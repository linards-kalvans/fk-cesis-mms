"""Search keeps invoice discovery within reconciliation permissions and scope."""

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from apps.billing import native_reconciliation
from tests.billing.test_native_reconciliation import SOURCE, configured, scenario, staff  # noqa: F401

pytestmark = pytest.mark.django_db


def test_search_parent_child_and_permission(configured, scenario):  # noqa: F811
    _, documents, actor = scenario
    receipt = native_reconciliation.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:search",
        amount="100.00",
        currency="EUR",
        value_date="2026-05-12",
    )
    client = Client()
    client.force_login(actor)
    endpoint = reverse("admin_hub:native-reconciliation")
    for query in ("Synthetic Guardian", "Synthetic Child"):
        response = client.post(
            endpoint,
            {"intent": "search_invoices", "receipt": receipt.pk, "query": query},
        )
        assert response.status_code == 200
        assert response.json()["matches"] == {
            str(item.pk): item.billing_record.member.full_name for item in documents
        }
        assert response["Cache-Control"] == "no-store"
    direct = client.post(
        endpoint,
        {
            "intent": "search_invoices",
            "receipt": receipt.pk,
            "query": documents[0].number_display,
        },
    )
    assert list(direct.json()["matches"]) == [str(documents[0].pk)]
    assert (
        client.post(
            endpoint,
            {"intent": "search_invoices", "receipt": 999999, "query": "Synthetic"},
        ).status_code
        == 404
    )
    user = get_user_model().objects.create_user(username="no_search", is_staff=True)
    client.force_login(user)
    assert (
        client.post(
            endpoint,
            {"intent": "search_invoices", "receipt": receipt.pk, "query": "Synthetic"},
        ).status_code
        == 404
    )


def test_search_omits_paid_and_out_of_scope(configured, scenario):  # noqa: F811
    from apps.billing.models import NativeInvoiceDocument

    _, documents, actor = scenario
    receipt = native_reconciliation.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:search-paid",
        amount="150.00",
        currency="EUR",
        value_date="2026-05-12",
    )
    preview = native_reconciliation.preview_allocation(
        actor=actor,
        receipt_id=str(receipt.pk),
        documents=[str(documents[0].pk)],
        amounts=["100.00"],
    )
    native_reconciliation.confirm_allocation(
        actor=actor,
        token=preview.token,
        receipt_id=str(receipt.pk),
        documents=[str(documents[0].pk)],
        amounts=["100.00"],
        operation_id=preview.operation_id,
    )
    NativeInvoiceDocument.objects.filter(pk=documents[1].pk).update(series="OTHER")
    client = Client()
    client.force_login(actor)
    endpoint = reverse("admin_hub:native-reconciliation")
    response = client.post(
        endpoint,
        {"intent": "search_invoices", "receipt": receipt.pk, "query": "Synthetic"},
    )
    assert response.json()["matches"] == {}
    paid = client.post(
        endpoint,
        {
            "intent": "preview_allocate",
            "receipt": receipt.pk,
            "document": documents[0].pk,
            "amount": "1.00",
        },
    )
    assert paid.status_code == 409
    hidden = client.post(
        endpoint,
        {
            "intent": "preview_allocate",
            "receipt": receipt.pk,
            "document": documents[1].pk,
            "amount": "1.00",
        },
    )
    assert hidden.status_code == 404
