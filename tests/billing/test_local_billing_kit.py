"""Confirm the browser handoff fixtures against the native FiDAViSta parser."""

from datetime import date
from decimal import Decimal
from zipfile import ZipFile

import pytest

from apps.billing import native_statement_import as bank
from apps.billing.models import NativePaymentReceipt
from scripts.local_billing_kit import build
from tests.billing.test_native_statement_import import make_document


@pytest.mark.django_db
def test_kit_preview_matrix(settings, admin_user, tmp_path):
    source = "local:bank"
    settings.LOCAL_BILLING_ENABLED = True
    settings.NATIVE_INVOICE_SERIES = "FKC"
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {source: "Swedbank"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {source: settings.LOCAL_BILLING_IBAN}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {source: "ab" * 32}
    invoice = make_document(amount="80.00")
    invoice.series = "FKC"
    invoice.save(update_fields=["series"])

    path = tmp_path / "private" / "handoff.zip"
    build(path, invoice.number_display, date(2026, 5, 12))
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        build(path, invoice.number_display, date(2026, 5, 12))
    with ZipFile(path) as kit:
        files = {name: kit.read(name) for name in kit.namelist()}
    assert invoice.number_display.encode() in files["START-HERE.md"]
    assert files["compare-files.html"]

    def preview(name):
        return bank.preview_statement(actor=admin_user, source=source, raw=files[name])

    with pytest.raises(bank.StatementRejected):
        preview("01-wrong-account.xml")
    unknown = preview("02-unmatched.xml").receipts[0]
    assert unknown.amount == Decimal("17") and unknown.suggested_document is None
    match = preview("03-match.xml")
    assert match.receipts[0].suggested_document == invoice
    assert match.receipts[0].amount == Decimal("40")
    assert not NativePaymentReceipt.objects.exists()
    bank.confirm_statement(data=files["03-match.xml"], actor=admin_user, token=match.token)
    assert preview("03-match.xml").receipts[0].action == "existing"
    overlap = preview("04-overlap.xml")
    assert sorted(row.action for row in overlap.receipts) == ["create", "existing"]
    conflict = preview("05-conflict.xml")
    assert not conflict.receipts and len(conflict.quarantines) == 1
    assert "conflict" in conflict.quarantines[0].reason.lower()
    assert NativePaymentReceipt.objects.get().amount == Decimal("40")
