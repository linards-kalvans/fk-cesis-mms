"""Developer tests for the Hub's local, TEST-only native invoicing surface.

These own the Hub-specific contract: the application-scoped routes, the
capability/gate denials, the discoverable billing-page entry, the persisted
document and delivery state, and the server-derived Hub return routes. The
billing services' own behaviour (eligibility, numbering, PDF bytes, sink
outcomes) is covered by ``tests/billing/test_native_issuance.py`` and
``tests/billing/test_native_delivery.py``.

``transaction=True`` mirrors a real autocommit request: the delivery
reservation deliberately refuses an ambient (enclosing) transaction, so a
wrapped test would be testing the wrong thing.
"""

from __future__ import annotations

import datetime
import hashlib
from decimal import Decimal
from html.parser import HTMLParser
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from tests.support import make_guardian

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.admin_view]

RIGA = ZoneInfo("Europe/Riga")
FROZEN = "2026-05-09T12:00:00"


def frozen(value: str = FROZEN):
    return patch(
        "django.utils.timezone.now",
        return_value=datetime.datetime.fromisoformat(value).replace(tzinfo=RIGA),
    )


class _Inputs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "input" and attributes.get("name"):
            self.values[attributes["name"]] = attributes.get("value", "")


def form_inputs(response) -> dict[str, str]:
    parser = _Inputs()
    parser.feed(response.content.decode())
    return parser.values


def url(name: str, *args) -> str:
    return str(reverse("admin_hub:native-" + name, args=args))


def billing_url(application) -> str:
    return str(reverse("admin_hub:billing", args=[application.pk]))


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def configured(settings, tmp_path):
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    settings.SITE_URL = "https://club.example.invalid"
    # A configured non-test backend must not be reached by the synthetic sink.
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    return settings


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_superuser(
        username="hub_native_staff", password="synthetic"
    )


@pytest.fixture
def staff_client(staff):
    client = Client(enforce_csrf_checks=True)
    client.force_login(staff)
    return client


@pytest.fixture
def plan(db):
    from apps.billing.models import MembershipPlan

    return MembershipPlan.objects.create(
        name="Synthetic",
        season="2026/2027",
        annual_amount=Decimal("500"),
        installment_count=10,
        first_installment_month=1,
        payment_due_day=20,
        skip_months="7,12",
    )


@pytest.fixture
def record(plan):
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    guardian = make_guardian(
        full_name="Līga Parauga", email="synthetic@example.invalid"
    )
    member = Member.objects.create(full_name="Rūdis Paraugs", guardian=guardian)
    return BillingRecord.objects.create(
        member=member,
        plan=plan,
        season=plan.season,
        base_amount=Decimal("500"),
        discount_amount=Decimal("0"),
        final_amount=Decimal("500"),
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        status=BillingRecord.Status.CONFIRMED,
        first_billing_month="2026-01",
        scheduled_installment_count=10,
    )


@pytest.fixture
def application(record):
    from apps.agreements.models import Agreement
    from apps.registrations.models import RegistrationApplication

    application = RegistrationApplication.objects.create(approved_member=record.member)
    record.agreement = Agreement.objects.create(
        member=record.member,
        generated_at=timezone.now(),
        signed_at=timezone.now(),
        state=Agreement.State.SIGNED,
        billing_plan=record.plan,
        first_billing_month="2026-01",
    )
    record.save(update_fields=["agreement"])
    return application


@pytest.fixture
def other_application(db, plan):
    """A second family, with its own confirmed record and agreement."""
    from apps.agreements.models import Agreement
    from apps.billing.models import BillingRecord
    from apps.members.models import Member
    from apps.registrations.models import RegistrationApplication

    guardian = make_guardian(full_name="Otra Persona", email="other@example.invalid")
    member = Member.objects.create(full_name="Cits Bērns", guardian=guardian)
    record = BillingRecord.objects.create(
        member=member,
        plan=plan,
        season=plan.season,
        base_amount=Decimal("500"),
        discount_amount=Decimal("0"),
        final_amount=Decimal("500"),
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        status=BillingRecord.Status.CONFIRMED,
        first_billing_month="2026-01",
        scheduled_installment_count=10,
    )
    application = RegistrationApplication.objects.create(approved_member=member)
    record.agreement = Agreement.objects.create(
        member=member,
        generated_at=timezone.now(),
        signed_at=timezone.now(),
        state=Agreement.State.SIGNED,
        billing_plan=plan,
        first_billing_month="2026-01",
    )
    record.save(update_fields=["agreement"])
    return application, record


