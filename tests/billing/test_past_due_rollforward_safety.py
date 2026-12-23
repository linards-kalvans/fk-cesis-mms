"""Past-due catch-up — crash/retry safety guards (GREEN regression tests).

These complement ``tests/billing/test_past_due_rollforward.py``. They pin the
two places where re-dating could silently diverge Django from Invoice Ninja:

1. a row whose provider create was *attempted* but whose remote outcome is
   unknown locally (``external_status="failed"`` with no
   ``external_invoice_id``) is never re-dated, and
2. the duplicate-invoice-number recovery (a prior attempt reached the provider
   but crashed before the local id was persisted) refuses to adopt a remote
   invoice whose ``due_date`` disagrees with the installment being created.

Both paths fail loud (a stored ``due_date_conflict`` code staff can act on)
instead of rewriting a date to match.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.test import override_settings

pytestmark = pytest.mark.django_db

PINNED_TODAY = datetime.date(2026, 12, 10)
NEXT_REGULAR = datetime.date(2027, 1, 20)

INVOICE_NINJA = dict(
    INVOICE_PROVIDER_MODE="invoiceninja",
    INVOICE_NINJA_API_URL="https://in.example.com/api/v1",
    INVOICE_NINJA_API_KEY="secret-token",
    INVOICE_NINJA_NUMBER_PREFIX="MMS",
)


def _pin_clock(monkeypatch, day: datetime.date) -> None:
    from django.utils import timezone as django_timezone

    monkeypatch.setattr(django_timezone, "localdate", lambda: day)


def _plan(**kwargs):
    from apps.billing.models import MembershipPlan

    fields = dict(
        name="Sezona 2026/2027",
        season="2026/2027",
        annual_amount=Decimal("300.00"),
        installment_count=10,
        first_installment_month=9,
        payment_due_day=20,
        skip_months="7,12",
        is_active=True,
    )
    fields.update(kwargs)
    return MembershipPlan.objects.create(**fields)


def _record(guardian, plan):
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    member = Member.objects.create(full_name="Jānis Bērziņš", guardian=guardian)
    return BillingRecord.objects.create(
        member=member,
        plan=plan,
        season=plan.season,
        base_amount=Decimal("300.00"),
        final_amount=Decimal("300.00"),
    )


def _row(record, sequence, due_date, **kwargs):
    from apps.billing.models import BillingInvoice

    return BillingInvoice.objects.create(
        billing_record=record,
        sequence=sequence,
        due_date=due_date,
        amount=Decimal("30.00"),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 1. An ambiguous create attempt is never silently re-dated
# ---------------------------------------------------------------------------


def test_attempted_row_without_remote_id_is_not_redated(monkeypatch, guardian):
    """``external_status="failed"`` means a create was attempted. Its remote
    outcome is unknown locally, so the catch-up declines to move it."""
    from apps.billing.services import roll_forward_past_due_installments

    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, _plan())
    attempted = _row(record, 1, "2026-10-20", external_status="failed")

    assert roll_forward_past_due_installments(record) == []

    attempted.refresh_from_db()
    assert attempted.due_date == datetime.date(2026, 10, 20)


def test_never_attempted_rows_on_the_same_record_still_roll(monkeypatch, guardian):
    """The skipped ambiguous row does not block the rows that are provably
    untouched by the provider."""
    from apps.billing.services import roll_forward_past_due_installments

    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, _plan())
    attempted = _row(record, 1, "2026-10-20", external_status="failed")
    untouched = _row(record, 2, "2026-11-20")

    changed = roll_forward_past_due_installments(record)

    assert [row.pk for row in changed] == [untouched.pk]
    untouched.refresh_from_db()
    attempted.refresh_from_db()
    assert untouched.due_date == NEXT_REGULAR
    assert attempted.due_date == datetime.date(2026, 10, 20)


# ---------------------------------------------------------------------------
# 2. Duplicate-number recovery must not adopt a divergent remote invoice
# ---------------------------------------------------------------------------


def _billing_invoice(active_plan, guardian, due_date):
    from apps.billing.models import BillingInvoice

    record = _record(guardian, active_plan)
    guardian.external_client_id = "client-1"
    guardian.save(update_fields=["external_client_id"])
    return record, BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date=due_date,
        amount=Decimal("30.00"),
    )


def _duplicate_responses(number, lookup_rows):
    post = SimpleNamespace(
        status_code=422,
        json=lambda: {},
        text=(
            '{"message":"The given data was invalid.",'
            '"errors":{"number":["The number has already been taken."]}}'
        ),
    )
    lookup = SimpleNamespace(status_code=200, json=lambda: {"data": lookup_rows}, text="")
    return [post, lookup]


@override_settings(**INVOICE_NINJA)
def test_recovery_rejects_remote_invoice_with_a_different_due_date(
    active_plan, guardian
):
    from apps.integrations import invoice_ninja
    from apps.integrations.invoice_platform import InvoicePlatformConflictError

    record, billing_invoice = _billing_invoice(
        active_plan, guardian, NEXT_REGULAR
    )
    number = invoice_ninja._number(record, billing_invoice.sequence)

    with patch(
        "apps.integrations.invoice_ninja.requests.request",
        side_effect=_duplicate_responses(
            number,
            [{"id": "inv-old", "number": number, "due_date": "2026-10-20"}],
        ),
    ):
        with pytest.raises(InvoicePlatformConflictError):
            invoice_ninja.create_invoice(record, billing_invoice)


@override_settings(**INVOICE_NINJA)
def test_recovery_adopts_a_matching_remote_invoice(active_plan, guardian):
    from apps.integrations import invoice_ninja

    record, billing_invoice = _billing_invoice(active_plan, guardian, NEXT_REGULAR)
    number = invoice_ninja._number(record, billing_invoice.sequence)

    with patch(
        "apps.integrations.invoice_ninja.requests.request",
        side_effect=_duplicate_responses(
            number,
            [{"id": "inv-same", "number": number, "due_date": "2027-01-20"}],
        ),
    ):
        result = invoice_ninja.create_invoice(record, billing_invoice)

    assert result.external_id == "inv-same"


@override_settings(**INVOICE_NINJA)
def test_recovery_without_remote_due_date_fails_closed(active_plan, guardian):
    """An unverifiable recovery is refused, never adopted: absence of evidence
    that the dates agree is not evidence that they agree."""
    from apps.integrations import invoice_ninja
    from apps.integrations.invoice_platform import InvoicePlatformConflictError

    record, billing_invoice = _billing_invoice(active_plan, guardian, NEXT_REGULAR)
    number = invoice_ninja._number(record, billing_invoice.sequence)

    with patch(
        "apps.integrations.invoice_ninja.requests.request",
        side_effect=_duplicate_responses(number, [{"id": "inv-blind", "number": number}]),
    ):
        with pytest.raises(InvoicePlatformConflictError):
            invoice_ninja.create_invoice(record, billing_invoice)


def test_conflict_is_a_permanent_code_with_staff_copy():
    """A conflict must not be retried (a retry cannot fix it) and it reaches
    staff as a distinct, actionable Latvian message."""
    from apps.billing.messages import get_invoice_error_message
    from apps.integrations import tasks
    from apps.integrations.invoice_platform import InvoicePlatformConflictError

    code, retry = tasks._classify_invoice_error(
        InvoicePlatformConflictError("different due date")
    )
    assert (code, retry) == ("due_date_conflict", False)

    message = get_invoice_error_message("due_date_conflict")
    assert "Invoice Ninja" in message
    assert message != get_invoice_error_message("")
