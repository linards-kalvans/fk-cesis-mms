"""Focused developer tests for W2 D7 local TEST statement import."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from apps.billing import native_financial_register as register
from apps.billing import native_reconciliation
from apps.billing import native_statement_import as importer
from apps.billing.models import (
    BillingRecord,
    MembershipPlan,
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentReceipt,
    NativeStatementImport,
    NativeStatementOriginal,
    NativeStatementQuarantine,
)
from apps.core.models import AuditEvent
from apps.members.models import Member
from tests.support import make_guardian

pytestmark = pytest.mark.django_db

RIGA = ZoneInfo("Europe/Riga")
SOURCE = "fixture:unit-account"
ACCOUNT = "LV00HABA0000009999999"
NS = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"
PDF = b"%PDF-1.4\nsynthetic D7 unit test\n%%EOF\n"


def frozen(instant: str):
    return patch(
        "django.utils.timezone.now",
        return_value=datetime.fromisoformat(instant).replace(tzinfo=RIGA),
    )


def entry(
    identity="fixture:U1",
    amount="20.00",
    reference="",
    indicator="CRDT",
    status="BOOK",
    extra="",
):
    ntry_ref = f"<NtryRef>{identity}</NtryRef>" if identity else ""
    acct_ref = f"<AcctSvcrRef>{identity}</AcctSvcrRef>" if identity else ""
    remittance = (
        "<NtryDtls><TxDtls><RmtInf><Strd><CdtrRefInf><Tp><CdOrPrtry><Cd>SCOR</Cd>"
        f"</CdOrPrtry></Tp><Ref>{reference}</Ref></CdtrRefInf></Strd></RmtInf></TxDtls></NtryDtls>"
        if reference
        else "<NtryDtls><TxDtls/></NtryDtls>"
    )
    return (
        f"<Ntry>{ntry_ref}<Amt Ccy=\"EUR\">{amount}</Amt>"
        f"<CdtDbtInd>{indicator}</CdtDbtInd>{extra}<Sts>{status}</Sts>"
        "<BookgDt><Dt>2026-05-08</Dt></BookgDt><ValDt><Dt>2026-05-08</Dt></ValDt>"
        f"{acct_ref}<BkTxCd><Domn><Cd>PMNT</Cd></Domn></BkTxCd>"
        f"{remittance}</Ntry>"
    )


def statement(*entries, namespace=NS, account=ACCOUNT):
    return (
        f'<Document xmlns="{namespace}"><BkToCstmrStmt><GrpHdr><MsgId>unit</MsgId>'
        "<CreDtTm>2026-05-09T12:00:00Z</CreDtTm></GrpHdr><Stmt><Id>unit</Id>"
        "<ElctrncSeqNb>1</ElctrncSeqNb><CreDtTm>2026-05-09T12:00:00Z</CreDtTm>"
        f"<Acct><Id><IBAN>{account}</IBAN></Id><Ccy>EUR</Ccy><Svcr><FinInstnId>"
        "<BIC>HABALV22</BIC></FinInstnId></Svcr></Acct>"
        f"{''.join(entries)}</Stmt></BkToCstmrStmt></Document>"
    ).encode()


def make_document(number=1, amount="100.00"):
    guardian = make_guardian(full_name="D7 Synthetic Guardian", email="d7@example.invalid")
    member = Member.objects.create(full_name="D7 Synthetic Child", guardian=guardian)
    plan = MembershipPlan.objects.create(
        name="Synthetic D7",
        season="2026/2027",
        annual_amount=Decimal("100.00"),
        installment_count=1,
        first_installment_month=5,
        payment_due_day=20,
        skip_months="7,12",
    )
    record = BillingRecord.objects.create(
        member=member,
        plan=plan,
        season=plan.season,
        status=BillingRecord.Status.CONFIRMED,
        base_amount=Decimal(amount),
        final_amount=Decimal(amount),
    )
    return NativeInvoiceDocument.objects.create(
        billing_record=record,
        series="TEST-W2",
        number=number,
        covered_month="2026-05",
        issue_date=date(2026, 5, 9),
        due_date=date(2026, 5, 20),
        amount=Decimal(amount),
        currency="EUR",
        member_name=member.full_name,
        pdf_bytes=PDF,
    )


@pytest.fixture
def configured(settings):
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {
        SOURCE: "Synthetic unit account",
    }
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = []
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {}
    return settings


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_superuser(
        username="d7staff"
    )


@pytest.fixture
def client(staff):
    client = Client()
    client.force_login(staff)
    return client


def grant(name, *permissions):
    user = get_user_model().objects.create_user(name, is_staff=True)
    for codename in permissions:
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="billing", codename=codename)
        )
    client = Client()
    client.force_login(user)
    return user, client


def test_preview_is_read_only_and_confirm_is_idempotent(configured, staff, client):
    with frozen("2026-05-09T12:00:00"):
        before = (
            NativePaymentReceipt.objects.count(),
            NativeStatementQuarantine.objects.count(),
            NativeStatementImport.objects.count(),
            AuditEvent.objects.count(),
        )
        preview = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(entry())
        )
        assert (
            NativePaymentReceipt.objects.count(),
            NativeStatementQuarantine.objects.count(),
            NativeStatementImport.objects.count(),
            AuditEvent.objects.count(),
        ) == before
        assert preview.receipts[0].reference == "fixture:U1"
        result = importer.confirm_statement(data=statement(entry()), actor=staff, token=preview.token)
        assert result.receipts_created == 1
        assert NativePaymentReceipt.objects.count() == 1
        assert not NativePaymentAllocation.objects.exists()
        assert AuditEvent.objects.filter(action="native_statement_imported").count() == 1
        replay = importer.confirm_statement(data=statement(entry()), actor=staff, token=preview.token)
        assert replay.replayed
        assert NativePaymentReceipt.objects.count() == 1
        assert AuditEvent.objects.filter(action="native_statement_imported").count() == 1


def test_view_preview_confirm_form_and_confirm(configured, staff, client):
    url = reverse("admin_hub:native-statement-import")
    preview_response = client.post(
        url,
        {
            "intent": "preview",
            "source": SOURCE,
            "statement": SimpleUploadedFile("synthetic.xml", statement(entry()), content_type="application/xml"),
        },
    )
    assert preview_response.status_code == 200
    text = preview_response.content.decode()
    assert 'data-d7-form="confirm"' in text
    assert "fixture:U1" in text and "20.00" in text
    assert ACCOUNT not in text
    import re

    token = re.search(r'name="preview_token" value="([^"]+)"', text).group(1)
    csrf = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', text).group(1)
    confirm = client.post(
        url,
        {"intent": "confirm", "preview_token": token, "csrfmiddlewaretoken": csrf, "statement": SimpleUploadedFile("test.xml", statement(entry()))},
    )
    assert confirm.status_code in (200, 302, 303)
    assert NativePaymentReceipt.objects.filter(source=SOURCE, reference="fixture:U1").count() == 1


@pytest.mark.parametrize(
    ("content", "status"),
    [
        (statement(entry(), namespace="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"), 400),
        (statement(entry(), account="LV00OTHER00000000001"), 422),
        (b"<Document><broken", 400),
        (b'<!DOCTYPE x [<!ENTITY x SYSTEM "file:///etc/passwd">]><Document>&x;</Document>', 400),
        (statement(entry(status="PDNG")), 422),
    ],
)
def test_rejected_files_write_nothing(configured, staff, content, status):
    before = (NativePaymentReceipt.objects.count(), NativeStatementQuarantine.objects.count())
    with pytest.raises(importer.StatementRejected) as excinfo:
        importer.preview_statement(actor=staff, source=SOURCE, raw=content)
    assert excinfo.value.status == status
    assert (NativePaymentReceipt.objects.count(), NativeStatementQuarantine.objects.count()) == before


def test_mixed_accounts_reject_whole_statement(configured, staff):
    first = statement(entry()).decode()
    other = statement(entry("fixture:U2"), account="LV00OTHER00000000001").decode()
    second_stmt = other[other.index("<Stmt>"):other.index("</Stmt>") + len("</Stmt>")]
    mixed = first.replace("</BkToCstmrStmt>", second_stmt + "</BkToCstmrStmt>").encode()
    with pytest.raises(importer.StatementRejected) as excinfo:
        importer.preview_statement(actor=staff, source=SOURCE, raw=mixed)
    assert excinfo.value.status == 422
    assert not NativePaymentReceipt.objects.exists()


def test_quarantine_identity_amount_conflict_and_d6_register(configured, staff):
    absent = entry("fixture:absent").replace("<NtryRef>fixture:absent</NtryRef>", "")
    unequal = entry("fixture:unequal").replace(
        "<AcctSvcrRef>fixture:unequal</AcctSvcrRef>", "<AcctSvcrRef>fixture:other</AcctSvcrRef>"
    )
    malformed = entry("fixture:bad-amount", "not-a-number")
    repeated_a = entry("fixture:duplicate", "7.00")
    repeated_b = entry("fixture:duplicate", "8.00")
    with frozen("2026-05-09T12:00:00"):
        preview = importer.preview_statement(
            actor=staff,
            source=SOURCE,
            raw=statement(absent, unequal, malformed, repeated_a, repeated_b),
        )
        reasons = " ".join(item.reason.lower() for item in preview.quarantines)
        assert "identity" in reasons and "amount" in reasons and "conflict" in reasons
        importer.confirm_statement(data=statement(absent, unequal, malformed, repeated_a, repeated_b), actor=staff, token=preview.token)
        assert not NativePaymentReceipt.objects.exists()
        assert NativeStatementQuarantine.objects.count() == 5

        bounds = register.parse_bounds(
            start="2026-05-01", end="2026-05-31", as_of="2026-05-09T09:00:00Z"
        )
        snapshot = register.build_snapshot(bounds)
        assert snapshot.totals["receipts"] == Decimal("0.00")
        assert snapshot.totals["quarantine"] == Decimal("55.00")
        assert snapshot.totals["quarantine_count"] == Decimal("5")

        early = register.parse_bounds(
            start="2026-05-01", end="2026-05-31", as_of="2026-05-09T08:59:59Z"
        )
        early_snapshot = register.build_snapshot(early)
        assert early_snapshot.totals["quarantine"] == Decimal("0.00")
        assert early_snapshot.totals["quarantine_count"] == Decimal("0")


def test_known_conflict_missing_id_and_debit_ignored(configured, staff):
    with frozen("2026-05-09T12:00:00"):
        native_reconciliation.record_receipt(
            actor=staff,
            source=SOURCE,
            reference="fixture:A1",
            amount="9.00",
            currency="EUR",
            value_date="2026-05-08",
        )
        preview = importer.preview_statement(
            actor=staff,
            source=SOURCE,
            raw=statement(
                entry("fixture:B1", "20.00"),
                entry("fixture:A1", "10.00"),
                entry("", "5.00"),
                entry("fixture:debit", "7.00", indicator="DBIT"),
            ),
        )
        assert len(preview.receipts) == 1
        assert len(preview.quarantines) == 2
        importer.confirm_statement(data=statement(entry('fixture:B1', '20.00'), entry('fixture:A1', '10.00'), entry('', '5.00'), entry('fixture:debit', '7.00', indicator='DBIT')), actor=staff, token=preview.token)
        assert NativePaymentReceipt.objects.filter(source=SOURCE).count() == 2
        assert NativePaymentReceipt.objects.get(reference="fixture:A1").amount == Decimal("9.00")
        assert NativeStatementQuarantine.objects.count() == 2

        bounds = register.parse_bounds(
            start="2026-05-01", end="2026-05-31", as_of="2026-05-31T23:59:59Z"
        )
        totals = register.build_snapshot(bounds).totals
        assert totals["receipts"] == Decimal("29.00")
        assert totals["unallocated"] == Decimal("29.00")
        assert totals["quarantine"] == Decimal("15.00")
        assert totals["quarantine_count"] == Decimal("2")


def test_reversal_and_multiple_details_quarantined(configured, staff):
    reversal = entry("fixture:reversed", extra="<RvslInd>true</RvslInd>")
    row = entry("fixture:ambiguous", "15.00", reference="TEST-W2-0001")
    second = (
        "<TxDtls><RmtInf><Strd><CdtrRefInf><Tp><CdOrPrtry><Cd>SCOR</Cd>"
        "</CdOrPrtry></Tp><Ref>TEST-W2-0002</Ref></CdtrRefInf></Strd></RmtInf></TxDtls>"
    )
    row = row.replace("</NtryDtls>", second + "</NtryDtls>")
    with frozen("2026-05-09T12:00:00"):
        preview = importer.preview_statement(
            actor=staff,
            source=SOURCE,
            raw=statement(entry("fixture:normal"), reversal, row),
        )
        assert [item.reference for item in preview.receipts] == ["fixture:normal"]
        reasons = [item.reason.lower() for item in preview.quarantines]
        assert any("reversal" in reason for reason in reasons)
        assert any("ambiguous" in reason for reason in reasons)
        importer.confirm_statement(data=statement(entry('fixture:normal'), reversal, row), actor=staff, token=preview.token)
        assert list(
            NativePaymentReceipt.objects.values_list("reference", flat=True)
        ) == ["fixture:normal"]
        assert not NativePaymentAllocation.objects.exists()


def test_exact_suggestion_only_eligible_and_unique(configured, staff):
    document = make_document(number=1)
    both = entry("fixture:matched", reference=document.number_display)
    partial = entry("fixture:partial", reference=document.number_display + "X")
    missing = entry("fixture:missing")
    with frozen("2026-05-09T12:00:00"):
        preview = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(both, partial, missing)
        )
        suggestions = [item.suggested_document for item in preview.receipts]
        assert [doc.pk if doc else None for doc in suggestions] == [
            document.pk,
            None,
            None,
        ]
        ambiguous = entry("fixture:ambiguous", reference=document.number_display)
        second = (
            "<Strd><CdtrRefInf><Tp><CdOrPrtry><Cd>SCOR</Cd></CdOrPrtry></Tp>"
            "<Ref>TEST-W2-9999</Ref></CdtrRefInf></Strd>"
        )
        ambiguous = ambiguous.replace("</RmtInf>", second + "</RmtInf>")
        ambiguous_preview = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(ambiguous)
        )
        assert ambiguous_preview.receipts[0].suggested_document is None

        # Fully paid invoices are not suggested.
        receipt = NativePaymentReceipt.objects.create(
            source=SOURCE,
            reference="fixture:paid",
            amount=Decimal("100.00"),
            currency="EUR",
            value_date="2026-05-08",
            actor=staff,
        )
        NativePaymentAllocation.objects.create(
            receipt=receipt, document=document, amount=Decimal("100.00"), actor=staff
        )
        paid_preview = importer.preview_statement(
            actor=staff,
            source=SOURCE,
            raw=statement(entry("fixture:new", reference=document.number_display)),
        )
        assert paid_preview.receipts[0].suggested_document is None
        assert paid_preview.receipts[0].overpayment
        assert not NativePaymentAllocation.objects.filter(
            receipt__reference__startswith="fixture:matched"
        ).exists()


def test_manual_overlap_stale_preview_and_conflict(configured, staff):
    with frozen("2026-05-09T12:00:00"):
        preview = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(entry("fixture:B1"))
        )
        original = native_reconciliation.record_receipt(
            actor=staff,
            source=SOURCE,
            reference="fixture:B1",
            amount="9.00",
            currency="EUR",
            value_date="2026-05-08",
        )
        with pytest.raises(importer.StatementRejected) as excinfo:
            importer.confirm_statement(data=statement(entry('fixture:B1')), actor=staff, token=preview.token)
        assert excinfo.value.status == 409
        assert NativePaymentReceipt.objects.filter(source=SOURCE).count() == 1

        fresh = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(entry("fixture:B1"))
        )
        assert len(fresh.quarantines) == 1
        assert "conflict" in fresh.quarantines[0].reason.lower()
        importer.confirm_statement(data=statement(entry('fixture:B1')), actor=staff, token=fresh.token)
        original.refresh_from_db()
        assert original.amount == Decimal("9.00")
        assert NativePaymentReceipt.objects.filter(source=SOURCE).count() == 1

        matching = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(entry("fixture:B1", "9.00"))
        )
        assert matching.receipts[0].action == "existing"
        result = importer.confirm_statement(data=statement(entry('fixture:B1', '9.00')), actor=staff, token=matching.token)
        assert result.existing_receipts == 1
        assert NativePaymentReceipt.objects.filter(source=SOURCE).count() == 1


def test_expired_tampered_and_size_limits(configured, staff):
    assert len(statement(entry())) < importer.MAX_UPLOAD_BYTES
    with frozen("2026-05-09T12:00:00"):
        preview = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(entry())
        )
        with pytest.raises(importer.StatementRejected) as excinfo:
            importer.confirm_statement(data=statement(entry()), actor=staff, token=preview.token + "x")
        assert excinfo.value.status == 400
    with frozen("2026-05-11T12:00:00"):
        with pytest.raises(importer.StatementRejected) as excinfo:
            importer.confirm_statement(data=statement(entry()), actor=staff, token=preview.token)
        assert excinfo.value.status == 409
    with pytest.raises(importer.StatementRejected) as excinfo:
        importer.preview_statement(
            actor=staff, source=SOURCE, raw=b"x" * (importer.MAX_UPLOAD_BYTES + 1)
        )
    assert excinfo.value.status == 413


def test_confirm_audit_failure_rolls_back_and_retry_succeeds(
    configured, staff, monkeypatch
):
    with frozen("2026-05-09T12:00:00"):
        preview = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(entry("fixture:rollback"), entry("", "5.00"))
        )
        def fail_audit(*args, **kwargs):
            raise RuntimeError("synthetic audit failure")

        with monkeypatch.context() as patch_ctx:
            patch_ctx.setattr(importer, "append_statement_import_audit", fail_audit)
            with pytest.raises(RuntimeError):
                importer.confirm_statement(data=statement(entry('fixture:rollback'), entry('', '5.00')), actor=staff, token=preview.token)
        assert not NativePaymentReceipt.objects.exists()
        assert not NativeStatementQuarantine.objects.exists()
        assert not NativeStatementImport.objects.exists()
        assert not NativeStatementOriginal.objects.exists()
        assert not AuditEvent.objects.filter(action="native_statement_imported").exists()
        result = importer.confirm_statement(data=statement(entry('fixture:rollback'), entry('', '5.00')), actor=staff, token=preview.token)
        assert result.receipts_created == 1 and result.quarantined == 1


def test_permissions_gate_and_bank_details(configured, settings, staff, client):
    url = reverse("admin_hub:native-statement-import")
    _, viewer = grant("d7-unit-viewer", "view_native_statement_import")
    _, importer_client = grant("d7-unit-importer", "import_native_statement", "retain_native_statement")
    _, details = grant("d7-unit-details", "view_native_statement_bank_details")

    assert viewer.get(url).status_code == 200
    assert ACCOUNT not in viewer.get(url).content.decode()
    assert importer_client.get(url).status_code == 200
    assert ACCOUNT not in importer_client.get(url).content.decode()
    details_page = details.get(url)
    assert details_page.status_code == 200
    assert ACCOUNT in details_page.content.decode()
    assert "Karantīna".encode() not in details_page.content
    assert "Karantīna".encode() in viewer.get(url).content
    assert b"data-d7-form" not in viewer.get(url).content
    assert "no-store" in details_page.get("Cache-Control", "")

    preview_response = client.post(
        url,
        {
            "intent": "preview",
            "source": SOURCE,
            "statement": SimpleUploadedFile("synthetic.xml", statement(entry()), content_type="application/xml"),
        },
    )
    assert preview_response.status_code == 200
    assert ACCOUNT not in preview_response.content.decode()

    viewer_preview = viewer.post(
        url,
        {
            "intent": "preview",
            "source": SOURCE,
            "statement": SimpleUploadedFile("synthetic.xml", statement(entry()), content_type="application/xml"),
        },
    )
    assert viewer_preview.status_code in (403, 404)

    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = False
    assert client.get(url).status_code in (403, 404)


def test_encoding_rejections(configured, staff):
    cases = [
        b'<?xml version="1.0" encoding="ISO-8859-1"?><Document/>',
        b"\xff\xfe" + "<Document/>".encode("utf-16-le"),
        b"\xff\xfe<Document/>",
        b"<Document></Document>".decode().encode("utf-16"),
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>".encode() + b"<Document></Document>",
    ]
    for content in [cases[0], cases[1], cases[2], cases[3]]:
        with pytest.raises(importer.StatementRejected) as excinfo:
            importer.preview_statement(actor=staff, source=SOURCE, raw=content)
        assert excinfo.value.status == 400, content


def test_non_eur_quarantine_not_counted_as_eur_in_d6(configured, staff):
    row = entry("fixture:usd", "5.00").replace('<Amt Ccy="EUR">', '<Amt Ccy="USD">')
    with frozen("2026-05-09T12:00:00"):
        preview = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(row)
        )
        assert preview.quarantines[0].currency == "USD"
        importer.confirm_statement(data=statement(row), actor=staff, token=preview.token)
        assert NativeStatementQuarantine.objects.get().currency == "USD"
        bounds = register.parse_bounds(
            start="2026-05-01", end="2026-05-31", as_of="2026-05-09T09:00:00Z"
        )
        snapshot = register.build_snapshot(bounds)
        assert snapshot.totals["quarantine"] == Decimal("0.00")
        assert snapshot.totals["quarantine_count"] == Decimal("0")


def test_capability_checked_before_post_parsing(configured, client):
    _, viewer = grant("d7-unit-viewer-only", "view_native_statement_import")
    url = reverse("admin_hub:native-statement-import")
    response = viewer.post(
        url,
        {
            "intent": "preview",
            "source": SOURCE,
            "statement": SimpleUploadedFile("synthetic.xml", statement(entry()), content_type="application/xml"),
        },
    )
    assert response.status_code in (403, 404)
    assert not NativePaymentReceipt.objects.exists()
    assert not NativeStatementQuarantine.objects.exists()


def _preview_form_inputs(response):
    import re

    text = response.content.decode()
    token = re.search(r'name="preview_token" value="([^"]+)"', text).group(1)
    csrf = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', text).group(1)
    return {"intent": "confirm", "preview_token": token, "csrfmiddlewaretoken": csrf}


def test_confidential_token_and_deterministic_quarantine_dedup(configured, staff):
    from decimal import Decimal as D

    content = statement(entry("", "5.00"), entry("", "7.00"))
    with frozen("2026-05-09T12:00:00"):
        first = importer.preview_statement(actor=staff, source=SOURCE, raw=content)
        assert all(
            item.reference.startswith("quarantine-")
            for item in first.quarantines
        )
        assert all(len(item.dedup_key) == 64 for item in first.quarantines)
        importer.confirm_statement(data=content, actor=staff, token=first.token)
        original = list(
            NativeStatementQuarantine.objects.order_by("pk").values()
        )
        assert len(original) == 2
        assert {row["amount"] for row in original} == {D("5.00"), D("7.00")}
        fresh = importer.preview_statement(actor=staff, source=SOURCE, raw=content)
        assert fresh.token != first.token
        assert {item.dedup_key for item in fresh.quarantines} == {
            item.dedup_key for item in first.quarantines
        }
        importer.confirm_statement(data=content, actor=staff, token=fresh.token)
        assert (
            list(NativeStatementQuarantine.objects.order_by("pk").values())
            == original
        )


def test_unsafe_identifier_never_in_preview_token_or_quarantine(
    configured, staff, client
):
    row = entry("fixture:safe-identity").replace(
        "<NtryRef>fixture:safe-identity</NtryRef>",
        f"<NtryRef>{ACCOUNT}</NtryRef>",
    )
    with frozen("2026-05-09T12:00:00"):
        preview = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(row)
        )
        assert ACCOUNT not in preview.token
        assert preview.quarantines[0].reference.startswith("quarantine-")
        assert ACCOUNT not in preview.quarantines[0].reference
        importer.confirm_statement(data=statement(row), actor=staff, token=preview.token)
        created = list(NativeStatementQuarantine.objects.values())
        assert len(created) == 1
        assert ACCOUNT not in repr(created)
        assert "identity" in created[0]["reason"].lower()


def test_present_invalid_value_date_is_not_replaced_by_bookgdt(configured, staff):
    row = entry("fixture:bad-value-date", "11.00").replace(
        "<ValDt><Dt>2026-05-08</Dt></ValDt>",
        "<ValDt><Dt>2026-02-30</Dt></ValDt>",
    )
    with frozen("2026-05-09T12:00:00"):
        preview = importer.preview_statement(
            actor=staff, source=SOURCE, raw=statement(row)
        )
        assert len(preview.receipts) == 0
        assert len(preview.quarantines) == 1
        assert "date" in preview.quarantines[0].reason.lower()
        importer.confirm_statement(data=statement(row), actor=staff, token=preview.token)
        assert not NativePaymentReceipt.objects.exists()
        created = NativeStatementQuarantine.objects.get()
        assert created.amount == Decimal("11.00")
        assert "date" in created.reason.lower()


def test_unexpected_view_failure_is_generic_and_redacted(
    configured, staff, client, monkeypatch
):
    def boom(*args, **kwargs):
        raise RuntimeError("synthetic secret-raw-detail")

    monkeypatch.setattr(importer, "preview_statement", boom)
    url = reverse("admin_hub:native-statement-import")
    response = client.post(
        url,
        {
            "intent": "preview",
            "source": SOURCE,
            "statement": SimpleUploadedFile(
                "synthetic.xml", statement(entry()), content_type="application/xml"
            ),
        },
    )
    assert response.status_code == 500
    body = response.content.decode()
    assert "secret-raw-detail" not in body
    assert "no-store" in response.get("Cache-Control", "")


@pytest.mark.parametrize(
    "account",
    [ACCOUNT, "LV15HABA0000007654321"],
    ids=["configured", "other-fictional"],
)
def test_fixture_prefixed_iban_like_identity_is_quarantined_opaque(
    configured, staff, account
):
    identifier = f"fixture:{account}"
    with frozen("2026-05-09T12:00:00"):
        preview = importer.preview_statement(
            actor=staff,
            source=SOURCE,
            raw=statement(entry(identifier, "13.00")),
        )
        assert not preview.receipts
        assert len(preview.quarantines) == 1
        assert preview.quarantines[0].reference.startswith("quarantine-")
        assert account not in preview.quarantines[0].reference
        assert account not in preview.token
        importer.confirm_statement(data=statement(entry(identifier, '13.00')), actor=staff, token=preview.token)
        assert not NativePaymentReceipt.objects.exists()
        created = list(NativeStatementQuarantine.objects.values())
        assert len(created) == 1 and account not in repr(created)
        assert created[0]["reference"].startswith("quarantine-")


def test_debug_context_failure_after_parse_is_generic_and_redacted(
    configured, settings, staff, client, monkeypatch, caplog
):
    from apps.admin_hub import statement_import_views as views

    settings.DEBUG = True
    from uuid import uuid4

    marker = uuid4().hex
    raw_marker = f"raw-{marker}"
    error_marker = f"error-{marker}"
    content = statement(entry("fixture:debug-safe")).replace(
        b"</GrpHdr>", f"<!--{raw_marker}--></GrpHdr>".encode()
    )

    def fail_context(*args, **kwargs):
        raise RuntimeError(error_marker)

    monkeypatch.setattr(views, "_base_context", fail_context)
    url = reverse("admin_hub:native-statement-import")
    with caplog.at_level("INFO"):
        response = client.post(
            url,
            {
                "intent": "preview",
                "source": SOURCE,
                "statement": SimpleUploadedFile(
                    "synthetic.xml", content, content_type="application/xml"
                ),
            },
        )
    assert response.status_code == 500
    body = response.content.decode()
    assert response.get("Cache-Control") == "no-store"
    assert "Traceback" not in body and "RuntimeError" not in body
    assert raw_marker not in body and error_marker not in body
    assert raw_marker not in caplog.text and error_marker not in caplog.text


def test_camt_debtor_and_purpose_are_used_for_advice(configured, staff):
    guardian = make_guardian(full_name="Synthetic Parent", email="matching@example.invalid")
    member = Member.objects.create(full_name="Synthetic Junior", guardian=guardian)
    raw_entry = entry().replace(
        "<TxDtls/>",
        "<TxDtls><RltdPties><Cdtr><Nm>Wrong Person</Nm></Cdtr>"
        "<Dbtr><Nm>Synthetic Parent</Nm></Dbtr></RltdPties>"
        "<RmtInf><Ustrd>Treniņi Synthetic Junior</Ustrd></RmtInf></TxDtls>",
    )
    raw = statement(raw_entry)
    preview = importer.preview_statement(actor=staff, source=SOURCE, raw=raw)
    assert preview.receipts[0].match["kind"] == "invoice"
    assert preview.receipts[0].match["members"] == [member.pk]
    assert "Synthetic Parent" not in str(preview.receipts[0].match)


def test_matching_change_invalidates_confirmation(configured, staff):
    guardian = make_guardian(full_name="Synthetic Parent", email="matching2@example.invalid")
    Member.objects.create(full_name="Synthetic Junior", guardian=guardian)
    raw_entry = entry().replace(
        "<TxDtls/>",
        "<TxDtls><RltdPties><Dbtr><Nm>Synthetic Parent</Nm></Dbtr></RltdPties>"
        "<RmtInf><Ustrd>Treniņi</Ustrd></RmtInf></TxDtls>",
    )
    raw = statement(raw_entry)
    preview = importer.preview_statement(actor=staff, source=SOURCE, raw=raw)
    Member.objects.create(full_name="Synthetic Sibling", guardian=guardian)
    with pytest.raises(importer.StatementRejected, match="stale_preview"):
        importer.confirm_statement(actor=staff, token=preview.token, data=raw)
    assert not NativePaymentReceipt.objects.exists()


def test_tournament_conflicts_with_membership_reference(configured, staff):
    make_document()
    incoming = entry(reference="TEST-W2-0001").replace(
        "<RmtInf>", "<RmtInf><Ustrd>Turnīra maksa</Ustrd>"
    )
    row = importer.preview_statement(actor=staff, source=SOURCE, raw=statement(incoming)).receipts[0]
    assert row.referenced_document is not None
    assert row.suggested_document is None
    assert row.match["kind"] == "unknown"
    assert row.match["members"] == []


@pytest.mark.parametrize("change", ["rename", "rename-and-swap", "swap"])
@pytest.mark.parametrize("legacy", [False, True])
def test_camt_source_reconfiguration_refuses_overlapping_statement(configured, staff, change, legacy):
    original = statement(entry())
    planned = importer.preview_statement(actor=staff, source=SOURCE, raw=original)
    importer.confirm_statement(actor=staff, token=planned.token, data=original)
    if legacy:
        NativeStatementImport.objects.update(camt_account_binding="")
    source = "fixture:renamed-account" if change.startswith("rename") else SOURCE
    account = "LV00HABA0000009999998" if change.endswith("swap") else ACCOUNT
    configured.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {source: account}
    configured.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {source: "New mapping"}
    overlapping = statement(entry(), entry("fixture:U2"), account=account)

    with pytest.raises(importer.StatementRejected) as rejected:
        planned = importer.preview_statement(actor=staff, source=source, raw=overlapping)
        importer.confirm_statement(actor=staff, token=planned.token, data=overlapping)
    assert rejected.value.status == 409
    assert NativeStatementImport.objects.count() == 1
    assert NativePaymentReceipt.objects.get().source == SOURCE


@pytest.mark.parametrize("original_state", ["missing", "expired", "invalid_digest"])
def test_unverifiable_legacy_camt_original_closes_import(configured, staff, original_state):
    with frozen("2026-05-09T12:00:00"):
        raw = statement(entry())
        planned = importer.preview_statement(actor=staff, source=SOURCE, raw=raw)
        importer.confirm_statement(actor=staff, token=planned.token, data=raw)
        NativeStatementImport.objects.update(camt_account_binding="")
        if original_state == "missing":
            NativeStatementOriginal.objects.all().delete()
        if original_state == "invalid_digest":
            NativeStatementImport.objects.update(original_digest="a" * 64)

    instant = "2026-11-09T12:00:00" if original_state == "expired" else "2026-05-10T12:00:00"
    with frozen(instant), pytest.raises(importer.StatementRejected) as rejected:
        importer.preview_statement(actor=staff, source=SOURCE, raw=statement(entry(), entry("fixture:U2")))
    assert rejected.value.status == 409
    assert NativeStatementImport.objects.count() == NativePaymentReceipt.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_camt_binding_migration_preserves_and_checks_populated_history(configured, staff):
    import hashlib

    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    from apps.billing import statement_retention

    old_target = ("billing", "0034_recovery_hold")
    executor = MigrationExecutor(connection)
    raw = statement(entry())
    digest = hashlib.sha256(raw).hexdigest()

    try:
        executor.migrate([old_target])
        old_apps = executor.loader.project_state([old_target]).apps
        old_import = old_apps.get_model("billing", "NativeStatementImport").objects.create(
            operation_id="legacy-camt-test",
            original_digest=digest,
            source=SOURCE,
            receipts_created=1,
        )
        old_receipt = old_apps.get_model("billing", "NativePaymentReceipt").objects.create(
            source=SOURCE, reference="fixture:U1", amount="20.00", value_date=date(2026, 5, 8)
        )
        old_original = old_apps.get_model("billing", "NativeStatementOriginal").objects.create(
            statement=old_import,
            ciphertext=statement_retention._cipher().encrypt(raw),
            expires_at=statement_retention.expiry(old_import.created_at),
        )
    finally:
        restore = MigrationExecutor(connection)
        restore.migrate(restore.loader.graph.leaf_nodes())

    from apps.billing.models import NativeReceiptSource

    assert NativeReceiptSource.objects.filter(source=SOURCE).exists()
    earlier = NativeStatementImport.objects.get(pk=old_import.pk)
    assert earlier.camt_account_binding == ""
    assert earlier.original_digest == digest
    assert statement_retention.decrypt(NativeStatementOriginal.objects.get(pk=old_original.pk)) == raw
    overlap = statement(entry(), entry("fixture:U2"))
    planned = importer.preview_statement(actor=staff, source=SOURCE, raw=overlap)
    assert [row.action for row in planned.receipts] == ["existing", "create"]
    result = importer.confirm_statement(
        actor=staff, token=planned.token, data=overlap, reviewed=True
    )
    earlier.refresh_from_db()
    assert earlier.camt_account_binding == ""
    assert NativePaymentReceipt.objects.get(reference="fixture:U1").pk == old_receipt.pk
    assert NativeStatementImport.objects.get(pk=result.import_pk).camt_account_binding

    # Resolving uncertainty at first confirmation keeps later imports
    # independent of the old original's normal retention expiry.
    NativeStatementOriginal.objects.filter(pk=old_original.pk).delete()
    replay = importer.preview_statement(actor=staff, source=SOURCE, raw=overlap)
    assert {row.action for row in replay.receipts} == {"existing"}


@pytest.mark.parametrize(
    ("purpose", "matches"),
    [
        ("TEST-W2-0001 Treniņu maksa", True),
        ("Treniņu maksa", True),
        ("TEST-W2-0002 Treniņu maksa", False),
        ("Treniņu maksa (TEST-W2-0002)", False),
        ("TEST-W2-0001 Treniņu maksa TEST-W2-0002", False),
    ],
)
def test_structured_reference_checked_against_payment_purpose(configured, staff, purpose, matches):
    document = make_document()
    incoming = entry(reference=document.number_display).replace(
        "<RmtInf>", f"<RmtInf><Ustrd>{purpose}</Ustrd>"
    )
    row = importer.preview_statement(actor=staff, source=SOURCE, raw=statement(incoming)).receipts[0]
    assert (row.suggested_document == document) is matches
    if not matches:
        assert row.match["kind"] == "unknown"
        assert row.referenced_document is None
