"""Catch-up must not lie about what each installment pays for.

Regression tests for the review finding on ``apps.billing.messages``: the
parent-facing Invoice Ninja note used to derive the billed period from
``due_date``, so once catch-up moved several installments onto one catch-up
date every one of them claimed the same month. The billed period is now
snapshotted on the row (``BillingInvoice.covered_month``) at materialisation and
survives re-dating, retries and plan edits.

Everything here goes through the real payload/note builders
(``invoice_ninja._build_invoice_body`` → ``messages.invoice_public_note``) or the
real push worker, not through a re-implementation of the rule.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest

pytestmark = pytest.mark.django_db

PINNED_TODAY = datetime.date(2026, 12, 10)
NEXT_REGULAR = datetime.date(2027, 1, 20)

MONTH_ACCUSATIVE = {
    9: "septembri",
    10: "oktobri",
    11: "novembri",
    1: "janvāri",
}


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


def _record(guardian, plan, *, status="confirmed", payment_mode="installments"):
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    member = Member.objects.create(full_name="Jānis Bērziņš", guardian=guardian)
    return BillingRecord.objects.create(
        member=member,
        plan=plan,
        season=plan.season,
        base_amount=Decimal("300.00"),
        final_amount=Decimal("300.00"),
        payment_mode=payment_mode,
        status=status,
    )


def _body_spy(monkeypatch):
    """Capture the real Invoice Ninja payload per created invoice.

    ``state["fail"]`` holds sequences whose create should raise a retryable
    provider error, so one spy can cover a transient failure and its retry.
    """
    from apps.integrations import invoice_platform, invoice_ninja

    captured: list[dict] = []
    state: dict[str, set[int]] = {"fail": set()}

    def _create_invoice(record, billing_invoice):
        captured.append(invoice_ninja._build_invoice_body(record, billing_invoice))
        if billing_invoice.sequence in state["fail"]:
            raise invoice_platform.InvoicePlatformTransientError("provider down")
        return invoice_platform.InvoiceResult(
            external_id=f"spy-invoice-{billing_invoice.pk}"
        )

    monkeypatch.setattr(invoice_platform, "create_invoice", _create_invoice)
    return captured, state


def _note_months(captured: list[dict]) -> list[str]:
    months = []
    for body in captured:
        line = [ln for ln in body["public_notes"].splitlines() if "Maksājums par" in ln]
        assert len(line) == 1
        months.append(line[0])
    return months


# ---------------------------------------------------------------------------
# Snapshot at materialisation
# ---------------------------------------------------------------------------


def test_materialized_rows_snapshot_the_month_they_cover(guardian):
    from apps.billing.services import materialize_installments

    record = _record(guardian, _plan())
    rows = materialize_installments(record)

    assert [row.covered_month for row in rows] == [
        row.due_date.replace(day=1) for row in rows
    ]
    assert rows[0].due_date == datetime.date(2026, 9, 20)
    assert rows[0].covered_month == datetime.date(2026, 9, 1)


# ---------------------------------------------------------------------------
# Re-dating must not re-label
# ---------------------------------------------------------------------------


def test_catch_up_keeps_each_installments_own_period_in_the_public_note(
    monkeypatch, guardian
):
    from apps.billing import messages
    from apps.billing.services import (
        materialize_installments,
        roll_forward_past_due_installments,
    )

    record = _record(guardian, _plan())
    materialize_installments(record)
    _pin_clock(monkeypatch, PINNED_TODAY)

    changed = roll_forward_past_due_installments(record)

    assert [row.sequence for row in changed] == [1, 2, 3]
    assert {row.due_date for row in changed} == {NEXT_REGULAR}
    for row in changed:
        note = messages.invoice_public_note(record, row)
        assert MONTH_ACCUSATIVE[row.covered_month.month] in note
        assert "janvāri" not in note
    # All three now share one due date but still name three different months.
    assert len({messages.invoice_public_note(record, row) for row in changed}) == 3


def test_invoice_payload_carries_covered_month_and_rolled_due_date(
    monkeypatch, guardian
):
    from apps.billing.services import (
        materialize_installments,
        roll_forward_past_due_installments,
    )

    record = _record(guardian, _plan())
    materialize_installments(record)
    _pin_clock(monkeypatch, PINNED_TODAY)
    roll_forward_past_due_installments(record)

    captured, _state = _body_spy(monkeypatch)
    from apps.integrations import tasks

    tasks.push_billing_record(record.pk)

    rolled = [
        body
        for body in captured
        if body["public_notes"].splitlines()[1]
        in {
            "Maksājums par 2026. gada septembri",
            "Maksājums par 2026. gada oktobri",
            "Maksājums par 2026. gada novembri",
        }
    ]
    assert len(rolled) == 3
    for body in rolled:
        assert body["due_date"] == NEXT_REGULAR.isoformat()
        # Invoice Ninja's own "invoice date" is derived from the due date and is
        # not the billed period; the period lives in public_notes only.
        assert body["date"] == NEXT_REGULAR.replace(day=1).isoformat()


def test_upfront_note_stays_the_season_line_after_catch_up(monkeypatch, guardian):
    from apps.billing import messages
    from apps.billing.services import (
        materialize_installments,
        roll_forward_past_due_installments,
    )

    record = _record(guardian, _plan(installment_count=1), payment_mode="upfront")
    rows = materialize_installments(record)
    assert len(rows) == 1
    _pin_clock(monkeypatch, PINNED_TODAY)

    changed = roll_forward_past_due_installments(record)

    assert [row.pk for row in changed] == [rows[0].pk]
    row = changed[0]
    assert row.due_date == NEXT_REGULAR
    assert row.covered_month == datetime.date(2026, 9, 1)
    assert messages.invoice_public_note(record, row).splitlines()[1] == (
        "Maksājums par 2026./2027. gada sezonu"
    )


def test_notes_survive_a_retry_after_a_transient_failure(monkeypatch, guardian):
    """A retry must not re-label and must not re-date an already-created row."""
    from apps.billing.services import materialize_installments
    from apps.integrations import tasks

    record = _record(guardian, _plan())
    materialize_installments(record)
    _pin_clock(monkeypatch, PINNED_TODAY)

    captured, state = _body_spy(monkeypatch)
    state["fail"] = {3}
    with pytest.raises(tasks.RetryableInvoiceError):
        tasks.push_billing_record(record.pk)

    assert _note_months(captured) == [
        "Maksājums par 2026. gada septembri",
        "Maksājums par 2026. gada oktobri",
        # Captured before the transient error: this payload never became an
        # invoice, and it too names its own month (November), not the due month.
        "Maksājums par 2026. gada novembri",
    ]

    captured.clear()
    state["fail"] = set()
    tasks.push_billing_record(record.pk)

    # The remaining rows are created now, each with its own month, and the
    # already-created rows are never re-sent.
    assert _note_months(captured) == [
        "Maksājums par 2026. gada novembri",
        "Maksājums par 2027. gada janvāri",
        "Maksājums par 2027. gada februāri",
        "Maksājums par 2027. gada martu",
        "Maksājums par 2027. gada aprīli",
        "Maksājums par 2027. gada maiju",
        "Maksājums par 2027. gada jūniju",
        "Maksājums par 2027. gada augustu",
    ]
    # The first two created on the retry both land on the catch-up date: the
    # November installment was re-dated, January was naturally due then.
    assert [body["due_date"] for body in captured[:2]] == [NEXT_REGULAR.isoformat()] * 2
    assert "Maksājums par 2026. gada novembri" in captured[0]["public_notes"]


def test_plan_edit_after_catch_up_does_not_rewrite_the_billed_period(
    monkeypatch, guardian
):
    from apps.billing import messages
    from apps.billing.services import (
        materialize_installments,
        roll_forward_past_due_installments,
    )

    plan = _plan()
    record = _record(guardian, plan)
    materialize_installments(record)
    _pin_clock(monkeypatch, PINNED_TODAY)
    changed = roll_forward_past_due_installments(record)
    before = [messages.invoice_public_note(record, row) for row in changed]

    plan.payment_due_day = 5
    plan.skip_months = "1,2,3"
    plan.installment_count = 4
    plan.save(update_fields=["payment_due_day", "skip_months", "installment_count"])

    after = [
        messages.invoice_public_note(record, row.__class__.objects.get(pk=row.pk))
        for row in changed
    ]
    assert after == before


def test_legacy_row_without_a_snapshot_falls_back_to_its_original_due_month(
    guardian,
):
    """Rows created before the column existed: the due month was the only
    definition the period ever had, and the migration backfills it."""
    from apps.billing import messages
    from apps.billing.models import BillingInvoice

    record = _record(guardian, _plan())
    legacy = BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date=datetime.date(2026, 10, 20),
        amount=Decimal("30.00"),
    )
    assert legacy.covered_month is None

    assert "oktobri" in messages.invoice_public_note(record, legacy)


def test_migration_backfill_fills_a_missing_snapshot_from_the_due_month(guardian):
    """The data migration must derive legacy snapshots from the original due
    month — the only period definition that existed before catch-up."""
    import importlib

    from django.apps import apps as django_apps

    from apps.billing.models import BillingInvoice

    record = _record(guardian, _plan())
    row = BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date=datetime.date(2026, 11, 20),
        amount=Decimal("30.00"),
    )
    BillingInvoice.objects.filter(pk=row.pk).update(covered_month=None)

    migration = importlib.import_module(
        "apps.billing.migrations.0016_billinginvoice_covered_month"
    )
    migration._backfill_covered_month(django_apps, None)

    row.refresh_from_db()
    assert row.covered_month == datetime.date(2026, 11, 1)


# ---------------------------------------------------------------------------
# Preflight failure: an all-skipped plan must not strand the record
# ---------------------------------------------------------------------------


def test_push_records_an_all_skipped_plan_instead_of_stranding_pending(
    monkeypatch, guardian
):
    from apps.integrations import invoice_platform, tasks

    # Every month skipped: no billable month exists, so neither materialisation
    # nor catch-up can produce a date.
    plan = _plan(skip_months=",".join(str(m) for m in range(1, 13)))
    record = _record(guardian, plan)

    captured, _state = _body_spy(monkeypatch)
    provider_calls: list[str] = []
    monkeypatch.setattr(
        invoice_platform,
        "ensure_product",
        lambda p: provider_calls.append("ensure_product"),
    )
    monkeypatch.setattr(
        invoice_platform,
        "ensure_client",
        lambda g: provider_calls.append("ensure_client"),
    )

    tasks.push_billing_record(record.pk)

    record.refresh_from_db()
    assert record.external_status == "failed"
    assert record.external_status != "pending"
    assert record.external_error_code == "schedule_unavailable"
    # The preflight runs before any provider call, so this failure is provably
    # local: no invoice create AND no product/client ensure was attempted.
    assert captured == []
    assert provider_calls == []

    from apps.billing.services import roll_forward_past_due_installments

    # Nothing was materialised, so there is nothing to re-date and no target to
    # derive: catch-up is a no-op, not a second failure.
    assert roll_forward_past_due_installments(record) == []


def test_all_skipped_plan_failure_is_not_retried(monkeypatch, guardian):
    """A plan configuration fault is permanent: raising RetryableInvoiceError
    would burn the queue's retries on something only staff can fix."""
    from apps.integrations import tasks

    plan = _plan(skip_months=",".join(str(m) for m in range(1, 13)))
    record = _record(guardian, plan)

    _body_spy(monkeypatch)
    tasks.push_billing_record(record.pk)  # must not raise


