"""Black-box Hub contract; all data and recipients are synthetic."""
import hashlib
import re
import subprocess

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.db import connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from tests.acceptance.w2_delivery.test_delivery import parent
from tests.acceptance.w2_native.test_native_issuance import (
    Form, body, browser_path, frozen,
)

pytest_plugins = ("tests.acceptance.w2_native.test_native_issuance",)
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def hub(scenario, settings):
    from apps.accounts.services import issue_one_time_code, verify_one_time_code
    from apps.agreements.models import Agreement
    from apps.registrations.models import RegistrationApplication

    record, staff, _ = scenario
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    settings.SITE_URL = "https://club.example.invalid"
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    account = record.member.guardian.parent_account
    code = issue_one_time_code(account.email)
    assert verify_one_time_code(account.email, code).pk == account.pk
    app = RegistrationApplication.objects.create(approved_member=record.member)
    record.agreement = Agreement.objects.create(
        member=record.member,
        generated_at=timezone.now(),
        signed_at=timezone.now(),
        state=Agreement.State.SIGNED,
        billing_plan=record.plan,
        # Shared D4/D5 scenarios intentionally use a legacy record-only
        # anchor so each can arrange its own synthetic covered period.
        first_billing_month="",
    )
    record.save(update_fields=["agreement"])
    return app, record, staff, parent(account)


def route(name, app, obj):
    return reverse("admin_hub:native-" + name, args=[app.pk, obj.pk])


def form(response):
    parsed = Form()
    parsed.feed(response.content.decode())
    assert parsed.inputs.get("csrfmiddlewaretoken")
    return parsed.inputs


def preview(hub):
    app, record, staff, _ = hub
    response = staff.get(route("preview", app, record), {"month": "2026-05"})
    assert response.status_code == 200
    assert "preview_token" in form(response)
    return response


def test_hub_journey_and_duplicate_protection(hub):
    from apps.billing.models import NativeInvoiceDeliveryAttempt, NativeInvoiceDocument
    from apps.core.models import AuditEvent

    app, record, staff, owner = hub
    billing = reverse("admin_hub:billing", args=[app.pk])
    with frozen("2026-05-09T12:00:00"):
        entry = staff.get(billing)
        assert entry.status_code == 200
        assert route("preview", app, record) in entry.content.decode()
        page = preview(hub)
        inputs = form(page)
        confirm_url = route("confirm", app, record)
        assert staff.post(confirm_url, inputs).status_code in (200, 302, 303)
        doc = NativeInvoiceDocument.objects.get(billing_record=record)
        assert staff.post(confirm_url, inputs).status_code in (200, 302, 303)
        assert NativeInvoiceDocument.objects.filter(billing_record=record).count() == 1
        download = route("download", app, doc)
        result = staff.get(download)
        assert result.status_code == 200 and "no-store" in result.get("Cache-Control", "")
        pdf = body(result)
        assert pdf.startswith(b"%PDF-") and hashlib.sha256(pdf).hexdigest() == doc.sha256
        issued = staff.get(billing).content.decode()
        assert download in issued and route("delivery", app, doc) in issued
        delivery = staff.get(route("delivery", app, doc))
        assert delivery.status_code == 200
        data = form(delivery)
        assert staff.post(route("delivery", app, doc), data).status_code in (200, 302, 303)
        assert staff.post(route("delivery", app, doc), data).status_code in (200, 302, 303, 409)
        assert NativeInvoiceDeliveryAttempt.objects.filter(document=doc).count() == 1
        assert len(mail.outbox) == 1 and mail.outbox[0].to == ["synthetic@example.invalid"]
        assert mail.outbox[0].attachments[0][1] == pdf
        portal = owner.get(reverse("registrations:parent-portal"))
        parent_url = reverse("billing:native-parent-download", args=[doc.pk])
        assert parent_url in portal.content.decode()
        parent_pdf = owner.get(parent_url)
        assert parent_pdf.status_code == 200 and body(parent_pdf) == pdf
        assert "no-store" in parent_pdf.get("Cache-Control", "")
        assert body(staff.get(download)) == pdf
        assert billing in staff.get(route("delivery", app, doc)).content.decode()
        assert NativeInvoiceDeliveryAttempt.objects.get(document=doc).status == "accepted"
        assert "accepted" in staff.get(billing).content.decode().lower() or "nosūt" in staff.get(billing).content.decode().lower()
        assert AuditEvent.objects.filter(action="native_invoice_access").exists()
        assert AuditEvent.objects.filter(action="native_invoice_delivery").exists()


