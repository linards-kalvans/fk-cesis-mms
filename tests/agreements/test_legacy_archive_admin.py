"""Red-phase contract tests for WeasyPrint Slice B staff archive retrieval.

Defines the staff-only, permissioned, audited, attachment-only retrieval
surface before implementation:

* ``admin:agreements_legacyagreementartifact_download`` reverse name.
* Django view permission ``agreements.view_legacyagreementartifact``.
* ``application/octet-stream`` + ``private, no-store`` + ``nosniff`` + forced
  ``attachment``.
* ``DOCUMENT_DOWNLOADED`` audit with the actor and internal artifact ID only.
* Fail closed on failed audit, missing bytes, corrupt bytes and absent parent
  access.
* Read-only admin: no add/change/delete.
"""

from __future__ import annotations

import hashlib
import importlib
import sys

import pytest
from django.contrib.auth.models import Permission, User
from django.core.files.base import ContentFile
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.core.models import AuditEvent

pytestmark = pytest.mark.django_db

_BODY = b"%PDF-1.7\nstaff retrieval body\n"
_DOWNLOAD_URL_NAME = "admin:agreements_legacyagreementartifact_download"


def _models():
    from apps.agreements import models

    return models


def _make_archive_and_artifact(*, agreement=None, body: bytes = _BODY):
    models = _models()
    archive = models.LegacyAgreementArchive.objects.create(
        source_namespace="docuseal",
        source_submission_id="legacy-submission-1",
        agreement=agreement,
    )
    artifact = models.LegacyAgreementArtifact(
        archive=archive,
        source_artifact_id="artifact-1",
        kind=models.LegacyArtifactKind.SIGNED,
        classification_basis=(
            models.LegacyClassificationBasis.PROVIDER_ATTESTED_SIGNED
        ),
        captured_at=timezone.now(),
        size_bytes=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
    )
    artifact.file.save("legacy-artifact.bin", ContentFile(body), save=False)
    artifact.save()
    return archive, artifact


def _grant_view_permission(user):
    user.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="agreements",
            codename="view_legacyagreementartifact",
        )
    )
    return user


@pytest.fixture(autouse=True)
def isolated_private_storage(settings, tmp_path):
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path


@pytest.fixture
def view_staff(db):
    user = User.objects.create_user(
        username="archive-viewer",
        email="archive-viewer@example.test",
        password="pw",
        is_staff=True,
    )
    return _grant_view_permission(user)


@pytest.fixture
def staff_without_permission(db):
    return User.objects.create_user(
        username="archive-no-permission",
        email="archive-no-permission@example.test",
        password="pw",
        is_staff=True,
    )


@pytest.fixture
def superuser(db):
    return User.objects.create_superuser(
        username="archive-superuser",
        email="archive-superuser@example.test",
        password="pw",
    )


def _client_for(user):
    client = Client()
    client.force_login(user)
    return client


def _download_url(artifact):
    return reverse(_DOWNLOAD_URL_NAME, args=[artifact.pk])


def _force_audit_failure(monkeypatch):
    def failing_audit(**kwargs):
        return None

    importlib.import_module("apps.agreements.admin")
    monkeypatch.setattr(
        "apps.core.audit.record_audit_event", failing_audit
    )
    for module_name in (
        "apps.agreements.admin",
        "apps.agreements.legacy_archive_admin",
    ):
        module = sys.modules.get(module_name)
        if module is not None and hasattr(module, "record_audit_event"):
            monkeypatch.setattr(module, "record_audit_event", failing_audit)


# ---------------------------------------------------------------------------
# Route, permission and read-only posture
# ---------------------------------------------------------------------------


def test_download_route_is_registered():
    assert reverse(_DOWNLOAD_URL_NAME, args=[1]).startswith("/admin/")


def test_only_the_dedicated_view_permission_authorizes_download(
    staff_without_permission, view_staff
):
    from django.contrib import admin

    model_admin = admin.site._registry[_models().LegacyAgreementArtifact]
    request = RequestFactory().get("/admin/")
    request.user = staff_without_permission
    assert model_admin.has_view_permission(request) is False
    request.user = view_staff
    assert model_admin.has_view_permission(request) is True