def test_schedule_unavailable_copy_covers_any_invalid_billing_date():
    """The same code covers an impossible due day and a malformed month, so the
    copy must be about invalid billing dates — not only skipped months."""
    from apps.billing.messages import get_invoice_error_message

    message = get_invoice_error_message("schedule_unavailable")
    assert message != get_invoice_error_message("")
    assert "maksājumu datumi nav derīgi" in message
    assert "neietver nevienu derīgu mēnesi" not in message


# ---------------------------------------------------------------------------
# A broken plan must only fail a push that actually needs a schedule
# ---------------------------------------------------------------------------


def test_all_skipped_plan_without_past_due_rows_is_a_noop(monkeypatch, guardian):
    """No past-due row means no catch-up date is needed, so an unusable month
    configuration must not raise at all."""
    from apps.billing.models import BillingInvoice
    from apps.billing.services import roll_forward_past_due_installments

    plan = _plan(skip_months=",".join(str(m) for m in range(1, 13)))
    record = _record(guardian, plan)
    _pin_clock(monkeypatch, PINNED_TODAY)
    future = BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date=NEXT_REGULAR,
        amount=Decimal("300.00"),
        covered_month=datetime.date(2027, 1, 1),
    )

    assert roll_forward_past_due_installments(record) == []

    future.refresh_from_db()
    assert future.due_date == NEXT_REGULAR


