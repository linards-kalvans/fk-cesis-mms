"""Browser smoke test for the local billing staff pages."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from tests.acceptance.test_invoice_actions import authenticated_page
from tests.acceptance.w2_native.test_native_issuance import browser_path


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), ((390, 844), (1440, 900)))
def test_local_billing_staff_pages(live_server, client, settings, width, height):
    playwright = pytest.importorskip("playwright.sync_api")
    settings.LOCAL_BILLING_ENABLED = True
    settings.LOCAL_BILLING_IBAN = "LV80BANK0000000000000"
    settings.NATIVE_INVOICE_SERIES = "MMS-2027"
    settings.W2_NATIVE_ONLY = True
    settings.W2_OPERATIONS_READY = True
    settings.W2_ISSUANCE_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {
        "local:manual": "Manuāli reģistrēts maksājums",
        "local:bank": "Swedbank",
    }
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {
        "local:bank": settings.LOCAL_BILLING_IBAN
    }
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {"local:bank": "1a" * 32}
    client.force_login(get_user_model().objects.create_superuser(username="local-billing"))
    with playwright.sync_playwright() as manager:
        browser = manager.chromium.launch(headless=True, executable_path=browser_path())
        page = authenticated_page(browser, live_server, client, width)
        page.set_viewport_size({"width": width, "height": height})
        for route, heading, control in (
            ("native-batch-preview", "Rēķinu partija", "#batch-month"),
            ("native-reconciliation", "Bankas ieņēmumu saskaņošana", "#d5-reference"),
            ("native-register", "Finanšu reģistrs", None),
            ("native-statement-import", "Bankas izraksta imports", "#d7-statement"),
        ):
            response = page.goto(live_server.url + reverse(f"admin_hub:{route}"))
            assert response.status == 200
            assert heading.casefold() in page.locator("main h1").inner_text().casefold()
            assert "(TEST)" not in page.title()
            assert "TEST" not in page.locator("main").inner_text()
            assert not page.locator('[placeholder^="fixture:"]').count()
            if control:
                assert page.locator(control).is_visible()
        assert "FiDAViSta 1.01" in page.locator("main").inner_text()
        assert "camt.053" not in page.locator("main").inner_text()

        from django.utils import timezone

        from apps.billing.models import NativePaymentReceipt

        page.goto(live_server.url + reverse("admin_hub:native-reconciliation"))
        page.fill("#d5-reference", "LOCAL-REF-01")
        page.fill("#d5-amount", "17,00")
        page.fill("#d5-value-date", timezone.localdate().isoformat())
        page.click('[data-d5-form="record"] button[type="submit"]')
        page.wait_for_url("**?receipt=*")
        assert page.reload().status == 200
        today = timezone.localdate().isoformat()
        page.goto(live_server.url + reverse("admin_hub:native-register") + f"?start={today}&end={today}")
        with page.expect_download() as downloaded:
            page.get_by_text("Lejupielādēt CSV").click()
        csv_text = downloaded.value.path().read_text(encoding="utf-8-sig")
        assert "closing_balance" in csv_text and "17.00" in csv_text
        assert "LOCAL-REF-01" not in csv_text
    assert NativePaymentReceipt.objects.filter(source="local:manual").count() == 1
