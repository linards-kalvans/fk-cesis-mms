import csv
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.billing import native_delivery
from apps.billing.models import NativeInvoiceDeliveryAttempt, NativeInvoiceDeliveryEvent
from apps.core.models import AuditEvent
from tests.admin_hub.test_native_delivery_batch import (
    local_invoice as local_invoice,
    sender as sender,
    verified_smtp_record as verified_smtp_record,
)
from tests.billing.test_native_delivery import make_document
from tests.billing.test_native_delivery import scenario as scenario

pytestmark = pytest.mark.django_db(transaction=True)

MESSAGE_ID = "mms-a1234567890123456789012345678901@club.example.invalid"
OTHER_ID = "mms-b1234567890123456789012345678901@club.example.invalid"
PRIVATE_SUBJECT = "Synthetic invoice details must never appear in the report"
PRIVATE_RECIPIENT = "private-recipient@example.invalid"
# July 1 in Riga runs from 21:00Z to 21:00Z on adjacent UTC dates.
START = datetime(2026, 6, 30, 21, tzinfo=UTC)
END = START + timedelta(days=1)


@pytest.mark.parametrize("smtp_raises", [False, True])
def test_smtp_message_id_is_recorded_before_send_and_reused_on_replay(
    local_invoice, sender, monkeypatch, smtp_raises,
):
    seen = []

    def send(message):
        persisted = NativeInvoiceDeliveryAttempt.objects.get(document=local_invoice)
        seen.append((
            persisted.status, getattr(persisted, "smtp_message_id", ""), str(message.message()["Message-ID"]),
        ))
        if smtp_raises:
            raise OSError("Uncertain SMTP outcome")
        return 1

    monkeypatch.setattr(mail.EmailMessage, "send", send)
    prepared = native_delivery.prepare(local_invoice, allow_smtp=True)
    kwargs = {"actor": sender, "expected_fingerprint": prepared.fingerprint()}
    attempt, created = native_delivery.deliver(local_invoice, **kwargs)
    assert created
    replay, created = native_delivery.deliver(local_invoice, **kwargs)
    assert not created
    assert attempt.pk == replay.pk
    (status_before_send, message_id, message_header), = seen
    assert status_before_send == "pending"
    assert re.fullmatch(r"mms-[0-9a-f]{32}@[^@<>\s]+", message_id)
    assert message_id == attempt.smtp_message_id == replay.smtp_message_id
    assert message_header == f"<{message_id}>"
    assert attempt.status == ("failed" if smtp_raises else "accepted")


def report(monkeypatch, provider_rows=(), *, start="2026-07-01", end="2026-07-01"):
    source = StringIO()
    writer = csv.writer(source)
    writer.writerow(["MessageID", "Status", "Subject", "Recipient(s)"])
    for message_id, status in provider_rows:
        writer.writerow([message_id, status, PRIVATE_SUBJECT, PRIVATE_RECIPIENT])
    source.seek(0)
    monkeypatch.setattr(sys, "stdin", source)
    output = StringIO()
    call_command("reconcile_zoho_delivery", "--from-date", start, "--to-date", end, stdout=output)
    raw = output.getvalue()
    for private_value in (PRIVATE_SUBJECT, PRIVATE_RECIPIENT, MESSAGE_ID, OTHER_ID):
        assert private_value not in raw
    return json.loads(raw)


@pytest.mark.parametrize(
    ("app_status", "provider_statuses", "expected"),
    [
        ("accepted", ["Delivered"], "matched"),
        ("accepted", [], "missing"),
        ("accepted", ["Delivered", "Delivered"], "duplicate"),
        ("accepted", ["Bounced"], "review"),
        ("accepted", ["<unknown private upstream status>"], "review"),
        ("pending", ["Delivered"], "review"),
        ("failed", ["Delivered"], "review"),
    ],
)
def test_zoho_report_compares_without_mutating_attempts(
    local_invoice, monkeypatch, app_status, provider_statuses, expected,
):
    attempt = NativeInvoiceDeliveryAttempt.objects.create(
        document=local_invoice, status=app_status, smtp_message_id=MESSAGE_ID, reserved_at=START,
    )
    before = (
        list(NativeInvoiceDeliveryAttempt.objects.values()),
        NativeInvoiceDeliveryEvent.objects.count(),
        AuditEvent.objects.count(),
    )
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected SMTP"))
    provider_rows = [(f"<{MESSAGE_ID}>", status) for status in provider_statuses]
    provider_rows.extend([
        (OTHER_ID, "Delivered"),
        (f"<{OTHER_ID}>", "Delivered"),
        ("non-invoice@example.invalid", "Delivered"),
    ])
    result = report(monkeypatch, provider_rows)
    row, = result["rows"]
    assert row["attempt_id"] == attempt.pk
    assert row["app"] == app_status
    assert row["result"] == expected
    assert "private upstream status" not in repr(result)
    assert result["provider_only"] == 1
    assert result["ignored_records"] == 1
    assert row["provider"] == [
        "unknown" if value.startswith("<") else value.lower() for value in provider_statuses
    ]
    assert before == (
        list(NativeInvoiceDeliveryAttempt.objects.values()),
        NativeInvoiceDeliveryEvent.objects.count(),
        AuditEvent.objects.count(),
    )


def test_zoho_report_uses_riga_dates_and_keeps_old_attempts_visible(local_invoice, monkeypatch):
    untracked = NativeInvoiceDeliveryAttempt.objects.create(
        document=local_invoice, status="accepted", reserved_at=END - timedelta(seconds=1),
    )
    for number, moment in ((2, START - timedelta(seconds=1)), (3, END)):
        document = make_document(
            local_invoice.billing_record, series=local_invoice.series, number=number, month=f"2026-0{number}",
        )
        NativeInvoiceDeliveryAttempt.objects.create(document=document, status="accepted", reserved_at=moment)
    result = report(monkeypatch)
    row, = result["rows"]
    assert row["attempt_id"] == untracked.pk
    assert row["result"] == "untracked"


def test_local_only_without_delivery_and_foreign_documents(local_invoice, settings, monkeypatch):
    settings.W2_DELIVERY_ENABLED = False
    foreign = make_document(local_invoice.billing_record, series="TEST-DEV", month="2026-03")
    NativeInvoiceDeliveryAttempt.objects.create(
        document=foreign, status="accepted", reserved_at=START,
    )
    assert report(monkeypatch)["rows"] == []
    settings.LOCAL_BILLING_ENABLED = False
    with pytest.raises(CommandError, match="Local invoice"):
        report(monkeypatch)


@pytest.mark.parametrize(
    ("source", "start", "end"),
    [
        ("Subject,Recipient\n", "2026-07-01", "2026-07-01"),
        ("MessageID,Status,Status\n", "2026-07-01", "2026-07-01"),
        ("MessageID,Status\nmalformed\n", "2026-07-01", "2026-07-01"),
        ("MessageID,Status\n", "2026-02-31", "2026-07-01"),
        ("MessageID,Status\n", "2026-07-02", "2026-07-01"),
    ],
)
def test_zoho_report_refuses_invalid_csv_schema_or_date_range(
    local_invoice, monkeypatch, source, start, end,
):
    monkeypatch.setattr(sys, "stdin", StringIO(source))
    with pytest.raises(CommandError) as error:
        call_command(
            "reconcile_zoho_delivery", "--from-date", start, "--to-date", end, stdout=StringIO(),
        )
    assert "Unknown command" not in str(error.value)
