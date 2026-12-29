"""A guardian can collect a real local PDF before starting an application."""

from decimal import Decimal

import pymupdf
import pytest
from django.urls import reverse

from apps.billing.models import BillingRecord, MembershipPlan
from apps.members.external_import import confirm_import, preview_import
from apps.members.import_csv import parse_import_csv
from apps.registrations import views
from apps.registrations.models import RegistrationApplication
from tests.acceptance.w2_native.test_native_issuance import browser_path
from tests.billing.test_native_issuance import frozen, issue


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("width", [1440, 390])
def test_import_to_parent_portal(settings, live_server, admin_user, monkeypatch, width):
    playwright = pytest.importorskip("playwright.sync_api")
    settings.LOCAL_BILLING_ENABLED = True
    settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
    settings.NATIVE_INVOICE_SERIES = "FKC"
    settings.W2_OPERATIONS_READY = settings.W2_ISSUANCE_ENABLED = True
    codes = []
    monkeypatch.setattr(
        views, "send_one_time_code_email", lambda email, code: codes.append(code)
    )
    plan = MembershipPlan.objects.create(
        name="Standarta",
        season="2026/2027",
        is_active=True,
        annual_amount=Decimal("480"),
        installment_count=10,
    )
    rows = parse_import_csv(
        b"member_name,member_personal_id,guardian_name,guardian_email\n"
        b"Test Child,01010012341,Test Adult,portal@example.invalid\n"
    )
    options = dict(plan=plan, first_month="2026-09", group=None)
    preview = preview_import(rows, **options)
    confirm_import(
        rows,
        **options,
        actor=admin_user,
        fingerprint=preview.fingerprint,
        agreements_confirmed=True,
        recipients_confirmed=True,
    )
    record = BillingRecord.objects.get(plan=plan)
    with frozen("2026-09-10T12:00:00"):
        invoice, created = issue(
            record, month="2026-09", series="FKC", actor=admin_user
        )
    assert created and invoice.amount == preview.total
    url = reverse("billing:native-parent-download", args=[invoice.pk])
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=browser_path())
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.set_default_timeout(15000)
        page.route("https://**", lambda route: route.abort())
        page.goto(live_server.url + reverse("registrations:start-registration"))
        page.locator("input[name=email]").fill(rows[0].guardian_email)
        page.locator("form:has(input[name=email]) button[type=submit]").click()
        code_input = page.locator("input[name=code]")
        code_input.wait_for()
        page.wait_for_load_state("load")
        code_input.fill(codes[0])
        page.locator(f'a[href="{url}"]').first.wait_for()
        page.reload()
        pdf = page.request.get(live_server.url + url)
        assert pdf.ok and pdf.body() == bytes(invoice.pdf_bytes)
        with pymupdf.open(stream=pdf.body(), filetype="pdf") as document:
            assert len(document) == 1
            text = " ".join(document[0].get_text().split())
        assert f"Personas kods: {record.member.personal_id}" in text
        assert f"p.k: {record.member.personal_id} (2026-09)" in text
        assert f"Maksājuma mērķī norādi rēķina numuru: {invoice.number_display}" in text
        assert record.member.personal_id not in page.content()
        page.get_by_role("button", name="Papildināt dalībnieka informāciju").click()
        page.wait_for_url(lambda value: "/portal/" not in value)
        browser.close()
    assert RegistrationApplication.objects.get().imported_member_id == record.member_id
