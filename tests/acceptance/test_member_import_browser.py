"""Staff CSV import runs in the Chromium-enabled acceptance lane."""

from decimal import Decimal

import pytest
from django.urls import reverse

from apps.billing.models import MembershipPlan
from apps.members.models import Member
from tests.acceptance.w2_native.test_native_issuance import browser_path
from tests.admin_hub.test_member_import import CSV, import_client as import_client


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", [1440, 390])
def test_browser_can_download_csv_preview_and_confirm(width, live_server, import_client, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")

    executable = browser_path()
    plan = MembershipPlan.objects.create(
        name="Standarta",
        is_active=True,
        season="2026/2027",
        annual_amount=Decimal("360.00"),
        installment_count=8,
        first_installment_month=9,
    )
    template_url = reverse("admin_hub:member-import-template")
    upload = tmp_path / "synthetic.csv"
    upload.write_bytes(CSV)
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=executable)
        page = browser.new_page(viewport={"width": width, "height": 900}, accept_downloads=True)
        page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
        page.route("https://fonts.gstatic.com/**", lambda route: route.abort())
        page.context.add_cookies(
            [{
                "name": "sessionid",
                "value": import_client.cookies["sessionid"].value,
                "url": live_server.url,
            }]
        )
        page.goto(live_server.url + reverse("admin_hub:queue"))
        page.get_by_role("link", name="Dalībnieku imports").click()
        with page.expect_download() as downloaded:
            page.locator(f'a[href="{template_url}"]').click()
        assert downloaded.value.path().read_bytes().decode("utf-8-sig").strip().split(";") == [
            "member_name", "member_personal_id", "guardian_name", "guardian_email",
            "guardian_phone", "training_group",
        ]
        page.get_by_label("CSV fails").set_input_files(upload)
        page.get_by_label("Maksājumu plāns").select_option(str(plan.pk))
        page.get_by_label("Pirmais rēķina mēnesis").fill("2026-09")
        page.get_by_role("button", name="Priekšskatīt importu").click()
        playwright.expect(page.get_by_text("Ārija Ozola")).to_be_visible()
        assert "010100-12341" not in page.content()
        playwright.expect(page.get_by_role("region", name="CSV rindas")).to_have_css("overflow-x", "auto")
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.get_by_label("CSV fails").set_input_files(upload)
        page.get_by_label("Dalībniekiem ir spēkā esoši parakstīti līgumi.").check()
        page.get_by_label("Esmu pārbaudījis norādītās rēķinu saņēmēju adreses.").check()
        page.get_by_label("Esmu pārbaudījis ģimenes dalībnieku secību atlaižu aprēķinā.").check()
        page.get_by_role("button", name="Apstiprināt importu").click()
        playwright.expect(page.get_by_text("Importēti dalībnieki: 2")).to_be_visible()
        page.reload()
        playwright.expect(page.get_by_role("heading", name="Esošo dalībnieku imports")).to_be_visible()
        browser.close()
    assert Member.objects.count() == 2
