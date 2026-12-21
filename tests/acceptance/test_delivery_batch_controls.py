"""Synthetic batch delivery through a real browser at phone and desktop widths."""

from email import policy
from email.parser import BytesParser

import pytest
from playwright.sync_api import sync_playwright
from django.urls import reverse

from tests.acceptance.w2_native.test_native_issuance import browser_path
from tests.billing.test_native_delivery import (
    PDF,
    make_document,
    scenario as scenario,
    staff as staff,
    staff_client as staff_client,
)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", (390, 1440))
def test_delivery_batch_browser(
    live_server, scenario, staff_client, settings, tmp_path, width
):
    from apps.billing.models import NativeInvoiceDeliveryAttempt

    mail_dir = tmp_path / "mail"
    mail_dir.mkdir(mode=0o700)
    settings.W2_TEST_MAIL_DIRECTORY = str(mail_dir)
    settings.W2_NATIVE_ONLY = width == 390
    settings.W2_OPERATIONS_READY = True
    settings.W2_DELIVERY_ENABLED = True
    first = make_document(scenario, month="2026-05", number=1)
    second = make_document(scenario, month="2026-06", number=2)
    with sync_playwright() as manager:
        browser = manager.chromium.launch(headless=True, executable_path=browser_path())
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.add_cookies(
            [
                {
                    "name": "sessionid",
                    "value": staff_client.cookies["sessionid"].value,
                    "url": live_server.url,
                }
            ]
        )
        page = context.new_page()
        page.goto(live_server.url + reverse("admin_hub:invoices"))
        page.get_by_role("link", name="Testa rēķinu piegāde").click()
        assert page.url.endswith(reverse("admin_hub:native-delivery-batch"))
        page.add_style_tag(path="static/admin_hub/hub.css")
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.get_by_role("link", name="Jāpārbauda").click()
        assert page.locator("input[name=documents]").count() == 0
        page.get_by_role("link", name="Bez piegādes mēģinājuma").click()
        page.locator("#delivery-batch-all").check()
        assert page.locator("input[name=documents]:checked").count() == 2
        page.locator("#delivery-batch-select button[type=submit]").click()
        assert page.locator("input[name=preview_token]").input_value()
        page.add_style_tag(path="static/admin_hub/hub.css")
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.locator("form:has(input[name=preview_token]) button[type=submit]").click()
        page.add_style_tag(path="static/admin_hub/hub.css")
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.reload()
        context.close()
        browser.close()
    assert (
        NativeInvoiceDeliveryAttempt.objects.filter(
            document__in=[first, second], status="accepted"
        ).count()
        == 2
    )
    messages = list(mail_dir.glob("*.eml"))
    assert len(messages) == 2
    for path in messages:
        message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        attachments = list(message.iter_attachments())
        assert len(attachments) == 1
        assert attachments[0].get_content_type() == "application/pdf"
        assert attachments[0].get_payload(decode=True) == PDF
