"""Frozen D7 synthetic statement import contract; no real bank data."""
import subprocess
from decimal import Decimal
from html.parser import HTMLParser

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.urls import reverse

from apps.billing.controls import staff_message
from apps.billing.models import (
    NativeStatementImport,
    NativeStatementOriginal,
    NativeStatementQuarantine,
)
from apps.core.models import AuditEvent
from tests.acceptance.w2_native.test_native_issuance import browser_path, frozen
from tests.acceptance.w2_reconciliation.conftest import SOURCE, ledger, record, state
from tests.acceptance.w2_register.test_register import access, totals

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native", "tests.acceptance.w2_reconciliation.conftest")
pytestmark = pytest.mark.django_db
ACCOUNT = "LV96HABA0000001234567"
NS = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"


def entry(identity="fixture:B1", amount="20.00", reference="", indicator="CRDT", status="BOOK"):
    ntry_ref = f"<NtryRef>{identity}</NtryRef>" if identity else ""
    identity = f"<AcctSvcrRef>{identity}</AcctSvcrRef>" if identity else ""
    remittance = f"<NtryDtls><TxDtls><RmtInf><Strd><CdtrRefInf><Tp><CdOrPrtry><Cd>SCOR</Cd></CdOrPrtry></Tp><Ref>{reference}</Ref></CdtrRefInf></Strd></RmtInf></TxDtls></NtryDtls>" if reference else ""
    return f'<Ntry>{ntry_ref}<Amt Ccy="EUR">{amount}</Amt><CdtDbtInd>{indicator}</CdtDbtInd><Sts>{status}</Sts><BookgDt><Dt>2026-05-08</Dt></BookgDt><ValDt><Dt>2026-05-08</Dt></ValDt>{identity}<BkTxCd><Domn><Cd>PMNT</Cd><Fmly><Cd>RCDT</Cd><SubFmlyCd>BOOK</SubFmlyCd></Fmly></Domn></BkTxCd>{remittance if remittance else "<NtryDtls><TxDtls/></NtryDtls>"}</Ntry>'


def statement(*entries, namespace=NS, account=ACCOUNT):
    import xml.etree.ElementTree as ET
    parsed = [ET.fromstring(item) for item in entries]
    def summary(indicator):
        selected = [node for node in parsed if node.findtext("CdtDbtInd") == indicator]
        amounts = []
        for node in selected:
            try:
                amounts.append(Decimal(node.findtext("Amt")))
            except Exception:
                pass  # Deliberately malformed fixture keeps the envelope parseable.
        return len(selected), sum(amounts, Decimal("0"))
    credits, credit_sum = summary("CRDT")
    debits, debit_sum = summary("DBIT")
    return (f'<Document xmlns="{namespace}"><BkToCstmrStmt><GrpHdr><MsgId>synthetic-message</MsgId><CreDtTm>2026-05-09T12:00:00Z</CreDtTm></GrpHdr><Stmt><Id>synthetic-statement</Id><ElctrncSeqNb>1</ElctrncSeqNb><CreDtTm>2026-05-09T12:00:00Z</CreDtTm><Acct><Id><IBAN>{account}</IBAN></Id><Ccy>EUR</Ccy><Svcr><FinInstnId><BIC>HABALV22</BIC></FinInstnId></Svcr></Acct><Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">0.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-05-08</Dt></Dt></Bal><Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">{max(credit_sum - debit_sum, 0):.2f}</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-05-08</Dt></Dt></Bal><TxsSummry><TtlCdtNtries><NbOfNtries>{credits}</NbOfNtries><Sum>{credit_sum:.2f}</Sum></TtlCdtNtries><TtlDbtNtries><NbOfNtries>{debits}</NbOfNtries><Sum>{debit_sum:.2f}</Sum></TtlDbtNtries></TxsSummry>{"".join(entries)}</Stmt></BkToCstmrStmt></Document>').encode()


@pytest.fixture
def statement_settings(settings):
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True


@pytest.fixture
def statement_one_document(d5_one_document, statement_settings):
    return d5_one_document


