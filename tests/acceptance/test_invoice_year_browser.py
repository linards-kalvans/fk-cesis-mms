"""Issue through the staff page and retrieve the original after Riga New Year."""

import pymupdf
import pytest
from django.test import Client
from django.urls import reverse

from tests.acceptance.test_invoice_actions import authenticated_page
from tests.acceptance.w2_native.test_native_issuance import browser_path
from tests.billing.test_native_issuance import (
    frozen,
    native_settings as native_settings,
    scenario as scenario,
)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", (390, 1440))
def test_issued_pdf_survives_rollover(live_server, admin_user, scenario, native_settings, width):
    playwright = pytest.importorskip("playwright.sync_api")
    native_settings.LOCAL_BILLING_ENABLED = True
    native_settings.NATIVE_INVOICE_SERIES = "FKC-2027"
    native_settings.NATIVE_INVOICE_ANNUAL_ROLLOVER = True
    native_settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
    native_settings.W2_NATIVE_ONLY = True
    native_settings.W2_OPERATIONS_READY = True
    native_settings.W2_ISSUANCE_ENABLED = True
    native_settings.W2_DELIVERY_ENABLED = True
    scenario.first_billing_month = "2027-01"
    scenario.save()
    number = "FKC-2027-0001"
    native_settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    native_settings.EMAIL_USE_TLS = True
    native_settings.EMAIL_USE_SSL = False
    native_settings.DEBUG = False
    with frozen("2027-12-30T12:00:00"):
        client = Client()
        client.force_login(admin_user)
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=browser_path())
        with frozen("2027-12-30T12:00:00"):
            page = authenticated_page(browser, live_server, client, width)
            page.set_default_timeout(7000)
            url = live_server.url + reverse("billing:native-preview", args=[scenario.pk]) + "?month=2027-11"
            assert page.goto(url).status == 200
            assert scenario.member.personal_id not in page.content()
            with page.expect_download() as downloaded:
                page.get_by_role("button", name="Apstiprināt un izrakstīt rēķinu").click()
            data = downloaded.value.path().read_bytes()
            with pymupdf.open(stream=data, filetype="pdf") as pdf:
                assert len(pdf) == 1
                text = " ".join(pdf[0].get_text().split())
                assert f"Maksājuma mērķī norādi rēķina numuru: {number}" in text
                assert text.count(scenario.member.personal_id) == 2
                assert "2027-11" in text and "10.01.2028" in text
        with frozen("2028-01-01T10:00:00"):
            assert page.reload().status == 200
            assert number in page.locator(".issued").inner_text()
            with page.expect_download() as again:
                page.get_by_text("Lejupielādēt PDF").click()
            assert again.value.path().read_bytes() == data
            admin = reverse("admin:billing_billingrecord_change", args=[scenario.pk])
            assert page.goto(live_server.url + admin).status == 200
            assert number in page.locator("body").inner_text()
            assert page.locator('a[href*="delivery"]', has_text=number).count() == 1
        browser.close()
