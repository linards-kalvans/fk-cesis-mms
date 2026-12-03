"""Family hub (GuardianAdmin) actions under explicit ``disabled`` provider mode.

The shared review-action endpoint already covers the lifecycle services; these
focused tests pin the GuardianAdmin catch blocks so a disabled provider is
reported as a visible Latvian error with no state, mail or queued work, while
a provider-independent local handover still succeeds.
"""

from __future__ import annotations

import hashlib
from unittest.mock import patch

import pytest
from django.contrib.messages import constants as message_constants
from django.contrib.messages import get_messages
from django.core import mail
from django.core.files.base import ContentFile
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement, GeneratedAgreementDocument

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.7\nfamily hub disabled fixture\n"


@pytest.fixture(autouse=True)
def isolated_private_storage(settings, tmp_path):
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path


@pytest.fixture
def disabled(settings):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    settings.AGREEMENT_DOCUSEAL_CREATE_ENABLED = True
    return settings


def _action_url(guardian):
    return reverse("admin:members_guardian_family_hub_action", args=[guardian.pk])


def _errors(response):
    request = getattr(response, "wsgi_request", None)
    if request is None:
        return []
    return [
        message
        for message in get_messages(request)
        if message.level >= message_constants.ERROR
    ]


def _current_agreement(application):
    return Agreement.objects.get(
        member=application.approved_member, is_current=True
    )


def _ready_local_document(agreement):
    document = GeneratedAgreementDocument.objects.create(
        agreement=agreement,
        status=GeneratedAgreementDocument.Status.READY,
        template_version="v1-2026-11",
        signing_path=agreement.signing_path,
        snapshot={},
        provenance={"template_version": "v1-2026-11"},
        size_bytes=len(PDF),
        sha256=hashlib.sha256(PDF).hexdigest(),
        ready_at=timezone.now(),
    )
    document.file.save("ready.pdf", ContentFile(PDF), save=True)
    document.refresh_from_db()
    return document


def test_family_hub_disabled_handover_is_visible_and_does_not_mutate(
    staff_client, disabled, approved_application
):
    agreement = _current_agreement(approved_application)
    mail.outbox.clear()

    with patch("apps.integrations.tasks.async_task") as enqueue:
        response = staff_client.post(
            _action_url(approved_application.guardian),
            {"action": "mark_agreement_sent", "agreement_id": agreement.pk},
        )

    assert response.status_code == 302
    enqueue.assert_not_called()
    assert _errors(response)
    agreement.refresh_from_db()
    assert agreement.state == Agreement.State.GENERATED
    assert agreement.sent_at is None
    assert len(mail.outbox) == 0


def test_family_hub_disabled_signing_is_visible_and_does_not_mutate(
    staff_client, disabled, approved_application
):
    agreement = _current_agreement(approved_application)
    agreement.state = Agreement.State.SENT
    agreement.sent_at = timezone.now()
    agreement.save(update_fields=["state", "sent_at"])
    mail.outbox.clear()

    with patch("apps.integrations.tasks.async_task") as enqueue:
        response = staff_client.post(
            _action_url(approved_application.guardian),
            {"action": "mark_agreement_signed", "agreement_id": agreement.pk},
        )

    assert response.status_code == 302
    enqueue.assert_not_called()
    assert _errors(response)
    agreement.refresh_from_db()
    assert agreement.state == Agreement.State.SENT
    assert agreement.signed_at is None
    assert len(mail.outbox) == 0


def test_family_hub_disabled_void_with_external_id_is_visible_and_does_not_mutate(
    staff_client, disabled, approved_application
):
    agreement = _current_agreement(approved_application)
    agreement.state = Agreement.State.SENT
    agreement.sent_at = timezone.now()
    agreement.external_id = "legacy-hub-void-1"
    agreement.external_state = "pending"
    agreement.save(
        update_fields=["state", "sent_at", "external_id", "external_state"]
    )
    mail.outbox.clear()

    with patch("apps.integrations.tasks.async_task") as enqueue:
        response = staff_client.post(
            _action_url(approved_application.guardian),
            {
                "action": "void_agreement",
                "agreement_id": agreement.pk,
                "void_reason": "test reason",
            },
        )

    assert response.status_code == 302
    enqueue.assert_not_called()
    assert _errors(response)
    agreement.refresh_from_db()
    assert agreement.state == Agreement.State.SENT
    assert agreement.voided_at is None
    assert agreement.void_reason == ""
    assert len(mail.outbox) == 0


@pytest.mark.parametrize("action", ["retry_docuseal", "sync_docuseal"])
def test_family_hub_disabled_provider_actions_are_visible_and_do_not_queue(
    staff_client, disabled, approved_application, action
):
    agreement = _current_agreement(approved_application)
    agreement.external_state = "failed"
    agreement.external_error_code = "unavailable"
    agreement.external_id = "legacy-hub-ext-1"
    agreement.save(
        update_fields=["external_state", "external_error_code", "external_id"]
    )

    with patch("apps.integrations.tasks.async_task") as enqueue:
        response = staff_client.post(
            _action_url(approved_application.guardian),
            {"action": action, "agreement_id": agreement.pk},
        )

    assert response.status_code == 302
    enqueue.assert_not_called()
    assert _errors(response)


def test_family_hub_local_handover_still_works_when_provider_disabled(
    staff_client, disabled, approved_application
):
    agreement = Agreement.objects.create(
        member=approved_application.approved_member,
        is_current=False,
        state=Agreement.State.GENERATED,
        signing_path=Agreement.SigningPath.PAPER,
        document_backend=Agreement.DocumentBackend.LOCAL,
        generated_at=timezone.now(),
        agreement_number="FKC-2026-955",
    )
    _ready_local_document(agreement)
    mail.outbox.clear()

    with patch("requests.request", side_effect=AssertionError("no HTTP")), patch(
        "apps.integrations.tasks.async_task"
    ) as enqueue:
        response = staff_client.post(
            _action_url(approved_application.guardian),
            {"action": "mark_agreement_sent", "agreement_id": agreement.pk},
        )

    assert response.status_code == 302
    enqueue.assert_not_called()
    assert _errors(response) == []
    agreement.refresh_from_db()
    assert agreement.state == Agreement.State.SENT
    assert agreement.sent_at is not None
    assert len(mail.outbox) == 1
