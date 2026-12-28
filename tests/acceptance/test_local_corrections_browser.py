"""Local Hub issuance and corrections use real forms and immutable downloads."""

from datetime import date
from decimal import Decimal

import pymupdf
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission

from apps.agreements.services import discontinue_agreement
from apps.billing.models import BillingRecord, NativeInvoiceCorrection, NativeInvoiceDocument
from apps.billing.native_corrections import outstanding
from tests.acceptance.test_invoice_actions import authenticated_page
from tests.acceptance.w2_native.test_native_issuance import browser_path
from tests.admin_hub.test_hub_native import (
    application as application,
    billing_url,
    configured as configured,
    frozen,
    issue,
    other_application as other_application,
    plan as plan,
    record as record,
    staff as staff,
    staff_client as staff_client,
    url,
)

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def local_browser_profile(configured, record):
    configured.LOCAL_BILLING_ENABLED = True
    configured.LOCAL_BILLING_IBAN = "LV80BANK0000000000000"
    configured.NATIVE_INVOICE_SERIES = "FKC-2027"
    configured.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    configured.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = False
    configured.W2_NATIVE_ONLY = True
    configured.W2_OPERATIONS_READY = configured.W2_ISSUANCE_ENABLED = True
    configured.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    record.member.personal_id = "010100-00000"
    record.member.save(update_fields=["personal_id"])


@pytest.fixture
def local_invoice(local_browser_profile, staff_client, application, record):
    with frozen():
        doc, _ = issue(staff_client, application, record)
        yield doc


@pytest.mark.parametrize("width", (390, 1440))
@pytest.mark.parametrize("action", ("credit", "void", "termination"))
def test_local_correction(
    live_server, staff_client, staff, application, record, local_invoice, width, action
):
    playwright = pytest.importorskip("playwright.sync_api")
    if action == "termination":
        discontinue_agreement(
            record.agreement, staff, date(2026, 4, 30), "Synthetic termination", []
        )
    original = bytes(local_invoice.pdf_bytes)
    with playwright.sync_playwright() as manager:
        browser = manager.chromium.launch(executable_path=browser_path())
        page = authenticated_page(browser, live_server, staff_client, width)
        assert page.goto(live_server.url + billing_url(application)).status == 200
        if action == "termination":
            page.get_by_role("link", name="Pārtraukšanas korekcija", exact=True).click()
            for month in ("2026-05", "2026-06"):
                page.locator(f'[name=covered_month][value="{month}"]').check()
        else:
            page.get_by_role("link", name="Korekcija", exact=True).click()
            page.locator("[name=kind]").select_option(action)
            page.locator("[name=amount]").fill(
                "20.00" if action == "credit" else "50.00"
            )
        page.locator("[name=reason]").fill("Synthetic correction")
        page.locator("[name=unpaid_confirmed]").check()
        page.locator("[data-d4-preview] button").click()
        page.locator("[data-d4-confirm] button").click()
        assert page.get_by_text("Korekcija reģistrēta", exact=True).is_visible()
        assert page.reload().status == 409
        assert (
            page.goto(
                live_server.url + url("correction", application.pk, local_invoice.pk)
            ).status
            == 200
        )
        with page.expect_download() as downloaded:
            page.locator("a.invoice-pdf").click()
        assert downloaded.value.path().read_bytes() == original
        browser.close()
    assert outstanding(local_invoice) == (
        Decimal("30") if action == "credit" else Decimal("0")
    )
    assert NativeInvoiceCorrection.objects.filter(document=local_invoice).count() == 1
    assert NativeInvoiceCorrection.objects.filter(
        billing_record=record, kind="cancel"
    ).count() == (1 if action == "termination" else 0)


