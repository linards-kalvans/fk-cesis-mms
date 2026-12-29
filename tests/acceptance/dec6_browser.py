"""Optional live Chromium acceptance. Run pytest tests/acceptance/dec6_browser.py with Playwright available."""

from contextlib import contextmanager

import pytest
from django.test import Client
from django.urls import reverse

from apps.billing import native_reconciliation
from tests.acceptance.w2_native.test_native_issuance import browser_path
from tests.billing.test_native_reconciliation import (
    SOURCE,
    configured as configured,
    scenario as scenario,
    staff as staff,
)
from tests.billing.test_fidavista_statement_import import (
    context as context,
    statement,
    transaction,
)
from tests.billing.test_native_statement_import import make_document


@contextmanager
def chromium_session():
    from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]

    with sync_playwright() as manager:
        chromium = manager.chromium.launch(
            headless=True, executable_path=browser_path()
        )
        yield chromium
        chromium.close()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), ((1440, 900), (390, 844)))
def test_browser_search(live_server, configured, scenario, width, height):
    _, docs, actor = scenario
    client = Client()
    client.force_login(actor)
    receipt = native_reconciliation.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:browser-search",
        amount="150.00",
        currency="EUR",
        value_date="2026-05-12",
    )
    with chromium_session() as browser:
        context = browser.new_context(viewport={"width": width, "height": height})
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
        assert page.locator(".hub-nav .is-active").all_text_contents() == [
            "Saskaņošana"
        ]
        page.locator(f'a[href="?receipt={receipt.pk}#d5-invoice-search"]').click()
        assert f"receipt={receipt.pk}" in page.url
        page.locator("#d5-invoice-search").fill("Synthetic Child 1")
        page.get_by_role("status").filter(has_text="Atrasti rēķini: 1").wait_for()
        assert page.locator('[data-d5-invoice="%s"]' % docs[1].pk).is_hidden()
        row = page.locator('[data-d5-invoice="%s"]' % docs[0].pk)
        amount = row.locator("[name=amount]")
        box = row.locator("[name=document]")
        assert amount.is_enabled() and not box.is_checked()
        row.locator("[data-search-member]").click()
        assert box.is_checked()
        row.locator("label").click()
        assert not box.is_checked()
        for empty in ("", "0", "0,00"):
            amount.fill("25,00")
            assert box.is_checked()
            amount.fill(empty)
            assert not box.is_checked()
        form = page.locator("form[data-d5-form=allocate]")
        submit = form.locator("button[type=submit]")
        for invalid in ("abc", "-1", "1e2", "1,005", "100.01"):
            amount.fill(invalid)
            submit.click()
            assert not amount.evaluate("el => el.checkValidity()")
            assert page.locator("[data-allocation-error]").inner_text()
        amount.fill("25,00")
        assert box.is_checked()
        page.locator("#d5-invoice-search").fill("")
        other = page.locator('[data-d5-invoice="%s"] [name=amount]' % docs[1].pk)
        amount.fill("100")
        other.fill("51")
        submit.click()
        assert "Kopsumma" in page.locator("[data-allocation-error]").inner_text()
        amount.fill("25,00")
        other.fill("0")
        assert form.evaluate("form => new FormData(form).getAll('amount')") == ["25,00"]
        assert form.locator("input[name=remember]").count() == 0
        submit.click()
        assert f"receipt={receipt.pk}" in page.url
        assert page.locator('[data-d5-form="confirm_allocate"]').count() == 0
        assert "125.00" in page.locator("[data-d5-remainder]").inner_text()
        context.close()
    assert receipt.allocations.get().amount == 25