@pytest.fixture
def statement_two_documents(d5_two_documents, statement_settings):
    return d5_two_documents


@pytest.fixture
def statement_client(d5_client, statement_settings):
    return d5_client


def url():
    return reverse("admin_hub:native-statement-import")


def preview(client, content, *, csrf=True):
    data = {"intent": "preview", "source": SOURCE, "statement": SimpleUploadedFile("synthetic.xml", content, content_type="application/xml")}
    if csrf:
        if "csrftoken" not in client.cookies:
            client.get(url())
        if "csrftoken" not in client.cookies:
            # Denied users may not receive a form; still test authorization
            # with a valid CSRF pair instead of masking denial behind CSRF.
            from django.middleware.csrf import _get_new_csrf_string

            client.cookies["csrftoken"] = _get_new_csrf_string()
        data["csrfmiddlewaretoken"] = client.cookies["csrftoken"].value
    response = client.post(url(), data)
    response.synthetic_file = content
    return response


class RepeatUpload(SimpleUploadedFile):
    def read(self, *args):
        self.seek(0)
        return self.file.read(*args)


class Confirm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.inputs = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form" and attrs.get("data-d7-form") == "confirm":
            assert attrs.get("method", "").lower() == "post"
            self.active = True
        if self.active and tag == "input" and attrs.get("name"):
            self.inputs[attrs["name"]] = attrs.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.active = False


def confirmation(response):
    assert response.status_code == 200
    form = Confirm()
    form.feed(response.content.decode())
    assert form.inputs.get("intent") == "confirm" and form.inputs.get("preview_token")
    form.inputs["statement"] = RepeatUpload("synthetic.xml", response.synthetic_file)
    return form.inputs


def test_environment():
    assert connection.vendor == "postgresql" and connection.pg_version // 10000 == 18


def test_preview_confirm_replay(statement_client):
    client = statement_client
    before = state()
    response = preview(client, statement(entry()))
    data = confirmation(response)
    assert state() == before
    assert client.post(url(), data).status_code in (200, 302, 303)
    receipts = ledger()[0].objects.filter(source=SOURCE, reference="fixture:B1")
    assert receipts.count() == 1 and receipts.get().amount == Decimal("20")
    assert not ledger()[1].objects.filter(receipt=receipts.get()).exists()
    after = state()
    assert client.post(url(), data).status_code in (200, 302, 303, 409)
    assert state() == after
    data2 = confirmation(preview(client, statement(entry())))
    assert client.post(url(), data2).status_code in (200, 302, 303, 409)
    assert state() == after


def test_stale_and_manual_overlap(statement_client):
    client = statement_client
    data = confirmation(preview(client, statement(entry())))
    original = record(client, reference="fixture:B1", amount="9.00")
    before = state()
    assert client.post(url(), data).status_code in (409, 422)
    assert state() == before
    fresh = confirmation(preview(client, statement(entry())))
    assert client.post(url(), fresh).status_code in (200, 302, 303)
    assert ledger()[0].objects.filter(source=SOURCE, reference="fixture:B1").count() == 1
    original.refresh_from_db()
    assert original.amount == Decimal("9")


@pytest.mark.django_db(transaction=True)
def test_quarantine_register(statement_client):
    client = statement_client
    record(client, reference="fixture:A1", amount="9.00")
    data = confirmation(preview(client, statement(entry("fixture:B1", "20.00"), entry("fixture:A1", "10.00"), entry("", "5.00"))))
    assert client.post(url(), data).status_code in (200, 302, 303)
    assert ledger()[0].objects.filter(source=SOURCE).count() == 2
    page = access(client, "native-register")
    values = totals(page)
    assert values["receipts"] == 29 and values["unallocated"] == 29
    assert values["quarantine"] == 15 and values["quarantine_count"] == 2
    assert not ledger()[1].objects.exists()
    response = client.get(url())
    assert response.status_code == 200
    assert b"A1" in response.content and b"10.00" in response.content and b"5.00" in response.content


