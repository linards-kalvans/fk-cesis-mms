"""Real staff selection and PDF retrieval on small and large screens."""

import hashlib

import pytest

from tests.acceptance.w2_native.test_native_issuance import browser_path
from tests.admin_hub.test_hub_native_batch import (
    MONTH,
    configured as configured,
    documents,
    frozen,
    plan as plan,
    preview_url,
    records as records,
    staff_client as staff_client,
)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", (390, 1440))
def test_batch_controls(live_server, staff_client, records, width):
    playwright = pytest.importorskip(
        "playwright.sync_api", reason="Optional Python Playwright browser checks"
    )
    with frozen(), playwright.sync_playwright() as manager:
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
        url = live_server.url + preview_url()
        page.goto(url)
        page.add_style_tag(path="static/admin_hub/hub.css")
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.locator("select#batch-month").select_option(MONTH)
        all_box = page.locator("#batch-all")
        checked = page.locator("input[name=records]:checked")
        assert checked.count() == 0
        # A large checkbox selection must stay in the body as a single field.
        assert all_box.evaluate("""el => {
            const extra = document.createElement('div');
            for (let i=10000; i<11001; ++i) {
                const input = document.createElement('input');
                input.type = 'checkbox';
                input.name = 'records';
                input.value = i;
                input.checked = true;
                extra.append(input);
            }
            el.form.append(extra);
            const data = new FormData(el.form);
            extra.remove();
            return el.form.method === 'post' && !data.has('records') &&
                data.get('selection').split(',').length === 1001;
        }""")
        all_box.check()
        assert checked.count() == 3
        assert not page.locator("input[name=records]:disabled").is_checked()
        page.locator(f"#record-{records[2].pk}").uncheck()
        assert all_box.evaluate("el => el.indeterminate")
        all_box.click()
        all_box.uncheck()
        assert checked.count() == 0
        all_box.check()
        page.get_by_text("Priekšskatīt izvēli").click()
        assert page.url == url
        page.add_style_tag(path="static/admin_hub/hub.css")
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.get_by_role(
            "button", name="Apstiprināt un izsniegt 3 TEST rēķinus"
        ).click()
        for attempt in range(2):
            if attempt:
                page.goto(url)
                page.locator("select#batch-month").select_option(MONTH)
                page.locator("#batch-all").check()
                page.get_by_text("Priekšskatīt izvēli").click()
                assert page.get_by_text("Nav jaunu izsniedzamu rēķinu.").is_visible()
            page.add_style_tag(path="static/admin_hub/hub.css")
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            links = page.locator("a.invoice-pdf.btn-primary")
            assert links.count() == 3
            with page.expect_download() as download:
                links.first.click()
            pdf = download.value.path().read_bytes()
            assert pdf.startswith(b"%PDF-")
            if not attempt:
                original = pdf
            assert original == pdf
        context.close()
        browser.close()
    assert documents().count() == 3
    assert documents().filter(sha256=hashlib.sha256(pdf).hexdigest()).exists()
