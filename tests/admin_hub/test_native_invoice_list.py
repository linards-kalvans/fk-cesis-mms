from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.billing.models import (
    NativeInvoiceCorrection,
    NativePaymentReceipt,
    NativePaymentAllocation,
    NativePaymentAllocationReversal,
)
from tests.billing.test_native_reconciliation import (
    configured as configured,
    scenario as scenario,
    staff as staff,
    SOURCE,
)


def test_native_list_uses_issued_ledger(client, settings, scenario):
    settings.W2_NATIVE_ONLY = True
    records, docs, actor = scenario
    client.force_login(actor)
    receipt = NativePaymentReceipt.objects.create(
        source=SOURCE,
        reference="fixture:list",
        value_date=date(2026, 5, 10),
        amount=100,
        currency="EUR",
        actor=actor,
    )
    for amount in (30, 10):
        allocation = NativePaymentAllocation.objects.create(
            document=docs[0],
            receipt=receipt,
            amount=amount,
            actor=actor,
        )
    NativePaymentAllocationReversal.objects.create(
        allocation=allocation, actor=actor, reason="test"
    )
    for record, doc, kind, value in zip(records, docs, ["credit", "void"], [20, 100]):
        NativeInvoiceCorrection.objects.create(
            document=doc,
            billing_record=record,
            kind=kind,
            amount=value,
            actor=actor,
        )
    url = reverse("admin_hub:invoices")
    for params in ({}, {"tab": "visi"}):
        response = client.get(url, params)
        assert response.context["totals"]["count"] == 2
        assert response.context["totals"]["outstanding"] == Decimal("50.00")
        assert response.context["totals"]["paid_total"] == Decimal("30.00")
        assert "no-store" in response["Cache-Control"]
        html = response.content.decode()
        assert "Invoice Ninja" not in html and "D5-SYNTHETIC-ID" not in html
        assert "Anulēts" in html
        for doc in docs:
            assert doc.number_display in html
            assert f'aria-label="Lejupielādēt {doc.number_display} · PDF"' in html
            assert reverse("billing:native-download", args=[doc.pk]) in html
    assert client.get(url, {"tab": "daleji"}).context["totals"]["count"] == 1
    client.force_login(
        get_user_model().objects.create_user(username="viewer", is_staff=True)
    )
    assert client.get(url).status_code == 403
    queue = reverse("admin_hub:queue")
    assert f'href="{url}"' not in client.get(queue).content.decode()
    from django.contrib.auth.models import Permission

    viewer = get_user_model().objects.get(username="viewer")
    viewer.user_permissions.add(
        Permission.objects.get(codename="correct_native_invoice")
    )
    assert client.get(url).status_code == 403
    viewer.user_permissions.add(Permission.objects.get(codename="issue_native_invoice"))
    assert f'href="{url}"' in client.get(queue).content.decode()
    assert client.get(url).status_code == 200


def test_settled_fractional_balance_is_never_overdue(client, settings, scenario):
    settings.W2_NATIVE_ONLY = True
    records, docs, actor = scenario
    client.force_login(actor)
    receipt = NativePaymentReceipt.objects.create(
        source=SOURCE,
        reference="fixture:cents",
        value_date=date(2026, 5, 10),
        amount=Decimal("0.20"),
        currency="EUR",
        actor=actor,
    )
    NativePaymentAllocation.objects.create(
        document=docs[0],
        receipt=receipt,
        amount=receipt.amount,
        actor=actor,
    )
    NativeInvoiceCorrection.objects.create(
        document=docs[0],
        billing_record=records[0],
        kind="credit",
        amount=Decimal("99.80"),
        actor=actor,
    )
    url = reverse("admin_hub:invoices")
    for tab in ("daleji", "neapmaksati", "kaveti"):
        assert docs[0] not in client.get(url, {"tab": tab}).context["rows"]
    assert "Segts" in client.get(url).content.decode()
