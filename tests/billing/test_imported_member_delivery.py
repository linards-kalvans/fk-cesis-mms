"""Local delivery for imported families before their first verified session."""

import pymupdf
import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import EmailVerificationCode, ParentAccount
from apps.billing import native_delivery, scheduled_delivery
from apps.billing.models import NativeInvoiceDeliveryAttempt
from apps.billing.services import materialize_installments
from apps.core.models import AuditEvent
from apps.members.models import ExternalMembership
from tests.admin_hub.test_native_delivery_batch import (
    confirmation,
    confirm_url,
    page,
    sender as sender,
    statuses,
    verified_smtp_record as verified_smtp_record,
)
from tests.billing.test_native_delivery import consume_verification_code, scenario as scenario
from tests.billing.test_native_issuance import frozen, issue

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def imported_invoice(verified_smtp_record, settings, sender):
    from django.contrib.auth.models import Permission

    sender.user_permissions.add(*(Permission.objects.get(codename=code) for code in (
        "email_local_invoice", "issue_native_invoice",
    )))
    settings.LOCAL_BILLING_ENABLED = True
    settings.NATIVE_INVOICE_SERIES = "FKC-2027"
    settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    settings.W2_ISSUANCE_ENABLED = True
    record = verified_smtp_record
    member = record.member
    member.personal_id = "010100-00000"
    member.save(update_fields=["personal_id"])
    EmailVerificationCode.objects.filter(email=member.guardian.email).delete()
    evidence = ExternalMembership.objects.create(
        member=member,
        guardian=member.guardian,
        confirmed_account=member.guardian.parent_account,
        confirmed_email=member.guardian.email,
        confirmed_at=timezone.now(),
        confirmed_by=sender,
        family_rank=0,
    )
    record.external_membership = evidence
    record.save(update_fields=["external_membership"])
    materialize_installments(record)
    with frozen("2027-01-05T12:00:00"):
        invoice, created = issue(record, series="FKC-2027", actor=sender)
    assert created and invoice.number_display == "FKC-2027-0001"
    return invoice, evidence


@pytest.mark.parametrize("route", ["individual", "batch", "scheduled"])
def test_send_before_email_verification(imported_invoice, staff_client, sender, monkeypatch, settings, route):
    invoice, evidence = imported_invoice
    emails = []
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: emails.append(self) or 1)
    if route == "individual":
        url = reverse("billing:native-delivery", args=[invoice.pk])
        data = page(staff_client.get(url)).inputs
        assert data["smtp_preview"]
        staff_client.post(url, data)
        staff_client.post(url, data)
    elif route == "batch":
        response, data = confirmation(staff_client, invoice)
        assert statuses(response) == {invoice.pk: "ready"}
        staff_client.post(confirm_url(), data)
        staff_client.post(confirm_url(), data)
    else:
        queued = []
        settings.LOCAL_INVOICE_AUTO_ENABLED = True
        settings.LOCAL_INVOICE_AUTO_USER_ID = sender.pk
        monkeypatch.setattr(scheduled_delivery, "async_task", lambda func, *args: queued.append(args))
        with frozen("2027-01-05T13:00:00"):
            assert scheduled_delivery.dispatch() == 1
            args, = queued
            assert scheduled_delivery.send_one(*args) == "accepted"
            assert not scheduled_delivery.dispatch()

    message, = emails
    assert message.to == [evidence.confirmed_email]
    assert reverse("registrations:start-registration") in message.body
    assert message.attachments[0].content == bytes(invoice.pdf_bytes)
    personal_id = evidence.member.personal_id
    assert personal_id not in message.subject + message.body
    with pymupdf.open(stream=message.attachments[0].content, filetype="pdf") as pdf:
        assert len(pdf) == 1
        text = " ".join(pdf[0].get_text().split())
    assert f"Personas kods: {personal_id}" in text
    assert f"p.k: {personal_id} (2026-05)" in text
    attempt = NativeInvoiceDeliveryAttempt.objects.get(document=invoice)
    assert attempt.status == "accepted"
    assert AuditEvent.objects.filter(
        action=AuditEvent.Action.NATIVE_INVOICE_DELIVERY,
        metadata__import_confirmation_id=evidence.pk,
    ).exists()


