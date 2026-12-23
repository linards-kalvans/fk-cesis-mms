"""Past-due installment roll-forward — RED regression tests (TDD).

Policy under test
-----------------
* An installment whose ``due_date`` is strictly before the calculation local
  date is moved to the next *regular* billable due date strictly after that
  date. The regular grid is the plan's own calendar: months listed in
  ``MembershipPlan.skip_months`` are skipped, the day is ``payment_due_day``
  clamped to the month length, and December rolls into January of the next
  year.
* Every past-due row of one record lands on that *same* date; each row keeps
  its own ``amount`` and ``sequence``.
* Future rows and rows due *today* are never touched.
* An upfront record stays a single invoice.
* A pushed or sent invoice is never altered — including in mixed records
  (some rows already pushed, some not) and on retries.
* Existing unpushed/unsent materialized rows are fixed before the push
  creates any remote invoice, idempotently and without remote changes.
* Autosend keeps its existing "on/after the 1st of the due month" behaviour.

Expected implementation surface (assumptions are listed in the hand-off
report):
    ``apps.billing.services.roll_forward_past_due_installments(record, today=None)``
        returns the rows it changed, ordered by ``sequence``.
    ``apps.integrations.tasks.push_billing_record()``
        applies it to every row without a remote invoice *before* creating
        any remote invoice.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.test import override_settings
from django.utils import timezone

pytestmark = pytest.mark.django_db

PINNED_TODAY = datetime.date(2026, 12, 10)
# Next regular billable date after PINNED_TODAY for skip_months="7,12",
# payment_due_day=20: December is skipped, so January 2027 day 20.
NEXT_REGULAR = datetime.date(2027, 1, 20)
# A date that is unambiguously in the past for every scenario below.
LONG_PAST = datetime.date(2026, 1, 15)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pin_clock(monkeypatch, day: datetime.date) -> None:
    """Pin the "calculation local date" without freezegun.

    ``apps.billing.services`` and ``apps.integrations.tasks`` both resolve the
    local date through ``django.utils.timezone.localdate`` at call time, so
    patching the module attribute pins both call sites.
    """
    from django.utils import timezone as django_timezone

    monkeypatch.setattr(django_timezone, "localdate", lambda: day)


def _plan(
    *,
    due_day: int = 20,
    skip_months: str = "7,12",
    installment_count: int = 10,
    first_installment_month: int = 9,
    season: str = "2026/2027",
):
    from apps.billing.models import MembershipPlan

    return MembershipPlan.objects.create(
        name=f"Sezona {season}",
        season=season,
        annual_amount=Decimal("300.00"),
        installment_count=installment_count,
        first_installment_month=first_installment_month,
        payment_due_day=due_day,
        skip_months=skip_months,
        is_active=True,
    )


def _record(
    guardian,
    plan,
    *,
    payment_mode: str = "installments",
    final: str = "300.00",
    status: str = "draft",
    external_status: str = "",
):
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    member = Member.objects.create(full_name="Jānis Bērziņš", guardian=guardian)
    return BillingRecord.objects.create(
        member=member,
        plan=plan,
        season=plan.season,
        base_amount=Decimal(final),
        final_amount=Decimal(final),
        payment_mode=payment_mode,
        status=status,
        external_status=external_status,
    )


def _row(record, sequence: int, due_date, amount: str = "30.00", **kwargs):
    from apps.billing.models import BillingInvoice

    if isinstance(due_date, str):
        due_date = datetime.date.fromisoformat(due_date)
    return BillingInvoice.objects.create(
        billing_record=record,
        sequence=sequence,
        due_date=due_date,
        amount=Decimal(amount),
        **kwargs,
    )


def _row_spy(monkeypatch):
    """Spy on ``create_invoice``: records ``(sequence, due_date)`` per call and
    returns a stub remote id. Panicking sequences listed in the returned
    ``state["fail"]`` set raise a retryable provider error instead."""
    from apps.integrations import invoice_platform

    calls: list[tuple[int, datetime.date]] = []
    state: dict[str, set[int]] = {"fail": set()}

    def _create_invoice(record, billing_invoice):
        if billing_invoice.sequence in state["fail"]:
            raise invoice_platform.InvoicePlatformTransientError("provider down")
        calls.append((billing_invoice.sequence, billing_invoice.due_date))
        return invoice_platform.InvoiceResult(
            external_id=f"spy-invoice-{billing_invoice.pk}"
        )

    monkeypatch.setattr(invoice_platform, "create_invoice", _create_invoice)
    return calls, state


def _forbid_remote_mutations(monkeypatch) -> list[str]:
    """Make every non-create remote call observable. The roll-forward must not
    change anything already at the provider."""
    from apps.integrations import invoice_platform

    touched: list[str] = []
    for name in ("email_invoice", "archive_invoice", "cancel_invoice"):
        monkeypatch.setattr(
            invoice_platform,
            name,
            lambda *a, _name=name, **k: touched.append(_name),
        )
    return touched


# ---------------------------------------------------------------------------
# Service contract: which date, and which rows move
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("today", "due_day", "skip_months", "expected"),
    [
        # The current month's due day is still ahead of today -> stay there.
        (datetime.date(2026, 9, 5), 20, "", datetime.date(2026, 9, 20)),
        # Due date equal to today is NOT strictly before today, and the same
        # month's day is not strictly after today -> advance one month.
        (datetime.date(2026, 9, 20), 20, "", datetime.date(2026, 10, 20)),
        # December is a skip month -> January of the next year.
        (datetime.date(2026, 12, 10), 20, "7,12", datetime.date(2027, 1, 20)),
        # payment_due_day clamped to a short month.
        (datetime.date(2027, 2, 10), 31, "", datetime.date(2027, 2, 28)),
        # Leap February keeps day 29, not 28.
        (datetime.date(2028, 2, 10), 31, "", datetime.date(2028, 2, 29)),
        # Clamped day already passed this month -> next month, full day.
        (datetime.date(2027, 2, 28), 31, "", datetime.date(2027, 3, 31)),
        # Year boundary crossed while skipping December.
        (datetime.date(2026, 12, 31), 31, "7,12", datetime.date(2027, 1, 31)),
    ],
)
def test_past_due_row_moves_to_next_regular_billable_due_date(
    monkeypatch, guardian, today, due_day, skip_months, expected
):
    from apps.billing.services import roll_forward_past_due_installments

    plan = _plan(due_day=due_day, skip_months=skip_months)
    _pin_clock(monkeypatch, today)
    record = _record(guardian, plan)
    row = _row(record, 1, LONG_PAST)

    changed = roll_forward_past_due_installments(record)

    assert [r.pk for r in changed] == [row.pk]
    row.refresh_from_db()
    assert row.due_date == expected


def test_past_due_rows_share_one_target_and_keep_amount_and_sequence(
    monkeypatch, guardian
):
    from apps.billing.services import roll_forward_past_due_installments

    plan = _plan()
    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, plan)
    past = [
        _row(record, 1, "2026-09-20", "30.00"),
        _row(record, 2, "2026-10-20", "30.01"),
        _row(record, 3, "2026-11-20", "29.99"),
    ]
    due_today = _row(record, 4, PINNED_TODAY, "30.00")
    future = _row(record, 5, "2027-01-20", "30.00")
    amounts = {row.pk: row.amount for row in past}
    sequences = {row.pk: row.sequence for row in past}

    changed = roll_forward_past_due_installments(record)

    assert [row.pk for row in changed] == [row.pk for row in past]
    for row in past:
        row.refresh_from_db()
        assert row.due_date == NEXT_REGULAR
        assert row.amount == amounts[row.pk]
        assert row.sequence == sequences[row.pk]

    # Rows due today (not strictly before) and future rows are untouched.
    due_today.refresh_from_db()
    future.refresh_from_db()
    assert due_today.due_date == PINNED_TODAY
    assert future.due_date == datetime.date(2027, 1, 20)


def test_default_calculation_date_comes_from_the_local_clock(monkeypatch, guardian):
    from apps.billing.services import roll_forward_past_due_installments

    plan = _plan()
    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, plan)
    row = _row(record, 1, "2026-11-20")

    roll_forward_past_due_installments(record)  # no explicit `today`

    row.refresh_from_db()
    assert row.due_date == NEXT_REGULAR


def test_upfront_record_stays_a_single_invoice(monkeypatch, guardian):
    from apps.billing.models import BillingInvoice
    from apps.billing.services import roll_forward_past_due_installments

    plan = _plan(installment_count=1)
    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, plan, payment_mode="upfront", final="300.00")
    row = _row(record, 1, "2026-09-20", "300.00")

    roll_forward_past_due_installments(record)

    rows = list(BillingInvoice.objects.filter(billing_record=record))
    assert len(rows) == 1
    assert rows[0].pk == row.pk
    assert rows[0].sequence == 1
    assert rows[0].amount == Decimal("300.00")
    assert rows[0].due_date == NEXT_REGULAR


def test_pushed_sent_cancelled_and_future_rows_are_never_altered(
    monkeypatch, guardian
):
    from apps.billing.services import roll_forward_past_due_installments

    plan = _plan()
    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, plan)
    sent_at = timezone.now()
    sent = _row(
        record,
        1,
        "2026-09-20",
        external_invoice_id="inv-sent",
        external_status="sent",
        sent_at=sent_at,
    )
    pushed_draft = _row(
        record, 2, "2026-10-20", external_invoice_id="inv-draft", external_status="created"
    )
    pending = _row(record, 3, "2026-11-20")
    future = _row(record, 4, "2027-01-20")
    cancelled = _row(
        record, 5, "2026-10-20", cancelled_at=sent_at, cancellation_reason="test"
    )

    changed = roll_forward_past_due_installments(record)

    assert [row.pk for row in changed] == [pending.pk]

    sent.refresh_from_db()
    pushed_draft.refresh_from_db()
    cancelled.refresh_from_db()
    future.refresh_from_db()
    pending.refresh_from_db()

    assert sent.due_date == datetime.date(2026, 9, 20)
    assert sent.external_invoice_id == "inv-sent"
    assert sent.external_status == "sent"
    assert sent.sent_at == sent_at

    assert pushed_draft.due_date == datetime.date(2026, 10, 20)
    assert pushed_draft.external_invoice_id == "inv-draft"
    assert pushed_draft.external_status == "created"

    # A locally cancelled installment is never resurrected.
    assert cancelled.due_date == datetime.date(2026, 10, 20)
    assert cancelled.cancelled_at is not None

    assert future.due_date == datetime.date(2027, 1, 20)
    assert pending.due_date == NEXT_REGULAR


def test_roll_forward_is_idempotent(monkeypatch, guardian):
    from apps.billing.services import roll_forward_past_due_installments

    plan = _plan()
    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, plan)
    pending = _row(record, 1, "2026-11-20")
    pushed = _row(
        record, 2, "2026-10-20", external_invoice_id="inv-1", external_status="sent"
    )

    roll_forward_past_due_installments(record)
    second = roll_forward_past_due_installments(record)

    assert second == []
    pending.refresh_from_db()
    pushed.refresh_from_db()
    assert pending.due_date == NEXT_REGULAR
    # A past-due row that lives at the provider stays where it is, forever.
    assert pushed.due_date == datetime.date(2026, 10, 20)


def test_record_without_past_due_rows_is_a_noop(monkeypatch, guardian):
    from apps.billing.services import roll_forward_past_due_installments

    plan = _plan()
    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, plan)
    today_row = _row(record, 1, PINNED_TODAY)
    future = _row(record, 2, "2027-01-20")

    assert roll_forward_past_due_installments(record) == []

    today_row.refresh_from_db()
    future.refresh_from_db()
    assert today_row.due_date == PINNED_TODAY
    assert future.due_date == datetime.date(2027, 1, 20)


# ---------------------------------------------------------------------------
# Push path: fix unpushed rows before any remote invoice exists
# ---------------------------------------------------------------------------


def test_push_rolls_forward_unpushed_rows_before_creating_remote_invoices(
    monkeypatch, guardian
):
    from apps.integrations import tasks

    plan = _plan()
    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, plan, status="confirmed")
    sent_at = timezone.now()
    sent = _row(
        record,
        1,
        "2026-09-20",
        external_invoice_id="inv-sent",
        external_status="sent",
        sent_at=sent_at,
    )
    pushed_draft = _row(
        record, 2, "2026-10-20", external_invoice_id="inv-draft", external_status="created"
    )
    pending_a = _row(record, 3, "2026-11-20")
    pending_b = _row(record, 4, "2026-10-20")
    future = _row(record, 5, "2027-01-20")

    created, _state = _row_spy(monkeypatch)
    remote_mutations = _forbid_remote_mutations(monkeypatch)

    tasks.push_billing_record(record.pk)

    # Only the rows without a remote invoice are created, and each one is
    # created with the rolled-forward due date.
    assert created == [
        (3, NEXT_REGULAR),
        (4, NEXT_REGULAR),
        (5, datetime.date(2027, 1, 20)),
    ]
    assert remote_mutations == []  # no email / archive / cancel on the provider

    sent.refresh_from_db()
    pushed_draft.refresh_from_db()
    pending_a.refresh_from_db()
    pending_b.refresh_from_db()
    future.refresh_from_db()

    assert sent.due_date == datetime.date(2026, 9, 20)
    assert sent.external_status == "sent"
    assert sent.sent_at == sent_at
    assert pushed_draft.due_date == datetime.date(2026, 10, 20)
    assert pushed_draft.external_invoice_id == "inv-draft"

    assert pending_a.due_date == NEXT_REGULAR
    assert pending_b.due_date == NEXT_REGULAR
    assert pending_a.external_invoice_id and pending_b.external_invoice_id
    assert future.due_date == datetime.date(2027, 1, 20)
    # Rolling the due date never rewrites the installment amount.
    assert pending_a.amount == Decimal("30.00")
    assert pending_b.amount == Decimal("30.00")
    assert [pending_a.sequence, pending_b.sequence, future.sequence] == [3, 4, 5]

    record.refresh_from_db()
    assert record.external_status == "synced"


def test_push_retry_after_transient_failure_never_moves_pushed_rows(
    monkeypatch, guardian
):
    from apps.integrations import tasks

    plan = _plan()
    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, plan, status="confirmed")
    sent = _row(
        record,
        1,
        "2026-09-20",
        external_invoice_id="inv-sent",
        external_status="sent",
        sent_at=timezone.now(),
    )
    pending_a = _row(record, 2, "2026-10-20")
    pending_b = _row(record, 3, "2026-11-20")
    pending_c = _row(record, 4, "2026-12-05")

    created, state = _row_spy(monkeypatch)
    state["fail"] = {3}

    with pytest.raises(tasks.RetryableInvoiceError):
        tasks.push_billing_record(record.pk)

    record.refresh_from_db()
    assert record.external_status == "failed"
    pending_a.refresh_from_db()
    assert pending_a.due_date == NEXT_REGULAR
    first_pass_created = list(created)
    assert first_pass_created == [(2, NEXT_REGULAR)]

    # Provider is healthy again: the retry finishes the remaining rows.
    state["fail"] = set()
    tasks.push_billing_record(record.pk)

    assert created == [
        (2, NEXT_REGULAR),
        (3, NEXT_REGULAR),
        (4, NEXT_REGULAR),
    ]
    # The already-pushed row is never created twice and never re-dated.
    assert [seq for seq, _due in created].count(2) == 1

    sent.refresh_from_db()
    pending_a.refresh_from_db()
    pending_b.refresh_from_db()
    pending_c.refresh_from_db()
    assert sent.due_date == datetime.date(2026, 9, 20)
    assert pending_a.due_date == NEXT_REGULAR
    assert pending_b.due_date == NEXT_REGULAR
    assert pending_c.due_date == NEXT_REGULAR

    record.refresh_from_db()
    assert record.external_status == "synced"


def test_push_never_creates_a_remote_invoice_that_is_already_past_due(
    monkeypatch, guardian
):
    from apps.billing.models import BillingInvoice
    from apps.integrations import tasks

    plan = _plan()
    _pin_clock(monkeypatch, PINNED_TODAY)
    record = _record(guardian, plan, status="confirmed")

    created, _state = _row_spy(monkeypatch)
    remote_mutations = _forbid_remote_mutations(monkeypatch)

    tasks.push_billing_record(record.pk)

    assert created, "expected installments to be created at the provider"
    assert all(due_date > PINNED_TODAY for _seq, due_date in created)
    assert remote_mutations == []

    stored = list(
        BillingInvoice.objects.filter(billing_record=record).values_list(
            "due_date", flat=True
        )
    )
    assert stored
    assert all(due_date > PINNED_TODAY for due_date in stored)


# ---------------------------------------------------------------------------
# Autosend: the existing "due month" behaviour is preserved
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("due_date", "today", "expected"),
    [
        # Same month, before the invoice's own due day -> already due.
        (datetime.date(2026, 12, 20), datetime.date(2026, 12, 10), True),
        # Past due rows keep being catch-up sent.
        (datetime.date(2026, 11, 20), datetime.date(2026, 12, 10), True),
        # A rolled-forward row is not sent in the month before its due month.
        (NEXT_REGULAR, PINNED_TODAY, False),
        (NEXT_REGULAR, datetime.date(2027, 1, 1), True),
        # Clamped short-month due date: due from the 1st of that month.
        (datetime.date(2027, 2, 28), datetime.date(2027, 2, 1), True),
    ],
)
def test_autosend_due_month_predicate_is_unchanged(due_date, today, expected):
    from apps.billing.models import BillingInvoice
    from apps.billing.services import is_invoice_due_to_send

    invoice = BillingInvoice(
        sequence=1,
        due_date=due_date,
        amount=Decimal("30.00"),
        external_invoice_id="inv-1",
        external_status="created",
    )
    assert is_invoice_due_to_send(invoice, today) is expected


@override_settings(BILLING_AUTOSEND_ENABLED=True)
def test_rolled_forward_rows_are_not_autosent_before_their_due_month(
    monkeypatch, guardian
):
    from apps.billing.services import roll_forward_past_due_installments
    from apps.integrations import invoice_platform, tasks

    plan = _plan()
    record = _record(guardian, plan)
    row = _row(record, 1, "2026-11-20")

    _pin_clock(monkeypatch, PINNED_TODAY)
    roll_forward_past_due_installments(record)

    # Becomes a live provider draft only after the roll-forward, exactly like
    # a pushed installment.
    row.refresh_from_db()
    row.external_invoice_id = "inv-rolled"
    row.external_status = "created"
    row.save(update_fields=["external_invoice_id", "external_status", "updated_at"])

    emailed: list[str] = []
    monkeypatch.setattr(invoice_platform, "email_invoice", lambda eid: emailed.append(eid))

    tasks.send_due_invoices()  # pinned today: 2026-12-10, before 2027-01-20

    assert emailed == []

    _pin_clock(monkeypatch, datetime.date(2027, 1, 1))
    tasks.send_due_invoices()

    assert emailed == ["inv-rolled"]