def test_artifact_admin_is_read_only(superuser):
    from django.contrib import admin

    model_admin = admin.site._registry[_models().LegacyAgreementArtifact]
    request = RequestFactory().get("/admin/")
    request.user = superuser

    assert model_admin.has_add_permission(request) is False
    assert model_admin.has_change_permission(request) is False
    assert model_admin.has_delete_permission(request) is False


def test_staff_without_permission_is_denied(
    staff_without_permission,
):
    _, artifact = _make_archive_and_artifact()

    response = _client_for(staff_without_permission).get(_download_url(artifact))

    assert response.status_code == 403
    assert _BODY not in response.content


# ---------------------------------------------------------------------------
# Successful retrieval: bytes, headers, detachment, audit
# ---------------------------------------------------------------------------


def test_authorized_staff_receive_attachment_only_octet_stream(view_staff):
    _, artifact = _make_archive_and_artifact()

    response = _client_for(view_staff).get(
        f"{_download_url(artifact)}?disposition=inline"
    )

    assert response.status_code == 200
    assert b"".join(response.streaming_content) == _BODY
    assert response["Content-Type"] == "application/octet-stream"
    assert "attachment" in response["Content-Disposition"]
    assert "inline" not in response["Content-Disposition"]
    assert "private, no-store" in response["Cache-Control"]
    assert response["X-Content-Type-Options"] == "nosniff"


def test_detached_archive_artifact_remains_retrievable_for_staff(view_staff):
    archive, artifact = _make_archive_and_artifact()
    archive.agreement = None
    archive.save(update_fields=["agreement"])

    response = _client_for(view_staff).get(_download_url(artifact))

    assert response.status_code == 200
    assert b"".join(response.streaming_content) == _BODY


def test_download_records_actor_and_internal_artifact_id_only(view_staff):
    archive, artifact = _make_archive_and_artifact()

    response = _client_for(view_staff).get(_download_url(artifact))
    assert response.status_code == 200
    b"".join(response.streaming_content)

    event = AuditEvent.objects.get(
        action=str(AuditEvent.Action.DOCUMENT_DOWNLOADED),
        target_id=str(artifact.pk),
    )
    assert event.actor_id == view_staff.pk
    assert event.target_type == "legacyagreementartifact"
    assert artifact.source_artifact_id not in repr(event.metadata)
    assert archive.source_submission_id not in repr(event.metadata)
    assert artifact.file.name not in repr(event.metadata)
    assert artifact.file.name not in event.target_repr
    assert archive.source_submission_id not in event.target_repr


def test_response_never_exposes_private_paths(view_staff):
    _, artifact = _make_archive_and_artifact()

    response = _client_for(view_staff).get(_download_url(artifact))
    assert response.status_code == 200
    body = b"".join(response.streaming_content)

    rendered = "\n".join(f"{key}: {value}" for key, value in response.items())
    rendered += "\n" + body.decode("latin-1")
    assert artifact.file.name not in rendered
    assert str(artifact.file.storage.location) not in rendered
    assert "private-uploads" not in rendered


# ---------------------------------------------------------------------------
# Fail-closed retrieval
# ---------------------------------------------------------------------------


def test_failed_audit_refuses_bytes(view_staff, monkeypatch):
    _, artifact = _make_archive_and_artifact()
    _force_audit_failure(monkeypatch)
    client = Client(raise_request_exception=False)
    client.force_login(view_staff)

    response = client.get(_download_url(artifact))

    assert response.status_code == 500
    assert _BODY not in response.content


def test_missing_file_fails_closed(view_staff):
    _, artifact = _make_archive_and_artifact()
    artifact.file.storage.delete(artifact.file.name)

    response = _client_for(view_staff).get(_download_url(artifact))

    assert response.status_code == 404
    assert _BODY not in response.content


def test_corrupt_file_fails_closed(view_staff):
    _, artifact = _make_archive_and_artifact()
    with open(artifact.file.path, "wb") as handle:
        handle.write(b"corrupt replacement")

    response = _client_for(view_staff).get(_download_url(artifact))

    assert response.status_code == 404
    assert _BODY not in response.content


def test_parent_access_is_absent(verified_client):
    _, artifact = _make_archive_and_artifact()

    response = verified_client.get(_download_url(artifact))

    assert response.status_code in (302, 403)
    assert _BODY not in response.content
