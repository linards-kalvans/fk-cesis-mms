"""Read-only first-cycle planning using synthetic billing records."""

import io
import json
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.management import CommandError, call_command

from apps.billing.models import (
    BillingInvoice,
    BillingRecord,
    NativeInvoiceDocument,
    NativeInvoiceSequence,
)
from apps.core.models import AuditEvent
from apps.members.models import Member

pytestmark = pytest.mark.django_db


def _record(guardian, active_plan, *, mode="installments", **fields):
    member = Member.objects.create(full_name="Redaction sentinel", guardian=guardian)
    return BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=Decimal("120"),
        final_amount=Decimal("120"),
        status=BillingRecord.Status.CONFIRMED,
        payment_mode=mode,
        **fields,
    )


def _run(*records, issue_date="2027-01-10", start="2026-07", next_month=False, **options):
    output = io.StringIO()
    args = ["--from-month", start, "--issue-date", issue_date]
    for row in records:
        args.extend(["--record-id", str(row.pk if isinstance(row, BillingRecord) else row)])
    if next_month:
        args.append("--include-next-month")
    call_command("w2_preflight", *args, stdout=output, **options)
    assert "Redaction sentinel" not in output.getvalue()
    return json.loads(output.getvalue())


def _installment(record, sequence, covered, amount, **fields):
    return BillingInvoice.objects.create(
        billing_record=record,
        sequence=sequence,
        covered_month=date.fromisoformat(covered),
        due_date=date.fromisoformat(covered).replace(day=20),
        amount=Decimal(amount),
        **fields,
    )


def test_delayed_installments_use_covered_month_and_keep_zero_amount(
    guardian, active_plan,
):
    record = _record(guardian, active_plan)
    record.base_amount = record.final_amount = Decimal("790.00")
    record.save(update_fields=["base_amount", "final_amount"])
    _installment(record, 0, "2026-07-01", "30")
    _installment(record, 1, "2026-08-01", "40")
    _installment(record, 2, "2026-12-01", "40")
    _installment(record, 3, "2027-01-01", "0")
    _installment(record, 4, "2027-02-01", "80")
    _installment(record, 5, "2027-03-01", "600")

    with patch("apps.integrations.invoice_ninja._require_config") as provider:
        report = _run(record, record)
        provider.assert_not_called()
    assert report["selected_records"] == 1
    assert report["installments"] == [
        dict(covered_month="2026-08", due_date="2027-02-10", currency="EUR", count=1, total="40.00"),
        dict(covered_month="2027-01", due_date="2027-02-10", currency="EUR", count=1, total="0.00"),
    ]
    assert report["exclusions"]["excluded_calendar_month"] == 2
    assert len(_run(record, next_month=True)["installments"]) == 3
    assert not NativeInvoiceSequence.objects.exists()
    assert not NativeInvoiceDocument.objects.exists()
    assert not AuditEvent.objects.exists()
    assert record.invoices.count() == 6


def test_upfront_uses_one_separate_advisory_total_and_next_day(
    guardian, active_plan,
):
    first = _record(guardian, active_plan, mode="upfront")
    second = _record(guardian, active_plan, mode="upfront")
    report = _run(first, second, issue_date="2026-12-15", upfront_due_day=15)
    assert report["installments"] == []
    assert report["upfront_advisory"] == [
        dict(due_date="2027-01-15", currency="EUR", count=2, total="240.00"),
    ]
    assert report["exclusions"]["upfront_issuance_unavailable"] == 2
    with pytest.raises(CommandError, match="between 1 and 28"):
        _run(first, upfront_due_day=29)


def test_provider_footprints_and_missing_record_are_reported_without_ids(
    guardian, active_plan,
):
    record = _record(guardian, active_plan)
    _installment(record, 0, "2026-08-01", "40", external_status="failed")
    _installment(record, 1, "2026-09-01", "40")
    _installment(record, 2, "2026-09-01", "40")
    report = _run(record, 717171717)
    assert "717171717" not in json.dumps(report)
    assert report["installments"] == []
    assert report["exclusions"]["record_missing"] == 1
    assert report["exclusions"]["provider_or_payment_history"] == 1
    assert report["exclusions"]["ambiguous_schedule"] == 1


@pytest.mark.parametrize(
    ("issue_date", "start"),
    (("2027-01-33", "2026-09"), ("2027-01-10", "2027-02"), ("2027-01-10", "0000-01")),
)
def test_invalid_scope_fails_closed(guardian, active_plan, issue_date, start):
    record = _record(guardian, active_plan)
    with pytest.raises(CommandError, match="Invalid preflight window"):
        _run(record, issue_date=issue_date, start=start)


def test_derived_obligations_keep_rounding_and_skip_issued(
    guardian, active_plan,
):
    record = _record(
        guardian, active_plan, first_billing_month="2026-08",
        scheduled_installment_count=3,
    )
    record.final_amount = Decimal("100.00")
    record.save(update_fields=["final_amount"])
    NativeInvoiceDocument.objects.create(
        billing_record=record,
        series="TEST-PREFLIGHT",
        number=1,
        covered_month="2026-08",
        issue_date=date(2026, 8, 1),
        due_date=date(2026, 8, 10),
        amount=Decimal("33.33"),
        currency="EUR",
        member_name="Redaction sentinel",
        guardian_name="Redaction sentinel",
        plan_name="Redaction sentinel",
        season=active_plan.season,
        pdf_bytes=b"%PDF-1.4 synthetic",
        content_type="application/pdf",
        file_size=18,
        sha256="test-only",
    )
    report = _run(record, issue_date="2026-10-10", start="2026-08")
    assert report["exclusions"]["already_issued"] == 1
    assert report["installments"] == [
        dict(covered_month="2026-09", due_date="2026-11-10", currency="EUR", count=1, total="33.33"),
        dict(covered_month="2026-10", due_date="2026-11-10", currency="EUR", count=1, total="33.34"),
    ]
    assert NativeInvoiceDocument.objects.count() == 1
    assert not BillingInvoice.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_standalone_command_uses_read_only_postgresql_snapshot(
    guardian, active_plan, monkeypatch,
):
    from django.db import connection

    from apps.billing.management.commands import w2_preflight

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL read-only transaction required")
    record = _record(guardian, active_plan, mode="upfront")
    original = w2_preflight.preflight

    def inspect_transaction(*args, **kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SHOW transaction_isolation")
            assert cursor.fetchone() == ("repeatable read",)
            cursor.execute("SHOW transaction_read_only")
            assert cursor.fetchone() == ("on",)
        return original(*args, **kwargs)

    monkeypatch.setattr(w2_preflight, "preflight", inspect_transaction)
    report = _run(record)
    assert report["upfront_advisory"][0]["total"] == "120.00"
