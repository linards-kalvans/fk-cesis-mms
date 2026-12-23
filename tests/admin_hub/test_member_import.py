from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from apps.billing.models import BillingRecord, MembershipPlan, NativeInvoiceDocument
from apps.members.models import Member

CSV = (
    "member_name;member_personal_id;guardian_name;guardian_email;guardian_phone\n"
    "Ārija Ozola;010100-12341;Inese Ozola;inese@example.invalid;+37120000001\n"
    "Agris Ozols;010100-12342;Inese Ozola;inese@example.invalid;+37120000001\n"
).encode()

pytestmark = pytest.mark.django_db


@pytest.fixture
def import_client(settings):
    settings.LOCAL_BILLING_ENABLED = True
    settings.W2_FINANCIAL_PAUSED = False
    settings.W2_OPERATIONS_READY = True
    user = get_user_model().objects.create_user(username="importer", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="import_external_members"))
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    return client


def _csv(data=CSV):
    return SimpleUploadedFile("members.csv", data, content_type="text/csv")


def _preview(client):
    plan = MembershipPlan.objects.create(
        name="Standarta",
        is_active=True,
        season="2026/2027",
        annual_amount=Decimal("360.00"),
        installment_count=8,
        first_installment_month=9,
    )
    url = reverse("admin_hub:member-import")
    landing = client.get(url)
    assert landing.status_code == 200
    csrf = client.cookies["csrftoken"].value
    result = client.post(
        url, {"intent": "preview", "plan": plan.pk, "first_month": "2026-09", "csv_file": _csv()},
        headers={"X-CSRFToken": csrf},
    )
    assert result.status_code == 200
    assert "Ārija Ozola" in result.content.decode()
    assert "010100-12341" not in result.content.decode()
    assert "Personas kods …2341" in result.content.decode()
    assert "Vieta ģimenē 1" in result.content.decode()
    assert "Vieta ģimenē 2" in result.content.decode()
    assert "no-store" in result.headers["Cache-Control"]
    assert not Member.objects.exists()
    return url, csrf, result.context["confirm_form"].initial["preview_token"]


def test_preview_rejects_changed_file_and_confirm_replays_without_duplicates(import_client):
    url, csrf, token = _preview(import_client)
    data = {
        "intent": "confirm",
        "preview_token": token,
        "agreements_confirmed": "on",
        "recipients_confirmed": "on",
        "sibling_order_confirmed": "on",
    }
    headers = {"X-CSRFToken": csrf}
    assert import_client.post(url, {**data, "csv_file": _csv()}).status_code == 403
    modified = CSV.replace(b"12342", b"12343")
    assert import_client.post(url, {**data, "csv_file": _csv(modified)}, headers=headers).status_code == 409
    without_attestation = {**data, "recipients_confirmed": "", "csv_file": _csv()}
    assert import_client.post(url, without_attestation, headers=headers).status_code == 400
    without_order = {**data, "sibling_order_confirmed": "", "csv_file": _csv()}
    assert import_client.post(url, without_order, headers=headers).status_code == 400
    assert not Member.objects.exists()

    result = import_client.post(url, {**data, "csv_file": _csv()}, headers=headers, follow=True)
    assert result.status_code == 200
    assert "Importēti dalībnieki: 2" in result.content.decode()
    assert Member.objects.count() == 2
    assert list(
        BillingRecord.objects.order_by("pk").values_list("sibling_discount_percent_applied", flat=True)
    ) == [Decimal("0"), Decimal("50")]
    assert not NativeInvoiceDocument.objects.exists()
    assert import_client.post(url, {**data, "csv_file": _csv()}, headers=headers).status_code == 409
    assert Member.objects.count() == 2


def test_template_and_post_require_current_staff_permission(import_client, settings):
    url = reverse("admin_hub:member-import")
    template_url = reverse("admin_hub:member-import-template")
    result = import_client.get(template_url)
    assert result.content.decode("utf-8-sig").split(";")[:2] == ["member_name", "member_personal_id"]
    assert "no-store" in result.headers["Cache-Control"]
    assert import_client.get(url).status_code == 200
    csrf = import_client.cookies["csrftoken"].value
    user = get_user_model().objects.get(username="importer")
    user.user_permissions.clear()
    # Valid CSRF cannot substitute for authorization.
    assert import_client.get(url).status_code == 403
    assert import_client.get(template_url).status_code == 403
    assert import_client.post(
        url, {"intent": "preview", "csv_file": _csv()}, headers={"X-CSRFToken": csrf}
    ).status_code == 403
    settings.LOCAL_BILLING_ENABLED = False
    assert import_client.get(url).status_code == 404


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", [1440, 390])
def test_browser_can_download_csv_preview_and_confirm(width, live_server, import_client, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    from tests.acceptance.w2_native.test_native_issuance import browser_path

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


def test_confirmation_is_actor_bound_and_expires(import_client, monkeypatch):
    url, csrf, token = _preview(import_client)
    user = get_user_model().objects.create_user(username="other", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="import_external_members"))
    other = Client(enforce_csrf_checks=True)
    other.force_login(user)
    assert other.get(url).status_code == 200
    data = {
        "intent": "confirm",
        "preview_token": token,
        "agreements_confirmed": "on",
        "recipients_confirmed": "on",
        "sibling_order_confirmed": "on",
    }
    assert other.post(
        url, {**data, "csv_file": _csv()}, headers={"X-CSRFToken": other.cookies["csrftoken"].value}
    ).status_code == 409
    from apps.admin_hub import member_import_views

    monkeypatch.setattr(member_import_views, "PREVIEW_SECONDS", -1)
    assert import_client.post(
        url, {**data, "csv_file": _csv()}, headers={"X-CSRFToken": csrf}
    ).status_code == 409
    assert not Member.objects.exists()
