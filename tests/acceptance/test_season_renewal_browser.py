"""Staff renew a training group and approve an unsigned agreement in the Hub."""

from decimal import Decimal

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement
from apps.billing.models import BillingRecord, MembershipPlan, NativeInvoiceDocument
from apps.members.models import Member, TrainingGroup
from tests.acceptance.test_invoice_actions import authenticated_page
from tests.acceptance.w2_native.test_native_issuance import browser_path
from tests.admin_hub.test_hub_native import (
    application as application,
    configured as configured,
    record as record,
    staff as staff,
)
from tests.admin_hub.test_hub_native import plan as plan

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("width", (390, 1440))
def test_renew_group_and_approve_unsigned(
    live_server, configured, staff, application, record, width
):
    playwright = pytest.importorskip("playwright.sync_api")
    configured.LOCAL_BILLING_ENABLED = True
    configured.NATIVE_INVOICE_SERIES = "FKC-2027"
    configured.NATIVE_INVOICE_ANNUAL_ROLLOVER = False
    configured.W2_NATIVE_ONLY = True
    configured.W2_OPERATIONS_READY = configured.W2_ISSUANCE_ENABLED = True
    configured.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    configured.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    target = MembershipPlan.objects.create(
        name="Jaunās sezonas plāns",
        season="2027/2028",
        annual_amount=Decimal("600"),
        installment_count=10,
        first_installment_month=1,
        skip_months="7,12",
        is_active=True,
    )
    group = TrainingGroup.objects.create(name="Parauga U10")
    record.member.training_group = group
    record.member.save(update_fields=["training_group"])
    unsigned = Member.objects.create(
        full_name="Anna Parauga",
        training_group=group,
        guardian=record.member.guardian,
    )
    Agreement.objects.create(
        member=unsigned,
        state=Agreement.State.GENERATED,
        generated_at=timezone.now(),
        billing_plan=target,
        first_billing_month="2027-01",
    )
    excluded = Member.objects.create(
        full_name="Ārpus grupas", guardian=record.member.guardian
    )
    client = Client()
    client.force_login(staff)
    with playwright.sync_playwright() as manager:
        browser = manager.chromium.launch(executable_path=browser_path())
        page = authenticated_page(browser, live_server, client, width)
        page.set_default_timeout(3000)
        page.set_default_navigation_timeout(10000)
        assert page.goto(live_server.url + reverse("admin_hub:queue")).status == 200
        navigation = page.get_by_role("navigation").get_by_role(
            "link", name="Sezonas atjaunošana"
        )
        navigation.click()
        assert navigation.get_attribute("aria-current") == "page"
        page.get_by_label("Maksājumu plāns").select_option(str(target.pk))
        page.get_by_label("Pirmais rēķina mēnesis").fill("2027-01")
        page.get_by_role("checkbox", name="Parauga U10").check()
        page.get_by_role("button", name="Priekšskatīt atjaunošanu").click()
        preview = page.get_by_role(
            "region", name="Sezonas atjaunošanas priekšskatījums"
        )
        assert preview.get_by_text(record.member.full_name, exact=True).is_visible()
        assert preview.get_by_text(unsigned.full_name, exact=True).is_visible()
        assert preview.get_by_text(excluded.full_name, exact=True).count() == 0
        page.wait_for_load_state("load")
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth"
        )
        preview.get_by_role("button", name="Apstiprināt atjaunošanu").click()
        assert page.get_by_text(
            "Apstiprināti norēķinu ieraksti", exact=False
        ).is_visible()
        assert page.reload().status == 200
        unsigned_list = page.get_by_role(
            "region", name="Norēķini bez parakstīta līguma"
        )
        assert unsigned_list.get_by_text(unsigned.full_name, exact=True).is_visible()
        unsigned_list.get_by_role("button", name="Atļaut rēķinu izrakstīšanu").click()
        assert unsigned_list.get_by_text(unsigned.full_name, exact=True).is_visible()
        unsigned_list.get_by_label("Pamatojums").fill(
            "Synthetic staff billing approval"
        )
        unsigned_list.get_by_role("button", name="Atļaut rēķinu izrakstīšanu").click()
        assert page.get_by_text("Rēķinu izrakstīšana atļauta", exact=False).is_visible()
        assert page.reload().status == 200
        assert unsigned_list.get_by_text(unsigned.full_name, exact=True).count() == 0
        follow_up = page.get_by_role("region", name="Rēķini atļauti, gaida parakstu")
        assert follow_up.get_by_text(unsigned.full_name, exact=True).is_visible()
        page.get_by_role("link", name="Izrakstīt rēķinus", exact=True).click()
        assert page.url.endswith(reverse("admin_hub:native-batch-preview"))
        browser.close()
    assert set(
        BillingRecord.objects.filter(
            plan=target,
            status=BillingRecord.Status.CONFIRMED,
        ).values_list("member_id", flat=True)
    ) == {record.member_id, unsigned.pk}
    assert Agreement.objects.get(member=unsigned).state == Agreement.State.GENERATED
    assert not NativeInvoiceDocument.objects.exists()
