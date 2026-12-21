"""Automatic reassessment through the ordinary Hub list and detail requests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.test import Client
from django.urls import reverse

from apps.billing import native_corrections, receipt_review
from apps.billing.models import (
    BillingInvoice,
    NativeInvoiceDocument,
    NativeInvoicePaymentEvidence,
    NativeInvoiceSequence,
    NativePayerLink,
    NativePaymentAllocation,
    NativePaymentReceipt,
    NativeReceiptClassification,
    NativeReceiptReview,
)
from apps.core.models import AuditEvent
from tests.admin_hub.test_hub_native_batch import (
    MONTH,
    confirm as confirm_batch,
    frozen,
    plan as plan,
    preview as preview_batch,
    records as records,
)
from tests.billing.test_fidavista_statement_import import (
    SOURCE,
    context as context,
    importer,
    preview as preview_statement,
    statement,
    transaction,
)
from tests.billing.test_native_issuance import preview_inputs

pytestmark = pytest.mark.django_db(transaction=True)


def import_payment(actor, bank_ref, invoice_ref, amount, *, reviewed=False):
    raw = statement(
        transaction(bank_ref, str(amount))
        .replace("TEST-W2-001", invoice_ref)
        .replace("2026-05-08", "2026-12-31")
    )
    before = set(NativePaymentReceipt.objects.values_list("pk", flat=True))
    importer.confirm_statement(
        actor=actor,
        token=preview_statement(actor, raw).token,
        data=raw,
        reviewed=reviewed,
    )
    return NativePaymentReceipt.objects.exclude(pk__in=before).get()


def issue_in_request(actor_id, records, batch):
    try:
        # The worker thread uses another database connection and a fresh client.
        issuer = Client(enforce_csrf_checks=True)
        issuer.force_login(get_user_model().objects.get(pk=actor_id))
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            backend_pid = cursor.fetchone()[0]
        if batch:
            _, inputs = preview_batch(issuer, records)
            assert confirm_batch(issuer, inputs).status_code == 200
        else:
            args = [records[0].pk]
            response = issuer.get(
                reverse("billing:native-preview", args=args), {"month": MONTH}
            )
            assert response.status_code == 200
            assert issuer.post(
                reverse("billing:native-confirm", args=args),
                preview_inputs(response),
            ).status_code in (302, 303)
        return backend_pid
    finally:
        connections.close_all()


def financial_state():
    return {
        model.__name__: list(model.objects.order_by("pk").values())
        for model in (
            BillingInvoice,
            NativePaymentReceipt,
            NativePaymentAllocation,
            NativeInvoicePaymentEvidence,
            NativeReceiptClassification,
            NativeReceiptReview,
            NativePayerLink,
        )
    }


def suggestion(insight):
    return (
        insight["classification"],
        insight["document"],
        insight["outstanding"],
        insight["remaining"],
        insight["applicable"],
        insight["excess"],
        insight["reasons"],
    )


@pytest.mark.parametrize(
    ("batch", "amount", "excess"),
    [
        (False, Decimal("125.00"), Decimal("25.00")),
        (True, Decimal("100.00"), Decimal("0.00")),
    ],
    ids=["individual-overpayment", "batch-exact-amount"],
)
def test_warm_hub_reassesses_after_issuance(
    client, context, records, settings, tmp_path, monkeypatch, batch, amount, excess
):
    if connection.vendor != "postgresql":
        pytest.skip("requires independent PostgreSQL connections")
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.W2_EXCESS_MIN = Decimal("10")
    settings.W2_EXCESS_RATIO = Decimal("0.25")
    settings.W2_REVIEW_DAYS = 14
    monkeypatch.setattr(receipt_review, "_cached", None)
    selected = records[:2] if batch else records[:1]
    url = reverse("admin_hub:native-reconciliation")
    future_ref = "TEST-W2-0042"

    def get(**params):
        response = client.get(url, params)
        assert response.status_code == 200
        return response

    with (
        frozen(),
        patch.object(receipt_review, "_scan", wraps=receipt_review._scan) as scan,
    ):
        client.force_login(context)
        NativeInvoiceSequence.objects.create(series="TEST-W2", last_number=41)
        assert not NativeInvoiceDocument.objects.exists()
        receipt = import_payment(context, "1200000000000001", future_ref, amount)
        initial = receipt.classifications.get()
        assert initial.kind == "unknown"
        assert initial.document_id is None

        # The default all-date list must reach the imported receipt on page two.
        unrelated = NativePaymentReceipt.objects.bulk_create(
            NativePaymentReceipt(
                source=SOURCE,
                reference=f"fixture:unrelated:{index}",
                amount=Decimal("10.00"),
                currency="EUR",
                value_date=date(2027, 1, 5),
            )
            for index in range(50)
        )
        before = financial_state()
        first_page = get().context
        assert first_page["page"].paginator.count == 51
        assert len(first_page["receipts"]) == 50
        assert first_page["review_count"] == 0
        assert [row.pk for row in get(page=2).context["receipts"]] == [receipt.pk]
        assert get(period="month").context["page"].paginator.count == 50
        unrelated_before = suggestion(get(receipt=unrelated[0].pk).context["insight"])
        old_detail = get(receipt=receipt.pk).context
        assert old_detail["receipt"].bank_details["purpose"] == future_ref
        assert AuditEvent.objects.filter(
            actor=context, action=AuditEvent.Action.NATIVE_STATEMENT_DETAILS
        ).exists()
        old = old_detail["insight"]
        assert old["document"] is None
        assert old["remaining"] == amount
        assert old["applicable"] == 0
        assert scan.call_count == 1
        assert financial_state() == before

        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            reader_pid = cursor.fetchone()[0]
        with ThreadPoolExecutor(max_workers=1) as pool:
            writer_pid = pool.submit(
                issue_in_request, context.pk, selected, batch
            ).result(timeout=30)
        assert writer_pid != reader_pid
        document = NativeInvoiceDocument.objects.get(billing_record=records[0])
        assert NativeInvoiceDocument.objects.count() == len(selected)
        assert document.number_display == future_ref
        assert document.amount == 100
        assert native_corrections.outstanding(document) == 100
        assert financial_state() == before

        # Ordinary reload is the first read after issuance, without a cache reset.
        page = get(page=2).context
        [listed] = page["receipts"]
        assert listed.pk == receipt.pk
        assert listed.classification["document"] == document.pk
        assert listed.insight["applicable"] == 100
        assert listed.insight["excess"] == excess
        detail = get(receipt=receipt.pk).context["insight"]
        assert detail["classification"]["kind"] == "invoice"
        assert detail["document"] == document
        assert detail["applicable"] == detail["outstanding"] == 100
        assert detail["remaining"] == amount
        assert detail["excess"] == excess
        assert bool(detail["reasons"]) == bool(excess)
        assert page["review_count"] == int(bool(excess))
        expected_review = [receipt.pk] if excess else []
        assert [
            row.pk for row in get(tab="review").context["receipts"]
        ] == expected_review
        assert [row.pk for row in get(tab="invoice").context["receipts"]] == [
            receipt.pk
        ]
        assert get(tab="unknown").context["page"].paginator.count == 50
        assert (
            suggestion(get(receipt=unrelated[0].pk).context["insight"])
            == unrelated_before
        )
        search = client.post(url, {"intent": "filter_receipts", "q": future_ref})
        assert search.status_code == 200
        assert [row.pk for row in search.context["receipts"]] == [receipt.pk]
        assert scan.call_count == 2

        refreshed = client.post(url, {"intent": "review_refresh"}, follow=True)
        assert refreshed.status_code == 200
        assert [row.pk for row in refreshed.context["receipts"]] == expected_review
        assert suggestion(get(receipt=receipt.pk).context["insight"]) == suggestion(
            detail
        )
        assert scan.call_count == 3
        assert financial_state() == before
        assert native_corrections.outstanding(document) == 100

        # Same advisory outcome when the invoice existed at import time.
        later = import_payment(
            context, "1200000000000002", future_ref, amount, reviewed=bool(excess)
        )
        assert later.classifications.get().document_id == document.pk
        assert suggestion(get(receipt=later.pk).context["insight"]) == suggestion(
            detail
        )
        assert not NativePaymentAllocation.objects.exists()
        assert not NativePayerLink.objects.exists()