def _statement_evidence():
    return state(), tuple(
        list(model.objects.order_by("pk").values())
        for model in (
            NativeStatementImport,
            NativeStatementOriginal,
            NativeStatementQuarantine,
            AuditEvent,
        )
    )


@pytest.mark.parametrize(
    ("content", "status", "reason"),
    [
        (
            statement(entry(), namespace="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"),
            400,
            "namespace_invalid",
        ),
        (statement(entry(), account="LV00OTHER00000000001"), 422, "account_mismatch"),
        (b"<Document><broken", 400, "malformed_xml"),
        (
            b'<!DOCTYPE x [<!ENTITY x SYSTEM "file:///etc/passwd">]><Document>&x;</Document>',
            400,
            "unsafe_xml",
        ),
        (statement(entry(status="PDNG")), 422, "entry_status_invalid"),
    ],
    ids=["namespace", "account", "malformed-xml", "unsafe-xml", "pending-entry"],
)
def test_rejected_input_has_no_financial_writes(statement_client, content, status, reason):
    before = _statement_evidence()
    response = preview(statement_client, content)
    assert response.status_code == status
    assert response.content.decode() == staff_message(reason)
    assert _statement_evidence() == before


def test_access_and_gate(hub, d5_settings, statement_settings, settings):
    _, _, client, owner = hub
    for other in (Client(), owner):
        response = other.get(url())
        assert response.status_code in (302, 403, 404)
        assert preview(other, statement(entry())).status_code in (302, 403, 404)
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = False
    assert client.get(url()).status_code in (403, 404)
    assert preview(client, statement(entry())).status_code in (403, 404)


def test_browser_preview(statement_client, tmp_path):
    client = statement_client
    response = preview(client, statement(entry()))
    confirmation(response)
    page = tmp_path / "preview.html"
    page.write_bytes(response.content)
    result = subprocess.run([browser_path(), "--no-sandbox", "--disable-gpu", "--dump-dom", page.as_uri()], capture_output=True, text=True, timeout=55, check=True)
    assert 'data-d7-form="confirm"' in result.stdout
    assert "B1" in result.stdout and "20.00" in result.stdout


def test_manual_import_both_orders(statement_client):
    client = statement_client
    first = record(client, reference="fixture:manual-first", amount="20.00")
    data = confirmation(preview(client, statement(entry("fixture:manual-first"))))
    assert client.post(url(), data).status_code in (200, 302, 303)
    assert ledger()[0].objects.get(reference="fixture:manual-first").pk == first.pk
    data = confirmation(preview(client, statement(entry("fixture:import-first"))))
    assert client.post(url(), data).status_code in (200, 302, 303)
    second = ledger()[0].objects.get(reference="fixture:import-first")
    assert record(client, reference="fixture:import-first", amount="20.00").pk == second.pk
    assert ledger()[0].objects.count() == 2


def test_required_identity_conflicts_and_malformed_amount(statement_client):
    client = statement_client
    absent_entry = entry("fixture:absent").replace("<NtryRef>fixture:absent</NtryRef>", "")
    unequal = entry("fixture:unequal").replace("<AcctSvcrRef>fixture:unequal</AcctSvcrRef>", "<AcctSvcrRef>fixture:other</AcctSvcrRef>")
    malformed = entry("fixture:bad-amount", "not-a-number")
    repeated_a = entry("fixture:duplicate", "7.00")
    repeated_b = entry("fixture:duplicate", "8.00")
    response = preview(client, statement(absent_entry, unequal, malformed, repeated_a, repeated_b))
    assert all(word in response.content.decode().lower() for word in ("trūkst darījuma identifikatora", "nederīgs summas formāts", "atšķirīgi darījumi"))
    data = confirmation(response)
    before = state()
    assert client.post(url(), data).status_code in (200, 302, 303)
    assert ledger()[0].objects.count() == 0
    assert state()[:3] == before[:3]
    page = client.get(url())
    assert page.status_code == 200 and "Karantīna" in page.content.decode()


