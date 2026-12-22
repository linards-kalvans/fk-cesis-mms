"""Chromium smoke coverage for the reconciliation review controls."""

import pytest
from django.test import Client
from django.urls import reverse

from tests.acceptance.dec6_browser import chromium_session
from apps.billing import receipt_classification
from apps.billing.models import NativePaymentReceipt
from tests.billing.test_native_reconciliation import SOURCE
from tests.billing.test_native_reconciliation import (
    configured as configured,
    scenario as scenario,
    staff as staff,
)


def _offline_context(browser, live_server, width, height):
    context = browser.new_context(viewport={"width": width, "height": height})
    context.route(
        "**/*",
        lambda route: (
            route.continue_()
            if route.request.url.startswith(live_server.url + "/")
            else route.abort()
        ),
    )
    return context


@pytest.mark.django_db(transaction=True)
def test_review_navigation_and_refresh(live_server, configured, scenario):
    _, docs, actor = scenario
    receipt = NativePaymentReceipt.objects.create(
        source=SOURCE,
        reference="fixture:browser-review",
        amount=125,
        value_date="2026-05-01",
    )
    receipt_classification.save_initial(
        receipt,
        actor,
        dict(kind="invoice", reason="Precīza atsauce", document=docs[0].pk, members=[]),
    )
    client = Client()
    client.force_login(actor)
    with chromium_session() as browser:
        for width, height in ((1440, 900), (390, 844)):
            context = _offline_context(browser, live_server, width, height)
            context.add_cookies(
                [
                    {
                        "name": "sessionid",
                        "value": client.cookies["sessionid"].value,
                        "url": live_server.url,
                    }
                ]
            )
            page = context.new_page()
            page.goto(live_server.url + reverse("admin_hub:native-reconciliation"))
            page.get_by_role("link", name="Jāpārbauda").click()
            assert "tab=review" in page.url
            page.get_by_role("button", name="Atjaunot izvērtējumu").click()
            assert "tab=review" in page.url
            assert page.locator("#receipt-results").is_visible()
            page.goto(
                live_server.url
                + reverse("admin_hub:native-reconciliation")
                + f"?receipt={receipt.pk}"
            )
            if width == 1440:
                page.get_by_role("button", name="Atzīmēt avansu").click()
                page.goto(
                    live_server.url
                    + reverse("admin_hub:native-reconciliation")
                    + f"?receipt={receipt.pk}"
                )
            assert page.get_by_text("Lēmums saglabāts: avanss").is_visible()
            context.close()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", (390, 1440))