@pytest.mark.django_db(transaction=True)
def test_browser_bank(live_server, context, settings):
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    client = Client()
    client.force_login(context)
    document = make_document()
    number = document.number_display
    with chromium_session() as browser:
        for width, height in ((1440, 900), (390, 844)):
            raw = statement(
                transaction(str(width), "125.00").replace(
                    "TEST-W2-001",
                    f"{number} Treniņu maksa — {document.member_name} p.k. 010100-00000 (2026-05)",
                )
            )
            file = dict(name="synthetic.xml", mimeType="application/xml", buffer=raw)
            ctx = browser.new_context(viewport={"width": width, "height": height})
            ctx.add_cookies(
                [
                    {
                        "name": "sessionid",
                        "value": client.cookies["sessionid"].value,
                        "url": live_server.url,
                    }
                ]
            )
            page = ctx.new_page()
            page.set_default_timeout(5000)
            page.goto(live_server.url + reverse("admin_hub:native-statement-import"))
            assert page.locator(".hub-nav .is-active").all_text_contents() == [
                "Izraksts"
            ]
            page.locator("#d7-statement").set_input_files(file)
            page.get_by_role("button", name="Priekšskatīt").click()
            suggestion = page.locator(f'[data-d7-suggestion-document="{document.pk}"]')
            assert suggestion.inner_text() == number
            form = page.locator('form[data-d7-form="confirm"]')
            form.locator("[name=reviewed]").check()
            assert form.locator("[name=statement]").is_hidden()
            assert "synthetic.xml" in form.inner_text()
            form.locator("button").click()
            with page.expect_download() as download:
                page.locator("a", has_text="Lejupielādēt #").first.click()
            assert download.value.path().read_bytes() == raw
            page.goto(live_server.url + reverse("admin_hub:native-register"))
            assert page.locator(".hub-nav .is-active").all_text_contents() == [
                "Reģistrs"
            ]
            ctx.close()


@pytest.mark.django_db(transaction=True)
def test_browser_quarantine(live_server, context, settings):
    from tests.billing.test_dec6_retention import upload

    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES["fixture:manual"] = "Manual"
    client = Client()
    client.force_login(context)
    hub = live_server.url + reverse("admin_hub:native-statement-import")
    for width, action in [(1440, "record"), (390, "link")]:
        raw = statement(transaction(f"bad reference {width}", "7.00"))
        token = upload(client, raw).context["preview"].token
        assert upload(client, raw, token).status_code == 302
        with chromium_session() as browser:
            ctx = browser.new_context(viewport={"width": width, "height": 870})
            ctx.add_cookies(
                [
                    {
                        "name": "sessionid",
                        "value": client.cookies["sessionid"].value,
                        "url": live_server.url,
                    }
                ]
            )
            page = ctx.new_page()
            page.set_default_timeout(5000)
            page.goto(hub)
            assert page.locator(".hub-nav .nav-count").inner_text() == "1"
            page.get_by_role("link", name="Izskatīt", exact=True).click()
            page.select_option("#action", action)
            if action == "record":
                page.fill("[name=reference]", "fixture:browser-review")
            else:
                page.locator("[name=receipt]").select_option(index=1)
            page.fill("[name=reason]", "Verified synthetic payment")
            page.get_by_role("button", name="Priekšskatīt lēmumu").click()
            page.check("[name=verified]")
            page.get_by_role("button", name="Apstiprināt lēmumu").click()
            assert "7.00" in page.locator("[data-d5-remainder]").inner_text()
            page.goto(hub)
            assert not page.locator(".hub-nav .nav-count").count()
            page.get_by_role("link", name="Vēsture").click()
            page.get_by_role("link", name="Skatīt", exact=True).first.click()
            assert "Verified synthetic payment" in page.locator("main").inner_text()
            ctx.close()


@pytest.mark.django_db(transaction=True)
def test_browser_family_classification(live_server, configured, scenario):
    from apps.billing.receipt_classification import save_initial
    from apps.billing.receipt_matching import classify

    _, docs, actor = scenario
    client = Client()
    client.force_login(actor)
    for i in range(2):
        receipt = native_reconciliation.record_receipt(
            actor=actor,
            source=SOURCE,
            reference=f"fixture:family{i}",
            amount="22.00",
            currency="EUR",
            value_date="2026-05-12",
        )
        save_initial(receipt, actor, classify("D5 Synthetic Guardian", "Pārskaitījums"))
    with chromium_session() as browser:
        for width in (390, 1440):
            session = browser.new_context(viewport={"width": width, "height": 900})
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
            page.set_default_timeout(4000)
            page.goto(live_server.url + reverse("admin_hub:native-reconciliation"))
            page.locator('[href="?tab=unknown"]').click()
            assert page.locator("[name=selection]").count() == 2
            page.locator('a[href*="#d5-invoice-search"]').first.click()
            assert page.get_by_text("Iespējamā sakritība", exact=False).count() == 2
            assert not page.locator("[name=document]:checked").count()
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            page.go_back()
            for tab, action in (("unknown", "other"), ("other", "undo")):
                page.locator(f'[href="?tab={tab}"]').click()
                page.locator("#select-receipts").click()
                assert page.locator("[name=selection]:checked").count() == 2
                page.locator("#clear-receipts").click()
                assert page.locator("[name=selection]:checked").count() == 0
                page.locator("#select-receipts").click()
                assert page.evaluate("document.documentElement.scrollWidth") <= width
                page.locator(f'button[value="{action}"]').click()
                assert page.locator("[name=selection]").count() == 0
            session.close()


