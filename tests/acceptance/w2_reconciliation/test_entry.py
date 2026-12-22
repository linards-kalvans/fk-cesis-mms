"""Staff entry, gate, permission, and receipt evidence acceptance."""

from decimal import Decimal

import pytest
from django.conf import settings as base_settings
from django.db import connection
from django.test import Client

from .conftest import (
    PERMISSIONS,
    REFERENCE,
    REJECTED,
    SECOND_SOURCE,
    SOURCE,
    SUCCESS,
    VALUE_DATE,
    allocate,
    allocation_payload,
    audit_rows,
    endpoint,
    ledger,
    new_staff,
    post,
    receipt_payload,
    record,
    reversal_payload,
    signed,
    state,
)

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native",)
pytestmark = pytest.mark.django_db


def test_postgresql_18_required():
    assert connection.vendor == "postgresql", "Use disposable PostgreSQL 18"
    assert connection.pg_version // 10000 == 18


def test_default_off():
    assert base_settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED is False


def test_access_and_distinct_permissions(d5_one_document):
    _, admin, parent, (doc,) = d5_one_document
    anonymous = Client(enforce_csrf_checks=True)
    assert anonymous.get(endpoint()).status_code in (302, 403, 404)
    assert parent.get(endpoint()).status_code in (302, 403, 404)
    roles = [new_staff(f"d5-role-{i}", perm)[1] for i, perm in enumerate(PERMISSIONS)]
    _, reader = new_staff("d5-reader", "view_nativepaymentreceipt")
    _, non_staff = new_staff("d5-nonstaff", *PERMISSIONS, is_staff=False)
    assert non_staff.get(endpoint()).status_code in (302, 403, 404)
    assert reader.get(endpoint()).status_code == 200
    receipt = record(roles[0])
    allocation = allocate(admin, receipt, (doc, "10.00")).get()
    alloc = allocation_payload(receipt, (doc, "5.00"))
    rev = reversal_payload(receipt, allocation)
    operations = (receipt_payload(reference=REFERENCE + "-new"), alloc, rev)
    for index, operation in enumerate(operations):
        before = state()
        assert non_staff.post(
            endpoint(),
            {**operation, "csrfmiddlewaretoken": non_staff.cookies["csrftoken"].value},
        ).status_code in (302, 403, 404)
        for candidate in [
            reader,
            *(client for i, client in enumerate(roles) if i != index),
        ]:
            assert post(candidate, operation, receipt=receipt).status_code in REJECTED
            if index:
                _, confirm = signed(admin, operation, receipt)
                confirm["csrfmiddlewaretoken"] = candidate.cookies["csrftoken"].value
                assert candidate.post(endpoint(), confirm).status_code in REJECTED
        assert state() == before
    reverse_only = roles[2]
    _, data = signed(reverse_only, rev, receipt)
    assert reverse_only.post(endpoint(), data).status_code in SUCCESS
    assert ledger()[2].objects.get(allocation=allocation).actor.username == "d5-role-2"
    assert allocate(roles[1], receipt, (doc, "5.00")).count() == 2


@pytest.mark.parametrize("operation", ["record", "allocate", "reverse"])
def test_missing_csrf(d5_one_document, operation):
    _, client, _, (doc,) = d5_one_document
    receipt = record(client)
    allocation = allocate(client, receipt, (doc, "10.00")).get()
    payloads = {
        "record": receipt_payload(reference=REFERENCE + "-other"),
        "allocate": allocation_payload(receipt, (doc, "5.00")),
        "reverse": reversal_payload(receipt, allocation),
    }
    payload = payloads[operation]
    before = state()
    assert client.post(endpoint(), payload).status_code == 403
    if operation != "record":
        _, data = signed(client, payload, receipt)
        del data["csrfmiddlewaretoken"]
        assert client.post(endpoint(), data).status_code == 403
    assert state() == before


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED", False),
        ("NATIVE_INVOICE_SERIES", ""),
        ("NATIVE_INVOICE_SERIES", "LIVE"),
        ("NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES", {}),
    ],
)
def test_boundary_rechecked(d5_one_document, settings, setting, value):
    _, client, _, (doc,) = d5_one_document
    receipt = record(client)
    allocation = allocate(client, receipt, (doc, "10.00")).get()
    previews = (
        allocation_payload(receipt, (doc, "5.00")),
        reversal_payload(receipt, allocation),
    )
    confirmations = [signed(client, payload, receipt)[1] for payload in previews]
    before = state()
    setattr(settings, setting, value)
    assert (
        post(client, receipt_payload(reference=REFERENCE + "-closed")).status_code
        in REJECTED
    )
    for preview, confirmation in zip(previews, confirmations, strict=True):
        assert post(client, preview, receipt=receipt).status_code in REJECTED
        assert client.post(endpoint(), confirmation).status_code in REJECTED
    assert state() == before


def test_receipt_identity_exact_replay_and_conflict(d5_client):
    client = d5_client
    receipt = record(client, amount="120")
    assert (
        receipt.source,
        receipt.reference,
        receipt.amount,
        receipt.currency,
        receipt.value_date,
    ) == (
        SOURCE,
        REFERENCE,
        Decimal("120.00"),
        "EUR",
        VALUE_DATE,
    )
    before = state()
    assert record(client, amount="120.0").pk == receipt.pk
    assert record(client, amount="120.00").pk == receipt.pk
    replay = post(client, receipt_payload())
    if replay.status_code in (302, 303):
        replay = client.get(replay["Location"])
    assert replay.status_code == 200
    assert f'data-d5-receipt="{receipt.pk}"' in replay.content.decode()
    for change in (
        {"amount": "120.01"},
        {"currency": "USD"},
        {"value_date": "2026-05-07"},
    ):
        response = post(client, receipt_payload(**change))
        assert response.status_code == 409
        assert response.content == b"receipt_identity_conflict"
        assert state() == before
    other = record(client, source=SECOND_SOURCE)
    assert other.pk != receipt.pk
    assert ledger()[0].objects.count() == audit_rows().count() == 2


@pytest.mark.parametrize(
    "change",
    [{"amount": amount} for amount in ("0", "-1", "1.001", "1.000", "NaN", "Infinity")]
    + [
        {"currency": "USD"},
        {"source": "not-configured"},
        {"value_date": "2026-02-30"},
        {"reference": ""},
        {"reference": "unmarked-bank-reference"},
    ],
)
def test_invalid_receipt(d5_client, change):
    client = d5_client
    before = state()
    response = post(client, receipt_payload(**change))
    assert response.status_code == 422
    assert response.content.decode() == f"{next(iter(change))}_invalid"
    assert state() == before