def preview_inputs(client, application, record, month="2026-05"):
    response = client.get(url("preview", application.pk, record.pk), {"month": month})
    assert response.status_code == 200
    inputs = form_inputs(response)
    assert inputs.get("preview_token")
    assert inputs.get("csrfmiddlewaretoken")
    return inputs


def confirm(client, application, record, inputs):
    return client.post(url("confirm", application.pk, record.pk), inputs)


def issue(client, application, record, month="2026-05"):
    from apps.billing.models import NativeInvoiceDocument

    inputs = preview_inputs(client, application, record, month)
    response = confirm(client, application, record, inputs)
    assert response.status_code == 302
    document = NativeInvoiceDocument.objects.get(billing_record=record)
    assert response["Location"] == url("download", application.pk, document.pk)
    return document, inputs


def verify_account(account):
    from apps.accounts.services import issue_one_time_code, verify_one_time_code

    code = issue_one_time_code(account.email)
    assert verify_one_time_code(account.email, code).pk == account.pk


# ---------------------------------------------------------------------------
# Discoverability on the existing billing surface
# ---------------------------------------------------------------------------


def test_billing_page_offers_only_pending_eligible_months(
    configured, staff_client, application, record
):
    with frozen():
        response = staff_client.get(billing_url(application))
    body = response.content.decode()
    assert response.status_code == 200
    assert url("preview", application.pk, record.pk) in body
    # Jan–Jun are pending; July is a skip month and August is beyond the
    # next-month window the writer itself enforces.
    for month in ("2026-01", "2026-05", "2026-06"):
        assert f'value="{month}"' in body
    assert 'value="2026-07"' not in body
    assert 'value="2026-08"' not in body


def test_issued_month_moves_from_the_selector_to_the_document_row(
    configured, staff_client, application, record
):
    with frozen():
        document, _ = issue(staff_client, application, record, "2026-05")
        response = staff_client.get(billing_url(application))
    body = response.content.decode()
    assert response.status_code == 200
    assert 'value="2026-05"' not in body
    assert document.number_display in body
    assert url("download", application.pk, document.pk) in body
    assert url("delivery", application.pk, document.pk) in body


def test_billing_page_hides_the_native_block_without_capability_or_series(
    configured, application, record
):
    limited = get_user_model().objects.create_user(
        username="hub_native_limited", is_staff=True
    )
    limited_client = Client()
    limited_client.force_login(limited)
    superuser = get_user_model().objects.create_superuser(
        username="hub_native_super", password="synthetic"
    )
    superuser_client = Client()
    superuser_client.force_login(superuser)
    with frozen():
        no_capability = limited_client.get(billing_url(application)).content.decode()
        configured.NATIVE_INVOICE_SERIES = ""
        no_series = superuser_client.get(billing_url(application)).content.decode()
        configured.NATIVE_INVOICE_SERIES = "TEST-W2"
        available = superuser_client.get(billing_url(application)).content.decode()
    for body in (no_capability, no_series):
        assert url("preview", application.pk, record.pk) not in body
    assert url("preview", application.pk, record.pk) in available


# ---------------------------------------------------------------------------
# Application scope, capability and gates
# ---------------------------------------------------------------------------


def test_preview_is_scoped_to_the_application_record(
    configured, staff_client, application, other_application
):
    foreign_application, foreign_record = other_application
    with frozen():
        assert (
            staff_client.get(
                url("preview", application.pk, foreign_record.pk), {"month": "2026-05"}
            ).status_code
            == 404
        )
        assert (
            staff_client.get(
                url("preview", foreign_application.pk, foreign_record.pk),
                {"month": "2026-05"},
            ).status_code
            == 200
        )
        inputs = preview_inputs(staff_client, foreign_application, foreign_record)
        assert (
            staff_client.post(
                url("confirm", application.pk, foreign_record.pk), inputs
            ).status_code
            == 404
        )
        # Nothing was issued through the borrowed application scope.
        from apps.billing.models import NativeInvoiceDocument

        assert not NativeInvoiceDocument.objects.exists()


