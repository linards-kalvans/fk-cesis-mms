"""Staff can preview, confirm and revisit local discounts at phone and desktop widths."""

from decimal import Decimal

import pytest
from django.test import Client
from django.urls import reverse

from apps.billing.models import LocalDiscount
from tests.acceptance.test_invoice_actions import authenticated_page
from tests.acceptance.w2_native.test_native_issuance import browser_path
from tests.billing.test_local_discounts import (
    JUNE,
    MAY,
    NOW,
    REASON,
    discount_staff as discount_staff,
    imported as imported,
)
from tests.billing.test_local_corrections import local_profile as local_profile
from tests.billing.test_native_issuance import (
    frozen,
    native_settings as native_settings,
    scenario as scenario,
)

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("width", (390, 1440))
def test_bulk_discount_preview_confirm_and_reload(
    live_server, discount_staff, scenario, imported, local_profile, width
):
    playwright = pytest.importorskip("playwright.sync_api")
    client = Client()
    client.force_login(discount_staff)
    with frozen(NOW), playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=browser_path())
        page = authenticated_page(browser, live_server, client, width)
        url = live_server.url + reverse("admin_hub:local-discounts")
        queue = live_server.url + reverse("admin_hub:queue")
        assert page.goto(queue).status == 200
        page.get_by_role("link", name="Atlaides", exact=True).first.click()
        assert page.url == url
        search = page.get_by_label("Meklēt pēc vārda, grupas vai plāna")
        first = page.locator(f'[name="record_ids"][value="{scenario.pk}"]')
        second = page.locator(f'[name="record_ids"][value="{imported.pk}"]')
        search.fill(scenario.member.full_name)
        first.check()
        assert not second.is_visible()
        search.fill(imported.member.full_name)
        assert not first.is_visible()
        second.check()
        search.clear()
        assert first.is_checked() and second.is_checked()
        page.locator('[name="start"]').fill(MAY)
        page.locator('[name="end"]').fill(JUNE)
        assert page.locator('[name="kind"]').count() == 0
        page.get_by_label("Atlaide mēnesī (%)").fill("50")
        page.locator('[name="reason"]').fill(REASON)
        page.locator('form:has([name="value"]) button[type="submit"]').click()
        confirm = page.locator('form:has([name="token"]) button[type="submit"]')
        assert confirm.is_visible()
        assert "50%" in page.locator("section").first.inner_text()
        assert page.get_by_text(imported.member.full_name, exact=True).first.is_visible()
        assert page.get_by_text("Vēl nav saglabātu atlaižu.", exact=True).is_visible()
        confirm.click()
        page.get_by_text("Atlaides saglabātas.", exact=True).wait_for()
        assert page.reload().status == 200
        assert page.get_by_text(REASON, exact=True).count() == 4
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        browser.close()

    rows = LocalDiscount.objects.all()
    assert rows.count() == 4
    assert {row.billing_record_id for row in rows} == {scenario.pk, imported.pk}
    assert all(row.amount * 2 == row.original_amount and row.value == Decimal("50") for row in rows)
