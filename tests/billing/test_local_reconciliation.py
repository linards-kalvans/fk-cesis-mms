"""Verify that the real-data workflow keeps the TEST ledger separate."""

from decimal import Decimal

import pytest

from apps.billing import native_financial_register as register
from apps.billing import native_reconciliation as ledger
from apps.billing import native_statement_import as bank
from apps.billing import statement_retention
from apps.billing.models import NativeInvoiceDocument, NativePaymentReceipt, NativeStatementOriginal
from apps.core.models import AuditEvent
from tests.billing.test_fidavista_statement_import import (
    SOURCE as TEST_SOURCE,
    statement,
    transaction,
)
from tests.billing.test_native_statement_import import entry, make_document
from tests.billing.test_native_statement_import import statement as camt_statement

pytestmark = pytest.mark.django_db

LOCAL_BANK = "local:bank"
LOCAL_MANUAL = "local:manual"
LOCAL_ACCOUNT = "LV00HABA0000009999981"


def test_local_workflow_isolates_test_history_and_preserves_receipt_identity(settings, admin_user):
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {TEST_SOURCE: "Synthetic"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {TEST_SOURCE: "LV00HABA0000009999999"}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {TEST_SOURCE: "ab" * 32}

    invoice = make_document(number=2)
    stale_document = NativeInvoiceDocument.objects.get(pk=invoice.pk)
    stale_document.pk = None
    stale_document.number = 1
    stale_document.covered_month = "2026-04"
    stale_document.save()
    legacy_file = statement(transaction())
    old = bank.preview_statement(actor=admin_user, source=TEST_SOURCE, raw=legacy_file)
    bank.confirm_statement(data=legacy_file, actor=admin_user, token=old.token)

    settings.LOCAL_BILLING_ENABLED = True
    settings.NATIVE_INVOICE_SERIES = "CLUB-2026"
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {
        LOCAL_BANK: "Bank",
        LOCAL_MANUAL: "Manual",
    }
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {LOCAL_BANK: LOCAL_ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {}
    with pytest.raises(bank.StatementRejected, match="fidavista_key_invalid"):
        bank.preview_statement(
            actor=admin_user, source=LOCAL_BANK, raw=camt_statement(entry(), account=LOCAL_ACCOUNT)
        )
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {LOCAL_BANK: "cd" * 32}

    NativeInvoiceDocument.objects.filter(pk=invoice.pk).update(series="CLUB-2026")
    invoice.refresh_from_db()
    content = statement(
        transaction().replace("TEST-W2-001", invoice.number_display), account=LOCAL_ACCOUNT
    )
    preview = bank.preview_statement(actor=admin_user, source=LOCAL_BANK, raw=content)
    assert preview.receipts[0].suggested_document == invoice
    assert "1200000000000001" not in repr(preview.receipts)
    imported = bank.confirm_statement(data=content, actor=admin_user, token=preview.token)
    replay = bank.confirm_statement(data=content, actor=admin_user, token=preview.token)
    assert replay.replayed
    receipt = NativePaymentReceipt.objects.get(source=LOCAL_BANK)

    with pytest.raises(ledger.ReconciliationRejected):
        ledger.preview_allocation(
            actor=admin_user,
            receipt_id=str(receipt.pk),
            documents=[str(stale_document.pk)],
            amounts=["20"],
        )
    allocation = ledger.preview_allocation(
        actor=admin_user,
        receipt_id=str(receipt.pk),
        documents=[str(invoice.pk)],
        amounts=["20"],
    )
    ledger.confirm_allocation(
        actor=admin_user,
        token=allocation.token,
        receipt_id=str(receipt.pk),
        documents=[str(invoice.pk)],
        amounts=["20"],
        operation_id=allocation.operation_id,
    )
    bounds = register.parse_bounds(start="2026-05-08", end="2099-12-31")
    snapshot = register._load_snapshot(bounds)
    assert snapshot.totals["outstanding"] == Decimal("80.00")
    assert snapshot.totals["receipts"] == Decimal("20.00")
    original = NativeStatementOriginal.objects.get(statement_id=imported.import_pk)
    assert statement_retention.decrypt(original) == content

    manual = {
        "actor": admin_user,
        "source": LOCAL_MANUAL,
        "reference": "M-2026-001",
        "amount": "5.00",
        "currency": "EUR",
        "value_date": "2026-05-08",
    }
    assert ledger.record_receipt(**manual) == ledger.record_receipt(**manual)
    with pytest.raises(ledger.ReconciliationRejected, match="reference_invalid"):
        ledger.record_receipt(**(manual | {"reference": LOCAL_ACCOUNT}))

    overlap = manual | {
        "amount": str(receipt.amount), "value_date": receipt.value_date.isoformat(),
        "reference": "M-2026-002",
    }
    with pytest.raises(ledger.ReconciliationRejected, match="bank_overlap"):
        ledger.record_receipt(**overlap)
    assert not NativePaymentReceipt.objects.filter(reference=overlap["reference"]).exists()
    reviewed = ledger.record_receipt(**overlap, distinct_from_bank=True)
    audit = AuditEvent.objects.get(
        action=AuditEvent.Action.NATIVE_PAYMENT_RECEIPT_RECORDED, target_id=str(reviewed.pk),
    )
    assert audit.metadata["bank_overlap_reviewed"] is True
    assert reviewed.reference not in str(audit.metadata)

    settings.NATIVE_INVOICE_SERIES = "CLUB-2027"
    with pytest.raises(register.RegisterRejected, match="invoice_series_missing"):
        register._load_snapshot(register.parse_bounds())


def test_new_year_payment_can_match_and_allocate_to_previous_year_invoice(
    settings, admin_user, monkeypatch
):
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    settings.LOCAL_BILLING_ENABLED = True
    settings.NATIVE_INVOICE_SERIES = "FKC-2027"
    settings.NATIVE_INVOICE_ANNUAL_ROLLOVER = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {LOCAL_BANK: "Synthetic bank"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {LOCAL_BANK: LOCAL_ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {LOCAL_BANK: "cd" * 32}
    now = datetime(2028, 1, 5, 12, tzinfo=ZoneInfo("Europe/Riga"))
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    invoice = make_document()
    NativeInvoiceDocument.objects.filter(pk=invoice.pk).update(
        series="FKC-2027",
        issue_date=date(2027, 11, 5),
        due_date=date(2027, 11, 10),
        covered_month="2027-11",
    )
    invoice.refresh_from_db()

    content = statement(
        transaction()
        .replace("2026-05-08", "2028-01-05")
        .replace("TEST-W2-001", f"{invoice.number_display} Parauga Bērns 010100-00000 (2027-11)"),
        account=LOCAL_ACCOUNT,
    )
    plan = bank.preview_statement(actor=admin_user, source=LOCAL_BANK, raw=content)
    assert plan.receipts[0].suggested_document == invoice
    bank.confirm_statement(data=content, actor=admin_user, token=plan.token)
    receipt = NativePaymentReceipt.objects.get(source=LOCAL_BANK)
    assert not receipt.allocations.exists()
    assert receipt.classifications.get().document_id == invoice.pk

    selection = {
        "actor": admin_user,
        "receipt_id": str(receipt.pk),
        "documents": [str(invoice.pk)],
        "amounts": ["20"],
    }
    allocation = ledger.preview_allocation(**selection)
    recorded = ledger.confirm_allocation(
        **selection, token=allocation.token, operation_id=allocation.operation_id
    )
    assert recorded[0].document_id == invoice.pk
    assert ledger.receipt_remaining(receipt) == Decimal("0.00")
