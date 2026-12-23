"""Staff decisions never modify quarantine evidence or allocate funds."""

from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse

from apps.billing.models import (
    NativePaymentReceipt,
    NativeQuarantineDecision,
    NativeStatementQuarantine,
)
from apps.core.models import AuditEvent
from tests.billing.test_dec6_retention import upload
from tests.billing.test_fidavista_statement_import import (
    context as context,
    statement,
    transaction,
)
from tests.billing.test_native_statement_import import grant

pytestmark = pytest.mark.django_db
MANUAL = "fixture:manual"
BANK = ("import_native_statement", "retain_native_statement")
RECORD = dict(source=MANUAL, reference="fixture:verified", value_date="2026-05-08")


@pytest.fixture
def case(context, settings):
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES[MANUAL] = "Manual"
    client = Client()
    client.force_login(context)
    raw = statement(transaction("invalid reference"))
    token = upload(client, raw).context["preview"].token
    assert upload(client, raw, token).status_code == 302
    row = NativeStatementQuarantine.objects.get()
    return client, row, reverse("admin_hub:quarantine-review", args=[row.pk])


def preview(client, url, action, **fields):
    response = client.post(
        url,
        dict(
            intent="preview", action=action, reason="staff verified synthetic", **fields
        ),
    )
    assert response.status_code == 200
    return dict(intent="confirm", verified="yes", token=response.context["token"])


def test_review_role_scope_and_history(case, settings):
    client, row, url = case
    page = reverse("admin_hub:native-statement-import")
    original = row.statements.get().nativestatementoriginal
    assert (
        reverse("admin_hub:native-statement-original", args=[original.pk])
        in client.get(url).content.decode()
    )
    assert Client().get(url).status_code == 302
    _, reader = grant("reader", "view_native_statement_import")
    assert reader.get(url).status_code == 404
    _, bank = grant("bank", *BANK)
    assert (
        bank.post(
            url, dict(intent="preview", action="record", reason="x", **RECORD)
        ).status_code
        == 403
    )
    pending = preview(client, url, "ignore")
    assert bank.post(url, pending).status_code == 409
    deferred = preview(client, url, "defer")
    assert client.post(url, deferred).status_code == 302
    assert client.post(url, pending).status_code == 409
    assert client.post(url, deferred).status_code == 409
    assert row.identifier in client.get(page).content.decode()
    ignore = preview(client, url, "ignore")
    assert client.post(url, ignore).status_code == 302
    assert client.post(url, ignore).status_code == 409
    assert row.identifier not in client.get(page).content.decode()
    assert row.identifier in client.get(page, {"status": "history"}).content.decode()
    assert row.decisions.count() == 2 and not NativePaymentReceipt.objects.exists()
    assert "staff verified" not in repr(list(AuditEvent.objects.values()))
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = False
    assert client.get(url).status_code == 404


def test_record_rollback_replay_and_link(case):
    client, row, url = case
    data = preview(client, url, "record", **RECORD)
    assert not NativePaymentReceipt.objects.exists()
    with patch(
        "apps.billing.quarantine_review.append_audit",
        side_effect=RuntimeError("private"),
    ):
        failed = client.post(url, data)
        assert failed.status_code == 500 and b"private" not in failed.content
    assert not NativePaymentReceipt.objects.exists() and not row.decisions.exists()
    assert client.post(url, data).status_code == 302
    assert client.post(url, data).status_code == 409
    receipt = NativePaymentReceipt.objects.get()
    assert receipt.amount == 20 and row.decisions.get().receipt == receipt
    assert not receipt.allocations.exists()
    raw = statement(transaction("another invalid"))
    assert (
        upload(client, raw, upload(client, raw).context["preview"].token).status_code
        == 302
    )
    second = NativeStatementQuarantine.objects.exclude(pk=row.pk).get()
    url = reverse("admin_hub:quarantine-review", args=[second.pk])
    assert (
        client.post(
            url, dict(intent="preview", action="record", reason="x", **RECORD)
        ).status_code
        == 409
    )
    data = preview(client, url, "link", receipt=receipt.pk)
    assert client.post(url, data).status_code == 302
    assert (
        second.decisions.get().receipt == receipt
        and NativePaymentReceipt.objects.count() == 1
    )
    assert NativeQuarantineDecision.objects.count() == 2


def test_money_checks_and_stale_overlap(case, settings):
    from apps.billing import native_reconciliation as ledger

    client, row, url = case
    assert row.value_date.isoformat() == RECORD["value_date"]
    data = preview(client, url, "record", **RECORD)
    assert client.post(url, {**data, "verified": ""}).status_code == 422
    assert client.post(url, {**data, "token": data["token"] + "x"}).status_code == 400
    assert (
        client.post(
            url,
            {
                **RECORD,
                "value_date": "2026-05-09",
                "intent": "preview",
                "reason": "test",
                "action": "record",
            },
        ).status_code
        == 422
    )
    other = ledger.record_receipt(
        actor=row.actor,
        amount="20",
        currency="EUR",
        **{**RECORD, "value_date": "2026-05-09"},
    )
    assert (
        client.post(
            url,
            dict(
                intent="preview", action="link", reason="wrong date", receipt=other.pk
            ),
        ).status_code
        == 404
    )
    ledger.record_receipt(
        actor=row.actor,
        amount="20",
        currency="EUR",
        **{**RECORD, "reference": "fixture:possible"},
    )
    assert client.post(url, data).status_code == 409
    assert not row.decisions.exists()
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {}
    assert client.post(url, data).status_code == 404


@pytest.mark.django_db(transaction=True)
def test_concurrent_record_has_one_winner(case):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL locking")
    client, row, url = case
    barrier = Barrier(2, timeout=15)
    plans = [
        preview(client, url, "record", **{**RECORD, "reference": f"fixture:racer-{i}"})
        for i in range(2)
    ]

    def post(data):
        try:
            other = Client()
            other.cookies.update(client.cookies)
            barrier.wait()
            return other.post(url, data).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(post, plans)) == [302, 409]
    assert NativePaymentReceipt.objects.count() == row.decisions.count() == 1
