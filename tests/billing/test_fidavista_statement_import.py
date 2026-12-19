"""Synthetic FiDAViSta statement import regressions."""

import pytest
from django.contrib.auth import get_user_model

from apps.billing import native_reconciliation, native_statement_import as importer
from apps.billing.models import NativePaymentReceipt

pytestmark = pytest.mark.django_db

SOURCE = "fixture:fidavista"
ACCOUNT = "LV00HABA0000009999999"
NS = "http://www.bankasoc.lv/fidavista/fidavista0101.xsd"


@pytest.fixture
def context(settings):
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {SOURCE: "Synthetic"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {SOURCE: "ab" * 32}
    return get_user_model().objects.create_superuser(username="fidavista-test")


def transaction(reference="1200000000000001", amount="20.00", direction="C"):
    return (
        "<TrxSet><TypeCode>INP</TypeCode><TypeName>Maksājums</TypeName>"
        "<RegDate>2026-05-08</RegDate><BookDate>2026-05-08</BookDate>"
        "<ValueDate>2026-05-08</ValueDate>"
        f"<BankRef>{reference}</BankRef><CorD>{direction}</CorD>"
        f"<AccAmt>{amount}</AccAmt><PmtInfo>TEST-W2-001</PmtInfo></TrxSet>"
    )


def statement(*entries, encoding="UTF-8", account=ACCOUNT):
    xml = (
        f'<?xml version="1.0" encoding="{encoding}"?>'
        f'<FIDAVISTA xmlns="{NS}"><Header><From>HABALV22</From></Header>'
        f"<Statement><BankSet><LegalId>40003074764</LegalId></BankSet><AccountSet><AccNo>{account}</AccNo><CcyStmt><Ccy>EUR</Ccy>"
        f"{''.join(entries)}</CcyStmt></AccountSet></Statement></FIDAVISTA>"
    )
    return xml.encode("cp1257" if encoding == "WINDOWS-1257" else "utf-8")


def preview(actor, raw):
    return importer.preview_statement(actor=actor, source=SOURCE, raw=raw)


@pytest.mark.parametrize("encoding", ["UTF-8", "WINDOWS-1257"])
def test_fidavista_preview_and_replay(context, encoding):
    content = statement(transaction(), transaction("1200000000000002", direction="D"), encoding=encoding)
    first = preview(context, content)
    assert len(first.receipts) == 1
    assert first.receipts[0].suggested_document is None
    assert not first.quarantines
    assert NativePaymentReceipt.objects.count() == 0
    importer.confirm_statement(data=content, actor=context, token=first.token)
    again = preview(context, statement(transaction(), transaction("1200000000000003"), encoding=encoding))
    assert sorted(row.action for row in again.receipts) == ["create", "existing"]
    importer.confirm_statement(data=statement(transaction(), transaction('1200000000000003'), encoding=encoding), actor=context, token=again.token)
    assert NativePaymentReceipt.objects.count() == 2
    conflict = preview(context, statement(transaction(amount="21.00"), encoding=encoding))
    assert len(conflict.quarantines) == 1
    assert "conflict" in conflict.quarantines[0].reason.lower()


def test_fidavista_rejects_wrong_account_and_unsafe_xml(context):
    with pytest.raises(importer.StatementRejected):
        preview(context, statement(transaction(), account="LV00HABA0000000000000"))
    with pytest.raises(importer.StatementRejected):
        preview(context, b'<!DOCTYPE FIDAVISTA [<!ENTITY x "x">]>' + statement(transaction()))
    assert NativePaymentReceipt.objects.count() == 0


def test_numeric_bank_reference_is_hmac_protected(context):
    sensitive = "1234567890123456"
    result = preview(context, statement(transaction(sensitive)))
    assert len(result.receipts) == 1
    assert result.receipts[0].reference.startswith("fidavista:")
    assert not result.quarantines
    assert sensitive not in repr(result)
    importer.confirm_statement(data=statement(transaction(sensitive)), actor=context, token=result.token)
    assert sensitive not in repr(list(NativePaymentReceipt.objects.values()))


def test_unconfigured_key_rejects_input(context, settings):
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {}
    with pytest.raises(importer.StatementRejected):
        preview(context, statement(transaction()))


def test_changed_key_invalidates_preview(context, settings):
    result = preview(context, statement(transaction()))
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {SOURCE: "cd" * 32}
    with pytest.raises(importer.StatementRejected):
        importer.confirm_statement(data=statement(transaction()), actor=context, token=result.token)
    assert NativePaymentReceipt.objects.count() == 0


def test_source_history_rejects_key_change_and_manual_overlap(context, settings):
    with pytest.raises(native_reconciliation.ReconciliationRejected) as manually_rejected:
        native_reconciliation.record_receipt(
            actor=context,
            source=SOURCE,
            reference="fixture:manual",
            amount="20.00",
            currency="EUR",
            value_date="2026-05-08",
        )
    assert manually_rejected.value.code == "source_invalid"
    first = preview(context, statement(transaction()))
    importer.confirm_statement(data=statement(transaction()), actor=context, token=first.token)

    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {SOURCE: "cd" * 32}
    with pytest.raises(importer.StatementRejected) as changed:
        preview(context, statement(transaction()))
    assert changed.value.code == "fidavista_source_conflict"
    assert NativePaymentReceipt.objects.count() == 1


def test_quarantine_only_confirmation_binds_source(context, settings):
    content = statement(transaction("invalid reference"))
    first = preview(context, content)
    assert not first.receipts and len(first.quarantines) == 1
    importer.confirm_statement(data=content, actor=context, token=first.token)

    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {SOURCE: "cd" * 32}
    with pytest.raises(importer.StatementRejected) as changed:
        preview(context, content)
    assert changed.value.code == "fidavista_source_conflict"


@pytest.mark.django_db(transaction=True)
def test_concurrent_overlapping_fidavista_confirmations(context):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("FiDAViSta confirmation locking requires PostgreSQL")
    first = preview(context, statement(transaction()))
    second = preview(context, statement(transaction(), transaction("1200000000000002", direction="D")))
    barrier = Barrier(2, timeout=15)

    def confirm(token, raw):
        try:
            with connections["default"].cursor() as cursor:
                cursor.execute("SET lock_timeout = '15s'")
                cursor.execute("SELECT pg_backend_pid()")
                pid = cursor.fetchone()[0]
            actor = get_user_model().objects.get(pk=context.pk)
            barrier.wait()
            try:
                importer.confirm_statement(data=raw, actor=actor, token=token)
                return pid, "confirmed"
            except importer.StatementRejected as exc:
                return pid, exc.code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(confirm, first.token, statement(transaction())), pool.submit(confirm, second.token, statement(transaction(), transaction("1200000000000002", direction="D")))]
        results = [future.result(timeout=30) for future in futures]
    assert len({pid for pid, _ in results}) == 2
    assert sorted(result for _, result in results) == ["confirmed", "stale_preview"]
    assert NativePaymentReceipt.objects.filter(source=SOURCE).count() == 1