def test_browser_hub_entry_and_confirmation(hub, tmp_path):
    app, record, staff, _ = hub
    with frozen("2026-05-09T12:00:00"):
        pages = [staff.get(reverse("admin_hub:billing", args=[app.pk])), preview(hub)]
    for index, response in enumerate(pages):
        path = tmp_path / f"hub-{index}.html"
        path.write_bytes(response.content)
        dom = subprocess.run([browser_path(), "--no-sandbox", "--disable-gpu", "--dump-dom", path.as_uri()], capture_output=True, text=True, timeout=30, check=True).stdout
        assert "Rūdis Paraugs" in dom
        assert "/hub/" in dom
        if index == 0:
            assert route("preview", app, record) in dom
        else:
            assert "2026-05" in dom and "preview_token" in dom
            assert "csrfmiddlewaretoken" in dom
            assert re.search(r'<form[^>]*method="post"', dom, re.I)
            assert route("confirm", app, record) in dom


def test_gates_permissions_csrf_and_application_scope(hub, settings):
    from apps.billing.models import NativeInvoiceDeliveryAttempt, NativeInvoiceDocument
    from apps.registrations.models import RegistrationApplication

    app, record, staff, _ = hub
    other = RegistrationApplication.objects.create()
    preview_url = route("preview", app, record)
    with frozen("2026-05-09T12:00:00"):
        inputs = form(preview(hub))
        assert staff.get(route("preview", other, record), {"month": "2026-05"}).status_code in (403, 404)
        assert staff.post(route("confirm", other, record), inputs).status_code in (403, 404)
        assert staff.post(route("confirm", app, record), {}).status_code == 403
        settings.NATIVE_INVOICE_SERIES = ""
        assert staff.post(route("confirm", app, record), inputs).status_code in (400, 403, 404, 409, 422)
        assert not NativeInvoiceDocument.objects.exists()
        settings.NATIVE_INVOICE_SERIES = "TEST-W2"
        user = get_user_model().objects.create_user(username="hub-no-issue", is_staff=True)
        denied = Client(enforce_csrf_checks=True)
        denied.force_login(user)
        denied.cookies["csrftoken"] = staff.cookies["csrftoken"].value
        assert denied.get(preview_url, {"month": "2026-05"}).status_code in (403, 404)
        assert denied.post(route("confirm", app, record), inputs).status_code in (403, 404)
        assert staff.post(route("confirm", app, record), inputs).status_code in (200, 302, 303)
        doc = NativeInvoiceDocument.objects.get(billing_record=record)
        assert staff.get(route("download", other, doc)).status_code in (403, 404)
        assert staff.get(route("delivery", other, doc)).status_code in (403, 404)
        delivery = form(staff.get(route("delivery", app, doc)))
        assert staff.post(route("delivery", other, doc), delivery).status_code in (403, 404)
        settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
        assert staff.post(route("delivery", app, doc), delivery).status_code in (403, 404, 409)
        settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
        user.user_permissions.add(Permission.objects.get(codename="issue_native_invoice"))
        assert denied.post(route("delivery", app, doc), delivery).status_code in (403, 404)
        assert not NativeInvoiceDeliveryAttempt.objects.filter(document=doc).exists()


def test_strict_database():
    assert connection.vendor == "postgresql", "Use disposable PostgreSQL for W2 acceptance"