@pytest.mark.django_db(transaction=True)
def test_receipt_text_search(live_server, context):
    from apps.billing import native_statement_import as bank
    from tests.billing.test_fidavista_statement_import import SOURCE as account

    def payment(ref, payer, purpose):
        return (
            transaction(ref)
            .replace("TEST-W2-001", purpose)
            .replace(
                "</TrxSet>",
                f"<CPartySet><AccNo>LV00HABA0000001234567</AccNo><AccHolder><Name>{payer}</Name></AccHolder></CPartySet></TrxSet>",
            )
        )

    raw = statement(
        payment("10001", "Āris Bērziņš", "Treniņu maksa"),
        payment("10002", "Anna Liepa", "TEST-W2-002"),
    )
    preview = bank.preview_statement(actor=context, source=account, raw=raw)
    bank.confirm_statement(actor=context, token=preview.token, data=raw)
    client = Client()
    client.force_login(context)
    with chromium_session() as browser:
        for width in (390, 1440):
            session = browser.new_context(viewport={"width": width, "height": 900})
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
            page.set_default_timeout(4000)
            page.goto(live_server.url + reverse("admin_hub:native-reconciliation"))
            search = page.locator("#receipt-search")
            visible = page.locator(".receipt-line:visible")
            page.locator("#select-receipts").click()
            search.fill("BERZINS")
            assert visible.count() == 1 and "Āris" in visible.inner_text()
            assert page.locator("[name=selection]:checked").count() == 1
            search.fill("aris treninu")
            assert visible.count() == 1
            search.fill("w2-002")
            assert visible.count() == 1 and "Anna" in visible.inner_text()
            assert not page.locator("[name=selection]:checked").count()
            page.locator("#select-receipts").click()
            assert page.locator("[name=selection]:checked").count() == 1
            search.fill("HABA")
            assert visible.count() == 0
            assert not page.locator("[name=selection]:checked").count()
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            search.press("Escape")
            assert visible.count() == 2
            session.close()


@pytest.mark.django_db(transaction=True)
def test_paginated_search(live_server, context):
    from apps.billing import native_statement_import as bank
    from tests.billing.test_fidavista_statement_import import SOURCE as account
    from playwright.sync_api import expect

    raw = statement(
        *[
            transaction(str(71000 + i), str(i + 1))
            .replace("TEST-W2-001", "Maksājums sens" if not i else "Maksājums")
            .replace("2026-05-08", "2026-05-07" if not i else "2026-05-08")
            for i in range(55)
        ]
    )
    preview = bank.preview_statement(actor=context, source=account, raw=raw)
    bank.confirm_statement(actor=context, token=preview.token, data=raw)
    client = Client()
    client.force_login(context)
    with chromium_session() as browser:
        for width in (390, 1440):
            session = browser.new_context(viewport={"width": width, "height": 900})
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
            page.set_default_timeout(5000)
            url = live_server.url + reverse("admin_hub:native-reconciliation")
            page.goto(url)
            rows = page.locator(".receipt-line")
            expect(rows).to_have_count(50)
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            page.locator('[data-page="2"]').first.click()
            expect(rows).to_have_count(5)
            page.locator("#receipt-search").fill("maksajums")
            expect(rows).to_have_count(50)
            page.locator('[data-page="2"]').first.click()
            expect(rows).to_have_count(5)
            page.locator("#select-receipts").click()
            expect(page.locator("[name=selection]:checked")).to_have_count(5)
            page.locator("#receipt-search").fill("sens")
            expect(rows).to_have_count(1)
            assert "sens" in rows.inner_text() and "sens" not in page.url
            assert not page.locator("[name=selection]:checked").count()
            page.locator("#receipt-search").fill("")
            expect(rows).to_have_count(50)
            page.locator("[name=start]").fill("2026-05-08")
            page.locator("[name=sort]").select_option("amount_asc")
            page.locator("#receipt-dates [type=submit]").click()
            expect(page.locator("#receipt-count")).to_contain_text("54")
            page.locator('[data-page="2"]').first.click()
            expect(rows).to_have_count(4)
            assert "start=2026-05-08" in page.url and "sort=amount_asc" in page.url
            session.close()


