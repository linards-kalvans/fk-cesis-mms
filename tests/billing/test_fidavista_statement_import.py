"""Synthetic FiDAViSta statement import regressions."""

from datetime import datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model

from apps.billing import native_financial_register as register
from apps.billing import native_reconciliation
from apps.billing import native_statement_import as importer
from apps.billing.models import NativePaymentReceipt, NativeStatementImport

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


@pytest.mark.parametrize("alias_key", ["ab", "cd"])
def test_account_alias_cannot_import_same_economic_receipt(context, settings, monkeypatch, alias_key):
    monkeypatch.setattr("django.utils.timezone.now", lambda: datetime.fromisoformat("2026-05-09T12:00:00+03:00"))
    raw = statement(transaction())
    importer.confirm_statement(data=raw, actor=context, token=preview(context, raw).token)
    alias = "fixture:alias"
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {
        SOURCE: "Original synthetic account",
        alias: "Alias",
    }
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: ACCOUNT, alias: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {SOURCE: "ab" * 32, alias: alias_key * 32}

    with pytest.raises(importer.StatementRejected) as rejected:
        alias_preview = importer.preview_statement(actor=context, source=alias, raw=raw)
        importer.confirm_statement(data=raw, actor=context, token=alias_preview.token)
    assert rejected.value.code == "fidavista_source_conflict"
    receipt = NativePaymentReceipt.objects.get()
    assert receipt.source == SOURCE
    bounds = register.parse_bounds(start="2026-05-01", end="2026-05-31")
    assert register.build_snapshot(bounds).totals["receipts"] == Decimal("20.00")