def test_correction_only_navigation(
    local_invoice, client, application, record, other_application
):
    doc = local_invoice
    actor = get_user_model().objects.create_user(
        username="local-corrector", is_staff=True
    )
    actor.user_permissions.add(Permission.objects.get(codename="correct_local_invoice"))
    client.force_login(actor)
    billing = client.get(billing_url(application))
    assert billing.status_code == 200
    correction = url("correction", application.pk, doc.pk)
    termination = url("termination-correction", application.pk, record.pk)
    assert correction.encode() in billing.content
    assert termination.encode() in billing.content
    assert client.get(correction).status_code == 200
    assert client.get(termination).status_code == 200
    assert client.get(url("download", application.pk, doc.pk)).status_code == 200
    assert client.get(url("preview", application.pk, record.pk)).status_code == 404
    assert (
        client.get(url("correction", other_application[0].pk, doc.pk)).status_code
        == 404
    )
    miss = client.post(
        correction,
        {
            "intent": "preview",
            "kind": "credit",
            "amount": "5.00",
            "reason": "Synthetic correction",
        },
        HTTP_ACCEPT="text/html",
    )
    assert miss.status_code == 409
    assert "Pārbaudiet maksājumus" in miss.content.decode()


def test_local_renewal_corrections_stay_with_the_same_member(
    local_invoice, staff_client, application, record, other_application
):
    from apps.billing.models import MembershipPlan

    # A renewal carries forward the existing agreement from the prior season.
    record.agreement.billing_plan = MembershipPlan.objects.create(
        name="Prior season",
        season="2025/2026",
        annual_amount=Decimal("500"),
    )
    record.agreement.save(update_fields=["billing_plan"])
    correction = url("correction", application.pk, local_invoice.pk)
    termination = url("termination-correction", application.pk, record.pk)
    billing = staff_client.get(billing_url(application))
    assert correction.encode() in billing.content
    assert termination.encode() in billing.content
    assert staff_client.get(correction).status_code == 200
    assert staff_client.get(termination).status_code == 200
    assert (
        staff_client.get(url("download", application.pk, local_invoice.pk)).status_code
        == 200
    )
    assert (
        staff_client.get(
            url("termination-correction", other_application[0].pk, record.pk)
        ).status_code
        == 404
    )


@pytest.mark.parametrize(
    ("width", "payment_mode", "month", "due", "amount", "description_period"),
    [
        (1440, BillingRecord.PaymentMode.INSTALLMENTS, "2026-05", "10.01.2027", "50,00", "2026-05"),
        (390, BillingRecord.PaymentMode.UPFRONT, "2026-01", "10.01.2027", "500,00", "2026/2027. gada sezona"),
    ],
)
def test_issue_local_invoice_and_download_pdf(
    local_browser_profile, live_server, staff_client, application, record,
    width, payment_mode, month, due, amount, description_period,
):
    playwright = pytest.importorskip("playwright.sync_api")
    record.payment_mode = payment_mode
    record.save(update_fields=["payment_mode"])
    child_id = record.member.personal_id

    with frozen("2027-01-05T12:00:00"), playwright.sync_playwright() as manager:
        browser = manager.chromium.launch(executable_path=browser_path())
        page = authenticated_page(browser, live_server, staff_client, width)
        billing = live_server.url + billing_url(application)
        assert page.goto(billing).status == 200
        page.locator("#native-month").select_option(month)
        page.get_by_role("button", name="Priekšskatīt rēķinu", exact=True).click()
        confirm = page.get_by_role("button", name="Apstiprināt un izrakstīt rēķinu")
        assert confirm.is_visible()
        assert child_id not in page.content()
        with page.expect_download() as downloaded:
            confirm.click()
        original = downloaded.value.path().read_bytes()

        assert page.goto(billing).status == 200
        assert page.reload().status == 200
        assert page.get_by_text("FKC-2027-0001", exact=True).is_visible()
        assert child_id not in page.content()
        with page.expect_download() as reloaded:
            page.locator("a.invoice-pdf").click()
        assert reloaded.value.path().read_bytes() == original
        browser.close()

    document = NativeInvoiceDocument.objects.get()
    assert document.number_display == "FKC-2027-0001"
    assert bytes(document.pdf_bytes) == original
    with pymupdf.open(stream=original, filetype="pdf") as pdf:
        assert len(pdf) == 1
        text = " ".join(pdf[0].get_text().split())
    service = f"Futbola treniņu un spēļu nodrošināšana — {record.member.full_name}"
    assert text.count(f"{service} ({description_period})") == 2
    assert f"Personas kods: {child_id}" in text
    assert f"pievienot aprakstu: {service} p.k: {child_id} ({description_period})" in text
    assert f"Maksājuma mērķī norādi rēķina numuru: {document.number_display}" in text
    assert f"Apmaksas termiņš {due}" in text
    assert f"Kopā {amount} €" in text