@pytest.mark.django_db(transaction=True)
def test_register_period_picker(live_server, context, settings):
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    client = Client()
    client.force_login(context)
    url = live_server.url + reverse("admin_hub:native-register")
    with chromium_session() as browser:
        for width in (1440, 390):
            session = browser.new_context(viewport={"width": width, "height": 900})
            session.add_cookies([{
                "name": "sessionid",
                "value": client.cookies["sessionid"].value,
                "url": live_server.url,
            }])
            page = session.new_page()
            page.goto(url + "?as_of=2024-12-31T22:15:00Z")
            cutoff = page.locator("[name=as_of]").input_value()
            controls = page.locator(".register-periods")
            controls.get_by_text("Šomēnes").click()
            assert page.locator("[name=start]").input_value() == "2025-01-01"
            page.add_style_tag(path="static/admin_hub/hub.css")
            controls.locator("summary").press("Enter")
            assert controls.locator(".register-months a").count() == 12
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            controls.get_by_text("Februāris 2024").click()
            assert page.locator("[name=start]").input_value() == "2024-02-01"
            assert page.locator("[name=end]").input_value() == "2024-02-29"
            assert page.locator("[name=as_of]").input_value() == cutoff
            with page.expect_download() as download:
                page.get_by_text("Lejupielādēt CSV").click()
            assert "2024-02-01-2024-02-29" in download.value.suggested_filename
            assert b"closing_balance" in download.value.path().read_bytes()
            session.close()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("width", "height"), ((1440, 900), (390, 844)))
def test_browser_allocation_respects_legacy_reservation(
    live_server, configured, scenario, width, height,
):
    from datetime import timedelta
    from decimal import Decimal

    from apps.billing.models import NativePaymentAllocation
    from apps.billing.native_balances import riga_today

    _, (document, _other), actor = scenario
    today = riga_today()
    pending = native_reconciliation.record_receipt(
        actor=actor, source=SOURCE, reference="fixture:legacy-reservation", amount="60",
        currency="EUR", value_date=(today + timedelta(days=1)).isoformat(),
    )
    NativePaymentAllocation.objects.create(
        receipt=pending, document=document, amount=Decimal("60.00"),
    )
    receipt = native_reconciliation.record_receipt(
        actor=actor, source=SOURCE, reference="fixture:available-reservation", amount="50",
        currency="EUR", value_date=today.isoformat(),
    )
    client = Client()
    client.force_login(actor)
    detail = live_server.url + reverse("admin_hub:native-reconciliation")
    with chromium_session() as browser:
        context = browser.new_context(viewport={"width": width, "height": height})
        context.add_cookies([{
            "name": "sessionid", "value": client.cookies["sessionid"].value, "url": live_server.url,
        }])
        page = context.new_page()
        page.goto(f"{detail}?receipt={pending.pk}")
        assert "valutēšanas datumu" in page.locator("main").inner_text()
        assert page.locator("form[data-d5-form=allocate]").count() == 0
        page.goto(f"{detail}?receipt={receipt.pk}")
        row = page.locator(f'[data-d5-invoice="{document.pk}"]')
        assert "Rezervēti" in row.inner_text()
        amount = row.locator("[name=amount]")
        amount.fill("40.01")
        assert "pārsniedz rēķina atlikumu" in amount.evaluate("input => input.validationMessage")
        amount.fill("40.00")
        assert amount.evaluate("input => input.checkValidity()")
        page.locator("form[data-d5-form=allocate] button[type=submit]").click()
        assert "10.00" in page.locator("[data-d5-remainder]").inner_text()
        page.reload()
        assert "10.00" in page.locator("[data-d5-remainder]").inner_text()
        assert "Rezervēti" in row.inner_text()
        context.close()
    assert receipt.allocations.get().amount == Decimal("40.00")