@pytest.mark.parametrize("renamed_key", ["ab", "cd"])
def test_source_key_rename_requires_review(context, settings, renamed_key):
    raw = statement(transaction())
    importer.confirm_statement(data=raw, actor=context, token=preview(context, raw).token)
    source = "fixture:renamed"
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {source: "New name"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {source: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {source: renamed_key * 32}

    with pytest.raises(importer.StatementRejected) as rejected:
        renamed = importer.preview_statement(actor=context, source=source, raw=raw)
        importer.confirm_statement(data=raw, actor=context, token=renamed.token)
    assert rejected.value.code == "fidavista_source_conflict"
    assert NativePaymentReceipt.objects.get().source == SOURCE


def test_alias_added_after_preview_blocks_confirmation(context, settings):
    raw = statement(transaction())
    planned = preview(context, raw)
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {
        SOURCE: ACCOUNT,
        "fixture:alias": ACCOUNT,
    }

    with pytest.raises(importer.StatementRejected) as rejected:
        importer.confirm_statement(data=raw, actor=context, token=planned.token)
    assert rejected.value.code == "fidavista_source_conflict"
    assert not NativeStatementImport.objects.exists()
    assert not NativePaymentReceipt.objects.exists()


def test_account_cannot_replace_historical_binding(context, settings):
    raw = statement(transaction())
    importer.confirm_statement(data=raw, actor=context, token=preview(context, raw).token)
    new_account = "LV00HABA0000009999998"
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: new_account}
    with pytest.raises(importer.StatementRejected) as rejected:
        preview(context, statement(transaction(), account=new_account))
    assert rejected.value.code == "fidavista_source_conflict"
    assert NativePaymentReceipt.objects.count() == NativeStatementImport.objects.count() == 1


def test_distinct_account_and_display_label_change_are_allowed(context, settings):
    raw = statement(transaction())
    importer.confirm_statement(data=raw, actor=context, token=preview(context, raw).token)
    first = NativePaymentReceipt.objects.get()
    second_source = "fixture:second"
    second_account = "LV00HABA0000009999998"
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {
        SOURCE: "Updated label",
        second_source: "Second account",
    }
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {
        SOURCE: ACCOUNT,
        second_source: second_account,
    }
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {
        SOURCE: "ab" * 32,
        second_source: "ab" * 32,
    }
    replay = importer.confirm_statement(data=raw, actor=context, token=preview(context, raw).token)
    assert replay.replayed
    second_raw = statement(transaction(), account=second_account)
    second = importer.preview_statement(actor=context, source=second_source, raw=second_raw)
    importer.confirm_statement(data=second_raw, actor=context, token=second.token)
    assert NativePaymentReceipt.objects.count() == 2
    assert NativePaymentReceipt.objects.get(source=SOURCE).pk == first.pk
    assert NativePaymentReceipt.objects.get(source=second_source).reference != first.reference


@pytest.mark.django_db(transaction=True)
def test_concurrent_imports_with_different_source_configurations(context, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import ContextVar
    from threading import Barrier

    from django.db import connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("FiDAViSta confirmation locking requires PostgreSQL")
    # Each worker sees one source. Both previews precede either write,
    # as with old and new processes overlapping during a configuration change.
    configured_source = ContextVar("configured_source", default=SOURCE)
    monkeypatch.setattr(importer, "configured_accounts", lambda: {configured_source.get(): ACCOUNT})
    monkeypatch.setattr(native_reconciliation, "configured_sources", lambda: {configured_source.get(): "Synthetic"})
    monkeypatch.setattr(
        importer, "_fidavista_key",
        lambda source: bytes.fromhex(("ab" if source == SOURCE else "cd") * 32)
        if source == configured_source.get() else None,
    )
    barrier = Barrier(2, timeout=15)
    raw = statement(transaction())

    def confirm(source):
        configured_source.set(source)
        try:
            with connections["default"].cursor() as cursor:
                cursor.execute("SET lock_timeout = '15s'")
                cursor.execute("SELECT pg_backend_pid()")
                pid = cursor.fetchone()[0]
            actor = get_user_model().objects.get(pk=context.pk)
            planned = importer.preview_statement(actor=actor, source=source, raw=raw)
            barrier.wait()
            try:
                importer.confirm_statement(data=raw, actor=actor, token=planned.token)
                return pid, "confirmed"
            except importer.StatementRejected as exc:
                return pid, exc.code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(confirm, source) for source in (SOURCE, "fixture:alias")]
        results = [future.result(timeout=30) for future in futures]
    assert len({pid for pid, _ in results}) == 2
    assert sorted(result for _, result in results) == ["confirmed", "fidavista_source_conflict"]
    assert NativePaymentReceipt.objects.count() == NativeStatementImport.objects.count() == 1


def test_reference_with_invoice_description_across_import_and_review(context, client):
    from django.urls import reverse
    from tests.billing.test_native_statement_import import make_document

    document = make_document()
    sentinel = "Parauga Bērns p.k. 010100-00000"
    purpose = f"{document.number_display} Treniņu maksa — {sentinel} (2026-05)"
    raw = statement(transaction().replace("TEST-W2-001", purpose))
    plan = preview(context, raw)
    assert plan.receipts[0].suggested_document == document
    assert sentinel not in repr(plan)
    assert not NativePaymentReceipt.objects.exists()

    importer.confirm_statement(data=raw, actor=context, token=plan.token)
    receipt = NativePaymentReceipt.objects.get()
    initial = receipt.classifications.get()
    assert initial.document_id == document.pk
    assert sentinel not in initial.reason
    assert not receipt.allocations.exists()
    assert native_reconciliation.receipt_remaining(receipt) == Decimal("20.00")

    client.force_login(context)
    result = client.get(
        reverse("admin_hub:native-reconciliation"), {"receipt": receipt.pk}
    ).context["insight"]
    assert result["document"] == document
    assert result["applicable"] == Decimal("20.00")
    replay = preview(context, raw)
    assert replay.receipts[0].action == "existing"
    assert importer.confirm_statement(data=raw, actor=context, token=replay.token).replayed
    assert NativePaymentReceipt.objects.count() == 1
    assert not receipt.allocations.exists()


@pytest.mark.parametrize(
    "purpose",
    [
        "TEST-W2-0001 Treniņu maksa TEST-W2-0002",
        "TEST-W2-0001 Treniņu maksa ＴＥＳＴ-Ｗ２-０００２",
        "TEST-W2-0001 Treniņu maksa TEST-W2-0001X",
        "TEST-W2-0001 Treniņu maksa, (OTHER-2027-0002)",
        "TEST-W2-0001 Treniņu maksa FKC-2027-001",
        "TEST-W2-0001X Treniņu maksa",
        "TEST-W2-0001/1 Treniņu maksa",
        "TEST-W2-0001.1 Treniņu maksa",
        "TEST-W2-00011 Treniņu maksa",
        "TEST-W2-001 Treniņu maksa",
        "TEST-W2-00001 Treniņu maksa",
        "TEST-W2-9999999999 Treniņu maksa",
        "OTHER-2027-0001 Treniņu maksa",
        "test-w2-0001 Treniņu maksa",
        "Treniņu maksa TEST-W2-0001",
    ],
)
def test_unsafe_reference_blocks_invoice_classification(context, purpose):
    from tests.billing.test_native_statement_import import make_document

    make_document()
    raw = statement(transaction().replace("TEST-W2-001", purpose))
    plan = preview(context, raw)
    row = plan.receipts[0]
    assert row.suggested_document is None
    assert row.referenced_document is None
    assert row.match["kind"] == "unknown"


def test_agreement_collision_invalidates_confirmation(context):
    from django.utils import timezone
    from apps.agreements.models import Agreement
    from tests.billing.test_native_statement_import import make_document

    document = make_document(number=1000)
    raw = statement(transaction().replace("TEST-W2-001", document.number_display))
    plan = preview(context, raw)
    assert plan.receipts[0].suggested_document == document
    Agreement.objects.create(
        member=document.billing_record.member,
        generated_at=timezone.now(),
        agreement_number=document.number_display,
    )
    with pytest.raises(importer.StatementRejected, match="stale_preview"):
        importer.confirm_statement(data=raw, actor=context, token=plan.token)
    assert not NativePaymentReceipt.objects.exists()
    assert preview(context, raw).receipts[0].suggested_document is None


def test_remembered_payer_conflict_invalidates_statement_preview(context, settings, monkeypatch):
    from apps.billing import payer_memory
    from apps.members.models import Member
    from tests.billing.test_native_statement_import import make_document
    from tests.support import make_guardian

    settings.W2_PAYER_KEY = "test-only-payer-key"
    account = "GB82WEST12345698765432"
    document = make_document()
    other = Member.objects.create(
        full_name="Otrs Parauga Bērns",
        guardian=make_guardian(full_name="Otra Persona", email="other@example.invalid"),
    )
    raw = statement(
        transaction().replace("TEST-W2-001", f"{document.number_display} Treniņu maksa")
        .replace('</TrxSet>', f'<CPartySet><AccNo>{account}</AccNo></CPartySet></TrxSet>')
    )
    plan = preview(context, raw)
    assert plan.receipts[0].suggested_document == document

    def remembered(source, digest):
        assert source == SOURCE
        assert digest == payer_memory.payer_identifier(account, source, settings.W2_PAYER_KEY)
        return {other.pk: 1}

    monkeypatch.setattr(payer_memory, "supported_members_for_source", remembered)
    with pytest.raises(importer.StatementRejected, match="stale_preview"):
        importer.confirm_statement(data=raw, actor=context, token=plan.token)
    assert not NativePaymentReceipt.objects.exists()
    new_plan = preview(context, raw)
    assert new_plan.receipts[0].suggested_document is None
    assert new_plan.receipts[0].match["kind"] == "unknown"
    importer.confirm_statement(data=raw, actor=context, token=new_plan.token)
    assert not NativePaymentReceipt.objects.get().allocations.exists()


@pytest.mark.parametrize("reason", ["voided", "provider", "foreign"])
def test_reference_does_not_suggest_an_existing_ineligible_invoice(context, reason):
    from apps.billing.models import BillingRecord, NativeInvoiceCorrection, NativeInvoiceDocument
    from tests.billing.test_native_statement_import import make_document

    document = make_document()
    if reason == "voided":
        NativeInvoiceCorrection.objects.create(
            billing_record=document.billing_record,
            document=document,
            kind=NativeInvoiceCorrection.Kind.VOID,
            amount=document.amount,
            actor=context,
            reason="Synthetic void",
        )
    elif reason == "provider":
        BillingRecord.objects.filter(pk=document.billing_record_id).update(payment_status="paid")
    else:
        NativeInvoiceDocument.objects.filter(pk=document.pk).update(series="TEST-FOREIGN")
        document.refresh_from_db()

    purpose = f"{document.number_display} Treniņu maksa"
    row = preview(context, statement(transaction().replace("TEST-W2-001", purpose))).receipts[0]
    assert row.referenced_document is None
    assert row.suggested_document is None
    assert row.match["kind"] == "unknown"
    assert not NativePaymentReceipt.objects.exists()


def test_duplicate_purpose_fields_preserve_receipt_without_suggesting(context):
    from tests.billing.test_native_statement_import import make_document

    document = make_document()
    incoming = transaction().replace(
        "<PmtInfo>TEST-W2-001</PmtInfo>",
        f"<PmtInfo>{document.number_display}</PmtInfo><PmtInfo>Testa apraksts</PmtInfo>",
    )
    raw = statement(incoming)
    plan = preview(context, raw)
    assert plan.receipts[0].suggested_document is None
    importer.confirm_statement(data=raw, actor=context, token=plan.token)
    assert not NativePaymentReceipt.objects.get().allocations.exists()


@pytest.mark.parametrize("extra", [
    "p.k: 020200-00000 (2027-01)", "02020000000 (2027-01)", "123-2027-0002",
    "123-0002", "123-2027-002",
])
def test_conflicting_child_code_or_second_numeric_reference(context, extra):
    from apps.billing import receipt_intelligence
    from tests.billing.test_native_statement_import import make_document

    document = make_document()
    document.member_personal_id = "010100-00000"
    document.save(update_fields=["member_personal_id"])
    purpose = f"{document.number_display} Treniņu maksa — {document.member_name} {extra}"
    raw = statement(transaction().replace("TEST-W2-001", purpose))
    plan = preview(context, raw)
    assert plan.receipts[0].suggested_document is None
    importer.confirm_statement(data=raw, actor=context, token=plan.token)
    receipt = NativePaymentReceipt.objects.get()
    insight = receipt_intelligence.evaluate(receipt, "", purpose)
    assert not insight["applicable"]
    assert extra not in repr(insight["classification"])
    assert not receipt.allocations.exists()


def test_duplicate_bank_ref_with_different_payer_evidence_is_quarantined(context):
    from tests.billing.test_native_statement_import import make_document

    document = make_document()
    entry = transaction().replace("TEST-W2-001", document.number_display)
    entries = [
        entry.replace("<PmtInfo>", f"<CPartySet><AccNo>{account}</AccNo></CPartySet><PmtInfo>")
        for account in ("LV00TEST0000000000001", "LV00TEST0000000000002")
    ]
    content = statement(*entries)
    plan = preview(context, content)
    assert not plan.receipts
    assert len(plan.quarantines) == 2
    importer.confirm_statement(data=content, actor=context, token=plan.token)
    assert not NativePaymentReceipt.objects.exists()


@pytest.mark.parametrize("period", ["2027-01", "2027/2028. gada sezona"])
def test_printed_optional_description_with_matching_personal_code(context, period):
    from tests.billing.test_native_statement_import import make_document

    document = make_document()
    document.member_personal_id = "010100-00000"
    document.save(update_fields=["member_personal_id"])
    description = (
        f"{document.number_display} Futbola treniņu un spēļu nodrošināšana — "
        f"{document.member_name} p.k: {document.member_personal_id} ({period})"
    )
    plan = preview(context, statement(transaction().replace("TEST-W2-001", description)))
    assert plan.receipts[0].suggested_document == document


def test_pre_upgrade_import_preview_requires_fresh_duplicate_checks(context):
    raw = statement(transaction())
    plan = preview(context, raw)
    previous = importer._load_token(plan.token)
    previous["version"] = 1
    with pytest.raises(importer.StatementRejected, match="preview_token"):
        importer.confirm_statement(data=raw, actor=context, token=importer._seal_token(previous))
    assert not NativePaymentReceipt.objects.exists()
