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
@pytest.mark.parametrize(("end_month", "count"), [("", 3), ("2027-02", 6)])
def test_batch_controls(live_server, staff_client, records, width, end_month, count, monkeypatch):
    # Exercise monthly continuation on both screens and catch-up on the phone.
    first_count = 2 if not end_month else 3 if width == 390 else count
    split = first_count < count
    if split:
        monkeypatch.setattr("apps.billing.native_batch.BATCH_PDF_LIMIT", first_count)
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
        page.locator("#batch-through-month").select_option(end_month)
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
            "button", name=f"Apstiprināt un izsniegt {first_count} TEST rēķinus"
        ).click()
        if split:
            page.add_style_tag(path="static/admin_hub/hub.css")
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            assert page.locator("a.invoice-pdf.btn-primary").count() == first_count
            page.get_by_role("button", name="Apstiprināt nākamo daļu (2 no 2)").click()
        for attempt in range(2):
            if attempt:
                page.goto(url)
                page.locator("select#batch-month").select_option(MONTH)
                page.locator("#batch-through-month").select_option(end_month)
                page.locator("#batch-all").check()
                page.get_by_text("Priekšskatīt izvēli").click()
                assert page.get_by_text("Nav jaunu izsniedzamu rēķinu.").is_visible()
            page.add_style_tag(path="static/admin_hub/hub.css")
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            links = page.locator("a.invoice-pdf.btn-primary")
            partial = split and not attempt
            assert links.count() == (count - first_count if partial else count)
            if end_month:
                months = [end_month] * 3 if partial else [MONTH] * 3 + [end_month] * 3
                assert page.locator('td[data-label="Mēnesis"]').all_text_contents() == months
            with page.expect_download() as download:
                links.last.click()
            pdf = download.value.path().read_bytes()
            assert pdf.startswith(b"%PDF-")
            if not attempt:
                original = pdf
            assert original == pdf
        context.close()
        browser.close()
    assert documents().count() == count
    assert documents().filter(sha256=hashlib.sha256(pdf).hexdigest()).exists()
