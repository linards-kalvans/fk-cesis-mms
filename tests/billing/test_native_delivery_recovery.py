"""Developer tests for W2 D3 synthetic delivery recovery.

The frozen black-box contract lives in ``tests/acceptance/w2_recovery``. These
tests cover the same behaviour at the service/view level plus the boundaries
review must be able to inspect: the distinct recovery capability, the
rejected-vs-ambiguous split (a legacy ``failed`` row is never retryable), the
deterministic ``VerifiedSinkRejection`` seam, the committed reservation + audit
before the sink, closure without fabricating acceptance, the stranded-pending
threshold, late acknowledgements, revalidation at execution time and redacted
audit/logs.

The module runs in ``transaction=True`` mode: reservations deliberately reject
ambient transactions, exactly like a real autocommit request.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.db import transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.billing import native_delivery
from apps.billing.models import (
    BillingRecord,
    MembershipPlan,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDeliveryEvent,
    NativeInvoiceDocument,
)
from apps.core.models import AuditEvent
from tests.support import make_guardian

pytestmark = pytest.mark.django_db(transaction=True)

PDF = b"%PDF-1.4\nsynthetic recovery unit-test invoice\n%%EOF\n"
FOREIGN_SECRETS = (
    "synthetic@example.invalid",
    "Līga Parauga",
    "Rūdis Paraugs",
    "https://club.example.invalid",
    "raw secret exception text",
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
    from apps.accounts.services import issue_one_time_code, verify_one_time_code

    code = issue_one_time_code(email)
    return verify_one_time_code(email, code)


def make_document(record, *, month="2026-05", number=1, pdf=PDF, series="TEST-W2"):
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
        sha256=hashlib.sha256(pdf).hexdigest(),
    )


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


@pytest.fixture
def staff():
    return get_user_model().objects.create_superuser(
        username="recovery-staff", email="staff@example.invalid"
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


def page_inputs(client, document):
    response = client.get(delivery_url(document))
    assert response.status_code == 200
    token = re.search(
        r'name="csrfmiddlewaretoken" value="([^"]+)"', response.content.decode()
    )
    assert token, "delivery page must carry a CSRF token"
    return response, token.group(1)


def deliver_once(client, document, *, side_effect):
    _, token = page_inputs(client, document)
    # ``unittest.mock.patch`` treats a falsy ``side_effect`` (``0``) as unset,
    # so a returned value is always wrapped in a callable.
    if not isinstance(side_effect, BaseException):
        value = side_effect

        def side_effect(*args, **kwargs):  # noqa: F811 — local wrapper
            return value

    with patch(
        "apps.billing.native_delivery.send_test_message", side_effect=side_effect
    ) as sink:
        response = client.post(
            delivery_url(document), {"csrfmiddlewaretoken": token}
        )
        assert sink.call_count == 1
    return response, attempt_of(document)


def attempt_of(document):
    return NativeInvoiceDeliveryAttempt.objects.get(document=document)


def rejected_document(client, document):
    deliver_once(
        client, document, side_effect=native_delivery.VerifiedSinkRejection()
    )
    attempt = attempt_of(document)
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.REJECTED
    return attempt


def recovery_post(client, document, action, attempt, *, token=None):
    _, fresh_token = page_inputs(client, document)
    return client.post(
        delivery_url(document),
        {
            "csrfmiddlewaretoken": token or fresh_token,
            "action": action,
            "attempt_id": str(attempt.pk),
        },
    )


def audit_outcomes():
    return [
        event.metadata["outcome"]
        for event in AuditEvent.objects.filter(
            action=AuditEvent.Action.NATIVE_INVOICE_DELIVERY
        ).order_by("pk")
    ]


# ---------------------------------------------------------------------------
# Capability and state predicates
# ---------------------------------------------------------------------------


def test_recovery_capability_is_distinct_from_delivery(scenario):
    assert Permission.objects.filter(
        codename="recover_native_invoice_delivery"
    ).exists()
    user = get_user_model().objects.create_user(
        username="recovery-only", is_staff=True
    )
    assert native_delivery.user_can_recover(user) is False
    user.user_permissions.add(
        Permission.objects.get(codename="recover_native_invoice_delivery")
    )
    reloaded = get_user_model().objects.get(pk=user.pk)
    assert native_delivery.user_can_recover(reloaded) is True
    assert native_delivery.user_can_deliver(reloaded) is False
    assert native_delivery.user_can_use_delivery_surface(reloaded) is True

    inactive = get_user_model().objects.create_user(
        username="recovery-inactive", is_staff=True, is_active=False
    )
    assert native_delivery.user_can_recover(inactive) is False
    assert native_delivery.user_can_recover(None) is False


@pytest.mark.parametrize(
    ("status", "retry", "close"),
    [
        (NativeInvoiceDeliveryAttempt.Status.PENDING, False, False),
        (NativeInvoiceDeliveryAttempt.Status.ACCEPTED, False, False),
        (NativeInvoiceDeliveryAttempt.Status.REJECTED, True, True),
        (NativeInvoiceDeliveryAttempt.Status.FAILED, False, True),
        (NativeInvoiceDeliveryAttempt.Status.UNKNOWN, False, True),
        (NativeInvoiceDeliveryAttempt.Status.CLOSED, False, False),
    ],
)
def test_only_a_proven_rejection_is_retryable_and_ambiguity_is_closable(
    status, retry, close
):
    attempt = NativeInvoiceDeliveryAttempt(status=status, created_at=timezone.now())
    assert native_delivery.retry_allowed(attempt) is retry
    assert (native_delivery.close_blocked_reason(attempt) == "") is close


def test_stranded_pending_threshold_is_thirty_days(scenario):
    document = make_document(scenario)
    attempt = NativeInvoiceDeliveryAttempt.objects.create(document=document)
    assert native_delivery.STRANDED_PENDING_DAYS == 30
    assert native_delivery.is_stranded(attempt) is False
    assert native_delivery.close_blocked_reason(attempt) == "pending_not_stranded"

    NativeInvoiceDeliveryAttempt.objects.filter(pk=attempt.pk).update(
        created_at=timezone.now() - timedelta(days=29, hours=23)
    )
    attempt.refresh_from_db()
    assert native_delivery.is_stranded(attempt) is False

    NativeInvoiceDeliveryAttempt.objects.filter(pk=attempt.pk).update(
        created_at=timezone.now() - timedelta(days=30, minutes=1)
    )
    attempt.refresh_from_db()
    assert native_delivery.is_stranded(attempt) is True
    assert native_delivery.close_blocked_reason(attempt) == ""


def test_actions_need_the_capabilities(scenario, staff):
    document = make_document(scenario)
    attempt = NativeInvoiceDeliveryAttempt.objects.create(
        document=document, status=NativeInvoiceDeliveryAttempt.Status.REJECTED
    )
    recoverer = get_user_model().objects.create_user(
        username="actions-recoverer", is_staff=True
    )
    recoverer.user_permissions.add(
        Permission.objects.get(codename="recover_native_invoice_delivery")
    )
    recoverer = get_user_model().objects.get(pk=recoverer.pk)
    # Recovery-only may close, never retry.
    assert native_delivery.recovery_actions(attempt, recoverer) == {
        "can_retry": False,
        "can_close": True,
    }
    assert native_delivery.recovery_actions(attempt, staff) == {
        "can_retry": True,
        "can_close": True,
    }
    deliverer = get_user_model().objects.create_user(
        username="actions-deliverer", is_staff=True
    )
    deliverer.user_permissions.add(
        Permission.objects.get(codename="deliver_native_invoice")
    )
    deliverer = get_user_model().objects.get(pk=deliverer.pk)
    assert native_delivery.recovery_actions(attempt, deliverer) == {
        "can_retry": False,
        "can_close": False,
    }


# ---------------------------------------------------------------------------
# Proven rejection and explicit retry
# ---------------------------------------------------------------------------


def test_verified_rejection_is_recorded_and_never_auto_retried(
    scenario, staff_client
):
    document = make_document(scenario)
    response, attempt = deliver_once(
        staff_client,
        document,
        side_effect=native_delivery.VerifiedSinkRejection(),
    )
    assert response.status_code == 302
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.REJECTED
    assert attempt.outcome_code == "sink_verified_rejection"
    assert attempt.finished_at is not None
    assert audit_outcomes() == ["reserved", "rejected"]
    assert list(
        attempt.events.values_list("kind", flat=True)
    ) == ["reserved", "rejected"]
    content = page_inputs(staff_client, document)[0].content.decode().lower()
    assert "rejected" in content

    # A plain replay of the confirmation never sends again.
    _, token = page_inputs(staff_client, document)
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        replay = staff_client.post(
            delivery_url(document), {"csrfmiddlewaretoken": token}
        )
        sink.assert_not_called()
    assert replay.status_code == 302
    assert attempt_of(document).status == NativeInvoiceDeliveryAttempt.Status.REJECTED


def test_retry_reserves_audits_then_sends_the_same_canonical_message_and_replays(
    scenario, staff_client
):
    document = make_document(scenario)
    attempt = rejected_document(staff_client, document)
    before = AuditEvent.objects.filter(
        action=AuditEvent.Action.NATIVE_INVOICE_DELIVERY
    ).count()
    seen = {}

    def sink(message):
        assert not transaction.get_connection().in_atomic_block
        assert (
            AuditEvent.objects.filter(
                action=AuditEvent.Action.NATIVE_INVOICE_DELIVERY
            ).count()
            > before
        )
        assert attempt_of(document).status == NativeInvoiceDeliveryAttempt.Status.PENDING
        seen["to"] = message.to
        seen["attachment"] = message.attachments[0][1]
        return 1

    with patch(
        "apps.billing.native_delivery.send_test_message", side_effect=sink
    ) as mock:
        response = recovery_post(staff_client, document, "retry", attempt)
        assert response.status_code == 302
        # Replay never sends again.
        replay = recovery_post(staff_client, document, "retry", attempt)
        assert replay.status_code == 409
        assert mock.call_count == 1

    assert seen["to"] == ["synthetic@example.invalid"]
    assert seen["attachment"] == PDF
    assert NativeInvoiceDeliveryAttempt.objects.filter(document=document).count() == 1
    settled = attempt_of(document)
    assert settled.pk == attempt.pk
    assert settled.status == NativeInvoiceDeliveryAttempt.Status.ACCEPTED
    assert audit_outcomes() == ["reserved", "rejected", "retry_reserved", "accepted"]
    assert list(settled.events.values_list("kind", flat=True)) == [
        "reserved",
        "rejected",
        "reserved",
        "accepted",
    ]
    content = page_inputs(staff_client, document)[0].content.decode().lower()
    assert "rejected" in content and "synthetic" in content and "accepted" in content
    # The retry is a synthetic acceptance for the same stored, verified PDF.
    assert settled.events.filter(kind="accepted").get().token == "synthetic accepted"
    assert hashlib.sha256(PDF).hexdigest() == document.sha256
    owner = parent_client(scenario.member.guardian.parent_account)
    download = owner.get(parent_url(document))
    assert download.status_code == 200 and body(download) == PDF
    assert "no-store" in download.get("Cache-Control", "")


def test_retry_reservation_audit_failure_rolls_back_intact(
    scenario, staff_client
):
    document = make_document(scenario)
    attempt = rejected_document(staff_client, document)
    events_before = list(attempt.events.values_list("pk", flat=True))
    _, token = page_inputs(staff_client, document)
    with patch(
        "apps.billing.native_delivery._audit_delivery", return_value=False
    ), patch("apps.billing.native_delivery.send_test_message") as sink:
        response = staff_client.post(
            delivery_url(document),
            {
                "csrfmiddlewaretoken": token,
                "action": "retry",
                "attempt_id": str(attempt.pk),
            },
        )
        sink.assert_not_called()
    assert response.status_code == 409
    attempt.refresh_from_db()
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.REJECTED
    assert attempt.finished_at is not None
    assert NativeInvoiceDeliveryAttempt.objects.filter(document=document).count() == 1
    assert list(attempt.events.values_list("pk", flat=True)) == events_before
    assert mail.outbox == []


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (RuntimeError("raw secret exception text"), "failed"),
        (0, "unknown"),
    ],
)
def test_ambiguous_outcomes_are_never_retried(
    scenario, staff_client, result, expected
):
    document = make_document(scenario)
    _, attempt = deliver_once(staff_client, document, side_effect=result)
    assert attempt.status == expected
    assert native_delivery.retry_allowed(attempt) is False
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        response = recovery_post(staff_client, document, "retry", attempt)
        sink.assert_not_called()
    assert response.status_code == 409
    assert attempt_of(document).status == expected


def test_legacy_failed_row_never_becomes_retryable(scenario, staff_client):
    document = make_document(scenario)
    # A pre-recovery row created directly with the legacy exception outcome.
    attempt = NativeInvoiceDeliveryAttempt.objects.create(
        document=document,
        status=NativeInvoiceDeliveryAttempt.Status.FAILED,
        outcome_code="sink_exception",
    )
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        response = recovery_post(staff_client, document, "retry", attempt)
        sink.assert_not_called()
    assert response.status_code == 409
    assert attempt_of(document).status == NativeInvoiceDeliveryAttempt.Status.FAILED


def test_retry_revalidates_series_recipient_origin_and_pdf(
    scenario, staff_client, settings
):
    document = make_document(scenario)
    attempt = rejected_document(staff_client, document)
    account = scenario.member.guardian.parent_account

    def refusal(**overrides):
        original = {}
        for field, value in overrides.items():
            if field == "settings":
                original[field] = getattr(settings, value[0])
                setattr(settings, value[0], value[1])
            else:
                original[field] = getattr(document, field)
                setattr(document, field, value)
                document.save(update_fields=[field])
        try:
            with patch("apps.billing.native_delivery.send_test_message") as sink:
                response = recovery_post(staff_client, document, "retry", attempt)
                sink.assert_not_called()
            assert response.status_code in (409, 422)
            attempt.refresh_from_db()
            assert attempt.status == NativeInvoiceDeliveryAttempt.Status.REJECTED
        finally:
            for field, value in overrides.items():
                if field == "settings":
                    setattr(settings, value[0], original[field])
                else:
                    setattr(document, field, original[field])
                    document.save(update_fields=[field])

    refusal(series="LIVE")
    refusal(pdf_bytes=b"tampered")
    refusal(**{"settings": ("SITE_URL", "http://club.example.invalid")})
    account.email = "live@example.com"
    account.save(update_fields=["email"])
    try:
        with patch("apps.billing.native_delivery.send_test_message") as sink:
            response = recovery_post(staff_client, document, "retry", attempt)
            sink.assert_not_called()
        assert response.status_code in (409, 422)
    finally:
        account.email = "synthetic@example.invalid"
        account.save(update_fields=["email"])


def test_retry_requires_both_capabilities_and_the_gate(scenario, staff_client, settings):
    document = make_document(scenario)
    attempt = rejected_document(staff_client, document)
    url = delivery_url(document)
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        recoverer = get_user_model().objects.create_user(
            username="retry-recoverer", is_staff=True
        )
        recoverer.user_permissions.add(
            Permission.objects.get(codename="recover_native_invoice_delivery")
        )
        recoverer_client = Client(enforce_csrf_checks=True)
        recoverer_client.force_login(recoverer)
        _, token = page_inputs(staff_client, document)
        recoverer_client.cookies["csrftoken"] = token
        denied = recoverer_client.post(
            url,
            {
                "csrfmiddlewaretoken": token,
                "action": "retry",
                "attempt_id": str(attempt.pk),
            },
        )
        assert denied.status_code in (403, 404)

        deliverer = get_user_model().objects.create_user(
            username="retry-deliverer", is_staff=True
        )
        deliverer.user_permissions.add(
            Permission.objects.get(codename="deliver_native_invoice")
        )
        deliverer_client = Client(enforce_csrf_checks=True)
        deliverer_client.force_login(deliverer)
        deliverer_client.cookies["csrftoken"] = token
        assert deliverer_client.post(
            url,
            {
                "csrfmiddlewaretoken": token,
                "action": "close",
                "attempt_id": str(attempt.pk),
            },
        ).status_code in (403, 404)

        settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
        assert staff_client.post(
            url,
            {
                "csrfmiddlewaretoken": token,
                "action": "retry",
                "attempt_id": str(attempt.pk),
            },
        ).status_code in (403, 404, 409)
        settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
        sink.assert_not_called()
    assert attempt_of(document).status == NativeInvoiceDeliveryAttempt.Status.REJECTED


def test_retry_and_close_refuse_an_enclosing_transaction(scenario, staff):
    document = make_document(scenario)
    attempt = NativeInvoiceDeliveryAttempt.objects.create(
        document=document, status=NativeInvoiceDeliveryAttempt.Status.REJECTED
    )
    with transaction.atomic():
        with pytest.raises(native_delivery.DeliveryRejected) as retry_exc:
            native_delivery.retry_attempt(document.pk, attempt_id=attempt.pk, actor=staff)
        with pytest.raises(native_delivery.DeliveryRejected) as close_exc:
            native_delivery.close_attempt(document.pk, attempt_id=attempt.pk, actor=staff)
    assert retry_exc.value.code == "ambient_transaction"
    assert close_exc.value.code == "ambient_transaction"
    attempt.refresh_from_db()
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.REJECTED


# ---------------------------------------------------------------------------
# Explicit closure, ambiguity, late acknowledgement and redaction
# ---------------------------------------------------------------------------


def test_close_is_explicit_no_send_no_acceptance_and_audited(
    scenario, staff_client, caplog
):
    document = make_document(scenario)
    owner = parent_client(scenario.member.guardian.parent_account)
    with caplog.at_level("DEBUG"):
        _, attempt = deliver_once(
            staff_client,
            document,
            side_effect=RuntimeError("raw secret exception text"),
        )
        assert attempt.status == NativeInvoiceDeliveryAttempt.Status.FAILED
        with patch("apps.billing.native_delivery.send_test_message") as sink:
            response = recovery_post(staff_client, document, "close", attempt)
            assert sink.call_count == 0
            again = recovery_post(staff_client, document, "close", attempt)
        assert again.status_code == 409

    assert response.status_code == 302
    closed = attempt_of(document)
    assert closed.status == NativeInvoiceDeliveryAttempt.Status.CLOSED
    assert closed.outcome_code == "closed_without_send"
    assert audit_outcomes() == ["reserved", "failed", "closed"]
    assert list(closed.events.values_list("kind", flat=True)) == [
        "reserved",
        "failed",
        "closed",
    ]
    content = page_inputs(staff_client, document)[0].content.decode().lower()
    assert "closed" in content
    assert "accepted" not in content
    # Closure never fabricates acceptance: the parent still cannot read.
    assert owner.get(parent_url(document)).status_code == 404
    assert owner.get(reverse("registrations:parent-portal")).status_code == 200
    assert parent_url(document) not in owner.get(
        reverse("registrations:parent-portal")
    ).content.decode()

    evidence = (
        repr(
            list(
                AuditEvent.objects.filter(
                    action=AuditEvent.Action.NATIVE_INVOICE_DELIVERY
                ).values()
            )
        )
        + repr(
            list(
                NativeInvoiceDeliveryEvent.objects.filter(attempt=closed).values()
            )
        )
        + caplog.text
    )
    for secret in FOREIGN_SECRETS:
        assert secret not in evidence
    for event in AuditEvent.objects.filter(
        action=AuditEvent.Action.NATIVE_INVOICE_DELIVERY
    ):
        assert set(event.metadata) == {"series", "number", "covered_month", "outcome"}


def test_fresh_pending_cannot_close_but_stranded_pending_can(scenario, staff_client):
    document = make_document(scenario)
    attempt = NativeInvoiceDeliveryAttempt.objects.create(document=document)
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        refused = recovery_post(staff_client, document, "close", attempt)
        assert refused.status_code == 409
        attempt.refresh_from_db()
        assert attempt.status == NativeInvoiceDeliveryAttempt.Status.PENDING
        assert "closed" not in page_inputs(staff_client, document)[0].content.decode().lower()

        NativeInvoiceDeliveryAttempt.objects.filter(pk=attempt.pk).update(
            created_at=timezone.now() - timedelta(days=30, minutes=1)
        )
        accepted = recovery_post(staff_client, document, "close", attempt)
        assert accepted.status_code == 302
        sink.assert_not_called()
    attempt.refresh_from_db()
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.CLOSED
    assert "closed" in page_inputs(staff_client, document)[0].content.decode().lower()


def test_late_acknowledgement_is_preserved_and_never_resends(scenario, staff_client):
    document = make_document(scenario)
    owner = parent_client(scenario.member.guardian.parent_account)
    attempt = rejected_document(staff_client, document)
    recovery_post(staff_client, document, "close", attempt)
    assert attempt_of(document).status == NativeInvoiceDeliveryAttempt.Status.CLOSED
    assert owner.get(parent_url(document)).status_code == 404

    # A genuine acknowledgement from the sink is stronger evidence than the
    # staff closure: it stays visible and grants the owning parent access.
    native_delivery._settle(
        attempt, NativeInvoiceDeliveryAttempt.Status.ACCEPTED, ""
    )
    attempt.refresh_from_db()
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.ACCEPTED
    assert list(attempt.events.values_list("kind", flat=True))[-1] == "accepted"
    content = page_inputs(staff_client, document)[0].content.decode().lower()
    assert "accepted" in content and "closed" in content
    assert owner.get(parent_url(document)).status_code == 200

    # A late acceptance never downgrades, and never triggers another send.
    native_delivery._settle(
        attempt, NativeInvoiceDeliveryAttempt.Status.FAILED, "sink_exception"
    )
    attempt.refresh_from_db()
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.ACCEPTED
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        assert recovery_post(staff_client, document, "retry", attempt).status_code == 409
        assert recovery_post(staff_client, document, "close", attempt).status_code == 409
        sink.assert_not_called()


def test_close_audit_failure_rolls_back(scenario, staff_client):
    document = make_document(scenario)
    attempt = rejected_document(staff_client, document)
    _, token = page_inputs(staff_client, document)
    with patch.object(native_delivery, "_audit_delivery", return_value=False):
        response = staff_client.post(
            delivery_url(document),
            {
                "csrfmiddlewaretoken": token,
                "action": "close",
                "attempt_id": str(attempt.pk),
            },
        )
    assert response.status_code == 409
    attempt.refresh_from_db()
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.REJECTED
    assert list(attempt.events.values_list("kind", flat=True)) == [
        "reserved",
        "rejected",
    ]


def test_unknown_action_and_attempt_are_refused(scenario, staff_client):
    document = make_document(scenario)
    attempt = rejected_document(staff_client, document)
    _, token = page_inputs(staff_client, document)
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        assert staff_client.post(
            delivery_url(document),
            {
                "csrfmiddlewaretoken": token,
                "action": "delete",
                "attempt_id": str(attempt.pk),
            },
        ).status_code == 400
        assert staff_client.post(
            delivery_url(document),
            {
                "csrfmiddlewaretoken": token,
                "action": "retry",
                "attempt_id": str(attempt.pk + 100),
            },
        ).status_code == 409
        assert staff_client.post(
            delivery_url(document),
            {"csrfmiddlewaretoken": token, "action": "close"},
        ).status_code == 409
        sink.assert_not_called()
    assert attempt_of(document).status == NativeInvoiceDeliveryAttempt.Status.REJECTED


def test_hub_billing_page_links_the_delivery_history_in_every_state(
    scenario, staff_client
):
    from apps.agreements.models import Agreement
    from apps.registrations.models import RegistrationApplication

    application = RegistrationApplication.objects.create(
        approved_member=scenario.member
    )
    Agreement.objects.create(
        member=scenario.member,
        generated_at=timezone.now(),
        billing_plan=scenario.plan,
        first_billing_month="2026-01",
    )
    document = make_document(scenario)
    link = reverse(
        "admin_hub:native-delivery", args=[application.pk, document.pk]
    )
    billing = reverse("admin_hub:billing", args=[application.pk])
    assert link in staff_client.get(billing).content.decode()

    deliver_once(
        staff_client,
        document,
        side_effect=native_delivery.VerifiedSinkRejection(),
    )
    issued = staff_client.get(billing).content.decode()
    assert link in issued
    assert "rejected" in issued.lower()


# ---------------------------------------------------------------------------
# One permitted retry, reservation aging and atomic settlement
# ---------------------------------------------------------------------------


def test_retry_is_permitted_at_most_once_even_when_the_retry_is_rejected(
    scenario, staff_client, staff
):
    document = make_document(scenario)
    attempt = rejected_document(staff_client, document)
    assert attempt.requested_by_id == staff.pk
    assert attempt.retried_at is None

    # A different authorized actor performs the one permitted retry, and that
    # retry is itself refused before acceptance.
    other = get_user_model().objects.create_superuser(
        username="second-retry-staff",
        email="second@example.invalid",
    )
    other_client = Client(enforce_csrf_checks=True)
    other_client.force_login(other)
    with patch(
        "apps.billing.native_delivery.send_test_message",
        side_effect=native_delivery.VerifiedSinkRejection(),
    ) as sink:
        response = recovery_post(other_client, document, "retry", attempt)
        assert sink.call_count == 1
    assert response.status_code == 302

    retried = attempt_of(document)
    assert retried.pk == attempt.pk
    assert retried.status == NativeInvoiceDeliveryAttempt.Status.REJECTED
    assert retried.retried_at is not None
    # The original requester is preserved: the retry actor is only in history.
    assert retried.requested_by_id == staff.pk
    assert native_delivery.retry_allowed(retried) is False
    assert native_delivery.recovery_actions(retried, staff)["can_retry"] is False
    assert "retry" not in _action_values(
        page_inputs(staff_client, document)[0].content.decode()
    )

    # Replaying the same original intent id never invokes another send.
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        assert recovery_post(staff_client, document, "retry", attempt).status_code == 409
        sink.assert_not_called()
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        with pytest.raises(native_delivery.DeliveryRejected) as exc:
            native_delivery.retry_attempt(
                document.pk, attempt_id=attempt.pk, actor=staff
            )
        sink.assert_not_called()
    assert exc.value.code == "retry_not_allowed"
    assert NativeInvoiceDeliveryAttempt.objects.filter(document=document).count() == 1
    assert list(retried.events.values_list("kind", flat=True)) == [
        "reserved",
        "rejected",
        "reserved",
        "rejected",
    ]


def _action_values(html: str) -> set[str]:
    return set(re.findall(r'name="action"\s+value="([^"]+)"', html))


def test_fresh_retry_of_an_old_intent_is_not_stranded(scenario, staff_client):
    document = make_document(scenario)
    attempt = rejected_document(staff_client, document)
    old = timezone.now() - timedelta(days=45)
    NativeInvoiceDeliveryAttempt.objects.filter(pk=attempt.pk).update(
        created_at=old, reserved_at=old
    )
    # The retry reserves the intent; simulate the crash window right after that
    # committed reservation by not running the sink settlement.
    with patch("apps.billing.native_delivery._send_and_record") as send:
        response = recovery_post(staff_client, document, "retry", attempt)
        assert response.status_code == 302
        send.assert_called_once()
    pending = attempt_of(document)
    assert pending.status == NativeInvoiceDeliveryAttempt.Status.PENDING
    assert pending.retried_at is not None
    # The age is measured from the fresh reservation, not the old intent.
    assert pending.reserved_at is not None and pending.reserved_at > old
    assert native_delivery.is_stranded(pending) is False
    assert native_delivery.close_blocked_reason(pending) == "pending_not_stranded"

    with patch("apps.billing.native_delivery.send_test_message") as sink:
        refused = recovery_post(staff_client, document, "close", pending)
        sink.assert_not_called()
    assert refused.status_code == 409
    assert "closed" not in page_inputs(staff_client, document)[0].content.decode().lower()

    # Only after the *current* reservation is itself older than the threshold.
    NativeInvoiceDeliveryAttempt.objects.filter(pk=pending.pk).update(
        reserved_at=timezone.now() - timedelta(days=30, minutes=1)
    )
    pending.refresh_from_db()
    assert native_delivery.is_stranded(pending) is True
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        accepted = recovery_post(staff_client, document, "close", pending)
        sink.assert_not_called()
    assert accepted.status_code == 302
    assert attempt_of(document).status == NativeInvoiceDeliveryAttempt.Status.CLOSED
    assert "closed" in page_inputs(staff_client, document)[0].content.decode().lower()


def test_settle_is_atomic_and_terminal_outcomes_are_preserved(scenario, staff):
    # 1) State and history commit together: a failing history write rolls back.
    doc1 = make_document(scenario, month="2026-05", number=1)
    a1 = NativeInvoiceDeliveryAttempt.objects.create(document=doc1)
    with patch.object(
        native_delivery, "_record_event", side_effect=RuntimeError("history failed")
    ):
        with pytest.raises(RuntimeError):
            native_delivery._settle(a1, "accepted", "")
    a1.refresh_from_db()
    assert a1.status == NativeInvoiceDeliveryAttempt.Status.PENDING
    assert not a1.events.exists()

    # 2) A closed attempt is never reopened by a late ambiguous/rejected result.
    doc2 = make_document(scenario, month="2026-06", number=2)
    a2 = NativeInvoiceDeliveryAttempt.objects.create(
        document=doc2,
        status=NativeInvoiceDeliveryAttempt.Status.FAILED,
        outcome_code="sink_exception",
        requested_by=staff,
    )
    native_delivery.close_attempt(doc2.pk, attempt_id=a2.pk, actor=staff)
    a2.refresh_from_db()
    assert a2.status == NativeInvoiceDeliveryAttempt.Status.CLOSED
    for outcome, code in (
        ("unknown", "sink_uncertain"),
        ("failed", "sink_exception"),
        ("rejected", "sink_verified_rejection"),
    ):
        native_delivery._settle(a2, outcome, code)
        a2.refresh_from_db()
        assert a2.status == NativeInvoiceDeliveryAttempt.Status.CLOSED
    # The legacy row had no history, so its prior classification was kept.
    assert list(a2.events.values_list("kind", flat=True)) == ["failed", "closed"]

    # 3) A genuine late acceptance is preserved and keeps the closure evidence;
    #    nothing downgrades it afterwards.
    native_delivery._settle(a2, "accepted", "")
    a2.refresh_from_db()
    assert a2.status == NativeInvoiceDeliveryAttempt.Status.ACCEPTED
    assert list(a2.events.values_list("kind", flat=True)) == [
        "failed",
        "closed",
        "accepted",
    ]
    native_delivery._settle(a2, "failed", "sink_exception")
    native_delivery._settle(a2, "rejected", "sink_verified_rejection")
    native_delivery._settle(a2, "accepted", "")
    a2.refresh_from_db()
    assert a2.status == NativeInvoiceDeliveryAttempt.Status.ACCEPTED
    assert list(a2.events.values_list("kind", flat=True)) == [
        "failed",
        "closed",
        "accepted",
    ]

    # 4) Acceptance is never downgraded by a late ambiguous/rejected outcome.
    doc3 = make_document(scenario, month="2026-08", number=3)
    a3 = NativeInvoiceDeliveryAttempt.objects.create(document=doc3)
    native_delivery._settle(a3, "accepted", "")
    for outcome, code in (
        ("failed", "sink_exception"),
        ("unknown", "sink_uncertain"),
        ("rejected", "sink_verified_rejection"),
    ):
        native_delivery._settle(a3, outcome, code)
        a3.refresh_from_db()
        assert a3.status == NativeInvoiceDeliveryAttempt.Status.ACCEPTED
    assert list(a3.events.values_list("kind", flat=True)) == ["accepted"]


def test_closing_a_legacy_row_preserves_prior_classification(
    scenario, staff_client
):
    document = make_document(scenario)
    attempt = NativeInvoiceDeliveryAttempt.objects.create(
        document=document,
        status=NativeInvoiceDeliveryAttempt.Status.FAILED,
        outcome_code="sink_exception",
    )
    assert not attempt.events.exists()
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        response = recovery_post(staff_client, document, "close", attempt)
        sink.assert_not_called()
    assert response.status_code == 302
    attempt.refresh_from_db()
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.CLOSED
    assert attempt.outcome_code == "closed_without_send"
    assert list(attempt.events.values_list("kind", "outcome_code")) == [
        ("failed", "sink_exception"),
        ("closed", "closed_without_send"),
    ]
    content = page_inputs(staff_client, document)[0].content.decode().lower()
    assert "failed" in content and "closed" in content
    assert "accepted" not in content


def test_recovery_only_viewer_gets_a_redacted_recipient(
    scenario, staff_client
):
    document = make_document(scenario)
    attempt = rejected_document(staff_client, document)
    staff_content = page_inputs(staff_client, document)[0].content.decode()
    assert "synthetic@example.invalid" in staff_content

    viewer = get_user_model().objects.create_user(
        username="redacted-viewer", is_staff=True
    )
    viewer.user_permissions.add(
        Permission.objects.get(codename="recover_native_invoice_delivery")
    )
    viewer_client = Client(enforce_csrf_checks=True)
    viewer_client.force_login(viewer)
    response = viewer_client.get(delivery_url(document))
    assert response.status_code == 200
    content = response.content.decode()
    assert "synthetic@example.invalid" not in content
    assert "rejected" in content.lower()
    token = re.search(
        r'name="csrfmiddlewaretoken" value="([^"]+)"', content
    ).group(1)
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        closed = viewer_client.post(
            delivery_url(document),
            {
                "csrfmiddlewaretoken": token,
                "action": "close",
                "attempt_id": str(attempt.pk),
            },
        )
        sink.assert_not_called()
    assert closed.status_code == 302
    after = viewer_client.get(delivery_url(document))
    assert "synthetic@example.invalid" not in after.content.decode()
    attempt.refresh_from_db()
    assert attempt.status == NativeInvoiceDeliveryAttempt.Status.CLOSED


# ---------------------------------------------------------------------------
# Recovery-only discovery: Hub billing page and Django billing-record admin
# ---------------------------------------------------------------------------


def _hub_application(record):
    from apps.agreements.models import Agreement
    from apps.registrations.models import RegistrationApplication

    application = RegistrationApplication.objects.create(
        approved_member=record.member
    )
    record.agreement = Agreement.objects.create(
        member=record.member,
        generated_at=timezone.now(),
        state=Agreement.State.SIGNED,
        signed_at=timezone.now(),
        billing_plan=record.plan,
        first_billing_month="2026-01",
    )
    record.save(update_fields=["agreement"])
    return application


def _permission_user(username, *codenames):
    user = get_user_model().objects.create_user(username=username, is_staff=True)
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(codename=codename))
    user = get_user_model().objects.get(pk=user.pk)
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    return user, client


def _issue_document(record, *, month, number, series="TEST-W2", attempt_status=None):
    document = make_document(record, month=month, number=number, series=series)
    attempt = None
    if attempt_status is not None:
        attempt = NativeInvoiceDeliveryAttempt.objects.create(
            document=document,
            status=attempt_status,
            outcome_code="sink_verified_rejection"
            if attempt_status == "rejected"
            else "",
        )
    return document, attempt


def test_recovery_only_hub_discovery_is_narrow_and_gated(
    scenario, staff_client, settings
):
    from django.urls import reverse

    application = _hub_application(scenario)
    with_attempt, _ = _issue_document(
        scenario,
        month="2026-05",
        number=1,
        attempt_status=NativeInvoiceDeliveryAttempt.Status.REJECTED,
    )
    without_attempt, _ = _issue_document(scenario, month="2026-06", number=2)
    hub_billing = reverse("admin_hub:billing", args=[application.pk])

    def hub_url(name, document):
        return reverse("admin_hub:native-" + name, args=[application.pk, document.pk])

    # Issuers can preview pending months on a TEST-only record.
    _issue_user, issuer_client = _permission_user(
        "hub-issuer",
        "issue_native_invoice",
        "recover_native_invoice_delivery",
    )
    issuer_content = issuer_client.get(hub_billing).content.decode()
    assert hub_url("preview", scenario) in issuer_content
    assert hub_url("delivery", with_attempt) in issuer_content
    assert hub_url("delivery", without_attempt) in issuer_content
    assert hub_url("download", with_attempt) in issuer_content

    live_with_attempt, _ = _issue_document(
        scenario,
        month="2026-08",
        number=3,
        series="LIVE",
        attempt_status=NativeInvoiceDeliveryAttempt.Status.REJECTED,
    )
    _user, client = _permission_user(
        "hub-recovery-only", "recover_native_invoice_delivery"
    )
    content = client.get(hub_billing).content.decode()
    assert "Piegādes vēsture" in content
    assert hub_url("delivery", with_attempt) in content
    assert hub_url("delivery", without_attempt) not in content
    assert hub_url("delivery", live_with_attempt) not in content
    # No issuance preview, no PDF download, no initial-send link anywhere.
    assert hub_url("preview", scenario) not in content
    assert "Priekšskatīt rēķinu" not in content
    assert "native-download" not in content and "Lejupielādēt PDF" not in content
    assert "Piegādāt testa rēķinu" not in content

    # The linked history page is reachable and shows the attempt state.
    history = client.get(hub_url("delivery", with_attempt))
    assert history.status_code == 200
    assert "rejected" in history.content.decode().lower()
    assert "synthetic@example.invalid" not in history.content.decode()
    # A staff member with no recovery capability sees none of it.
    _none, plain = _permission_user("hub-no-recovery")
    plain_content = plain.get(hub_billing).content.decode()
    assert "Piegādes vēsture" not in plain_content
    assert hub_url("delivery", with_attempt) not in plain_content

    # With the local gate off the recovery history disappears entirely.
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    gated = client.get(hub_billing).content.decode()
    assert hub_url("delivery", with_attempt) not in gated
    assert "Piegādes vēsture" not in gated

    # Mixed history blocks new issuance but preserves scoped recovery access.
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    mixed = issuer_client.get(hub_billing).content.decode()
    assert hub_url("preview", scenario) not in mixed
    assert "citas sērijas rēķins" in mixed
    assert hub_url("delivery", with_attempt) in mixed
    assert hub_url("download", live_with_attempt) not in mixed


def test_recovery_only_django_admin_billing_record_discovery(
    scenario, settings
):
    from django.urls import reverse

    document_with_attempt, _ = _issue_document(
        scenario,
        month="2026-05",
        number=1,
        attempt_status=NativeInvoiceDeliveryAttempt.Status.FAILED,
    )
    document_without_attempt, _ = _issue_document(scenario, month="2026-06", number=2)
    live_with_attempt, _ = _issue_document(
        scenario,
        month="2026-08",
        number=3,
        series="LIVE",
        attempt_status=NativeInvoiceDeliveryAttempt.Status.FAILED,
    )
    change_url = reverse("admin:billing_billingrecord_change", args=[scenario.pk])

    def delivery_url(document):
        return reverse("billing:native-delivery", args=[document.pk])

    _user, client = _permission_user(
        "admin-recovery-only",
        "view_billingrecord",
        "recover_native_invoice_delivery",
    )
    page = client.get(change_url)
    assert page.status_code == 200
    content = page.content.decode()
    assert delivery_url(document_with_attempt) in content
    assert delivery_url(document_without_attempt) not in content
    assert delivery_url(live_with_attempt) not in content
    # No issuance/PDF links are widened for a recovery-only viewer.
    assert reverse("billing:native-download", args=[document_with_attempt.pk]) not in content
    assert reverse("billing:native-preview", args=[scenario.pk]) not in content

    # The recovery-only viewer can open the linked history page.
    history = client.get(delivery_url(document_with_attempt))
    assert history.status_code == 200
    assert "failed" in history.content.decode().lower()

    # Gate off: the recovery block disappears.
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    gated = client.get(change_url).content.decode()
    assert delivery_url(document_with_attempt) not in gated

    # Without the billing-record view permission the admin page stays closed.
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    _denied_user, denied = _permission_user(
        "admin-recovery-no-view", "recover_native_invoice_delivery"
    )
    assert denied.get(change_url).status_code == 403


def test_attempt_from_another_invoice_is_refused(scenario, staff_client, staff):
    document = make_document(scenario, month="2026-05", number=1)
    other_document = make_document(scenario, month="2026-06", number=2)
    other_attempt = NativeInvoiceDeliveryAttempt.objects.create(
        document=other_document,
        status=NativeInvoiceDeliveryAttempt.Status.REJECTED,
        outcome_code="sink_verified_rejection",
        requested_by=staff,
    )
    other_events_before = list(other_attempt.events.values_list("pk", flat=True))
    _, token = page_inputs(staff_client, document)
    for action in ("retry", "close"):
        with patch("apps.billing.native_delivery.send_test_message") as sink:
            response = staff_client.post(
                delivery_url(document),
                {
                    "csrfmiddlewaretoken": token,
                    "action": action,
                    "attempt_id": str(other_attempt.pk),
                },
            )
            sink.assert_not_called()
        assert response.status_code == 409
    other_attempt.refresh_from_db()
    assert other_attempt.status == NativeInvoiceDeliveryAttempt.Status.REJECTED
    assert list(other_attempt.events.values_list("pk", flat=True)) == other_events_before
    assert not NativeInvoiceDeliveryAttempt.objects.filter(document=document).exists()

    with patch("apps.billing.native_delivery.send_test_message") as sink:
        with pytest.raises(native_delivery.DeliveryRejected) as exc:
            native_delivery.retry_attempt(
                document.pk, attempt_id=other_attempt.pk, actor=staff
            )
        sink.assert_not_called()
    assert exc.value.code == "unknown_attempt"
    with pytest.raises(native_delivery.DeliveryRejected) as close_exc:
        native_delivery.close_attempt(
            document.pk, attempt_id=other_attempt.pk, actor=staff
        )
    assert close_exc.value.code == "unknown_attempt"


def test_recovery_only_history_get_is_limited_to_test_documents_with_attempts(
    scenario, staff_client, settings
):
    from django.urls import reverse

    from apps.billing.native_views import RECOVERY_SCOPE_NOT_FOUND_BODY

    # DEBUG on: the fixed plain 404 must never be replaced by Django's
    # technical 404 body.
    settings.DEBUG = True

    application = _hub_application(scenario)
    test_with_attempt, test_attempt = _issue_document(
        scenario,
        month="2026-05",
        number=1,
        attempt_status=NativeInvoiceDeliveryAttempt.Status.FAILED,
    )
    test_without_attempt, _ = _issue_document(scenario, month="2026-06", number=2)
    live_with_attempt, _ = _issue_document(
        scenario,
        month="2026-08",
        number=3,
        series="LIVE",
        attempt_status=NativeInvoiceDeliveryAttempt.Status.FAILED,
    )
    live_without_attempt, _ = _issue_document(
        scenario, month="2026-09", number=4, series="LIVE"
    )

    def hub_url(name, document):
        return reverse("admin_hub:native-" + name, args=[application.pk, document.pk])

    _user, recovery_client = _permission_user(
        "history-recover-only", "recover_native_invoice_delivery"
    )

    # Allowed: TEST history with an existing attempt, on both URLs.
    assert recovery_client.get(hub_url("delivery", test_with_attempt)).status_code == 200
    assert recovery_client.get(delivery_url(test_with_attempt)).status_code == 200

    # Denied: non-TEST history and history without an attempt, on both URLs.
    for document in (live_with_attempt, live_without_attempt, test_without_attempt):
        assert recovery_client.get(hub_url("delivery", document)).status_code == 404
        assert recovery_client.get(delivery_url(document)).status_code == 404

    # The delivery-capable GET contract is preserved (frozen wrong-series POST
    # flows fetch this page as a sender first; their POST already fails closed).
    assert staff_client.get(hub_url("delivery", live_with_attempt)).status_code == 200
    assert staff_client.get(delivery_url(live_with_attempt)).status_code == 200

    # Recovery-only: neither history template offers a PDF link, and the
    # existing download endpoints stay denied (no route changes).
    for url in (
        hub_url("delivery", test_with_attempt),
        delivery_url(test_with_attempt),
    ):
        page = recovery_client.get(url)
        assert page.status_code == 200
        content = page.content.decode()
        assert "Lejupielādēt rēķina PDF" not in content
        assert (
            reverse("billing:native-download", args=[test_with_attempt.pk])
            not in content
        )
        assert (
            reverse(
                "admin_hub:native-download", args=[application.pk, test_with_attempt.pk]
            )
            not in content
        )
    assert recovery_client.get(
        reverse("billing:native-download", args=[test_with_attempt.pk])
    ).status_code in (403, 404)
    assert recovery_client.get(
        reverse(
            "admin_hub:native-download", args=[application.pk, test_with_attempt.pk]
        )
    ).status_code in (403, 404)

    # An issue-capable viewer keeps both PDF links and the download endpoint.
    _issue_user, issue_client = _permission_user(
        "history-issuer",
        "issue_native_invoice",
        "recover_native_invoice_delivery",
    )
    direct_content = issue_client.get(delivery_url(test_with_attempt)).content.decode()
    assert (
        reverse("billing:native-download", args=[test_with_attempt.pk])
        in direct_content
    )
    hub_content = issue_client.get(hub_url("delivery", test_with_attempt)).content.decode()
    assert (
        reverse("admin_hub:native-download", args=[application.pk, test_with_attempt.pk])
        in hub_content
    )
    assert (
        issue_client.get(
            reverse("billing:native-download", args=[test_with_attempt.pk])
        ).status_code
        == 200
    )

    # With DEBUG on, every recovery-only out-of-scope history request returns
    # the same fixed plain 404 — never Django's technical 404 body — for a
    # missing document, a non-TEST document and a TEST document without an
    # attempt, on both routes and for both GET and POST (CSRF-valid).
    allowed_page = recovery_client.get(delivery_url(test_with_attempt))
    csrf = re.search(
        r'name="csrfmiddlewaretoken" value="([^"]+)"', allowed_page.content.decode()
    ).group(1)
    missing_pk = max(
        test_with_attempt.pk,
        test_without_attempt.pk,
        live_with_attempt.pk,
        live_without_attempt.pk,
    ) + 100

    def close_post(url, attempt_id):
        return recovery_client.post(
            url,
            {
                "csrfmiddlewaretoken": csrf,
                "action": "close",
                "attempt_id": str(attempt_id),
            },
        )

    out_of_scope_urls = (
        ("missing", reverse("billing:native-delivery", args=[missing_pk])),
        (
            "missing",
            reverse("admin_hub:native-delivery", args=[application.pk, missing_pk]),
        ),
        ("non-test", delivery_url(live_with_attempt)),
        ("non-test", hub_url("delivery", live_with_attempt)),
        ("non-test", delivery_url(live_without_attempt)),
        ("non-test", hub_url("delivery", live_without_attempt)),
        ("no-attempt", delivery_url(test_without_attempt)),
        ("no-attempt", hub_url("delivery", test_without_attempt)),
    )
    baseline = None
    for _case, url in out_of_scope_urls:
        for response in (
            recovery_client.get(url),
            close_post(url, test_attempt.pk),
        ):
            assert response.status_code == 404
            content = response.content.decode()
            if baseline is None:
                baseline = content
            assert content == baseline
    assert baseline == RECOVERY_SCOPE_NOT_FOUND_BODY
    assert "DEBUG" not in baseline and "<html" not in baseline.lower()

    # In-scope TEST history: the close POST succeeds once, and the service's
    # own guard (not the scope check) refuses the replay.
    assert (
        close_post(hub_url("delivery", test_with_attempt), test_attempt.pk).status_code
        == 302
    )
    assert (
        close_post(delivery_url(test_with_attempt), test_attempt.pk).status_code == 409
    )


def test_delivery_gate_applies_again_between_reservation_and_sink(
    scenario, staff, settings
):
    settings.W2_NATIVE_ONLY = True
    settings.W2_OPERATIONS_READY = True
    settings.W2_DELIVERY_ENABLED = True
    doc = make_document(scenario)
    original_reserve = native_delivery.reserve_intent

    def reserve_and_pause(*args, **kwargs):
        result = original_reserve(*args, **kwargs)
        settings.W2_FINANCIAL_PAUSED = True
        return result

    with (
        patch.object(native_delivery, "reserve_intent", side_effect=reserve_and_pause),
        patch.object(native_delivery, "send_test_message") as sink,
    ):
        with pytest.raises(native_delivery.DeliveryRejected, match="financial_paused"):
            native_delivery.deliver(doc, actor=staff)
        attempt = NativeInvoiceDeliveryAttempt.objects.get(document=doc)
        assert attempt.status == "pending"
        settings.W2_FINANCIAL_PAUSED = False
        repeated_attempt, created = native_delivery.deliver(doc, actor=staff)
        assert repeated_attempt.pk == attempt.pk and not created
        sink.assert_not_called()


def test_synthetic_file_sink_is_private_and_contains_original_attachment(
    scenario, staff, settings, tmp_path
):
    from email.parser import BytesParser
    from email.policy import default
    from stat import S_IMODE

    directory = tmp_path / "synthetic-mail"
    directory.mkdir(mode=0o700)
    settings.W2_TEST_MAIL_DIRECTORY = str(directory)
    settings.EMAIL_BACKEND = "invalid.smtp.backend"
    doc = make_document(scenario)

    attempt, _ = native_delivery.deliver(doc, actor=staff)

    assert attempt.status == "accepted"
    (message_file,) = directory.glob("*.eml")
    assert S_IMODE(message_file.stat().st_mode) == 0o600
    payload = BytesParser(policy=default).parsebytes(message_file.read_bytes())
    (attachment,) = payload.iter_attachments()
    assert attachment.get_payload(decode=True) == PDF


def test_public_synthetic_mail_directory_refused_before_reservation(
    scenario, staff, settings, tmp_path
):
    directory = tmp_path / "unsafe-mail"
    directory.mkdir()
    directory.chmod(0o755)
    settings.W2_TEST_MAIL_DIRECTORY = str(directory)
    with pytest.raises(native_delivery.DeliveryRejected, match="test_mail_directory_unsafe"):
        native_delivery.deliver(make_document(scenario), actor=staff)
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    assert not list(directory.iterdir())


def test_pause_during_message_construction_blocks_sink(scenario, staff, settings):
    document = make_document(scenario)
    original_build = native_delivery.build_message

    def build_and_pause(*args, **kwargs):
        message = original_build(*args, **kwargs)
        settings.W2_FINANCIAL_PAUSED = True
        return message

    with (
        patch.object(native_delivery, "build_message", side_effect=build_and_pause),
        patch.object(native_delivery, "send_test_message") as sink,
    ):
        with pytest.raises(native_delivery.DeliveryRejected, match="financial_paused"):
            native_delivery.deliver(document, actor=staff)
        sink.assert_not_called()
    assert NativeInvoiceDeliveryAttempt.objects.get(document=document).status == "pending"


def test_mail_sink_rejects_private_mode_inside_served_root(scenario, staff, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    directory = tmp_path / "mail"
    directory.mkdir(mode=0o700)
    settings.W2_TEST_MAIL_DIRECTORY = str(directory)
    with pytest.raises(native_delivery.DeliveryRejected, match="test_mail_directory_unsafe"):
        native_delivery.deliver(make_document(scenario), actor=staff)
    assert not list(directory.iterdir())
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