def test_document_routes_are_scoped_to_the_application(
    configured, staff_client, application, other_application
):
    foreign_application, foreign_record = other_application
    with frozen():
        document, _ = issue(staff_client, foreign_application, foreign_record)
        delivery_inputs = form_inputs(
            staff_client.get(url("delivery", foreign_application.pk, document.pk))
        )
        assert (
            staff_client.get(url("download", application.pk, document.pk)).status_code
            == 404
        )
        assert (
            staff_client.get(url("delivery", application.pk, document.pk)).status_code
            == 404
        )
        assert (
            staff_client.post(
                url("delivery", application.pk, document.pk), delivery_inputs
            ).status_code
            == 404
        )
        from apps.billing.models import NativeInvoiceDocument

        assert NativeInvoiceDocument.objects.count() == 1
        from apps.billing.models import NativeInvoiceDeliveryAttempt

        assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_issue_capability_is_required_for_preview_confirm_and_download(
    configured, staff_client, application, record
):
    with frozen():
        _, inputs = issue(staff_client, application, record)
        from apps.billing.models import NativeInvoiceDocument

        document = NativeInvoiceDocument.objects.get(billing_record=record)
        limited = get_user_model().objects.create_user(
            username="hub_native_viewer", is_staff=True
        )
        limited.user_permissions.add(
            Permission.objects.get(
                codename="view_nativeinvoicedocument",
                content_type__app_label="billing",
            )
        )
        client = Client(enforce_csrf_checks=True)
        client.force_login(limited)
        client.cookies["csrftoken"] = staff_client.cookies["csrftoken"].value
        assert (
            client.get(
                url("preview", application.pk, record.pk), {"month": "2026-05"}
            ).status_code
            == 404
        )
        assert (
            client.post(
                url("confirm", application.pk, record.pk), inputs
            ).status_code
            == 404
        )
        assert (
            client.get(url("download", application.pk, document.pk)).status_code == 404
        )


def test_confirm_requires_a_csrf_token(configured, staff_client, application, record):
    with frozen():
        inputs = preview_inputs(staff_client, application, record)
        response = staff_client.post(
            url("confirm", application.pk, record.pk),
            {"preview_token": inputs["preview_token"]},
        )
    assert response.status_code == 403
    from apps.billing.models import NativeInvoiceDocument

    assert not NativeInvoiceDocument.objects.exists()


def test_disabled_test_series_issues_nothing(
    configured, staff_client, application, record
):
    with frozen():
        # A confirmation that was legitimate while the series was configured
        # must still be refused once the gate is closed.
        inputs = preview_inputs(staff_client, application, record)
        configured.NATIVE_INVOICE_SERIES = ""
        assert (
            staff_client.get(
                url("preview", application.pk, record.pk), {"month": "2026-05"}
            ).status_code
            == 404
        )
        assert confirm(staff_client, application, record, inputs).status_code == 404
    from apps.billing.models import NativeInvoiceDocument, NativeInvoiceSequence

    assert not NativeInvoiceDocument.objects.exists()
    assert not NativeInvoiceSequence.objects.exists()


# ---------------------------------------------------------------------------
# One immutable document, one attempt, persisted evidence
# ---------------------------------------------------------------------------


def test_confirm_issues_one_document_and_hub_links_stay_stable(
    configured, staff_client, application, record
):
    from apps.core.models import AuditEvent

    with frozen():
        document, inputs = issue(staff_client, application, record)
        pdf = bytes(document.pdf_bytes)
        repeated = confirm(staff_client, application, record, inputs)
        assert repeated.status_code == 302
        download = staff_client.get(url("download", application.pk, document.pk))
        assert download.status_code == 200
        assert "no-store" in download.get("Cache-Control", "")
        assert download.content == pdf
        assert hashlib.sha256(download.content).hexdigest() == document.sha256

        # A preview taken before the record changed cannot be confirmed.
        stale = preview_inputs(staff_client, application, record, "2026-06")
        record.final_amount = Decimal("400")
        record.save(update_fields=["final_amount"])
        assert confirm(staff_client, application, record, stale).status_code == 409

    from apps.billing.models import NativeInvoiceDocument

    assert NativeInvoiceDocument.objects.filter(billing_record=record).count() == 1
    assert AuditEvent.objects.filter(action="native_invoice_issued").count() == 1
    assert AuditEvent.objects.filter(action="native_invoice_downloaded").exists()


