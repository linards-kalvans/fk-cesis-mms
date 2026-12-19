from datetime import timedelta
from decimal import Decimal
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from apps.billing import (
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
    scenario as scenario,
    staff as staff,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def case(scenario, settings, client):
    records, docs, actor = scenario
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {SOURCE: "Synthetic"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {SOURCE: "ab" * 32}
    settings.W2_PAYER_KEY = "synthetic-key-for-test-only-00000000"
    raw = statement(
        transaction(amount="30.00")
        .replace("2026-05-08", timezone.localdate().isoformat())
        .replace("TEST-W2-001", "TEST-W2-0002")
        .replace(
            "</TrxSet>",
            "<CPartySet><AccNo>GB82WEST12345698765432</AccNo></CPartySet></TrxSet>",
        )
    )
    preview = bank.preview_statement(actor=actor, source=SOURCE, raw=raw)
    bank.confirm_statement(actor=actor, token=preview.token, data=raw)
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
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection, connections
    from django.test import Client

    if connection.vendor != "postgresql":
        pytest.skip("Requires independent PostgreSQL row locks")
    url, receipt, docs = case
    data = quick(client, case)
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
    assert receipt.allocations.get().amount == 30
    assert NativePayerLink.objects.get().member_id == docs[1].billing_record.member_id
