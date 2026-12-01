"""Task 1 red contract: staff web surfaces under ``disabled`` provider mode.

Covers the review-action admin POSTs (retry/sync/handover/sign/void), the
DocuSeal webhook endpoint and the parent blank-template preview. In disabled
mode every one of them must fail visibly, without transport, queueing, legacy
state mutation, mail, billing or a stale legacy preview.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pymupdf
import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement
from apps.billing.models import BillingRecord, MembershipPlan
from apps.core.models import AuditEvent
from apps.registrations.models import RegistrationApplication

pytestmark = pytest.mark.django_db

_FIELDS = (
    "state",
    "sent_at",
    "signed_at",
    "voided_at",
    "void_reason",
    "external_provider",
    "external_id",
    "external_state",
    "external_url",
    "external_error_code",
)


def _snapshot(agreement):
    return {
        "agreement": Agreement.objects.filter(pk=agreement.pk)
        .values(*_FIELDS)
        .get(),
        "mail": len(mail.outbox),
        "audit": AuditEvent.objects.count(),
        "billing": BillingRecord.objects.count(),
    }


def _admin_errors(response):
    """Return ERROR-level messages queued by the admin POST."""
    from django.contrib.messages import constants as message_constants
    from django.contrib.messages import get_messages

    request = getattr(response, "wsgi_request", None)
    if request is None:
        return []
    return [
        message
        for message in get_messages(request)
        if message.level >= message_constants.ERROR
    ]


def _action_url(application) -> str:
    url: str = reverse(
        "admin:registrations_registrationapplication_review-action",
        args=[application.id],
    )
    return url


@pytest.fixture
def disabled(settings):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    settings.AGREEMENT_DOCUSEAL_CREATE_ENABLED = True
    return settings


@pytest.fixture
def docuseal_configured(settings):
    settings.DOCUSEAL_API_URL = "https://docuseal.invalid"
    settings.DOCUSEAL_API_KEY = "test-key"
    settings.DOCUSEAL_TEMPLATE_ID = "1"
    settings.DOCUSEAL_WEBHOOK_SECRET = "test-webhook-secret"
    return settings


@pytest.fixture
def web_guardian(db):
    from tests.support import make_guardian

    return make_guardian(
        full_name="Anna Bērziņa",
        email="anna-web@example.test",
        phone="+37120000000",
        personal_id="111111-11111",
        address="Rīgas iela 1, Cēsis",
    )


@pytest.fixture
def web_member(db, web_guardian):
    from apps.members.models import Member

    return Member.objects.create(
        full_name="Jānis Bērziņš",
        personal_id="151210-22222",
        birth_date=date(2015, 12, 10),
        guardian=web_guardian,
        training_group=None,
    )


@pytest.fixture
def web_plan(db):
    return MembershipPlan.objects.create(
        name="Web Disabled Plan",
        season="2026/2027",
        annual_amount=Decimal("300.00"),
        installment_count=10,
        first_installment_month=9,
        is_active=True,
    )


@pytest.fixture
def make_legacy_agreement(web_member, web_plan):
    def _make(**overrides):
        values = {
            "member": web_member,
            "state": Agreement.State.GENERATED,
            "signing_path": Agreement.SigningPath.ELECTRONIC,
            "document_backend": Agreement.DocumentBackend.DOCUSEAL,
            "generated_at": timezone.now(),
            "agreement_number": "FKC-2026-721",
            "billing_plan": web_plan,
            "first_billing_month": "2026-09",
        }
        values.update(overrides)
        return Agreement.objects.create(**values)

    return _make


@pytest.fixture
def make_application(web_member):
    def _make(agreement):
        guardian = web_member.guardian
        return RegistrationApplication.objects.create(
            status=RegistrationApplication.Status.APPROVED,
            parent_account=guardian.parent_account,
            guardian=guardian,
            approved_member=web_member,
            member_full_name=web_member.full_name,
            member_personal_id=web_member.personal_id,
            member_birth_date=web_member.birth_date,
            preferred_agreement_signing=agreement.signing_path,
        )

    return _make


# ---------------------------------------------------------------------------
# Admin review actions
# ---------------------------------------------------------------------------


def test_admin_retry_is_visible_and_does_not_queue(
    staff_client, disabled, make_legacy_agreement, make_application
):
    agreement = make_legacy_agreement(
        external_state="failed", external_error_code="unavailable"
    )
    application = make_application(agreement)
    before = _snapshot(agreement)

    with patch("apps.integrations.tasks.async_task") as enqueue:
        response = staff_client.post(
            _action_url(application), {"action": "retry_docuseal"}
        )

    assert response.status_code == 302
    enqueue.assert_not_called()
    assert _admin_errors(response)
    assert _snapshot(agreement) == before


def test_admin_sync_is_visible_and_does_not_queue(
    staff_client, disabled, make_legacy_agreement, make_application
):
    agreement = make_legacy_agreement(
        state=Agreement.State.SENT,
        sent_at=timezone.now(),
        external_id="legacy-sync-1",
        external_state="pending",
    )
    application = make_application(agreement)
    before = _snapshot(agreement)

    with patch("apps.integrations.tasks.async_task") as enqueue:
        response = staff_client.post(
            _action_url(application), {"action": "sync_docuseal"}
        )

    assert response.status_code == 302
    enqueue.assert_not_called()
    assert _admin_errors(response)
    assert _snapshot(agreement) == before


def test_admin_handover_is_blocked_before_effects(
    staff_client, disabled, make_legacy_agreement, make_application
):
    agreement = make_legacy_agreement()
    application = make_application(agreement)
    mail.outbox.clear()
    before = _snapshot(agreement)

    with patch("apps.integrations.tasks.async_task") as enqueue:
        response = staff_client.post(
            _action_url(application), {"action": "mark_agreement_sent"}
        )

    assert response.status_code == 302
    enqueue.assert_not_called()
    assert _admin_errors(response)
    assert _snapshot(agreement) == before


def test_admin_signing_is_blocked_before_effects(
    staff_client, disabled, make_legacy_agreement, make_application
):
    agreement = make_legacy_agreement(
        state=Agreement.State.SENT, sent_at=timezone.now()
    )
    application = make_application(agreement)
    mail.outbox.clear()
    before = _snapshot(agreement)

    with patch("apps.integrations.tasks.async_task") as enqueue:
        response = staff_client.post(
            _action_url(application), {"action": "mark_agreement_signed"}
        )

    assert response.status_code == 302
    enqueue.assert_not_called()
    assert _admin_errors(response)
    assert _snapshot(agreement) == before


def test_admin_void_with_external_id_is_refused_before_effects(
    staff_client, disabled, make_legacy_agreement, make_application
):
    agreement = make_legacy_agreement(
        state=Agreement.State.SENT,
        sent_at=timezone.now(),
        external_id="legacy-void-1",
        external_state="pending",
    )
    application = make_application(agreement)
    mail.outbox.clear()
    before = _snapshot(agreement)

    with patch("apps.integrations.tasks.async_task") as enqueue:
        response = staff_client.post(
            _action_url(application),
            {"action": "void_agreement", "void_reason": "test reason"},
        )

    assert response.status_code == 302
    enqueue.assert_not_called()
    assert _admin_errors(response)
    assert _snapshot(agreement) == before


# ---------------------------------------------------------------------------
# Webhook
# ---------------------------------------------------------------------------


def _valid_webhook_header(secret: str, body: bytes) -> str:
    timestamp = str(int(time.time()))
    digest = hmac.new(
        secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    return f"{timestamp}.{digest}"


def test_webhook_is_forbidden_and_does_not_sign(
    disabled, docuseal_configured, make_legacy_agreement
):
    agreement = make_legacy_agreement(
        state=Agreement.State.SENT,
        sent_at=timezone.now(),
        external_id="legacy-hook-1",
        external_state="pending",
    )
    before = _snapshot(agreement)
    body = json.dumps(
        {
            "event_type": "submission.completed",
            "data": {"id": "legacy-hook-1"},
        }
    ).encode()
    header = _valid_webhook_header("test-webhook-secret", body)

    response = Client().post(
        reverse("agreements:docuseal-webhook"),
        data=body,
        content_type="application/json",
        HTTP_X_DOCUSEAL_SIGNATURE=header,
    )

    assert response.status_code == 403
    assert _snapshot(agreement) == before
    agreement.refresh_from_db()
    assert agreement.state == Agreement.State.SENT


# ---------------------------------------------------------------------------
# Parent blank-template preview
# ---------------------------------------------------------------------------


def _pdf_bytes(pages: int = 2) -> bytes:
    with pymupdf.open() as document:
        for number in range(pages):
            page = document.new_page()
            page.insert_text((72, 72), f"Agreement template page {number + 1}")
        data: bytes = document.tobytes()
        return data


@pytest.fixture
def preview_cache(settings, tmp_path):
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path
    from apps.agreements import template_preview

    return template_preview


def test_local_blank_preview_still_works_when_provider_is_disabled(
    preview_cache, settings
):
    settings.AGREEMENT_DOCUMENT_MODE = "local"
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    version = preview_cache.template_version_for("local")

    with patch(
        "apps.agreements.template_preview.render_agreement_pdf",
        return_value=_pdf_bytes(),
    ), patch(
        "apps.integrations.agreement_platform.fetch_template_documents",
        side_effect=AssertionError("no provider"),
    ) as fetch:
        preview_cache.refresh_template_preview(
            backend="local", signing_path="electronic", template_version=version
        )

    fetch.assert_not_called()
    preview = preview_cache.get_preview(
        backend="local", signing_path="electronic", template_version=version
    )
    assert preview is not None
    assert preview["pages"]


def test_disabled_mode_never_serves_a_cached_legacy_preview(
    preview_cache, settings
):
    settings.AGREEMENT_DOCUMENT_MODE = "docuseal"
    settings.AGREEMENT_PROVIDER_MODE = "stub"
    with patch(
        "apps.integrations.agreement_platform.fetch_template_documents",
        return_value=[_pdf_bytes()],
    ):
        preview_cache.refresh_template_preview()
    assert preview_cache.get_preview() is not None

    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    assert preview_cache.get_preview() is None


def test_disabled_mode_legacy_refresh_never_fetches(preview_cache, settings):
    settings.AGREEMENT_DOCUMENT_MODE = "docuseal"
    settings.AGREEMENT_PROVIDER_MODE = "disabled"

    with patch(
        "apps.integrations.agreement_platform.fetch_template_documents",
        side_effect=AssertionError("no provider"),
    ) as fetch:
        preview_cache.refresh_template_preview()

    fetch.assert_not_called()


def test_disabled_legacy_preview_route_does_not_serve_or_enqueue(
    verified_client, preview_cache, settings
):
    settings.AGREEMENT_DOCUMENT_MODE = "docuseal"
    settings.AGREEMENT_PROVIDER_MODE = "stub"
    with patch(
        "apps.integrations.agreement_platform.fetch_template_documents",
        return_value=[_pdf_bytes()],
    ):
        preview_cache.refresh_template_preview()

    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    with patch("django_q.tasks.async_task") as enqueue:
        response = verified_client.get(
            reverse("registrations:agreement-template-preview")
        )

    # Disabled legacy preview is unavailable now, not a queued "preparing"
    # state: the parent must not be told to wait for work that will never run.
    assert response.status_code == 503
    assert "pages" not in response.json()
    assert "nav pieejams" in response.json()["message"]
    enqueue.assert_not_called()
