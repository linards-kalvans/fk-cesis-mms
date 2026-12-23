from datetime import timedelta
from decimal import Decimal
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from apps.billing import (
    native_corrections,
    native_statement_import as bank,
    native_reconciliation as ledger,
    payer_memory,
    statement_details,
)
from apps.billing.models import (
    NativePaymentReceipt,
    NativePayerLink,
    NativeStatementOriginal,
    NativeInvoiceCorrection,
)
from tests.billing.test_fidavista_statement_import import (
    SOURCE,
    ACCOUNT,
    statement,
    transaction,
)
from tests.billing.test_native_reconciliation import (
    configured as configured,
    frozen,
    scenario as scenario,
    staff as staff,
)
from tests.support import make_guardian

pytestmark = pytest.mark.django_db


@pytest.fixture
def case(scenario, settings, client):
    return import_case(scenario, settings, client, "30.00")


def import_case(scenario, settings, client, amount):
    records, docs, actor = scenario
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {SOURCE: "Synthetic"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {SOURCE: "ab" * 32}
    settings.W2_PAYER_KEY = "synthetic-key-for-test-only-00000000"
    raw = statement(
        transaction(amount=amount)
        .replace("2026-05-08", timezone.localdate().isoformat())
        .replace("TEST-W2-001", "TEST-W2-0002")
        .replace(
            "</TrxSet>",
            "<CPartySet><AccNo>GB82WEST12345698765432</AccNo></CPartySet></TrxSet>",
        )
    )
    preview = bank.preview_statement(actor=actor, source=SOURCE, raw=raw)
    bank.confirm_statement(
        actor=actor, token=preview.token, data=raw, reviewed=Decimal(amount) > 100
    )
    client.force_login(actor)
    return (
        reverse("admin_hub:native-reconciliation"),
        NativePaymentReceipt.objects.get(),
        docs,
    )


def quick(client, case):
    url, r, docs = case
    response = client.get(url)
    assert b'data-d5-form="quick_allocate"' in response.content
    return dict(
        intent="quick_allocate",
        receipt=r.pk,
        document=docs[1].pk,
        amount="30.00",
        allocation_token=response.context["receipts"][0].quick_token,
        remember="1",
    )


def test_quick_one_click_replay_and_tamper(client, case):
    url, r, docs = case
    data = quick(client, case)
    for change in (
        dict(document=docs[0].pk),
        dict(amount="2"),
        dict(allocation_token="bad"),
        dict(intent="allocate"),
    ):
        assert client.post(url, dict(data, **change)).status_code >= 400
    assert not r.allocations.exists()
    assert client.post(url, data).status_code == 302
    assert client.post(url, data).status_code == 409
    assert r.allocations.get().amount == 30
    assert ledger.receipt_remaining(r) == 0
    assert NativePayerLink.objects.get().member_id == docs[1].billing_record.member_id
    from apps.billing.native_corrections import outstanding

    assert outstanding(docs[1]) == Decimal("70")


@pytest.fixture
def excess_case(scenario, settings, client):
    records, _, _ = scenario
    sibling = records[0].member
    sibling.guardian = make_guardian(email="independent-family@example.invalid")
    sibling.save(update_fields=["guardian"])
    settings.W2_EXCESS_MIN = Decimal("10")
    settings.W2_EXCESS_RATIO = Decimal("0.25")
    settings.W2_REVIEW_DAYS = 14
    with frozen("2026-05-09T12:00:00"):
        yield import_case(scenario, settings, client, "125.00")


def excess_quick_form(client, case):
    url, receipt, docs = case
    response = client.get(url, {"tab": "review"})
    assert response.status_code == 200
    [item] = response.context["receipts"]
    assert item.pk == receipt.pk
    assert item.insight["document"] == docs[1]
    assert item.insight["reasons"] == ["Maksājums būtiski pārsniedz rēķina atlikumu"]
    assert b'data-d5-form="quick_allocate"' in response.content
    assert b'name="remember"' not in response.content
    assert item.quick_amount == "100.00"
    return {
        "intent": "quick_allocate",
        "receipt": receipt.pk,
        "document": docs[1].pk,
        "amount": item.quick_amount,
        "allocation_token": item.quick_token,
    }


def test_quick_excess_applies_only_outstanding(client, excess_case):
    url, receipt, docs = excess_case
    form = excess_quick_form(client, excess_case)
    assert not receipt.allocations.exists()
    assert native_corrections.outstanding(docs[1]) == 100

    for fields in (
        {"amount": "125.00"},
        {"amount": "99.00"},
        {"document": docs[0].pk},
        {"remember": "1"},
    ):
        assert client.post(url, form | fields).status_code == 409
        assert not receipt.allocations.exists()
        assert not NativePayerLink.objects.exists()

    assert client.post(url, form).status_code == 302
    assert client.post(url, form).status_code == 409
    allocation = receipt.allocations.get()
    assert (allocation.document, allocation.amount) == (docs[1], Decimal("100.00"))
    assert ledger.receipt_remaining(receipt) == 25
    assert native_corrections.outstanding(docs[1]) == 0
    assert native_corrections.outstanding(docs[0]) == 100
    assert not NativePayerLink.objects.exists()


def test_quick_small_excess_still_leaves_remainder(client, scenario, settings):
    settings.W2_EXCESS_MIN = Decimal("10")
    settings.W2_EXCESS_RATIO = Decimal("0.25")
    settings.W2_REVIEW_DAYS = 14
    url, receipt, docs = import_case(scenario, settings, client, "100.01")
    [item] = client.get(url).context["receipts"]
    assert not item.insight["reasons"]
    assert item.quick_amount == "100.00"
    response = client.post(
        url,
        {
            "intent": "quick_allocate",
            "receipt": receipt.pk,
            "document": docs[1].pk,
            "amount": item.quick_amount,
            "allocation_token": item.quick_token,
        },
    )
    assert response.status_code == 302
    assert native_corrections.outstanding(docs[1]) == 0
    assert ledger.receipt_remaining(receipt) == Decimal("0.01")


@pytest.mark.parametrize("change", ["sibling", "expired_original"])
def test_quick_excess_rechecks_evidence_on_submit(client, excess_case, change):
    url, receipt, docs = excess_case
    form = excess_quick_form(client, excess_case)
    if change == "sibling":
        sibling = docs[0].billing_record.member
        sibling.guardian = docs[1].billing_record.member.guardian
        sibling.save(update_fields=["guardian"])
        response = client.get(url, {"tab": "review"})
        [item] = response.context["receipts"]
        assert "Saistītam bērnam ir neapmaksāts rēķins" in item.insight["reasons"]
        assert b'data-d5-form="quick_allocate"' not in response.content
    else:
        NativeStatementOriginal.objects.update(expires_at=timezone.now())

    assert client.post(url, form).status_code == 409
    assert not receipt.allocations.exists()
    assert not NativePayerLink.objects.exists()
    assert ledger.receipt_remaining(receipt) == 125
    assert native_corrections.outstanding(docs[1]) == 100


@pytest.mark.parametrize("reason", ["audit", "expired", "credit", "permission"])
def test_atomic_rejection(client, case, reason, monkeypatch):
    url, r, docs = case
    data = quick(client, case)
    if reason == "audit":
        monkeypatch.setattr(payer_memory, "_audit", lambda *a: 1 / 0)
    if reason == "expired":
        NativeStatementOriginal.objects.update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
    if reason == "credit":
        NativeInvoiceCorrection.objects.create(
            document=docs[1],
            billing_record=docs[1].billing_record,
            kind="credit",
            amount=5,
            reason="Synthetic",
        )
        data.pop("remember")
    if reason == "permission":
        monkeypatch.setattr(bank, "user_can_import", lambda actor: False)
    response = client.post(url, data)
    assert response.status_code >= 400 and "no-store" in response["Cache-Control"]
    assert not r.allocations.exists() and not NativePayerLink.objects.exists()


@pytest.mark.parametrize("remember", [False, True])
def test_direct_split(client, case, remember):
    url, r, docs = case
    page = client.get(url, {"receipt": r.pk})
    data = dict(
        intent="allocate",
        receipt=r.pk,
        document=[d.pk for d in docs],
        amount=["10", "12"],
        allocation_token=page.context["allocation_token"],
    )
    if remember:
        data["remember"] = "1"
    assert client.post(url, data).status_code == 302
    assert ledger.receipt_remaining(r) == 8
    assert client.post(url, data).status_code == 409
    assert NativePayerLink.objects.count() == (2 if remember else 0)
    assert b"payer_remember" not in client.get(url, {"receipt": r.pk}).content


def test_consent_after_reversal(client, case, scenario):
    url, receipt, docs = case
    actor = scenario[2]
    data = quick(client, case)
    assert client.post(url, data).status_code == 302
    assert receipt.allocations.count() == 1
    statement_details.attach(actor, [receipt])
    member_id = docs[1].billing_record.member_id
    assert payer_memory.supported_members(receipt) == {member_id: 1}
    allocation = receipt.allocations.get()
    selection = dict(
        actor=actor,
        receipt_id=receipt.pk,
        allocation_id=allocation.pk,
        reason="Synthetic reversal",
    )
    preview = ledger.preview_reversal(**selection)
    ledger.confirm_reversal(
        **selection, operation_id=preview.operation_id, token=preview.token
    )
    assert payer_memory.supported_members(receipt) == {}
    data = quick(client, case)
    assert client.post(url, data).status_code == 302
    assert receipt.allocations.count() == 2
    assert payer_memory.supported_members(receipt) == {member_id: 1}


def test_known_payer_conflict_does_not_depend_on_role(client, case, scenario):
    url, receipt, docs = case
    actor = scenario[2]
    data = quick(client, case)
    assert client.post(url, data).status_code == 302
    raw = statement(
        transaction("90002", "30.00")
        .replace("2026-05-08", timezone.localdate().isoformat())
        .replace("TEST-W2-001", "TEST-W2-0001")
        .replace(
            "</TrxSet>",
            "<CPartySet><AccNo>GB82WEST12345698765432</AccNo></CPartySet></TrxSet>",
        )
    )
    preview = bank.preview_statement(actor=actor, source=SOURCE, raw=raw)
    bank.confirm_statement(actor=actor, token=preview.token, data=raw)
    next_receipt = NativePaymentReceipt.objects.exclude(pk=receipt.pk).get()
    response = client.get(url)
    assert not response.context["receipts"][0].__dict__.get("quick_token")
    assert response.context["receipts"][0].insight["reasons"] == [
        "Rēķina bērns atšķiras no atcerētā maksātāja"
    ]
    allocator = get_user_model().objects.create_user(
        username="allocator", is_staff=True
    )
    allocator.user_permissions.add(
        Permission.objects.get(codename="allocate_native_payment_receipt")
    )
    client.force_login(allocator)
    response = client.get(url)
    item = response.context["receipts"][0]
    assert item.pk == next_receipt.pk
    assert not item.__dict__.get("quick_token")


@pytest.mark.django_db(transaction=True)
def test_concurrent_quick_confirmation(client, case, monkeypatch):
    url, receipt, docs = case
    simultaneous_submits(client, url, quick(client, case), monkeypatch)
    assert receipt.allocations.get().amount == 30
    assert NativePayerLink.objects.get().member_id == docs[1].billing_record.member_id


@pytest.mark.django_db(transaction=True)
def test_concurrent_excess_confirmation(client, excess_case, monkeypatch):
    url, receipt, docs = excess_case
    simultaneous_submits(client, url, excess_quick_form(client, excess_case), monkeypatch)
    assert receipt.allocations.get().amount == 100
    assert native_corrections.outstanding(docs[1]) == 0
    assert ledger.receipt_remaining(receipt) == 25
    assert not NativePayerLink.objects.exists()


def simultaneous_submits(client, url, data, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection, connections
    from django.test import Client

    if connection.vendor != "postgresql":
        pytest.skip("Requires independent PostgreSQL row locks")
    ready = Barrier(2, timeout=30)
    confirm = ledger.confirm_allocation

    def simultaneous(**kwargs):
        ready.wait()
        return confirm(**kwargs)

    monkeypatch.setattr(ledger, "confirm_allocation", simultaneous)

    def submit():
        browser = Client()
        browser.cookies.update(client.cookies)
        try:
            return browser.post(url, data).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(submit) for _ in range(2)]
        assert sorted(result.result() for result in results) == [302, 409]
