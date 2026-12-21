"""Downloads from each staff invoice screen return the same issued PDF."""

import hashlib

import pytest
from django.urls import reverse

from tests.acceptance.w2_delivery.test_delivery import accepted, delivery as delivery

from tests.acceptance.w2_native.test_native_issuance import (
    browser_path,
    scenario as scenario,
)
from tests.admin_hub.test_hub_native import (
    application as application,
    billing_url,
    configured as configured,
    frozen,
    issue,
    plan as plan,
    record as record,
    staff as staff,
    staff_client as staff_client,
    url,
)


def authenticated_page(browser, live_server, client, width):
    context = browser.new_context(viewport={"width": width, "height": 900})
    context.add_cookies(
        [
            {
                "name": "sessionid",
                "value": client.cookies["sessionid"].value,
                "url": live_server.url,
            }
        ]
    )
    context.route(
        "**/*",
        lambda route: (
            route.continue_()
            if route.request.url.startswith(live_server.url + "/")
            else route.abort()
        ),
    )
    return context.new_page()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", (390, 1440))
def test_invoice_actions(
    live_server, configured, staff_client, application, record, width
):
    playwright = pytest.importorskip("playwright.sync_api")
    configured.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    with frozen():
        doc, _ = issue(staff_client, application, record)
    with frozen(), playwright.sync_playwright() as manager:
        browser = manager.chromium.launch(executable_path=browser_path())
        page = authenticated_page(browser, live_server, staff_client, width)
        for path in (
            billing_url(application),
            url("preview", application.pk, record.pk) + "?month=2026-05",
            url("delivery", application.pk, doc.pk),
            url("correction", application.pk, doc.pk),
        ):
            assert page.goto(live_server.url + path).status == 200
            page.add_style_tag(path="static/admin_hub/hub.css")
            assert page.evaluate("document.documentElement.scrollWidth") <= width, path
            if path == billing_url(application):
                for action in ("delivery", "correction"):
                    target = url(action, application.pk, doc.pk)
                    assert page.locator(
                        f'a.btn-secondary[href="{target}"]'
                    ).is_visible()
            link = page.locator("a.invoice-pdf.btn-primary")
            assert link.is_visible() and link.locator("svg").count() == 1
            assert doc.number_display in link.get_attribute("aria-label")
            assert link.evaluate("a => a.scrollWidth <= a.clientWidth")
            with page.expect_download(timeout=5000) as download:
                link.click()
            assert (
                hashlib.sha256(download.value.path().read_bytes()).hexdigest()
                == doc.sha256
            )
        browser.close()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", (390, 1440))
def test_parent_invoice_download(live_server, delivery, width, settings):
    playwright = pytest.importorskip("playwright.sync_api")
    _, _, doc, original, _, owner, other = delivery
    from apps.billing.models import NativePaymentReceipt, NativePaymentAllocation

    settings.NATIVE_INVOICE_TEST_PARENT_BALANCES_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    accepted(delivery)
    receipt = NativePaymentReceipt.objects.create(
        source="fixture:family",
        reference="fixture:private",
        value_date=doc.issue_date,
        amount=12,
        currency="EUR",
        actor=doc.issued_by,
    )
    NativePaymentAllocation.objects.create(
        receipt=receipt,
        document=doc,
        amount=12,
        actor=doc.issued_by,
    )
    portal = live_server.url + reverse("registrations:parent-portal")
    pdf = reverse("billing:native-parent-download", args=[doc.pk])
    with playwright.sync_playwright() as manager:
        browser = manager.chromium.launch(executable_path=browser_path())
        for client in (owner, other):
            page = authenticated_page(browser, live_server, client, width)
            assert page.goto(portal).status == 200
            assert page.reload().status == 200
            for path in (
                "style-guide/tokens.css",
                "static/css/parent_theme.css",
                "static/css/parent_pages.css",
            ):
                page.add_style_tag(path=path)
            link = page.locator(f'a[href="{pdf}"]')
            summary = page.locator(".fk-family-summary")
            assert "fixture:private" not in page.content()
            if client is other:
                assert summary.count() == 0
                assert link.count() == 0 and doc.number_display not in page.content()
                assert page.request.get(live_server.url + pdf).status in (403, 404)
                continue
            assert "38,00" in summary.inner_text().replace(".", ",")
            assert page.get_by_text("Daļēji apmaksāts", exact=True).is_visible()
            assert link.is_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            with page.expect_download(timeout=5000) as download:
                link.click()
            assert download.value.path().read_bytes() == original
        browser.close()