def test_review_search_and_payer_consent(
    live_server, scenario, settings, monkeypatch, width
):
    from playwright.sync_api import expect
    from apps.billing import native_statement_import as bank
    from apps.billing.models import NativePayerLink
    from tests.billing.test_fidavista_statement_import import (
        SOURCE as account,
        ACCOUNT,
        statement,
        transaction,
    )

    _, docs, actor = scenario
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {account: "Synthetic"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {account: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {account: "ab" * 32}
    settings.W2_PAYER_KEY = "synthetic-key-for-test-only-00000000"
    # Exercise multiple review pages with a small bank statement.
    # dec6_browser.test_paginated_search covers the default page size.
    monkeypatch.setattr("apps.admin_hub.receipt_list.PAGE_SIZE", 3)
    raw = statement(
        *[
            transaction(str(72000 + i), "125.00")
            .replace("TEST-W2-001", "TEST-W2-0001")
            .replace(
                "</TrxSet>",
                f"<CPartySet><AccNo>GB82WEST12345698765432</AccNo><AccHolder><Name>Testa Persona Z{i:03}</Name></AccHolder></CPartySet></TrxSet>",
            )
            for i in range(5)
        ]
    )
    preview = bank.preview_statement(actor=actor, source=account, raw=raw)
    bank.confirm_statement(actor=actor, token=preview.token, data=raw, reviewed=True)
    receipt = NativePaymentReceipt.objects.order_by("pk").first()
    client = Client()
    client.force_login(actor)
    url = live_server.url + reverse("admin_hub:native-reconciliation")
    with chromium_session() as browser:
        session = _offline_context(browser, live_server, width, 900)
        session.add_cookies(
            [
                {
                    "name": "sessionid",
                    "value": client.cookies["sessionid"].value,
                    "url": live_server.url,
                }
            ]
        )
        page = session.new_page()
        page.goto(url + "?tab=review")
        rows = page.locator(".receipt-line")
        expect(rows).to_have_count(3)
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.locator('[data-page="2"]').first.click()
        expect(rows).to_have_count(2)
        page.locator("#receipt-search").fill("Persona Z000")
        expect(rows).to_have_count(1)
        assert "Persona" not in page.url
        # The dynamically replaced row must stay compact and support
        # keyboard disclosure without changing selection or navigation.
        summary = rows.locator(".receipt-insight summary")
        expect(summary).to_contain_text("Jāpārbauda")
        body = rows.locator(".insight-body")
        expect(body).to_be_hidden()
        summary.focus()
        page.keyboard.press("Enter")
        expect(body).to_be_visible()
        expect(body).to_contain_text("TEST-W2-0002")
        assert body.evaluate(
            "el => el.clientWidth >= 200 && el.scrollWidth <= el.clientWidth"
        )
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.keyboard.press("Space")
        expect(body).to_be_hidden()
        rows.locator("a").first.click()
        page.wait_for_load_state("load")
        form = page.locator('form[data-d5-form="allocate"]')
        remember = form.locator('input[name="remember"]')
        expect(remember).not_to_be_checked()
        form.locator(f'[data-d5-invoice="{docs[0].pk}"] input[name="amount"]').fill(
            "10"
        )
        expect(form.locator("input[name=document]").first).to_be_checked()
        expect(form.locator("[data-payer-selection]")).to_contain_text("Synthetic Child 1")
        remember.check()
        other = form.locator(f'[data-d5-invoice="{docs[1].pk}"] input[name="amount"]')
        other.fill("12")
        expect(remember).not_to_be_checked()
        names = form.locator("[data-payer-selection]")
        expect(names).to_contain_text("Synthetic Child 1")
        expect(names).to_contain_text("Synthetic Child 2")
        other.fill("")
        expect(names).not_to_contain_text("Synthetic Child 2")
        remember.check()
        form.get_by_role("button", name="Apstiprināt sadalījumu").click()
        expect(page.locator('[data-d5-history="allocation"]')).to_contain_text("10.00")
        assert page.url == url + f"?receipt={receipt.pk}"
        expect(
            page.locator("form:has(input[name=intent][value=payer_remember])")
        ).to_have_count(0)
        page.goto(url)
        summary = page.locator("summary").filter(has_text="Saglabātie maksātāji")
        revoke = page.locator('form:has(input[value="payer_revoke"]) button')
        expect(revoke).to_have_count(1)
        expect(revoke).to_be_hidden()
        summary.click()
        expect(revoke).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        summary.press("Space")
        expect(revoke).to_be_hidden()
        summary.press("Enter")
        expect(revoke).to_be_visible()
        page.reload()
        expect(revoke).to_be_hidden()
        summary.click()
        revoke.click()
        expect(summary).to_have_count(0, timeout=15000)
        session.close()
    assert receipt.allocations.get().document_id == docs[0].pk
    assert (
        NativePayerLink.objects.get(receipt=receipt).member_id
        == docs[0].billing_record.member_id
    )
    assert NativePayerLink.objects.get().digest == ""


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "remember"), ((390, True), (1440, False)))
def test_quick_allocation_and_payer_consent(
    live_server, scenario, settings, width, remember
):
    from django.utils import timezone
    from playwright.sync_api import expect

    from apps.billing import native_corrections
    from apps.billing import native_statement_import as bank
    from apps.billing.models import NativePayerLink
    from tests.billing.test_fidavista_statement_import import (
        SOURCE as account,
        ACCOUNT,
        statement,
        transaction,
    )

    _, (document, *others), actor = scenario
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {account: "Synthetic"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {account: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {account: "ab" * 32}
    settings.W2_PAYER_KEY = "synthetic-key-for-test-only-00000000"
    raw = statement(
        transaction("72080", "30.00")
        .replace("2026-05-08", timezone.localdate().isoformat())
        .replace("TEST-W2-001", document.number_display)
        .replace(
            "</TrxSet>",
            "<CPartySet><AccNo>GB82WEST12345698765432</AccNo>"
            "<AccHolder><Name>Testa maksātājs</Name></AccHolder></CPartySet></TrxSet>",
        )
    )
    preview = bank.preview_statement(actor=actor, source=account, raw=raw)
    bank.confirm_statement(actor=actor, token=preview.token, data=raw)
    receipt = NativePaymentReceipt.objects.get()
    client = Client()
    client.force_login(actor)
    url = live_server.url + reverse("admin_hub:native-reconciliation")
    with chromium_session() as browser:
        session = _offline_context(browser, live_server, width, 900)
        session.add_cookies(
            [
                {
                    "name": "sessionid",
                    "value": client.cookies["sessionid"].value,
                    "url": live_server.url,
                }
            ]
        )
        page = session.new_page()
        page.goto(url)
        form = page.locator('form[data-d5-form="quick_allocate"]')
        expect(form).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        expect(form.locator('button[name="remember"][value="1"]')).to_be_visible()
        expect(form.locator('button[type="submit"]:not([value="1"])')).to_be_visible()
        submit = (
            form.locator('button[name="remember"][value="1"]')
            if remember
            else form.locator('button[type="submit"]:not([value="1"])')
        )
        submit.click()
        expect(page.locator('[data-d5-history="allocation"]')).to_contain_text("30.00")
        assert page.url == url + f"?receipt={receipt.pk}"
        expect(page.locator('form[data-d5-form="confirm_allocate"]')).to_have_count(0)
        session.close()
    assert receipt.allocations.get().document_id == document.pk
    assert native_corrections.outstanding(document) == 70
    links = NativePayerLink.objects.filter(receipt=receipt)
    if remember:
        assert links.get().member_id == document.billing_record.member_id
    else:
        assert not links.exists()
