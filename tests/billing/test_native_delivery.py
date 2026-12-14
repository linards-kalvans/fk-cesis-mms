"""Developer tests for the W2 D3 synthetic test delivery slice.

The frozen black-box contract lives in ``tests/acceptance/w2_delivery``. These
tests cover the same behaviour at the service/view level plus the boundaries
independent review must be able to inspect: the default-off gate, the distinct
delivery permission, server-derived recipient/origin, the hardwired in-memory
sink, the durable intent committed before the sink (and the refusal of an
enclosing transaction), the absence of an automatic retry, per-request
ownership, the shared listing/download rule and the redacted audit.

The module runs in ``transaction=True`` mode: the reservation deliberately
rejects ambient transactions, and this is also how the acceptance suite (and a
real autocommit request) runs.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.db import transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import EmailVerificationCode, MagicLinkToken
from apps.billing import native_delivery
from apps.billing.models import (
    BillingInvoice,
    BillingRecord,
    MembershipPlan,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
)
from apps.core.models import AuditEvent
from tests.support import make_guardian

pytestmark = pytest.mark.django_db(transaction=True)

PDF = b"%PDF-1.4\nsynthetic unit-test invoice\n%%EOF\n"
FOREIGN_SECRETS = (
    "synthetic@example.invalid",
    "Līga Parauga",
    "Rūdis Paraugs",
    "https://club.example.invalid",
)


def body(response):
    return (
        b"".join(response.streaming_content)
        if response.streaming
        else response.content
    )


def delivery_url(document):
    return reverse("billing:native-delivery", args=[document.pk])


def parent_url(document):
    return reverse("billing:native-parent-download", args=[document.pk])


def consume_verification_code(email):
    """Establish the durable consumed-code proof for *email*."""
    from apps.accounts.services import issue_one_time_code, verify_one_time_code

    code = issue_one_time_code(email)
    return verify_one_time_code(email, code)


@pytest.fixture
def scenario(settings, tmp_path):
    from apps.members.models import Member

    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    settings.SITE_URL = "https://club.example.invalid"
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    guardian = make_guardian(
        full_name="Līga Parauga", email="synthetic@example.invalid"
    )
    # The current synthetic address carries consumed one-time-code evidence, the
    # same local proof the frozen acceptance fixture establishes.
    consume_verification_code(guardian.parent_account.email)
    member = Member.objects.create(full_name="Rūdis Paraugs", guardian=guardian)
    plan = MembershipPlan.objects.create(
        name="Synthetic",
        season="2026/2027",
        annual_amount=Decimal("500"),
        installment_count=10,
        first_installment_month=1,
        payment_due_day=20,
        skip_months="7,12",
    )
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


def make_document(
    record,
    *,
    month="2026-05",
    number=1,
    pdf=PDF,
    series="TEST-W2",
    sha256=None,
):
    return NativeInvoiceDocument.objects.create(
        billing_record=record,
        series=series,
        number=number,
        covered_month=month,
        issue_date=date(2026, 5, 9),
        due_date=date(2026, 5, 10),
        amount=Decimal("50.00"),
        currency="EUR",
        member_name=record.member.full_name,
        guardian_name=record.member.guardian.display_name,
        plan_name=record.plan.name,
        season=record.plan.season,
        pdf_bytes=pdf,
        content_type="application/pdf",
        file_size=len(pdf),
        sha256=sha256 if sha256 is not None else hashlib.sha256(pdf).hexdigest(),
    )


@pytest.fixture
def staff():
    return get_user_model().objects.create_superuser(
        username="delivery-staff", password="synthetic", email="staff@example.invalid"
    )


@pytest.fixture
def staff_client(staff):
    client = Client(enforce_csrf_checks=True)
    client.force_login(staff)
    return client


def parent_client(account):
    from apps.accounts.session import PARENT_ACCOUNT_SESSION_KEY

    client = Client()
    session = client.session
    session[PARENT_ACCOUNT_SESSION_KEY] = account.pk
    session.save()
    return client


def confirmation(client, document):
    response = client.get(delivery_url(document))
    assert response.status_code == 200
    token = re.search(
        r'name="csrfmiddlewaretoken" value="([^"]+)"', response.content.decode()
    )
    assert token, "delivery confirmation must carry a CSRF token"
    return response, {"csrfmiddlewaretoken": token.group(1)}


def confirm(client, document):
    _, inputs = confirmation(client, document)
    return client.post(delivery_url(document), inputs)


def attempts(document):
    return NativeInvoiceDeliveryAttempt.objects.filter(document=document)


def snapshot(record):
    return (
        list(BillingRecord.objects.filter(pk=record.pk).values()),
        list(BillingInvoice.objects.filter(billing_record=record).values()),
    )


# ---------------------------------------------------------------------------
# Gate, configuration and permissions
# ---------------------------------------------------------------------------


def test_delivery_gate_is_disabled_by_default(settings):
    del settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED
    assert native_delivery.delivery_enabled() is False


def test_disabled_gate_refuses_without_writing(scenario, staff_client, settings):
    document = make_document(scenario)
    _, inputs = confirmation(staff_client, document)
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    assert staff_client.get(delivery_url(document)).status_code == 404
    assert staff_client.post(delivery_url(document), inputs).status_code == 404
    assert not attempts(document).exists()
    assert mail.outbox == []


def test_view_permission_is_not_a_delivery_capability(scenario):
    staff = get_user_model().objects.create_user(
        username="view-only", is_staff=True
    )
    staff.user_permissions.add(
        Permission.objects.get(codename="view_nativeinvoicedocument")
    )
    assert native_delivery.user_can_deliver(staff) is False
    staff.user_permissions.add(
        Permission.objects.get(codename="deliver_native_invoice")
    )
    # Permission caches live on the user instance; reload it.
    assert native_delivery.user_can_deliver(
        get_user_model().objects.get(pk=staff.pk)
    ) is True

    inactive = get_user_model().objects.create_user(
        username="inactive", is_staff=True, is_active=False
    )
    assert native_delivery.user_can_deliver(inactive) is False
    assert native_delivery.user_can_deliver(None) is False


def test_endpoint_denies_view_only_staff_and_anonymous(scenario):
    document = make_document(scenario)
    assert Client().get(delivery_url(document)).status_code == 302

    staff = get_user_model().objects.create_user(username="endpoint-view", is_staff=True)
    staff.user_permissions.add(
        Permission.objects.get(codename="view_nativeinvoicedocument")
    )
    plain = Client()
    plain.force_login(staff)
    assert plain.get(delivery_url(document)).status_code == 404

    csrf = Client(enforce_csrf_checks=True)
    csrf.force_login(staff)
    # A missing CSRF token is rejected before the permission gate runs.
    assert csrf.post(delivery_url(document), {}).status_code == 403

    # A valid CSRF token does not help: the capability check still denies.
    from django.middleware.csrf import get_token
    from django.test import RequestFactory

    request = RequestFactory().get(delivery_url(document))
    masked_token = get_token(request)
    csrf.cookies["csrftoken"] = request.META["CSRF_COOKIE"]
    with patch("apps.billing.native_delivery.send_test_message") as mocked:
        response = csrf.post(
            delivery_url(document), {"csrfmiddlewaretoken": masked_token}
        )
        mocked.assert_not_called()
    assert response.status_code in (403, 404)
    assert not attempts(document).exists()


def test_service_requires_the_delivery_capability(scenario):
    document = make_document(scenario)
    viewer = get_user_model().objects.create_user(
        username="service-viewer", is_staff=True
    )
    with pytest.raises(native_delivery.DeliveryRejected) as excinfo:
        native_delivery.deliver(document, actor=viewer)
    assert excinfo.value.code == "delivery_forbidden"
    assert not attempts(document).exists()
    assert mail.outbox == []


# ---------------------------------------------------------------------------
# Fail-closed egress: series, recipient, origin, evidence
# ---------------------------------------------------------------------------


def test_non_test_series_is_refused(scenario, staff_client):
    document = make_document(scenario, series="LIVE")
    assert confirm(staff_client, document).status_code == 409
    assert not attempts(document).exists()
    assert mail.outbox == []


@pytest.mark.parametrize(
    ("email", "is_active", "status"),
    [
        ("live@example.com", True, 422),
        ("guardian@example.test", True, 422),
        ("synthetic@example.invalid", False, 409),
    ],
)
def test_live_or_inactive_recipient_is_refused(
    scenario, staff_client, email, is_active, status
):
    document = make_document(scenario)
    account = scenario.member.guardian.parent_account
    account.email = email
    account.is_active = is_active
    account.save()
    assert confirm(staff_client, document).status_code == status
    assert not attempts(document).exists()
    assert mail.outbox == []


@pytest.mark.parametrize(
    "site_url",
    [
        "",
        "club.example.invalid",
        "http://club.example.invalid",
        "https://club.example.invalid/portal/",
        "https://",
        "https://club.example.invalid:abc",
        "https://club.example.invalid:",
        "https://club.example.invalid:0",
        "https://club.example.invalid:65536",
        "https://bad|host",
    ],
)
def test_invalid_site_url_is_refused_before_side_effects(
    scenario, staff_client, settings, site_url
):
    settings.SITE_URL = site_url
    document = make_document(scenario)
    assert confirm(staff_client, document).status_code == 409
    assert not attempts(document).exists()
    assert mail.outbox == []


@pytest.mark.parametrize("sha256", ["", "0" * 64])
def test_unverifiable_evidence_is_refused_before_the_sink(
    scenario, staff_client, sha256
):
    document = make_document(scenario, sha256=sha256)
    assert confirm(staff_client, document).status_code == 409
    assert not attempts(document).exists()
    assert mail.outbox == []


@pytest.mark.parametrize(
    "host_url", ["https://localhost", "https://[::1]:8443"]
)
def test_site_origin_keeps_localhost_and_valid_ipv6(settings, host_url):
    settings.SITE_URL = host_url
    assert native_delivery.site_origin() == host_url


def test_valid_https_port_is_kept_in_the_only_link(scenario, staff_client, settings):
    settings.SITE_URL = "https://club.example.invalid:8443"
    document = make_document(scenario)
    assert confirm(staff_client, document).status_code == 302
    links = re.findall(r"https?://[^\s<>\"']+", mail.outbox[0].body)
    assert len(links) == 1
    assert urlsplit(links[0]).netloc == "club.example.invalid:8443"
    assert urlsplit(links[0]).path == parent_url(document)


def test_recipient_requires_consumed_verification_evidence(scenario, staff_client):
    document = make_document(scenario)
    account = scenario.member.guardian.parent_account
    # Remove the fixture proof: a live .invalid address alone is not verified.
    EmailVerificationCode.objects.filter(email__iexact=account.email).delete()
    assert confirm(staff_client, document).status_code == 422
    assert not attempts(document).exists()

    # An issued-but-unconsumed code proves nothing.
    EmailVerificationCode.objects.create(
        email=account.email,
        code_hash="unconsumed-code",
        expires_at=timezone.now() + timedelta(minutes=5),
    )
    assert confirm(staff_client, document).status_code == 422

    # A consumed magic link issued for the account (no claimed email) proves
    # nothing about the address.
    MagicLinkToken.objects.create(
        account=account,
        token_hash="account-issued-consumed",
        expires_at=timezone.now() + timedelta(minutes=5),
        used_at=timezone.now(),
    )
    # A claimed-email token for this address that was never consumed is not
    # proof either.
    MagicLinkToken.objects.create(
        account=account,
        claimed_email=account.email,
        token_hash="claimed-unconsumed",
        expires_at=timezone.now() + timedelta(minutes=5),
    )
    assert confirm(staff_client, document).status_code == 422
    assert not attempts(document).exists()
    assert mail.outbox == []


def test_consumed_claimed_email_magic_link_is_evidence(scenario, staff_client):
    document = make_document(scenario)
    account = scenario.member.guardian.parent_account
    EmailVerificationCode.objects.filter(email__iexact=account.email).delete()
    MagicLinkToken.objects.create(
        account=account,
        claimed_email=account.email,
        token_hash="claimed-consumed",
        expires_at=timezone.now() + timedelta(minutes=5),
        used_at=timezone.now(),
    )
    assert confirm(staff_client, document).status_code == 302
    assert mail.outbox[0].to == [account.email]


def test_different_current_address_needs_its_own_proof(scenario, staff_client):
    document = make_document(scenario)
    account = scenario.member.guardian.parent_account
    account.email = "moved@example.invalid"
    account.save(update_fields=["email"])
    # The proof bound to the previous address does not carry over.
    assert confirm(staff_client, document).status_code == 422
    assert not attempts(document).exists()

    consume_verification_code("moved@example.invalid")
    assert confirm(staff_client, document).status_code == 302
    assert mail.outbox[0].to == ["moved@example.invalid"]


# ---------------------------------------------------------------------------
# Durable intent, enclosing transactions, failure and uncertainty
# ---------------------------------------------------------------------------


def test_enclosing_transaction_is_refused_without_side_effects(scenario, staff):
    document = make_document(scenario)
    with transaction.atomic():
        with pytest.raises(native_delivery.DeliveryRejected) as excinfo:
            native_delivery.deliver(document, actor=staff)
    assert excinfo.value.code == "ambient_transaction"
    assert not attempts(document).exists()
    assert mail.outbox == []


def test_reservation_audit_failure_aborts_without_sending(scenario, staff_client):
    document = make_document(scenario)
    _, inputs = confirmation(staff_client, document)
    with patch(
        "apps.billing.native_delivery.record_audit_event", return_value=None
    ), patch("apps.billing.native_delivery.send_test_message") as mocked:
        response = staff_client.post(delivery_url(document), inputs)
        mocked.assert_not_called()
    assert response.status_code == 409
    assert not attempts(document).exists()
    assert mail.outbox == []


def test_accepted_delivery_sends_one_canonical_message(scenario, staff_client):
    document = make_document(scenario)
    original = snapshot(scenario)
    assert confirm(staff_client, document).status_code == 302

    attempt = attempts(document).get()
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.ACCEPTED
    assert attempt.requested_by is not None

    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["synthetic@example.invalid"]
    assert message.cc == [] and message.bcc == []
    assert len(message.attachments) == 1
    name, content, mimetype = message.attachments[0]
    assert name == f"{document.number_display}.pdf"
    assert content == PDF and mimetype == "application/pdf"
    links = re.findall(r"https?://[^\s<>\"']+", message.body)
    assert len(links) == 1
    assert urlsplit(links[0]).netloc == "club.example.invalid"
    assert urlsplit(links[0]).scheme == "https"
    assert urlsplit(links[0]).path == parent_url(document)
    assert snapshot(scenario) == original


def test_forged_recipient_and_origin_are_ignored(scenario, staff_client):
    document = make_document(scenario)
    _, inputs = confirmation(staff_client, document)
    inputs.update(
        {
            "recipient": "attacker@example.com",
            "origin": "https://attacker.example",
            "url": "https://attacker.example/",
            "series": "LIVE",
        }
    )
    assert staff_client.post(delivery_url(document), inputs).status_code == 302
    assert mail.outbox[0].to == ["synthetic@example.invalid"]
    assert "attacker" not in mail.outbox[0].body
    links = re.findall(r"https?://[^\s<>\"']+", mail.outbox[0].body)
    assert urlsplit(links[0]).netloc == "club.example.invalid"


def test_the_configured_mail_backend_is_never_used(scenario, staff_client, settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    document = make_document(scenario)

    def forbidden(*args, **kwargs):
        pytest.fail("configured SMTP backend reached")

    with patch(
        "django.core.mail.backends.smtp.EmailBackend.send_messages", forbidden
    ):
        assert confirm(staff_client, document).status_code == 302
    assert attempts(document).get().status == "accepted"
    assert len(mail.outbox) == 1


def test_intent_commits_before_the_sink_and_only_once(scenario, staff_client):
    document = make_document(scenario)

    def sink(message):
        assert attempts(document).count() == 1
        assert attempts(document).get().status == NativeInvoiceDeliveryAttempt.Status.PENDING
        return 1

    with patch(
        "apps.billing.native_delivery.send_test_message", side_effect=sink
    ) as mocked:
        _, inputs = confirmation(staff_client, document)
        staff_client.post(delivery_url(document), inputs)
        staff_client.post(delivery_url(document), inputs)
        assert mocked.call_count == 1
    assert attempts(document).count() == 1


@pytest.mark.parametrize(
    ("result", "expected"),
    [(RuntimeError("sensitive synthetic error"), "failed"), (0, "unknown")],
)
def test_failure_and_uncertainty_are_durable_and_not_retried(
    scenario, staff_client, caplog, result, expected
):
    document = make_document(scenario)
    _, inputs = confirmation(staff_client, document)

    def sink(message):
        if isinstance(result, Exception):
            raise result
        return result

    with caplog.at_level("DEBUG"), patch(
        "apps.billing.native_delivery.send_test_message", side_effect=sink
    ) as mocked:
        staff_client.post(delivery_url(document), inputs)
        staff_client.post(delivery_url(document), inputs)
        assert mocked.call_count == 1

    attempt = attempts(document).get()
    assert attempt.status == expected
    assert attempt.finished_at is not None
    assert mail.outbox == []
    assert "sensitive synthetic error" not in caplog.text
    page, _ = confirmation(staff_client, document)
    assert expected in page.content.decode().lower()


def test_pending_attempt_is_unresolved_and_never_resent(scenario, staff_client):
    document = make_document(scenario)
    NativeInvoiceDeliveryAttempt.objects.create(
        document=document, status=NativeInvoiceDeliveryAttempt.Status.PENDING
    )
    page, inputs = confirmation(staff_client, document)
    content = page.content.decode().lower()
    assert "pending" in content and "nav pabeigts" in content
    assert "pieņēmis sūtījumu" not in content

    with patch("apps.billing.native_delivery.send_test_message") as mocked:
        assert staff_client.post(delivery_url(document), inputs).status_code == 302
        mocked.assert_not_called()
    assert attempts(document).count() == 1
    assert attempts(document).get().status == "pending"
    assert mail.outbox == []


# ---------------------------------------------------------------------------
# Parent access: shared rule on every request, delivery, integrity, audit
# ---------------------------------------------------------------------------


def test_parent_download_requires_delivery_and_ownership(scenario, staff_client):
    document = make_document(scenario)
    owner = parent_client(scenario.member.guardian.parent_account)
    foreign = parent_client(
        make_guardian(full_name="Otra Persona", email="other@example.invalid").parent_account
    )
    assert owner.get(parent_url(document)).status_code == 404
    assert foreign.get(parent_url(document)).status_code == 404

    assert confirm(staff_client, document).status_code == 302
    result = owner.get(parent_url(document))
    assert result.status_code == 200 and body(result) == PDF
    assert "no-store" in result.get("Cache-Control", "")
    assert result["Content-Type"] == "application/pdf"
    assert foreign.get(parent_url(document)).status_code == 404

    anonymous = Client().get(parent_url(document))
    assert anonymous.status_code == 302
    assert reverse("registrations:start-registration") in anonymous["Location"]

    replacement = make_guardian(full_name="New Owner", email="new@example.invalid")
    scenario.member.guardian = replacement
    scenario.member.save(update_fields=["guardian"])
    assert owner.get(parent_url(document)).status_code == 404
    assert parent_client(replacement.parent_account).get(parent_url(document)).status_code == 200

    document.pdf_bytes = b"%PDF-tampered"
    document.save(update_fields=["pdf_bytes"])
    assert parent_client(replacement.parent_account).get(
        parent_url(document)
    ).status_code == 404


@pytest.mark.parametrize("failure", ["disabled", "series", "missing_hash", "bad_hash"])
def test_parent_download_fails_closed(
    scenario, staff_client, settings, failure
):
    document = make_document(scenario)
    owner = parent_client(scenario.member.guardian.parent_account)
    assert confirm(staff_client, document).status_code == 302

    if failure == "disabled":
        settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    elif failure == "series":
        document.series = "LIVE"
        document.save(update_fields=["series"])
    elif failure == "missing_hash":
        document.sha256 = ""
        document.save(update_fields=["sha256"])
    else:
        document.sha256 = "0" * 64
        document.save(update_fields=["sha256"])

    assert owner.get(parent_url(document)).status_code == 404
    assert parent_url(document) not in owner.get(
        reverse("registrations:parent-portal")
    ).content.decode()


def test_inactive_account_is_denied_even_with_an_existing_session(
    scenario, staff_client
):
    document = make_document(scenario)
    owner = parent_client(scenario.member.guardian.parent_account)
    assert confirm(staff_client, document).status_code == 302
    assert owner.get(parent_url(document)).status_code == 200

    account = scenario.member.guardian.parent_account
    account.is_active = False
    account.save(update_fields=["is_active"])

    denied = owner.get(parent_url(document))
    assert denied.status_code == 302
    assert reverse("registrations:start-registration") in denied["Location"]
    assert parent_url(document) not in owner.get(
        reverse("registrations:parent-portal")
    ).content.decode()


def test_portal_lists_only_accepted_deliveries_for_the_owner(scenario, staff_client):
    portal = reverse("registrations:parent-portal")
    owner = parent_client(scenario.member.guardian.parent_account)
    foreign = parent_client(
        make_guardian(full_name="Otra Persona", email="other@example.invalid").parent_account
    )
    document = make_document(scenario)
    link = parent_url(document)

    assert link not in owner.get(portal).content.decode()

    assert confirm(staff_client, document).status_code == 302
    page = owner.get(portal)
    assert page.status_code == 200
    content = page.content.decode()
    assert link in content
    assert "Maksājuma statuss nav pārbaudīts" in content
    assert "Kavēts" not in content and "Apstiprināts" not in content
    assert link not in foreign.get(portal).content.decode()

    NativeInvoiceDeliveryAttempt.objects.filter(document=document).update(
        status=NativeInvoiceDeliveryAttempt.Status.FAILED
    )
    assert link not in owner.get(portal).content.decode()


def test_portal_listing_respects_the_gate_and_series(scenario, staff_client, settings):
    portal = reverse("registrations:parent-portal")
    owner = parent_client(scenario.member.guardian.parent_account)
    document = make_document(scenario)
    assert confirm(staff_client, document).status_code == 302
    assert parent_url(document) in owner.get(portal).content.decode()

    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    assert parent_url(document) not in owner.get(portal).content.decode()

    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    document.series = "LIVE"
    document.save(update_fields=["series"])
    assert parent_url(document) not in owner.get(portal).content.decode()


def test_delivery_and_access_audits_are_redacted(scenario, staff_client, caplog):
    document = make_document(scenario)
    owner = parent_client(scenario.member.guardian.parent_account)
    with caplog.at_level("DEBUG"):
        assert confirm(staff_client, document).status_code == 302
        assert owner.get(parent_url(document)).status_code == 200

    events = list(
        AuditEvent.objects.filter(
            action__in=[
                AuditEvent.Action.NATIVE_INVOICE_DELIVERY,
                AuditEvent.Action.NATIVE_INVOICE_ACCESS,
            ]
        ).values()
    )
    assert {event["action"] for event in events} == {
        "native_invoice_delivery",
        "native_invoice_access",
    }
    delivery_events = [e for e in events if e["action"] == "native_invoice_delivery"]
    # AuditEvent orders newest first: the outcome follows the reservation.
    assert sorted(e["metadata"]["outcome"] for e in delivery_events) == [
        "accepted",
        "reserved",
    ]
    assert set(delivery_events[0]["metadata"]) == {
        "series",
        "number",
        "covered_month",
        "outcome",
    }
    text = repr(events) + caplog.text
    for secret in FOREIGN_SECRETS:
        assert secret not in text


# ---------------------------------------------------------------------------
# Admin entry point
# ---------------------------------------------------------------------------


def test_admin_link_requires_the_gate_and_the_delivery_capability(
    scenario, staff_client, settings
):
    document = make_document(scenario)
    change_url = reverse(
        "admin:billing_billingrecord_change", args=[scenario.pk]
    )
    page = staff_client.get(change_url)
    assert page.status_code == 200
    assert delivery_url(document) in page.content.decode()

    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    assert delivery_url(document) not in staff_client.get(change_url).content.decode()

    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    staff = get_user_model().objects.create_user(
        username="issuer-only", password="synthetic", is_staff=True
    )
    staff.user_permissions.add(
        Permission.objects.get(codename="change_billingrecord"),
        Permission.objects.get(codename="view_billinginvoice"),
        Permission.objects.get(codename="issue_native_invoice"),
    )
    issuer = Client()
    issuer.force_login(staff)
    page = issuer.get(change_url)
    assert page.status_code == 200
    assert delivery_url(document) not in page.content.decode()


def test_portal_native_card_shows_issued_facts_and_no_empty_state(
    scenario, staff_client
):
    document = make_document(scenario)
    scenario.member.full_name = "Changed Synthetic Name"
    scenario.member.save(update_fields=["full_name"])
    scenario.plan.currency = "USD"
    scenario.plan.save(update_fields=["currency"])

    assert confirm(staff_client, document).status_code == 302
    owner = parent_client(scenario.member.guardian.parent_account)
    page = owner.get(reverse("registrations:parent-portal"))
    assert page.status_code == 200
    body = page.content.decode()
    for value in (
        document.number_display,
        document.member_name,
        document.covered_month,
        "09.05.2026",
        "10.05.2026",
        "50.00",
        "EUR",
    ):
        assert value in body
    assert "Changed Synthetic Name" not in body
    assert "USD" not in body
    assert "Maksājuma statuss nav pārbaudīts" in body
    assert "Nav rēķinu" not in body
    assert parent_url(document) in body
    assert document.sha256 not in body