@pytest.mark.parametrize("change", ["email", "account", "guardian", "replacement", "disabled"])
def test_stale_import_confirmation_never_sends(imported_invoice, staff_client, monkeypatch, change):
    invoice, evidence = imported_invoice
    response, data = confirmation(staff_client, invoice)
    assert statuses(response) == {invoice.pk: "ready"}
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected SMTP"))
    account = evidence.guardian.parent_account
    if change == "replacement":
        evidence.replaced_at = timezone.now()
        evidence.save(update_fields=["replaced_at"])
    elif change == "guardian":
        other = ParentAccount.objects.create(email="other@example.org")
        guardian = type(evidence.guardian).objects.create(
            parent_account=other, first_name=evidence.guardian.first_name,
            family_name=evidence.guardian.family_name,
        )
        evidence.member.guardian = guardian
        evidence.member.save(update_fields=["guardian"])
    elif change == "email":
        account.email = "changed@example.org"
        account.save(update_fields=["email"])
    elif change == "account":
        account.email = "changed@example.org"
        account.save(update_fields=["email"])
        other = ParentAccount.objects.create(email=evidence.confirmed_email)
        evidence.guardian.parent_account = other
        evidence.guardian.save(update_fields=["parent_account"])
    else:
        account.is_active = False
        account.save(update_fields=["is_active"])
    staff_client.post(confirm_url(), data)
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_import_email_attestation_grants_no_pdf_access(imported_invoice, client):
    from apps.accounts.session import PARENT_ACCOUNT_SESSION_KEY

    invoice, evidence = imported_invoice
    account = evidence.guardian.parent_account
    url = reverse("billing:native-parent-download", args=[invoice.pk])
    assert client.get(url).status_code == 302
    session = client.session
    session[PARENT_ACCOUNT_SESSION_KEY] = account.pk
    session.save()
    assert client.get(url).status_code == 404

    consume_verification_code(account.email)
    response = client.get(url)
    assert response.status_code == 200
    assert response.content == bytes(invoice.pdf_bytes)

    other = ParentAccount.objects.create(email="other@example.org")
    consume_verification_code(other.email)
    session[PARENT_ACCOUNT_SESSION_KEY] = other.pk
    session.save()
    assert client.get(url).status_code == 404


def test_import_attestation_does_not_enable_test_dev_delivery(imported_invoice, settings):
    from datetime import UTC, datetime

    from tests.billing.test_native_delivery import make_document

    invoice, _ = imported_invoice
    settings.LOCAL_BILLING_ENABLED = False
    settings.NATIVE_INVOICE_SERIES = "TEST-DEV"
    settings.W2_DEV_SMTP_VERIFIED_FROM = datetime(2026, 1, 1, tzinfo=UTC)
    test_invoice = make_document(invoice.billing_record, series="TEST-DEV", number=2, month="2026-06")
    with pytest.raises(native_delivery.DeliveryRejected) as rejected:
        native_delivery.prepare(test_invoice, allow_smtp=True)
    assert rejected.value.code == "recipient_unverified"


def test_imported_guardian_reaches_invoice_through_email_verification(imported_invoice, client, monkeypatch):
    from apps.registrations import views
    from apps.registrations.models import RegistrationApplication

    invoice, evidence = imported_invoice
    delivered_codes = []
    monkeypatch.setattr(views, "send_one_time_code_email", lambda email, code: delivered_codes.append((email, code)))
    response = client.post(reverse("registrations:start-registration"), {"email": evidence.confirmed_email})
    assert response.status_code == 302
    assert response.url == reverse("accounts:verify-one-time-code")
    (recipient, code), = delivered_codes
    assert recipient == evidence.confirmed_email

    response = client.post(response.url, {"code": code}, follow=True)
    assert response.status_code == 200
    url = reverse("billing:native-parent-download", args=[invoice.pk])
    assert url.encode() in response.content
    pdf = client.get(url)
    assert pdf.status_code == 200
    assert pdf.content == bytes(invoice.pdf_bytes)
    assert not RegistrationApplication.objects.exists()


def test_revocation_after_reservation_holds_the_send(imported_invoice, sender, monkeypatch):
    invoice, evidence = imported_invoice
    original_send = native_delivery._send_and_record

    def revoke_before_send(*args, **kwargs):
        assert NativeInvoiceDeliveryAttempt.objects.filter(
            document=invoice, status=NativeInvoiceDeliveryAttempt.Status.PENDING,
        ).exists()
        ExternalMembership.objects.filter(pk=evidence.pk).update(replaced_at=timezone.now())
        original_send(*args, **kwargs)

    monkeypatch.setattr(native_delivery, "_send_and_record", revoke_before_send)
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected SMTP"))
    prepared = native_delivery.prepare(invoice, allow_smtp=True)
    with pytest.raises(native_delivery.DeliveryRejected) as rejected:
        native_delivery.deliver(invoice, actor=sender, expected_fingerprint=prepared.fingerprint())
    assert rejected.value.code == "recipient_unverified"
    assert NativeInvoiceDeliveryAttempt.objects.get(document=invoice).status == "pending"


def test_unlinked_record_cannot_use_import_attestation(imported_invoice):
    invoice, evidence = imported_invoice
    invoice.billing_record.external_membership = None
    with pytest.raises(native_delivery.DeliveryRejected) as exc:
        native_delivery.prepare(invoice, allow_smtp=True)
    assert exc.value.code == "recipient_unverified"


def test_verified_different_family_cannot_inherit_imported_invoice(imported_invoice):
    invoice, evidence = imported_invoice
    other = ParentAccount.objects.create(email="other@example.org")
    consume_verification_code(other.email)
    guardian = type(evidence.guardian).objects.create(
        parent_account=other, first_name=evidence.guardian.first_name,
        family_name=evidence.guardian.family_name,
    )
    member = invoice.billing_record.member
    member.guardian = guardian
    member.save(update_fields=["guardian"])
    assert not native_delivery.parent_can_read(invoice, other)
    with pytest.raises(native_delivery.DeliveryRejected) as exc:
        native_delivery.prepare(invoice, allow_smtp=True)
    assert exc.value.code == "recipient_unavailable"