def test_push_proceeds_for_existing_future_rows_on_an_all_skipped_plan(
    monkeypatch, guardian
):
    """Existing rows carry their own dates, so a bad plan must not block a push
    that needs no derivation."""
    from apps.billing.models import BillingInvoice
    from apps.integrations import tasks

    plan = _plan(skip_months=",".join(str(m) for m in range(1, 13)))
    record = _record(guardian, plan)
    _pin_clock(monkeypatch, PINNED_TODAY)
    BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date=NEXT_REGULAR,
        amount=Decimal("300.00"),
        covered_month=datetime.date(2027, 1, 1),
    )

    captured, _state = _body_spy(monkeypatch)
    tasks.push_billing_record(record.pk)

    record.refresh_from_db()
    assert record.external_status == "synced"
    assert record.external_error_code == ""
    assert [body["due_date"] for body in captured] == [NEXT_REGULAR.isoformat()]


def test_invalid_stored_due_day_records_schedule_unavailable_without_provider_call(
    monkeypatch, guardian
):
    """A due day below 1 cannot produce a calendar date. That must classify as
    schedule_unavailable (not escape as a bare date ValueError and strand the
    record in pending), before any provider call."""
    from apps.integrations import invoice_platform, tasks

    plan = _plan(payment_due_day=0)
    record = _record(guardian, plan)

    captured, _state = _body_spy(monkeypatch)
    provider_calls: list[str] = []
    monkeypatch.setattr(
        invoice_platform,
        "ensure_product",
        lambda p: provider_calls.append("ensure_product"),
    )
    monkeypatch.setattr(
        invoice_platform,
        "ensure_client",
        lambda g: provider_calls.append("ensure_client"),
    )

    tasks.push_billing_record(record.pk)  # must not raise

    record.refresh_from_db()
    assert record.external_status == "failed"
    assert record.external_status != "pending"
    assert record.external_error_code == "schedule_unavailable"
    assert captured == []
    assert provider_calls == []


