"""Portal access to locally issued invoices without delivery attempts."""

from datetime import date
from decimal import Decimal

import pytest
from django.test import Client
from django.urls import reverse

from apps.billing import native_delivery
from apps.billing.models import (
    NativeInvoiceDeliveryAttempt,
    NativePaymentAllocation,
    NativePaymentReceipt,
)
from tests.billing.test_native_delivery import (
    body,
    make_document,
    parent_client,
    parent_url,
    scenario as scenario,
    staff as staff,
)
from tests.support import make_guardian

pytestmark = pytest.mark.django_db


def test_owner_can_download_an_issued_local_invoice_without_delivery(settings, scenario, admin_client, admin_user):
    settings.LOCAL_BILLING_ENABLED = True
    settings.NATIVE_INVOICE_SERIES = "FK-2026"
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    settings.NATIVE_INVOICE_TEST_PARENT_BALANCES_ENABLED = False
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {"local:manual": "Manual"}
    document = make_document(scenario, series="FK-2026")
    receipt = NativePaymentReceipt.objects.create(
        source="local:manual",
        reference="internal-only-receipt-reference",
        amount=Decimal("10.00"),
        value_date=date(2026, 5, 10),
    )
    NativePaymentAllocation.objects.create(
        receipt=receipt, document=document, amount=receipt.amount,
    )
    owner = parent_client(scenario.member.guardian.parent_account)
    other_guardian = make_guardian(email="other@example.invalid")
    portal_url = reverse("registrations:parent-portal")

    page = owner.get(portal_url)
    assert page.status_code == 200
    assert page.context["native_deliveries"][0]["document"] == document
    assert page.context["native_summary"]["balance"] == Decimal("40.00")
    assert receipt.reference not in page.content.decode()
    assert "Vietējie testa rēķini" not in page.content.decode()
    assert body(owner.get(parent_url(document))) == bytes(document.pdf_bytes)
    foreign_response = parent_client(other_guardian.parent_account).get(parent_url(document))
    assert foreign_response.status_code == 404
    assert Client().get(parent_url(document)).status_code == 302
    assert not NativeInvoiceDeliveryAttempt.objects.exists()

    # An inconsistent historical link must not generate a misleading balance.
    from apps.billing.controls import blocked_reason
    from apps.billing import native_financial_register as register

    NativePaymentReceipt.objects.filter(pk=receipt.pk).update(source="fixture:manual")
    assert blocked_reason() == "allocation_scope_conflict"
    assert admin_client.get(reverse("admin_hub:native-reconciliation")).status_code == 409
    from apps.billing import native_statement_import as bank

    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {"local:bank": "SYNTHETIC"}
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    with pytest.raises(bank.StatementRejected, match="allocation_scope_conflict"):
        bank.preview_statement(actor=admin_user, source="local:bank", raw=b"")
    assert owner.get(portal_url).context["native_summary"] is None
    with pytest.raises(register.RegisterRejected, match="allocation_scope_conflict"):
        register._load_snapshot(register.parse_bounds())


def test_local_invoice_portal_excludes_test_and_corrupted_documents(settings, scenario):
    settings.LOCAL_BILLING_ENABLED = True
    settings.NATIVE_INVOICE_SERIES = "FK-2026"
    test_document = make_document(scenario)
    corrupt_document = make_document(
        scenario, series="FK-2026", month="2026-06", sha256="0" * 64
    )
    owner = parent_client(scenario.member.guardian.parent_account)

    page = owner.get(reverse("registrations:parent-portal"))
    assert page.status_code == 200
    assert not page.context["native_deliveries"]
    assert owner.get(parent_url(test_document)).status_code == 404
    assert owner.get(parent_url(corrupt_document)).status_code == 404


def test_local_invoice_cannot_be_submitted_for_test_delivery(settings, scenario, staff, monkeypatch):
    settings.LOCAL_BILLING_ENABLED = True
    settings.NATIVE_INVOICE_SERIES = "FK-2026"
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    document = make_document(scenario, series="FK-2026")

    def unexpected_send(*args, **kwargs):
        pytest.fail("A local invoice reached the synthetic delivery sink")

    monkeypatch.setattr(native_delivery, "send_test_message", unexpected_send)
    with pytest.raises(native_delivery.DeliveryRejected) as exc_info:
        native_delivery.deliver(document, actor=staff)
    assert exc_info.value.code == "delivery_disabled"
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