def test_invalid_reference_and_unknown_credit_are_quarantined(context):
    invalid = transaction(reference="bad reference")
    unknown = transaction(reference="1200000000000002").replace("<TypeCode>INP</TypeCode>", "<TypeCode>OTHER</TypeCode>")
    result = preview(context, statement(invalid, unknown))
    assert not result.receipts
    assert len(result.quarantines) == 2
    assert "bad reference" not in repr(result)


def test_hub_upload_shows_preview_without_bank_reference(context):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.test import Client
    from django.urls import reverse

    client = Client()
    client.force_login(context)
    raw_reference = "1200000000000001"
    response = client.post(
        reverse("admin_hub:native-statement-import"),
        {
            "intent": "preview",
            "source": SOURCE,
            "statement": SimpleUploadedFile(
                "synthetic.xml",
                statement(transaction(raw_reference), encoding="WINDOWS-1257"),
                content_type="application/xml",
            ),
        },
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert 'data-d7-form="confirm"' in content
    assert "20.00" in content
    assert raw_reference not in content
    assert ACCOUNT not in content
    assert NativePaymentReceipt.objects.count() == 0

    reconciliation_page = client.get(reverse("admin_hub:native-reconciliation"))
    assert reconciliation_page.status_code == 200
    assert not reconciliation_page.context["can_record"]
    assert SOURCE not in reconciliation_page.context["sources"]
