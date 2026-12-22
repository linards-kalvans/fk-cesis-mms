"""Browser smoke test for the local billing staff pages."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from apps.billing.models import NativePaymentReceipt
from tests.billing.test_fidavista_statement_import import statement, transaction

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
    today = timezone.localdate().isoformat()
    raw = statement(
        transaction(amount="40.00").replace("2026-05-08", today),
        account=settings.LOCAL_BILLING_IBAN,
    )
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

        page.set_input_files("#d7-statement", {
            "name": "wrong-account.xml", "mimeType": "application/xml",
            "buffer": statement(transaction()),
        })
        for code, warning in [(422, "Izraksta konts neatbilst"), (413, "fails ir pārāk liels")]:
            if code == 413:
                page.set_input_files("#d7-statement", {
                    "name": "large.xml", "mimeType": "application/xml", "buffer": b"x" * 1048576,
                })
            with page.expect_response(page.url) as upload:
                page.click('[data-d7-form="preview"] button[type="submit"]')
            assert upload.value.status == code
            playwright.expect(page.locator('[data-d7-form="preview"] [role=status]')).to_contain_text(warning)
            assert "1200000000000001" not in page.content()
            assert page.locator("#d7-statement").is_visible()

        page.set_input_files("#d7-statement", {
            "name": "synthetic.xml", "mimeType": "application/xml", "buffer": raw,
        })
        page.click('[data-d7-form="preview"] button[type="submit"]')
        page.click('[data-d7-form="confirm"] button[type="submit"]')
        with page.expect_download() as original:
            page.locator("a", has_text="Lejupielādēt #").first.click()
        assert original.value.path().read_bytes() == raw

        register = live_server.url + reverse("admin_hub:native-register")
        assert page.goto(register + "?start=invalid").status == 400
        assert "sākuma datumu" in page.get_by_role("alert").inner_text()
        page.get_by_text("Atgriezties reģistrā").click()
        assert page.locator("main h1").is_visible()

        page.goto(live_server.url + reverse("admin_hub:native-reconciliation"))
        page.fill("#d5-reference", "QA-MANUAL-01")
        page.fill("#d5-amount", "40,00")
        page.fill("#d5-value-date", today)
        with page.expect_navigation() as navigation:
            page.click('[data-d5-form="record"] button[type="submit"]')
        refused = navigation.value
        assert refused.status == 409
        assert page.evaluate("document.characterSet") == "UTF-8"
        assert "no-store" in refused.headers["cache-control"]
        alert = page.locator("main [role=alert]")
        assert "Šajā datumā bankas izrakstā" in alert.inner_text()
        assert alert.evaluate("el => el.getBoundingClientRect().top >= 0 && el.getBoundingClientRect().bottom <= innerHeight")
        assert page.locator("#d5-reference").input_value() == "QA-MANUAL-01"
        assert page.locator("#d5-amount").input_value() == "40,00"
        assert page.locator("#d5-value-date").input_value() == today
        assert not page.locator('[name="distinct_from_bank"]').is_checked()
        assert page.locator("main h1").is_visible()
        # Correct the inputs and submit a genuinely distinct payment.
        page.fill("#d5-reference", "LOCAL-REF-01")
        page.fill("#d5-amount", "17,00")
        page.fill("#d5-value-date", timezone.localdate().isoformat())
        page.click('[data-d5-form="record"] button[type="submit"]')
        page.wait_for_url("**?receipt=*")
        assert page.reload().status == 200
        page.goto(register + f"?start={today}&end={today}")
        with page.expect_download() as downloaded:
            page.get_by_text("Lejupielādēt CSV").click()
        csv_text = downloaded.value.path().read_text(encoding="utf-8-sig")
        assert "closing_balance" in csv_text and "17.00" in csv_text
        assert "LOCAL-REF-01" not in csv_text
    assert NativePaymentReceipt.objects.count() == 2
    assert NativePaymentReceipt.objects.filter(source="local:manual").count() == 1
