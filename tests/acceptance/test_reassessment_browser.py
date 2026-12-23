"""Reopen the Latvian reconciliation Hub after an invoice is issued."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import re

import pytest
from django.db import connections
from django.urls import reverse

from apps.billing import native_corrections, native_statement_import as bank
from apps.billing.models import (
    NativePayerLink,
    NativePaymentReceipt,
    NativeReceiptReview,
)
from tests.acceptance.dec6_browser import chromium_session
from tests.admin_hub.test_hub_native import (
    application as application,
    configured as configured,
    frozen,
    issue,
    plan as plan,
    record as record,
    staff as staff,
    staff_client as staff_client,
)
from tests.billing.test_fidavista_statement_import import (
    ACCOUNT,
    SOURCE,
    statement,
    transaction,
)
from tests.billing.test_native_statement_import import grant


def _authenticated_page(browser, live_server, client, width):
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
    page = context.new_page()
    # Serve the current local stylesheet even without collected static files.
    page.route(
        "**/static/admin_hub/hub.css",
        lambda route: route.fulfill(path="static/admin_hub/hub.css"),
    )
    return page


def _database_call(callback):
    # Playwright's synchronous API runs an asyncio loop in its own greenlet.
    # Run synchronous Django requests and ORM checks on a separate connection.
    def run():
        try:
            return callback()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(run).result()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", (390, 1440))
@pytest.mark.parametrize("action", ("advance", "allocate"))
def test_ordinary_reconciliation_reload_after_issuance(
    live_server, configured, staff, staff_client, application, record, width, action,
    monkeypatch,
):
    expect = pytest.importorskip("playwright.sync_api").expect
    configured.W2_EXCESS_MIN = Decimal("10")
    configured.W2_EXCESS_RATIO = Decimal("0.25")
    configured.W2_REVIEW_DAYS = 14
    configured.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    configured.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {SOURCE: "Synthetic"}
    configured.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    configured.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: ACCOUNT}
    configured.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {SOURCE: "ab" * 32}
    # Keep the target beyond page one with only three newer receipts.
    page_size = 3
    monkeypatch.setattr("apps.admin_hub.receipt_list.PAGE_SIZE", page_size)
    record.base_amount = record.final_amount = Decimal("1000")
    record.save(update_fields=["base_amount", "final_amount"])
    future_number = "TEST-W2-0001"
    raw = statement(
        transaction(amount="125.00")
        .replace("TEST-W2-001", future_number)
        .replace(
            "</TrxSet>",
            "<CPartySet><AccHolder><Name>Sintētisks Maksātājs</Name>"
            "</AccHolder></CPartySet></TrxSet>",
        )
    )
    _, restricted = grant("browser_recorder", "record_native_payment_receipt")
    list_url = live_server.url + reverse("admin_hub:native-reconciliation")
    with frozen():
        preview = bank.preview_statement(actor=staff, source=SOURCE, raw=raw)
        bank.confirm_statement(actor=staff, token=preview.token, data=raw)
        receipt = NativePaymentReceipt.objects.get()
        stored = list(receipt.classifications.values())
        assert len(stored) == 1 and stored[0]["document_id"] is None
        NativePaymentReceipt.objects.bulk_create(
            [
                NativePaymentReceipt(
                    source=SOURCE,
                    reference=f"fixture:reassessment-browser:{i}",
                    amount=1,
                    value_date="2026-05-09",
                )
                for i in range(page_size)
            ]
        )
        detail = f"?receipt={receipt.pk}"
        with chromium_session() as browser:
            page = _authenticated_page(browser, live_server, staff_client, width)
            assert page.goto(list_url).status == 200
            expect(page.locator(".hub-nav .is-active")).to_have_text("Saskaņošana")
            rows = page.locator(".receipt-line")
            expect(rows).to_have_count(page_size)
            expect(rows.locator(f'a[href="{detail}"]')).to_have_count(0)
            review_tab = page.get_by_role("link", name=re.compile(r"^Jāpārbauda"))
            expect(review_tab).to_have_text("Jāpārbauda (0)")

            document, _ = _database_call(
                lambda: issue(staff_client, application, record)
            )
            assert document.number_display == future_number

            def outstanding():
                return native_corrections.outstanding(document)

            assert _database_call(outstanding) == Decimal("100.00")
            assert page.reload().status == 200
            expect(review_tab).to_have_text("Jāpārbauda (1)")
            page.locator("#receipt-search").fill(future_number)
            expect(rows).to_have_count(1)
            expect(rows.locator(".insight-number")).to_have_text(future_number)
            assert future_number not in page.url
            expect(rows.get_by_role("checkbox")).to_be_enabled()
            rows.get_by_role("checkbox").check()
            expect(page.locator("#selection-count")).to_have_text("Atlasīti: 1")

            review_tab.click()
            expect(rows).to_have_count(1)
            expect(rows.locator(".receipt-insight summary")).to_contain_text(
                "Iespējamais pārpalikums"
            )
            if action == "allocate":
                rows.locator(".receipt-insight summary").click()
                confirm = rows.get_by_role(
                    "button", name=re.compile(r"Apstiprināt sadalījumu.*100[.,]00 €")
                )
                expect(confirm).to_be_visible()
                expect(rows).to_contain_text(
                    re.compile(r"Nesadalīti paliks 25[.,]00 €")
                )
                assert page.evaluate("document.documentElement.scrollWidth") <= width
                assert _database_call(outstanding) == 100
                confirm.click()
                page.wait_for_url(list_url + detail)
                page.reload()
                expect(page.locator('[data-d5-history="allocation"]')).to_contain_text(
                    "100.00"
                )
                assert _database_call(outstanding) == 0
                assert _database_call(lambda: receipt.allocations.get().amount) == 100
                assert not _database_call(NativePayerLink.objects.exists)
                assert not _database_call(NativeReceiptReview.objects.exists)
                page.context.close()
                return
            rows.locator(f'a[href="{detail}"]').click()
            expect(page.locator(".receipt-insight .insight-number")).to_have_text(
                future_number
            )
            applicable = page.get_by_text("Var sadalīt", exact=True).locator(
                "xpath=following-sibling::dd[1]"
            )
            excess = page.get_by_text("Iespējamais pārpalikums", exact=True).locator(
                "xpath=following-sibling::dd[1]"
            )
            expect(applicable).to_have_text(re.compile(r"100[.,]00\s*€"))
            expect(excess).to_have_text(re.compile(r"25[.,]00\s*€"))
            assert page.evaluate("document.documentElement.scrollWidth") <= width

            def assert_unchanged_ledger():
                assert list(receipt.classifications.values()) == stored
                assert not receipt.allocations.exists()
                assert not NativePayerLink.objects.exists()
                assert outstanding() == Decimal("100.00")

            _database_call(assert_unchanged_ledger)
            assert not _database_call(NativeReceiptReview.objects.exists)

            form = page.locator('form:has(input[name="intent"][value="review_decide"])')
            confirmation = form.evaluate(
                "form => Object.fromEntries(new FormData(form))"
            )
            confirmation["action"] = "advance"
            other_page = _authenticated_page(browser, live_server, restricted, width)
            assert (
                other_page.goto(live_server.url + reverse("admin:index")).status == 200
            )
            confirmation_denied = {
                **confirmation,
                "csrfmiddlewaretoken": other_page.locator(
                    '#logout-form [name="csrfmiddlewaretoken"]'
                ).input_value(),
            }
            assert other_page.goto(list_url + detail).status == 200
            expect(other_page.get_by_text("Sintētisks Maksātājs")).to_have_count(0)
            expect(
                other_page.get_by_role("button", name="Atzīmēt avansu")
            ).to_have_count(0)
            assert (
                other_page.request.post(list_url, form=confirmation_denied).status
                == 409
            )
            assert not _database_call(NativeReceiptReview.objects.exists)
            other_page.context.close()

            page.get_by_role("button", name="Atzīmēt avansu").click()
            expect(review_tab).to_have_text("Jāpārbauda (0)")
            assert page.request.post(list_url, form=confirmation).status == 409
            page.goto(list_url + detail)
            expect(page.get_by_text("Lēmums saglabāts: avanss")).to_be_visible()
            assert (
                _database_call(
                    lambda: NativeReceiptReview.objects.get(receipt=receipt).actor_id
                )
                == staff.pk
            )
            page.context.close()

        assert_unchanged_ledger()