def test_mixed_account_rejected_atomically(statement_client):
    first = statement(entry()).decode()
    other = statement(entry("fixture:other"), account="LV00OTHER00000000001").decode()
    second_stmt = other[other.index("<Stmt>"):other.index("</Stmt>") + len("</Stmt>")]
    mixed = first.replace("</BkToCstmrStmt>", second_stmt + "</BkToCstmrStmt>").encode()
    before = _statement_evidence()
    response = preview(statement_client, mixed)
    assert response.status_code == 422
    assert response.content.decode() == staff_message("account_mismatch")
    assert _statement_evidence() == before


def test_exact_reference_suggestion_without_allocation(statement_one_document):
    _, client, _, (doc,) = statement_one_document
    exact = doc.number_display
    response = preview(client, statement(entry("fixture:matched", reference=exact), entry("fixture:partial", reference=exact + "X"), entry("fixture:missing")))
    assert response.status_code == 200
    text = response.content.decode()
    assert f'data-d7-suggestion-document="{doc.pk}"' in text
    assert text.count('data-d7-suggestion-document=') == 1
    assert not ledger()[1].objects.exists()
    assert client.post(url(), confirmation(response)).status_code in (200, 302, 303)
    assert ledger()[0].objects.count() == 3 and not ledger()[1].objects.exists()


@pytest.mark.django_db(transaction=True)
def test_import_allocation_reversal_and_d6_export(statement_one_document):
    from tests.acceptance.w2_reconciliation.conftest import allocate, endpoint, reversal_payload, signed
    from tests.acceptance.w2_register.test_register import rows

    _, client, _, (doc,) = statement_one_document
    data = confirmation(preview(client, statement(entry("fixture:fin10", "120.00"), entry("", "5.00"))))
    assert client.post(url(), data).status_code in (200, 302, 303)
    receipt = ledger()[0].objects.get(reference="fixture:fin10")
    allocation = allocate(client, receipt, (doc, "100.00")).get()
    numbers = totals(access(client, "native-register"))
    assert (numbers["receipts"], numbers["allocations"], numbers["unallocated"], numbers["quarantine"]) == (120, 100, 20, 5)
    exported = rows(access(client, "native-register-export"))
    assert any(r["type"] == "receipt" and r["evidence_id"] == str(receipt.pk) and Decimal(r["amount"]) == 120 for r in exported)
    assert any(r["type"] == "allocation" and r["evidence_id"] == str(allocation.pk) and Decimal(r["amount"]) == 100 for r in exported)
    assert sum(Decimal(r["amount"]) for r in exported if r["type"] == "quarantine") == 5
    _, confirm = signed(client, reversal_payload(receipt, allocation), receipt)
    assert client.post(endpoint(), confirm).status_code in (200, 302, 303)
    assert ledger()[2].objects.filter(allocation=allocation).count() == 1
    numbers = totals(access(client, "native-register"))
    assert (numbers["receipts"], numbers["allocations"], numbers["unallocated"], numbers["quarantine"]) == (120, 0, 120, 5)


@pytest.mark.django_db(transaction=True)
def test_confirm_audit_failure_rolls_back(statement_client, monkeypatch):
    from importlib import import_module

    client = statement_client
    data = confirmation(preview(client, statement(entry("fixture:rollback"), entry("", "5.00"))))
    before = state(), list(AuditEvent.objects.order_by("pk").values())
    report_before = totals(access(client, "native-register"))
    module = import_module("apps.billing.native_statement_import")
    called = []
    def fail_audit(*args, **kwargs):
        called.append(True)
        raise RuntimeError("synthetic audit failure")
    client.raise_request_exception = False
    with monkeypatch.context() as patch:
        patch.setattr(module, "append_statement_import_audit", fail_audit)
        assert client.post(url(), data).status_code >= 500
    assert called
    assert (state(), list(AuditEvent.objects.order_by("pk").values())) == before
    report_after = totals(access(client, "native-register"))
    for key in ("receipts", "allocations", "unallocated", "quarantine", "quarantine_count"):
        assert report_after[key] == report_before[key]
    # Positive control proves this same batch actually creates both types of evidence.
    assert client.post(url(), data).status_code in (200, 302, 303)
    assert ledger()[0].objects.filter(source=SOURCE, reference="fixture:rollback", amount=20).count() == 1
    report_success = totals(access(client, "native-register"))
    assert report_success["quarantine"] - report_before["quarantine"] == 5
    assert report_success["quarantine_count"] - report_before["quarantine_count"] == 1


