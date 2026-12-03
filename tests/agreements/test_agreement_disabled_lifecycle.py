"""Task 1 red contract: lifecycle actions are fenced in disabled mode.

Legacy (DocuSeal-backed) handover, signing confirmation and archive-on-void
must refuse visibly *before* any business effect when the provider mode is
``disabled``. Provider-independent local lifecycle behaviour is preserved.
"""

from __future__ import annotations

import hashlib
from unittest.mock import patch

import pytest
from django.core import mail
from django.core.files.base import ContentFile
from django.utils import timezone

from apps.agreements.models import Agreement, GeneratedAgreementDocument
from apps.agreements.services import (
    mark_agreement_sent,
    mark_agreement_signed,
    void_agreement,
)
from apps.billing.models import BillingRecord
from apps.core.models import AuditEvent
from apps.integrations import agreement_platform

pytestmark = pytest.mark.django_db

_FIELDS = (
    "state",
    "sent_at",
    "signed_at",
    "voided_at",
    "void_reason",
    "signing_path",
    "external_provider",
    "external_id",
    "external_state",
    "external_url",
    "external_error_code",
)


def _disabled_error():
    error = getattr(agreement_platform, "AgreementPlatformDisabledError", None)
    if error is None:
        pytest.fail("AgreementPlatformDisabledError is not defined")
    return error


@pytest.fixture(autouse=True)
def isolated_private_storage(settings, tmp_path):
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path


@pytest.fixture
def disabled(settings):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    settings.AGREEMENT_DOCUSEAL_CREATE_ENABLED = True
    return settings


@pytest.fixture
def legacy_agreement(agreement_member, default_plan):
    return Agreement.objects.create(
        member=agreement_member,
        state=Agreement.State.GENERATED,
        signing_path=Agreement.SigningPath.ELECTRONIC,
        document_backend=Agreement.DocumentBackend.DOCUSEAL,
        generated_at=timezone.now(),
        agreement_number="FKC-2026-711",
        billing_plan=default_plan,
        first_billing_month="2026-09",
    )


@pytest.fixture
def local_agreement(agreement_member, default_plan):
    return Agreement.objects.create(
        member=agreement_member,
        state=Agreement.State.GENERATED,
        signing_path=Agreement.SigningPath.PAPER,
        document_backend=Agreement.DocumentBackend.LOCAL,
        generated_at=timezone.now(),
        agreement_number="FKC-2026-712",
        billing_plan=default_plan,
        first_billing_month="2026-09",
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


def _ready_local_document(agreement, data=b"%PDF-1.7\nlocal disabled fixture\n"):
    document = GeneratedAgreementDocument.objects.create(
        agreement=agreement,
        status=GeneratedAgreementDocument.Status.READY,
        template_version="v1-2026-11",
        signing_path=agreement.signing_path,
        snapshot={},
        provenance={"template_version": "v1-2026-11"},
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        ready_at=timezone.now(),
    )
    document.file.save("ready.pdf", ContentFile(data), save=True)
    document.refresh_from_db()
    return document


def test_handover_is_blocked_before_effects(disabled, legacy_agreement, actor):
    mail.outbox.clear()
    before = _snapshot(legacy_agreement)

    with patch("apps.integrations.tasks.async_task") as enqueue:
        with pytest.raises(_disabled_error()):
            mark_agreement_sent(legacy_agreement, actor)

    enqueue.assert_not_called()
    assert _snapshot(legacy_agreement) == before
    legacy_agreement.refresh_from_db()
    assert legacy_agreement.state == Agreement.State.GENERATED
    assert legacy_agreement.sent_at is None


def test_signing_confirmation_is_blocked_before_effects(
    disabled, legacy_agreement, actor
):
    legacy_agreement.state = Agreement.State.SENT
    legacy_agreement.sent_at = timezone.now()
    legacy_agreement.save(update_fields=["state", "sent_at"])
    mail.outbox.clear()
    before = _snapshot(legacy_agreement)

    with patch("apps.integrations.tasks.async_task") as enqueue:
        with pytest.raises(_disabled_error()):
            mark_agreement_signed(legacy_agreement, actor)

    enqueue.assert_not_called()
    assert _snapshot(legacy_agreement) == before
    legacy_agreement.refresh_from_db()
    assert legacy_agreement.state == Agreement.State.SENT
    assert legacy_agreement.signed_at is None


def test_void_with_external_id_is_refused_before_effects(
    disabled, legacy_agreement, actor
):
    legacy_agreement.state = Agreement.State.SENT
    legacy_agreement.sent_at = timezone.now()
    legacy_agreement.external_id = "legacy-ext-void-1"
    legacy_agreement.external_state = "pending"
    legacy_agreement.save(
        update_fields=["state", "sent_at", "external_id", "external_state"]
    )
    mail.outbox.clear()
    before = _snapshot(legacy_agreement)

    with patch("apps.integrations.tasks.async_task") as enqueue:
        with pytest.raises(_disabled_error()):
            void_agreement(legacy_agreement, actor, "test reason")

    enqueue.assert_not_called()
    assert _snapshot(legacy_agreement) == before
    legacy_agreement.refresh_from_db()
    assert legacy_agreement.state == Agreement.State.SENT
    assert legacy_agreement.voided_at is None
    assert legacy_agreement.void_reason == ""


def test_local_void_still_works_when_provider_is_disabled(
    disabled, local_agreement, actor
):
    """Provider-independent local lifecycle is preserved, not fenced."""
    mail.outbox.clear()

    with patch("requests.request", side_effect=AssertionError("no HTTP")), patch(
        "apps.integrations.tasks.async_task"
    ) as enqueue:
        void_agreement(local_agreement, actor, "local reason")

    enqueue.assert_not_called()
    local_agreement.refresh_from_db()
    assert local_agreement.state == Agreement.State.VOID
    assert local_agreement.voided_at is not None
    assert local_agreement.void_reason == "local reason"
    assert len(mail.outbox) == 1


def test_local_handover_still_works_when_provider_is_disabled(
    disabled, local_agreement, actor
):
    """Local handover never depended on DocuSeal, so it must still work."""
    _ready_local_document(local_agreement)
    mail.outbox.clear()

    with patch("requests.request", side_effect=AssertionError("no HTTP")), patch(
        "apps.integrations.tasks.async_task"
    ) as enqueue:
        mark_agreement_sent(local_agreement, actor)

    enqueue.assert_not_called()
    local_agreement.refresh_from_db()
    assert local_agreement.state == Agreement.State.SENT
    assert local_agreement.sent_at is not None
    assert len(mail.outbox) == 1


def test_local_signing_confirmation_still_works_when_provider_is_disabled(
    disabled, local_agreement, actor
):
    """Local signing confirmation must not be fenced with the provider."""
    _ready_local_document(local_agreement)
    local_agreement.signed_artifact = "agreements/signed/local.pdf"
    local_agreement.save(update_fields=["signed_artifact"])
    mail.outbox.clear()

    with patch("requests.request", side_effect=AssertionError("no HTTP")), patch(
        "apps.integrations.tasks.async_task"
    ) as enqueue:
        mark_agreement_signed(local_agreement, actor)

    enqueue.assert_not_called()
    local_agreement.refresh_from_db()
    assert local_agreement.state == Agreement.State.SIGNED
    assert local_agreement.signed_at is not None
    assert len(mail.outbox) == 1