def test_invalid_stored_due_day_with_existing_past_due_rows_is_classified(
    monkeypatch, guardian
):
    """The catch-up target needs the due day, so a bad day classifies the same
    way instead of raising out of the worker."""
    from apps.billing.models import BillingInvoice
    from apps.integrations import tasks

    plan = _plan(payment_due_day=0)
    record = _record(guardian, plan)
    _pin_clock(monkeypatch, PINNED_TODAY)
    past = BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date=datetime.date(2026, 11, 20),
        amount=Decimal("300.00"),
        covered_month=datetime.date(2026, 11, 1),
    )

    captured, _state = _body_spy(monkeypatch)
    tasks.push_billing_record(record.pk)

    record.refresh_from_db()
    assert record.external_status == "failed"
    assert record.external_error_code == "schedule_unavailable"
    assert captured == []
    past.refresh_from_db()
    assert past.due_date == datetime.date(2026, 11, 20)


def test_unrelated_pre_materialisation_failure_is_not_masked(monkeypatch, guardian):
    """Only the schedule error class is caught: an unrelated bug must still
    surface instead of being recorded as a plan configuration problem."""
    import apps.billing.services as billing_services
    from apps.integrations import tasks

    record = _record(guardian, _plan())

    def _boom(_record):
        raise RuntimeError("unexpected database problem")

    monkeypatch.setattr(billing_services, "materialize_installments", _boom)

    with pytest.raises(RuntimeError):
        tasks.push_billing_record(record.pk)

    record.refresh_from_db()
    assert record.external_status == "pending"  # claim committed; failure raised
    assert record.external_error_code != "schedule_unavailable"