def test_upload_size_csrf_and_retention(statement_client, settings, tmp_path, caplog):
    from uuid import uuid4

    from django.apps import apps
    client = statement_client
    roots = [tmp_path / name for name in ("media", "private", "upload-temp")]
    for root in roots:
        root.mkdir()
    settings.MEDIA_ROOT, settings.PRIVATE_DOCUMENTS_ROOT, settings.FILE_UPLOAD_TEMP_DIR = map(str, roots)
    settings.FILE_UPLOAD_MAX_MEMORY_SIZE = 1  # Exercise Django's temporary-upload path.
    billing_models = [model for model in apps.get_app_config("billing").get_models() if model._meta.managed and not model._meta.proxy]
    existing = {model: set(model.objects.values_list("pk", flat=True)) for model in billing_models}
    audit_before = set(AuditEvent.objects.values_list("pk", flat=True))
    before = state()
    assert preview(client, b"x" * (1024 * 1024 + 1)).status_code in (400, 413, 422)
    assert state() == before
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.cookies.update(client.cookies)
    assert preview(csrf_client, statement(entry()), csrf=False).status_code == 403
    secret = f"raw-only-ignored-marker-{uuid4().hex}"
    # XML comments are ignored by parsing and must never become stored evidence.
    content = statement(entry("fixture:private")).replace(b"</GrpHdr>", f"<!--{secret}--></GrpHdr>".encode())
    def assert_no_raw_persistence():
        for root in roots:
            for path in root.rglob("*"):
                if path.is_file():
                    assert secret.encode() not in path.read_bytes()
                    assert content not in path.read_bytes()
        evidence = []
        for model in billing_models:
            for row in model.objects.exclude(pk__in=existing[model]).values():
                evidence.append({key: bytes(value) if isinstance(value, memoryview) else value for key, value in row.items()})
        assert secret not in repr(evidence) and repr(content) not in repr(evidence)
        assert secret not in repr(dict(client.session.items()))

    result = preview(client, content)
    data = confirmation(result)
    assert_no_raw_persistence()
    assert client.post(url(), data).status_code in (200, 302, 303)
    assert_no_raw_persistence()
    # Inspect only newly created billing rows, the associated session and new audits.
    persisted = repr(list(AuditEvent.objects.exclude(pk__in=audit_before).values()))
    assert secret not in persisted and ACCOUNT not in persisted and secret not in caplog.text and ACCOUNT not in caplog.text
    assert secret not in data["preview_token"] and ACCOUNT not in data["preview_token"]


