"""End-to-end local agreement flow through the Admin Hub.

The Hub no longer offers a send action. A ready local PDF plus an uploaded
signed artifact is enough to confirm signing directly, matching the service
guards.
"""

from __future__ import annotations

import hashlib

import pytest
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement, GeneratedAgreementDocument
from apps.agreements.services import upload_signed_artifact

pytestmark = [pytest.mark.django_db, pytest.mark.admin_view]

LOCAL = Agreement.DocumentBackend.LOCAL
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


@pytest.fixture
def isolated_private_storage(settings, tmp_path):
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path


@pytest.fixture
def application_with_agreement(approved_application):
    return approved_application


@pytest.fixture
def local_ready_agreement(application_with_agreement):
    agreement = application_with_agreement.approved_member.agreements.get(
        is_current=True
    )
    Agreement.objects.filter(pk=agreement.pk).update(document_backend=LOCAL)
    agreement.refresh_from_db()
    document = GeneratedAgreementDocument(
        agreement=agreement,
        status=GeneratedAgreementDocument.Status.READY,
        template_version="v1-2026-11",
        signing_path=agreement.signing_path,
        snapshot={},
        provenance={"template_version": "v1-2026-11"},
        size_bytes=len(PDF_BYTES),
        sha256=hashlib.sha256(PDF_BYTES).hexdigest(),
        ready_at=timezone.now(),
    )
    document.file.save("ready.pdf", ContentFile(PDF_BYTES), save=False)
    document.save()
    return agreement


def test_ready_pdf_and_uploaded_artifact_sign_directly(
    client, acting_reviewer, application_with_agreement, local_ready_agreement
):
    agreement = local_ready_agreement
    upload_signed_artifact(
        agreement,
        SimpleUploadedFile(
            "signed.pdf", PDF_BYTES, content_type="application/pdf"
        ),
        acting_reviewer,
    )

    client.force_login(acting_reviewer)
    hub_url = reverse(
        "admin_hub:agreement", args=[application_with_agreement.pk]
    )
    response = client.post(
        reverse(
            "admin:registrations_registrationapplication_review-action",
            args=[application_with_agreement.pk],
        ),
        {"action": "mark_agreement_signed", "next": hub_url},
    )

    assert response.status_code == 302
    assert response["Location"] == hub_url
    agreement.refresh_from_db()
    assert agreement.state == Agreement.State.SIGNED
