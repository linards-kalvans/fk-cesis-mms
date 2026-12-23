"""Synthetic batch delivery through a real browser at phone and desktop widths."""

from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser

import pytest
from django.urls import reverse
from playwright.sync_api import sync_playwright

from tests.acceptance.w2_native.test_native_issuance import browser_path
from tests.billing.test_native_delivery import (
    PDF,
    consume_verification_code,
    make_document,
    scenario as scenario,
    staff as staff,
    staff_client as staff_client,
)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", (390, 1440))
@pytest.mark.parametrize("profile", ("synthetic", "dev-smtp", "local-smtp"))
def test_delivery_batch_browser(
    live_server, scenario, staff_client, settings, tmp_path, width, profile, monkeypatch
):
    from apps.billing.models import NativeInvoiceDeliveryAttempt

    local = profile == "local-smtp"
    smtp = profile != "synthetic"
    mail_dir = tmp_path / "mail"
    mail_dir.mkdir(mode=0o700)
    settings.W2_TEST_MAIL_DIRECTORY = "" if local else str(mail_dir)
    settings.W2_NATIVE_ONLY = width == 390
    settings.W2_OPERATIONS_READY = True
    settings.W2_DELIVERY_ENABLED = True
    outgoing = []
    if smtp:
        settings.W2_NATIVE_ONLY = True
        settings.LOCAL_BILLING_ENABLED = local
        settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = not local
        settings.NATIVE_INVOICE_SERIES = "FKC" if local else "TEST-DEV"
        settings.W2_DEV_SMTP_VERIFIED_FROM = None if local else datetime(2026, 1, 1, tzinfo=UTC)
        settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
        settings.EMAIL_USE_TLS = True
        settings.EMAIL_USE_SSL = False
        account = scenario.member.guardian.parent_account
        account.email = "guardian+test@example.org"
        account.save(update_fields=["email"])
        consume_verification_code(account.email)
        monkeypatch.setattr(
            "django.core.mail.backends.smtp.EmailBackend.send_messages",
            lambda self, messages: outgoing.extend(messages) or len(messages),
        )
    series = settings.NATIVE_INVOICE_SERIES
    first = make_document(scenario, month="2026-05", number=1, series=series)
    second = make_document(scenario, month="2026-06", number=2, series=series)
    if smtp:
        single = make_document(scenario, month="2026-08", number=3, series=series)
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
        if smtp:
            response = page.goto(
                live_server.url + reverse("billing:native-delivery", args=[single.pk])
            )
            assert response is not None and response.ok
            assert page.locator("input[name=smtp_preview]").input_value(timeout=5000)
            assert not outgoing
            page.get_by_role("button", name="Nosūtīt īstu e-pastu").click()
            page.locator('[data-delivery-status="accepted"]').wait_for(timeout=5000)
            page.reload()
            assert "SMTP serveris pieņēma" in page.content()
            assert len(outgoing) == 1
        page.goto(live_server.url + reverse("admin_hub:invoices"))
        page.get_by_role(
            "link", name="Rēķinu piegāde" if local else "Testa rēķinu piegāde", exact=True
        ).click()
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
        if smtp:
            assert page.get_by_role("button", name="Nosūtīt īstu e-pastu").is_visible()
            assert len(outgoing) == 1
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
    if smtp:
        assert not messages
        assert len(outgoing) == 3
        for item in outgoing:
            assert item.recipients() == ["guardian+test@example.org"]
            assert item.attachments[0].content == PDF
        return
    assert len(messages) == 2
    for path in messages:
        message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        attachments = list(message.iter_attachments())
        assert len(attachments) == 1
        assert attachments[0].get_content_type() == "application/pdf"
        assert attachments[0].get_payload(decode=True) == PDF