@pytest.mark.django_db(transaction=True)
def test_irrelevant_booked_debit_is_ignored(statement_client):
    client = statement_client
    data = confirmation(preview(client, statement(entry("fixture:credit"), entry("fixture:debit", "7.00", indicator="DBIT"))))
    assert client.post(url(), data).status_code in (200, 302, 303)
    assert list(ledger()[0].objects.values_list("reference", flat=True)) == ["fixture:credit"]
    values = totals(access(client, "native-register"))
    assert values["quarantine"] == 0 and values["quarantine_count"] == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_confirmations_preserve_one_receipt(statement_client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import connections

    client = statement_client
    data_a = confirmation(preview(client, statement(entry("fixture:race"))))
    data_b = confirmation(preview(client, statement(entry("fixture:race"))))
    cookies = {key: morsel.value for key, morsel in client.cookies.items()}
    barrier = Barrier(2, timeout=15)
    def run(data):
        other = Client()
        for key, value in cookies.items():
            other.cookies[key] = value
        try:
            with connections["default"].cursor() as cursor:
                cursor.execute("SET lock_timeout = '15s'")
                cursor.execute("SELECT pg_backend_pid()")
                pid = cursor.fetchone()[0]
            barrier.wait()
            return pid, other.post(url(), data).status_code
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, data) for data in (data_a, data_b)]
        outcomes = [future.result(timeout=30) for future in futures]
    assert len({pid for pid, _ in outcomes}) == 2
    assert all(status in (200, 302, 303, 409) for _, status in outcomes)
    assert ledger()[0].objects.filter(source=SOURCE, reference="fixture:race", amount=20).count() == 1
    assert not ledger()[1].objects.exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_manual_and_import_identity(statement_client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import connections
    from tests.acceptance.w2_reconciliation.conftest import endpoint, post, receipt_payload

    client = statement_client
    data = confirmation(preview(client, statement(entry("fixture:race-manual"))))
    cookies = {key: morsel.value for key, morsel in client.cookies.items()}
    barrier = Barrier(2, timeout=15)
    def run(importing):
        other = Client()
        for key, value in cookies.items():
            other.cookies[key] = value
        try:
            with connections["default"].cursor() as cursor:
                cursor.execute("SET lock_timeout = '15s'")
                cursor.execute("SELECT pg_backend_pid()")
                pid = cursor.fetchone()[0]
            barrier.wait()
            response = other.post(url(), data) if importing else post(other, receipt_payload(reference="fixture:race-manual", amount="20.00"))
            return pid, response.status_code
        finally:
            connections.close_all()
    assert endpoint()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(run, side) for side in (True, False)]
        outcomes = [future.result(timeout=30) for future in results]
    assert len({pid for pid, _ in outcomes}) == 2
    assert all(status in (200, 302, 303, 409) for _, status in outcomes)
    assert ledger()[0].objects.filter(source=SOURCE, reference="fixture:race-manual", amount=20).count() == 1
    assert not ledger()[1].objects.exists()


def test_separate_statement_permissions(statement_client):
    from tests.acceptance.w2_register.test_register import grant

    _, viewer = grant("d7-viewer", "view_native_statement_import")
    _, importer = grant("d7-importer", "import_native_statement", "retain_native_statement")
    _, details = grant("d7-details", "view_native_statement_bank_details")
    assert viewer.get(url()).status_code == 200
    assert preview(viewer, statement(entry())).status_code in (403, 404)
    response = preview(importer, statement(entry()))
    assert ACCOUNT not in response.content.decode()
    data = confirmation(response)
    assert importer.post(url(), data).status_code in (200, 302, 303)
    assert ACCOUNT not in viewer.get(url()).content.decode()
    assert ACCOUNT not in importer.get(url()).content.decode()
    page = details.get(url())
    assert page.status_code == 200 and ACCOUNT in page.content.decode()
    assert "no-store" in page.get("Cache-Control", "")


def test_fully_paid_invoice_is_not_suggested(statement_one_document):
    from tests.acceptance.w2_reconciliation.conftest import allocate
    _, client, _, (doc,) = statement_one_document
    receipt = record(client, reference="fixture:already-paid", amount="100")
    allocate(client, receipt, (doc, "100"))
    before = state()
    response = preview(client, statement(entry("fixture:new-payment", reference=doc.number_display)))
    assert response.status_code == 200
    assert f'data-d7-suggestion-document="{doc.pk}"' not in response.content.decode()
    assert state() == before


def test_tampered_confirmation_is_rejected(statement_client):
    client = statement_client
    data = confirmation(preview(client, statement(entry())))
    before = state()
    data["preview_token"] += "invalid"
    assert client.post(url(), data).status_code in (400, 403, 409, 422)
    assert state() == before


@pytest.mark.django_db(transaction=True)
def test_imported_receipt_uses_shared_allocation_locks(statement_two_documents):
    from tests.acceptance.w2_reconciliation.conftest import allocation_payload, endpoint, signed
    from tests.acceptance.w2_reconciliation.test_races import distinct_winner, race

    _, client, _, (one, two) = statement_two_documents
    data = confirmation(preview(client, statement(entry("fixture:lock", "100.00"))))
    assert client.post(url(), data).status_code in (200, 302, 303)
    receipt = ledger()[0].objects.get(reference="fixture:lock")
    confirms = [signed(client, allocation_payload(receipt, (doc, "70")), receipt)[1] for doc in (one, two)]
    winner = distinct_winner(race(client, receipt, [(endpoint(), data) for data in confirms]))
    allocation = ledger()[1].objects.get(receipt=receipt)
    assert allocation.document_id == (one, two)[winner].pk and allocation.amount == 70
    assert ledger()[0].objects.get(pk=receipt.pk).amount == 100