def test_delivery_gate_off_writes_nothing(configured, staff_client, application, record):
    with frozen():
        document, _ = issue(staff_client, application, record)
        csrf = staff_client.cookies["csrftoken"].value
        configured.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
        assert (
            staff_client.get(url("delivery", application.pk, document.pk)).status_code
            == 404
        )
        assert (
            staff_client.post(
                url("delivery", application.pk, document.pk),
                {"csrfmiddlewaretoken": csrf},
            ).status_code
            == 404
        )
    from apps.billing.models import NativeInvoiceDeliveryAttempt

    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    assert mail.outbox == []


def test_delivery_needs_the_distinct_permission(
    configured, staff_client, application, record
):
    with frozen():
        document, _ = issue(staff_client, application, record)
        delivery_inputs = form_inputs(
            staff_client.get(url("delivery", application.pk, document.pk))
        )
        issuer = get_user_model().objects.create_user(
            username="hub_native_issuer", is_staff=True
        )
        issuer.user_permissions.add(
            Permission.objects.get(
                codename="issue_native_invoice",
                content_type__app_label="billing",
            )
        )
        client = Client(enforce_csrf_checks=True)
        client.force_login(issuer)
        client.cookies["csrftoken"] = staff_client.cookies["csrftoken"].value
        assert (
            client.get(url("delivery", application.pk, document.pk)).status_code == 404
        )
        assert (
            client.post(
                url("delivery", application.pk, document.pk), delivery_inputs
            ).status_code
            == 404
        )
    from apps.billing.models import NativeInvoiceDeliveryAttempt

    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    assert mail.outbox == []


def test_delivery_sends_once_and_returns_to_hub_billing(
    configured, staff_client, application, record, caplog
):
    from apps.billing.models import NativeInvoiceDeliveryAttempt

    verify_account(record.member.guardian.parent_account)
    with frozen():
        document, _ = issue(staff_client, application, record)
        page = staff_client.get(url("delivery", application.pk, document.pk))
        assert page.status_code == 200
        # The only link out of the confirmation is the server-derived Hub
        # billing route, not a Django-admin URL.
        assert billing_url(application) in page.content.decode()
        delivery_inputs = form_inputs(page)

        with caplog.at_level("DEBUG"):
            first = staff_client.post(
                url("delivery", application.pk, document.pk), delivery_inputs
            )
            second = staff_client.post(
                url("delivery", application.pk, document.pk), delivery_inputs
            )
        assert first.status_code == 302 and second.status_code == 302

        attempt = NativeInvoiceDeliveryAttempt.objects.get(document=document)
        assert attempt.status == "accepted"
        assert len(mail.outbox) == 1
        message = mail.outbox[0]
        assert message.to == ["synthetic@example.invalid"]
        assert message.attachments[0][1] == bytes(document.pdf_bytes)

        revealed = staff_client.get(billing_url(application)).content.decode()
        assert "accepted" in revealed
        assert url("download", application.pk, document.pk) in revealed
    assert NativeInvoiceDeliveryAttempt.objects.filter(document=document).count() == 1
    output = caplog.text
    for secret in ("synthetic@example.invalid", "Līga Parauga", "Rūdis Paraugs"):
        assert secret not in output


def test_delivery_page_shows_the_persisted_outcome(
    configured, staff_client, application, record
):
    from apps.billing.models import NativeInvoiceDeliveryAttempt

    with frozen():
        document, _ = issue(staff_client, application, record)
        NativeInvoiceDeliveryAttempt.objects.create(
            document=document,
            status=NativeInvoiceDeliveryAttempt.Status.FAILED,
            outcome_code="sink_exception",
        )
        response = staff_client.get(url("delivery", application.pk, document.pk))
    body = response.content.decode()
    assert response.status_code == 200
    assert 'data-delivery-status="failed"' in body
    assert "Neizdevās" in body
    assert "Pārbaudiet to manuāli" in body
    assert "disabled" in body


