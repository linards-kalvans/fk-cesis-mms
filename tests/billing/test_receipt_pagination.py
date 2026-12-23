from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.billing import native_statement_import as bank
from apps.billing.models import NativePaymentReceipt, NativeStatementOriginal
from tests.billing.test_fidavista_statement_import import (
    SOURCE,
    context as context,
    statement,
    transaction,
)
from tests.billing.test_native_statement_import import grant

pytestmark = pytest.mark.django_db


@pytest.fixture
def imported(context):
    entries = [
        transaction(f"{1200000000000000 + i}", amount=str(i + 1))
        .replace("2026-05-08", "2026-05-07" if i == 0 else "2026-05-08")
        .replace("TEST-W2-001", "Unique old purpose" if i == 0 else "Normal payment")
        .replace(
            "</TrxSet>",
            "<CPartySet><AccHolder><Name>Test Payer</Name></AccHolder></CPartySet></TrxSet>",
        )
        for i in range(55)
    ]
    raw = statement(*entries)
    preview = bank.preview_statement(actor=context, source=SOURCE, raw=raw)
    bank.confirm_statement(actor=context, token=preview.token, data=raw)
    client = Client()
    client.force_login(context)
    return client


def test_pages_dates_sort_and_cross_page_search(imported):
    url = reverse("admin_hub:native-reconciliation")
    first = imported.get(url)
    second = imported.get(url, {"page": 2})
    assert first.status_code == second.status_code == 200
    assert len(first.context["receipts"]) == 50
    assert len(second.context["receipts"]) == 5
    assert (
        first.context["receipts"][0].value_date
        >= second.context["receipts"][-1].value_date
    )
    old = imported.get(url, {"start": "2026-05-07", "end": "2026-05-07"})
    assert len(old.context["receipts"]) == 1
    sorted_page = imported.get(url, {"sort": "amount_desc"})
    assert sorted_page.context["receipts"][0].amount == 55
    response = imported.post(url, {"intent": "filter_receipts", "q": "unique old"})
    assert response.status_code == 200
    assert len(response.context["receipts"]) == 1
    assert response.context["receipts"][0].amount == 1
    assert response["Cache-Control"] == "no-store"


def test_search_permission_and_expired_original(imported):
    url = reverse("admin_hub:native-reconciliation")
    _, reader = grant("pagination_reader", "record_native_payment_receipt")
    result = reader.post(url, {"intent": "filter_receipts", "q": "Unique old"})
    assert result.status_code in (200, 403, 404)
    if result.status_code == 200:
        assert not result.context["receipts"]
        assert "Unique old" not in result.content.decode()
    NativeStatementOriginal.objects.update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    result = imported.post(url, {"intent": "filter_receipts", "q": "Unique old"})
    assert result.status_code == 200
    assert not result.context["receipts"]
    assert NativePaymentReceipt.objects.count() == 55