def test_ambiguous_multiple_structured_references_are_not_suggested(statement_two_documents):
    _, client, _, (one, two) = statement_two_documents
    row = entry("fixture:ambiguous", reference=one.number_display)
    second = f"<Strd><CdtrRefInf><Tp><CdOrPrtry><Cd>SCOR</Cd></CdOrPrtry></Tp><Ref>{two.number_display}</Ref></CdtrRefInf></Strd>"
    row = row.replace("</RmtInf>", second + "</RmtInf>")
    response = preview(client, statement(row))
    assert response.status_code == 200
    assert b"data-d7-suggestion-document" not in response.content
    assert client.post(url(), confirmation(response)).status_code in (200, 302, 303)
    assert not ledger()[1].objects.exists()


@pytest.mark.django_db(transaction=True)
def test_quarantine_respects_recorded_as_of(statement_client):
    client = statement_client
    data = confirmation(preview(client, statement(entry("", "5.00"))))
    assert client.post(url(), data).status_code in (200, 302, 303)
    early = totals(access(client, "native-register", as_of="2026-05-09T08:59:59Z"))
    late = totals(access(client, "native-register", as_of="2026-05-09T09:00:00Z"))
    assert (early["quarantine"], early["quarantine_count"]) == (0, 0)
    assert (late["quarantine"], late["quarantine_count"]) == (5, 1)
    assert early["receipts"] == late["receipts"] == 0


def test_expired_confirmation_rejected(statement_client):
    client = statement_client
    data = confirmation(preview(client, statement(entry())))
    before = state()
    with frozen("2026-05-11T12:00:00"):
        assert client.post(url(), data).status_code in (400, 403, 409, 422)
    assert state() == before


def test_reversal_entry_cannot_be_imported_as_receipt(statement_client):
    client = statement_client
    row = entry("fixture:reversed").replace("<Sts>BOOK</Sts>", "<RvslInd>true</RvslInd><Sts>BOOK</Sts>")
    response = preview(client, statement(row))
    if response.status_code == 200:
        assert client.post(url(), confirmation(response)).status_code in (200, 302, 303)
    else:
        assert response.status_code in (400, 409, 422)
    assert not ledger()[0].objects.exists()


@pytest.mark.django_db(transaction=True)
def test_multiple_transaction_details_quarantined(statement_two_documents):
    _, client, _, (first, second) = statement_two_documents
    # A single booked credit containing two transaction details cannot be
    # assigned the amount or reference of either detail safely.
    row = entry("fixture:ambiguous-batch", "15.00", reference=first.number_display)
    second_detail = (
        f"<TxDtls><RmtInf><Strd><CdtrRefInf><Tp><CdOrPrtry><Cd>SCOR</Cd>"
        f"</CdOrPrtry></Tp><Ref>{second.number_display}</Ref></CdtrRefInf>"
        "</Strd></RmtInf></TxDtls>"
    )
    row = row.replace("</NtryDtls>", second_detail + "</NtryDtls>")
    response = preview(client, statement(entry("fixture:normal", "20.00"), row))
    assert response.status_code == 200
    assert "vairāki darījumi" in response.content.decode()
    assert client.post(url(), confirmation(response)).status_code in (200, 302, 303)
    assert list(ledger()[0].objects.values_list("reference", flat=True)) == ["fixture:normal"]
    assert not ledger()[1].objects.exists()
    values = totals(access(client, "native-register"))
    assert (values["receipts"], values["unallocated"]) == (20, 20)
    assert (values["quarantine"], values["quarantine_count"]) == (15, 1)
    assert "vairāki darījumi" in client.get(url()).content.decode()