def test_draft_record_has_no_pending_native_months(configured, record):
    from apps.admin_hub.native import _pending_month_details
    from apps.billing.models import BillingRecord

    record.status = BillingRecord.Status.DRAFT
    record.save(update_fields=["status"])
    assert _pending_month_details(record)[0] == []


def test_native_series_hides_legacy_invoice_card_without_capability_or_record(
    configured, staff_client, application, record
):
    from apps.billing.models import BillingInvoice

    configured.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    billing = billing_url(application)
    push_url = reverse("admin:billing_billingrecord_push", args=[record.pk])

    body = staff_client.get(billing).content.decode()
    assert "Invoice Ninja" not in body
    assert "IN statuss" not in body
    assert "Rēķinu priekšskatījums" not in body
    assert "Izrakstīt rēķinus →" not in body
    assert push_url not in body
    assert url("preview", application.pk, record.pk) in body
    assert body.count('<span class="card__step">6</span>') == 1

    BillingInvoice.objects.create(
        billing_record=record,
        sequence=47,
        due_date="2026-05-20",
        covered_month="2026-05-01",
        amount=Decimal("37.25"),
        external_invoice_id="synthetic-provider-id",
        external_status="sent",
    )
    persisted = staff_client.get(billing).content.decode()
    assert "Invoice Ninja" not in persisted
    assert push_url not in persisted

    limited = get_user_model().objects.create_user(
        username="hub_native_limited_uat", is_staff=True
    )
    limited_client = Client()
    limited_client.force_login(limited)
    limited_body = limited_client.get(billing).content.decode()
    assert "Invoice Ninja" not in limited_body
    assert push_url not in limited_body

    record.delete()
    no_record_body = staff_client.get(billing).content.decode()
    assert "Invoice Ninja" not in no_record_body
    assert "Izrakstīt rēķinus →" not in no_record_body


def test_disabled_series_keeps_legacy_invoice_card(
    configured, staff_client, application, record
):
    configured.NATIVE_INVOICE_SERIES = ""
    body = staff_client.get(billing_url(application)).content.decode()
    assert "Invoice Ninja" in body
    assert "Rēķinu priekšskatījums" in body
    assert reverse(
        "admin:billing_billingrecord_push", args=[record.pk]
    ) in body


def test_hub_refuses_missing_pdf_digest(configured, staff_client, application, record):
    with frozen():
        document, _ = issue(staff_client, application, record)
        document.sha256 = ""
        document.save(update_fields=["sha256"])
        response = staff_client.get(url("download", application.pk, document.pk))
    assert response.status_code == 409
    assert "no-store" in response["Cache-Control"]
    assert bytes(document.pdf_bytes) not in response.content


def test_hub_and_admin_keep_held_months_visible_with_choices_and_evidence(
    configured, staff_client, application, record,
):
    from datetime import date

    from apps.billing.models import BillingInvoice

    BillingInvoice.objects.bulk_create([
        BillingInvoice(
            billing_record=record, sequence=index,
            covered_month=date(2026, month, 1), due_date=date(2026, month, 20),
            amount=Decimal(amount),
        )
        for index, (month, amount) in enumerate([(5, "50"), (6, "-1"), (8, "50")], start=1)
    ])
    with frozen("2026-07-09T12:00:00"):
        original, _ = issue(staff_client, application, record, "2026-05")
        hub = staff_client.get(billing_url(application))
        admin = staff_client.get(reverse("admin:billing_billingrecord_change", args=[record.pk]))
    assert hub.status_code == admin.status_code == 200
    hub_html, admin_html = hub.content.decode(), admin.content.decode()
    for html in (hub_html, admin_html):
        assert original.number_display in html
        assert "2026-06 — Maksājuma daļas summa nav derīga." in html
    assert '<option value="2026-08">' in hub_html
    assert '<option value="2026-06">' not in hub_html
    assert "?month=2026-08" in admin_html
    assert "?month=2026-06" not in admin_html
