"""Task 2 offline archived document contract tests (RED phase).

Covers the preserved legacy archive as the *only* byte source for staff
downloads and shadow comparison once ``AGREEMENT_PROVIDER_MODE=disabled``:

* the new ``attested_primary_unsigned`` classification basis (string based)
  distinguishes the independently attested original primary PDF from generic
  unsigned artifacts, and is accepted only for ``kind="unsigned"``;
* shadow comparison requires an exact, explicitly linked DocuSeal archive
  (configured namespace + submission ID) whose stored non-secret provider
  fingerprint matches ``LEGACY_ARCHIVE_SHADOW_API_BASE_FINGERPRINT``;
* only one confirmed unsigned original is eligible; a signed artifact is
  never substituted, and zero/ambiguous/unknown/non-PDF/corrupt/missing
  artifacts fail closed;
* normal staff agreement PDF reads route unsigned agreements to the confirmed
  unsigned primary and signed/superseded/discontinued agreements to the
  provider-attested signed PDF, without any provider network call and without
  opening a parent route;
* when a signed-family row has **zero** signed artifacts, exactly one confirmed
  unsigned primary may be served instead, unmistakably labelled as the
  generated (unsigned) copy — and any signed candidate, ambiguous candidate or
  unreadable signed candidate blocks that downgrade;
* the local comparison PDF stays readable, while new shadow forwarding,
  retries and delayed worker jobs fail in disabled mode without mutating a
  pending row;
* a failed audit refuses the bytes.

Routing inputs here are created directly as fixture artifacts (private
storage + model rows); they never depend on import acceptance, so archive
routing and normalized import are tested independently.
"""

from __future__ import annotations

import hashlib
import importlib
import io
import itertools
import json
import sys
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission, User
from django.core.files.base import ContentFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.models import AuditEvent

pytestmark = pytest.mark.django_db

def _synthetic_pdf(label: str) -> bytes:
    """A real, minimal synthetic PDF — valid enough for bounded validation.

    Serving now proves the artifact opens as a functioning PDF (page count),
    so positive fixtures must not be bare ``%PDF-`` headers.
    """
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((20, 100), label)
    data = document.tobytes()
    document.close()
    return bytes(data)


_PRIMARY_BODY = _synthetic_pdf("confirmed unsigned primary original")
_SIGNED_BODY = _synthetic_pdf("provider attested signed original")
_DECOY_BODY = _synthetic_pdf("wrong or decoy artifact")
_CORRUPT_BODY = b"corrupt replacement"
_NON_PDF_BODY = b"this is not a pdf document"

_ARCHIVE_PERMISSION = ("agreements", "view_legacyagreementartifact")
_SHADOW_URL_NAME = "admin:agreements_agreementpdfshadow_pdf"
_AGREEMENT_DOCUMENT_URL_NAME = "admin:agreements_agreement_docuseal_document"

# The plan adds this basis for the independently attested original primary PDF.
_CONFIRMED_UNSIGNED_BASIS = "attested_primary_unsigned"

# Unmistakable generated-copy marking (ASCII suffix, header, audit value and the
# Latvian change-page notice above the preview iframe).
_COPY_HEADER = "X-Agreement-Copy"
_COPY_HEADER_VALUE = "generated-unsigned"
_COPY_FILENAME_SUFFIX = "-genereta-kopija"
_COPY_NOTICE = (
    "Rāda ģenerēto (neparakstīto) līguma kopiju — "
    "parakstītais dokuments arhīvā nav pieejams."
)


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def isolated_private_storage(settings, tmp_path):
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path


def _models():
    from apps.agreements import models

    return models


def _grant_archive_permission(user):
    app_label, codename = _ARCHIVE_PERMISSION
    user.user_permissions.add(
        Permission.objects.get(
            content_type__app_label=app_label, codename=codename
        )
    )
    return user


@pytest.fixture
def archive_staff(db):
    user = User.objects.create_user(
        username="offline-archive-staff",
        email="offline-archive-staff@example.test",
        password="pw",
        is_staff=True,
    )
    return _grant_archive_permission(user)


@pytest.fixture
def staff_without_archive_permission(db):
    return User.objects.create_user(
        username="offline-archive-no-permission",
        email="offline-archive-no-permission@example.test",
        password="pw",
        is_staff=True,
    )


def _client_for(user):
    client = Client()
    client.force_login(user)
    return client


_agreement_counter = itertools.count(1)


def _make_agreement(member, **overrides):
    models = _models()
    defaults = {
        "member": member,
        "state": models.Agreement.State.GENERATED,
        "is_current": True,
        "document_backend": models.Agreement.DocumentBackend.DOCUSEAL,
        "generated_at": timezone.now(),
        "external_provider": "docuseal",
        "external_id": "submission-1",
        "agreement_number": f"OFFLINE-{next(_agreement_counter)}",
    }
    if "is_current" not in overrides and models.Agreement.objects.filter(
        member=member, is_current=True
    ).exists():
        defaults["is_current"] = False
    defaults.update(overrides)
    return models.Agreement.objects.create(**defaults)


def _make_archive(agreement, *, submission_id="submission-1", namespace="docuseal"):
    models = _models()
    return models.LegacyAgreementArchive.objects.create(
        source_namespace=namespace,
        source_submission_id=submission_id,
        agreement=agreement,
    )


def _make_artifact(
    archive,
    *,
    body: bytes = _PRIMARY_BODY,
    kind: str = "unsigned",
    basis: str = _CONFIRMED_UNSIGNED_BASIS,
    artifact_id: str = "artifact-1",
):
    models = _models()
    artifact = models.LegacyAgreementArtifact(
        archive=archive,
        source_artifact_id=artifact_id,
        kind=kind,
        classification_basis=basis,
        captured_at=timezone.now(),
        size_bytes=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
    )
    artifact.file.save("legacy-artifact.bin", ContentFile(body), save=False)
    artifact.save()
    return artifact


def _make_shadow(
    agreement,
    *,
    submission_id="submission-1",
    provenance=None,
    status="pending",
    snapshot=None,
):
    from apps.agreements.models import AgreementPDFShadow
    from apps.agreements.pdf_rendering import TEMPLATE_VERSION

    return AgreementPDFShadow.objects.create(
        agreement=agreement,
        primary_external_id=submission_id,
        template_version=TEMPLATE_VERSION,
        signing_path=agreement.signing_path,
        status=status,
        snapshot={} if snapshot is None else snapshot,
        provenance={} if provenance is None else provenance,
    )


def _former_identity(settings, *, url="https://former-docuseal.example.test/api/v1"):
    """Build the stored non-secret fingerprint, then switch to disabled mode.

    The current disabled mode must never derive the comparison fingerprint from
    live provider settings/credentials; it compares against the explicit
    offline setting instead.
    """
    from apps.agreements.shadow import primary_provider_identity

    settings.AGREEMENT_PROVIDER_MODE = "docuseal"
    settings.DOCUSEAL_API_URL = url
    identity = primary_provider_identity()
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    settings.LEGACY_ARCHIVE_SHADOW_API_BASE_FINGERPRINT = identity[
        "api_base_fingerprint"
    ]
    return identity


def _provenance(identity):
    return {
        "primary_provider": identity["mode"],
        "primary_provider_identity": identity,
    }


def _disabled_errors():
    """Accept the documented disabled error or a plain ValueError."""
    from apps.integrations import agreement_platform

    error = getattr(
        agreement_platform, "AgreementPlatformDisabledError", None
    )
    if error is None or not issubclass(error, Exception):
        return ValueError
    return (error, ValueError)


@contextmanager
def _forbid_provider_calls():
    from apps.integrations import docuseal

    with (
        patch(
            "apps.integrations.agreement_platform.stream_submission_document"
        ) as stream,
        patch(
            "apps.integrations.agreement_platform.create_submission"
        ) as create,
        patch.object(docuseal, "_request") as request,
    ):
        yield {"stream": stream, "create": create, "request": request}


def _force_audit_failure(monkeypatch):
    def failing_audit(**kwargs):
        return None

    for module_name in (
        "apps.agreements.admin",
        "apps.agreements.shadow_admin",
        "apps.agreements.legacy_archive_admin",
        "apps.agreements.document_proxy",
    ):
        importlib.import_module(module_name)

    monkeypatch.setattr("apps.core.audit.record_audit_event", failing_audit)
    for module_name in (
        "apps.agreements.admin",
        "apps.agreements.shadow_admin",
        "apps.agreements.legacy_archive_admin",
        "apps.agreements.document_proxy",
    ):
        module = sys.modules.get(module_name)
        if module is not None and hasattr(module, "record_audit_event"):
            monkeypatch.setattr(module, "record_audit_event", failing_audit)


def _shadow_url(shadow, source="primary", disposition=None):
    url = reverse(_SHADOW_URL_NAME, args=[shadow.pk, source])
    if disposition is not None:
        url = f"{url}?disposition={disposition}"
    return url


def _agreement_document_url(agreement, disposition=None):
    url = reverse(_AGREEMENT_DOCUMENT_URL_NAME, args=[agreement.pk])
    if disposition is not None:
        url = f"{url}?disposition={disposition}"
    return url


def _agreement_change_url(agreement):
    return reverse("admin:agreements_agreement_change", args=[agreement.pk])


def _assert_not_labelled_copy(response):
    assert _COPY_HEADER not in response
    assert _COPY_FILENAME_SUFFIX not in response["Content-Disposition"]


def _body(response):
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content)
    return response.content


def _ready_shadow_with_local_file(shadow, body: bytes = b"%PDF-comparison"):
    models = _models()
    shadow.file.save("shadow-local.pdf", ContentFile(body), save=False)
    models.AgreementPDFShadow.objects.filter(pk=shadow.pk).update(
        status="ready",
        file=shadow.file.name,
        file_size=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
        completed_at=timezone.now(),
    )
    shadow.refresh_from_db()
    return body


# ---------------------------------------------------------------------------
# Normalized import: new attested_primary_unsigned basis (string inputs)
# ---------------------------------------------------------------------------


def _capture(module, *, body=_PRIMARY_BODY, **changes):
    values = {
        "source_namespace": "docuseal",
        "source_submission_id": "submission-1",
        "source_artifact_id": "artifact-primary",
        "kind": "unsigned",
        "classification_basis": _CONFIRMED_UNSIGNED_BASIS,
        "captured_at": timezone.now(),
        "size_bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "source": io.BytesIO(body),
    }
    values.update(changes)
    return module.LegacyArtifactCapture(**values)


def test_attested_primary_unsigned_choice_is_string_backed():
    models = _models()

    assert (
        models.LegacyClassificationBasis.ATTESTED_PRIMARY_UNSIGNED
        == _CONFIRMED_UNSIGNED_BASIS
    )
    assert _CONFIRMED_UNSIGNED_BASIS in (
        models.LegacyClassificationBasis.values
    )


@pytest.mark.django_db(transaction=True)
def test_normalized_import_accepts_attested_primary_unsigned_for_unsigned(
    agreement_member,
):
    from apps.agreements import legacy_archive

    agreement = _make_agreement(agreement_member)

    result = legacy_archive.import_legacy_artifact(
        _capture(legacy_archive),
        agreement_id=agreement.pk,
        dry_run=False,
    )

    assert result.outcome == "imported"
    artifact = legacy_archive.LegacyAgreementArtifact.objects.get(
        pk=result.artifact_id
    )
    assert artifact.kind == "unsigned"
    assert artifact.classification_basis == _CONFIRMED_UNSIGNED_BASIS
    assert artifact.sha256 == hashlib.sha256(_PRIMARY_BODY).hexdigest()


def test_attested_primary_unsigned_is_rejected_for_signed_artifacts(
    agreement_member,
):
    from apps.agreements import legacy_archive

    agreement = _make_agreement(agreement_member)
    capture = _capture(
        legacy_archive,
        kind="signed",
        classification_basis=_CONFIRMED_UNSIGNED_BASIS,
    )

    result = legacy_archive.import_legacy_artifact(
        capture, agreement_id=agreement.pk, dry_run=False
    )

    assert result.outcome == "invalid"
    assert result.error_code == "invalid_classification"
    assert legacy_archive.LegacyAgreementArtifact.objects.count() == 0


def test_generic_provider_attested_unsigned_basis_still_imports(
    agreement_member,
):
    from apps.agreements import legacy_archive

    agreement = _make_agreement(agreement_member)

    result = legacy_archive.import_legacy_artifact(
        _capture(
            legacy_archive,
            classification_basis="provider_attested_unsigned",
        ),
        agreement_id=agreement.pk,
    )

    assert result.outcome == "would_import"
    assert result.error_code == ""


# ---------------------------------------------------------------------------
# Shadow comparison in disabled mode: exact linked archive + fingerprint
# ---------------------------------------------------------------------------


def test_shadow_comparison_serves_confirmed_unsigned_from_exact_linked_archive(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    agreement = _make_agreement(agreement_member)
    linked = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(linked)
    # A same-submission archive in another namespace is not authoritative.
    decoy = _make_archive(
        agreement, submission_id="submission-1", namespace="other-docuseal"
    )
    _make_artifact(
        decoy,
        body=_DECOY_BODY,
        artifact_id="decoy-artifact",
    )
    shadow = _make_shadow(agreement, provenance=_provenance(identity))
    client = _client_for(archive_staff)

    with _forbid_provider_calls() as provider:
        response = client.get(_shadow_url(shadow, disposition="inline"))

    assert response.status_code == 200
    assert _body(response) == _PRIMARY_BODY
    assert response["Content-Type"] == "application/pdf"
    assert "inline" in response["Content-Disposition"]
    assert "no-store" in response["Cache-Control"]
    assert response["X-Content-Type-Options"] == "nosniff"
    assert not provider["stream"].called
    assert not provider["create"].called
    assert not provider["request"].called
    assert AuditEvent.objects.filter(
        action=str(AuditEvent.Action.DOCUMENT_PREVIEWED)
    ).exists()


def test_shadow_comparison_supports_historical_agreement_rows(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    # Matching is against the shadow's saved submission, not the agreement's
    # current (possibly renewed) provider ID, and not current-row status.
    agreement = _make_agreement(
        agreement_member,
        is_current=False,
        external_id="current-submission-after-renewal",
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(archive)
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 200
    assert _body(response) == _PRIMARY_BODY


def test_shadow_comparison_requires_configured_offline_fingerprint(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    settings.LEGACY_ARCHIVE_SHADOW_API_BASE_FINGERPRINT = ""
    agreement = _make_agreement(agreement_member)
    _make_artifact(_make_archive(agreement))
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    with _forbid_provider_calls() as provider:
        response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 404
    assert _PRIMARY_BODY not in _body(response)
    assert not provider["stream"].called


def test_shadow_comparison_rejects_mismatched_stored_fingerprint(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    settings.LEGACY_ARCHIVE_SHADOW_API_BASE_FINGERPRINT = "f" * 64
    agreement = _make_agreement(agreement_member)
    _make_artifact(_make_archive(agreement))
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    with _forbid_provider_calls() as provider:
        response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 404
    assert not provider["stream"].called


def test_shadow_comparison_rejects_stub_provenance(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    settings.LEGACY_ARCHIVE_SHADOW_API_BASE_FINGERPRINT = "a" * 64
    agreement = _make_agreement(agreement_member)
    _make_artifact(_make_archive(agreement))
    shadow = _make_shadow(
        agreement,
        provenance={
            "primary_provider": "stub",
            "primary_provider_identity": {
                "mode": "stub",
                "api_base_fingerprint": "a" * 64,
            },
        },
    )

    with _forbid_provider_calls() as provider:
        response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 404
    assert not provider["stream"].called


def test_shadow_comparison_requires_matching_submission_id(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    agreement = _make_agreement(agreement_member)
    _make_artifact(
        _make_archive(agreement, submission_id="a-different-submission")
    )
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 404
    assert _PRIMARY_BODY not in _body(response)


def test_shadow_comparison_requires_configured_source_namespace(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    settings.LEGACY_ARCHIVE_SOURCE_NAMESPACE = "docuseal"
    agreement = _make_agreement(agreement_member)
    archive = _make_archive(
        agreement, submission_id="submission-1", namespace="other-docuseal"
    )
    _make_artifact(archive, body=_DECOY_BODY)
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 404
    assert _DECOY_BODY not in _body(response)


def test_shadow_comparison_requires_an_explicit_agreement_link(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    agreement = _make_agreement(agreement_member)
    ghost = _make_agreement(agreement_member, external_id="other-submission")
    archive = _make_archive(ghost, submission_id="submission-1")
    _make_artifact(archive)
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 404
    assert _PRIMARY_BODY not in _body(response)


def test_shadow_comparison_rejects_ambiguous_unsigned_originals(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    agreement = _make_agreement(agreement_member)
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(archive, artifact_id="primary-a")
    _make_artifact(archive, body=_DECOY_BODY, artifact_id="primary-b")
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    with _forbid_provider_calls() as provider:
        response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 404
    assert _PRIMARY_BODY not in _body(response)
    assert _DECOY_BODY not in _body(response)
    assert not provider["stream"].called


def test_shadow_comparison_never_substitutes_a_signed_artifact(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    agreement = _make_agreement(agreement_member)
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 404
    assert _SIGNED_BODY not in _body(response)


def test_shadow_comparison_ignores_generic_unsigned_artifacts(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    agreement = _make_agreement(agreement_member)
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(
        archive, basis="provider_attested_unsigned"
    )
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 404
    assert _PRIMARY_BODY not in _body(response)


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_shadow_comparison_fails_closed_for_unavailable_bytes(
    agreement_member, archive_staff, settings, damage
):
    identity = _former_identity(settings)
    agreement = _make_agreement(agreement_member)
    archive = _make_archive(agreement, submission_id="submission-1")
    artifact = _make_artifact(archive)
    if damage == "missing":
        artifact.file.storage.delete(artifact.file.name)
    else:
        with open(artifact.file.path, "wb") as handle:
            handle.write(_CORRUPT_BODY)
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    response = _client_for(archive_staff).get(_shadow_url(shadow))

    assert response.status_code == 404
    assert _PRIMARY_BODY not in _body(response)


def test_shadow_comparison_requires_archive_view_permission(
    agreement_member,
    staff_without_archive_permission,
    settings,
):
    identity = _former_identity(settings)
    agreement = _make_agreement(agreement_member)
    _make_artifact(_make_archive(agreement))
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    response = _client_for(staff_without_archive_permission).get(
        _shadow_url(shadow)
    )

    assert response.status_code in (403, 404)
    assert _PRIMARY_BODY not in _body(response)


def test_shadow_comparison_refuses_bytes_when_audit_fails(
    agreement_member, archive_staff, settings, monkeypatch
):
    identity = _former_identity(settings)
    agreement = _make_agreement(agreement_member)
    _make_artifact(_make_archive(agreement))
    shadow = _make_shadow(agreement, provenance=_provenance(identity))
    _force_audit_failure(monkeypatch)
    client = Client(raise_request_exception=False)
    client.force_login(archive_staff)

    with _forbid_provider_calls() as provider:
        response = client.get(_shadow_url(shadow))

    assert response.status_code == 500
    assert _PRIMARY_BODY not in _body(response)
    assert not provider["stream"].called


# ---------------------------------------------------------------------------
# Generated-copy selection: signed artifact first, unique unsigned only if none
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "state", ["signed", "superseded", "discontinued", "void"]
)
def test_select_staff_pdf_artifact_reports_generated_copy_for_signed_family(
    agreement_member, settings, state
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    from apps.agreements import legacy_archive

    overrides = {"state": state}
    if state in {"superseded", "discontinued"}:
        overrides["is_current"] = False
    if state == "void":
        overrides["signed_at"] = timezone.now()
    agreement = _make_agreement(agreement_member, **overrides)
    _make_artifact(_make_archive(agreement), artifact_id="primary")

    selection = legacy_archive.select_staff_pdf_artifact(agreement)

    assert selection.served_copy is True
    assert selection.artifact.kind == "unsigned"
    assert selection.artifact.classification_basis == _CONFIRMED_UNSIGNED_BASIS


def test_select_staff_pdf_artifact_does_not_flag_the_signed_artifact_as_copy(
    agreement_member, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    from apps.agreements import legacy_archive

    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement)
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )

    selection = legacy_archive.select_staff_pdf_artifact(agreement)

    assert selection.served_copy is False
    assert selection.artifact.kind == "signed"


@pytest.mark.parametrize("case", ["missing_artifact", "local_backend"])
def test_select_staff_pdf_artifact_raises_when_unavailable(
    agreement_member, settings, case
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    from apps.agreements import legacy_archive

    overrides = {"state": _models().Agreement.State.SIGNED}
    if case == "local_backend":
        overrides["document_backend"] = _models().Agreement.DocumentBackend.LOCAL
    agreement = _make_agreement(agreement_member, **overrides)
    archive = _make_archive(agreement)
    if case == "local_backend":
        # A local row is refused even when a matching archive artifact exists.
        _make_artifact(archive, artifact_id="primary")

    with pytest.raises(legacy_archive.LegacyArchiveError):
        legacy_archive.select_staff_pdf_artifact(agreement)


def test_resolve_staff_pdf_artifact_stays_a_compatible_wrapper(
    agreement_member, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    from apps.agreements import legacy_archive

    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    _make_artifact(_make_archive(agreement), artifact_id="primary")

    selection = legacy_archive.select_staff_pdf_artifact(agreement)
    resolved = legacy_archive.resolve_staff_pdf_artifact(agreement)

    assert resolved.pk == selection.artifact.pk


def test_select_staff_pdf_artifact_is_fenced_in_enabled_mode_without_reads(
    agreement_member, settings
):
    """The new selector is disabled-mode-only and must not query the archive.

    The old wrapper still supports enabled-mode direct calls; the new entry
    point refuses before any artifact lookup.
    """
    settings.AGREEMENT_PROVIDER_MODE = "docuseal"
    from apps.agreements import legacy_archive

    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    _make_artifact(_make_archive(agreement), artifact_id="primary")

    with (
        patch(
            "apps.agreements.legacy_archive._resolve_at_most_one"
        ) as at_most_one,
        patch(
            "apps.agreements.legacy_archive._resolve_exactly_one"
        ) as exactly_one,
    ):
        with pytest.raises(legacy_archive.LegacyArchiveError):
            legacy_archive.select_staff_pdf_artifact(agreement)

    at_most_one.assert_not_called()
    exactly_one.assert_not_called()


@pytest.mark.parametrize("has_signed", [True, False])
def test_resolve_staff_pdf_artifact_keeps_old_signed_behavior_when_enabled(
    agreement_member, settings, has_signed
):
    """The wrapper keeps its pre-generated-copy direct-call contract."""
    settings.AGREEMENT_PROVIDER_MODE = "docuseal"
    from apps.agreements import legacy_archive

    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement)
    _make_artifact(archive, artifact_id="primary")
    if has_signed:
        signed = _make_artifact(
            archive,
            body=_SIGNED_BODY,
            kind="signed",
            basis="provider_attested_signed",
            artifact_id="signed",
        )
        resolved = legacy_archive.resolve_staff_pdf_artifact(agreement)
        assert resolved.pk == signed.pk
    else:
        with pytest.raises(legacy_archive.LegacyArchiveError):
            legacy_archive.resolve_staff_pdf_artifact(agreement)


# ---------------------------------------------------------------------------
# Normal staff agreement PDF route in disabled mode
# ---------------------------------------------------------------------------


def test_unsigned_agreement_staff_download_serves_confirmed_unsigned_primary(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member,
        state=_models().Agreement.State.GENERATED,
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(archive)
    client = _client_for(archive_staff)

    with _forbid_provider_calls() as provider:
        response = client.get(
            _agreement_document_url(agreement, disposition="attachment")
        )

    assert response.status_code == 200
    assert _body(response) == _PRIMARY_BODY
    assert response["Content-Type"] == "application/pdf"
    assert "attachment" in response["Content-Disposition"]
    assert "no-store" in response["Cache-Control"]
    assert response["X-Content-Type-Options"] == "nosniff"
    _assert_not_labelled_copy(response)
    assert not provider["stream"].called
    assert not provider["create"].called
    assert not provider["request"].called
    assert AuditEvent.objects.filter(
        action=str(AuditEvent.Action.DOCUMENT_DOWNLOADED)
    ).exists()


@pytest.mark.parametrize(
    "state", ["signed", "superseded", "discontinued"]
)
def test_signed_agreement_staff_download_serves_provider_attested_signed(
    agreement_member, archive_staff, settings, state
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    models = _models()
    agreement = _make_agreement(
        agreement_member,
        state=state,
        is_current=state == "signed",
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )
    client = _client_for(archive_staff)

    with _forbid_provider_calls() as provider:
        response = client.get(_agreement_document_url(agreement))

    assert response.status_code == 200
    assert _body(response) == _SIGNED_BODY
    assert not provider["stream"].called
    event = AuditEvent.objects.get(
        action=str(AuditEvent.Action.DOCUMENT_PREVIEWED)
    )
    assert "served_copy" not in event.metadata


def test_signed_agreement_prefers_signed_over_an_unsigned_original(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(archive, artifact_id="primary")
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
        artifact_id="signed",
    )

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 200
    assert _body(response) == _SIGNED_BODY
    _assert_not_labelled_copy(response)


def test_unsigned_agreement_prefers_the_confirmed_primary_over_signed(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SENT
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(archive, artifact_id="primary")
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
        artifact_id="signed",
    )

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 200
    assert _body(response) == _PRIMARY_BODY
    _assert_not_labelled_copy(response)


def test_signed_agreement_without_any_artifact_is_unavailable(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    _make_archive(agreement, submission_id="submission-1")

    with _forbid_provider_calls() as provider:
        response = _client_for(archive_staff).get(
            _agreement_document_url(agreement)
        )

    assert response.status_code == 404
    assert _COPY_HEADER not in response
    assert not provider["stream"].called


def test_signed_agreement_with_only_unsigned_primary_serves_labelled_copy(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member,
        state=_models().Agreement.State.SIGNED,
        agreement_number="COPY-001",
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(archive)

    with _forbid_provider_calls() as provider:
        response = _client_for(archive_staff).get(
            _agreement_document_url(agreement, disposition="attachment")
        )

    assert response.status_code == 200
    assert _body(response) == _PRIMARY_BODY
    assert response[_COPY_HEADER] == _COPY_HEADER_VALUE
    # The copy filename keeps the descriptive ASCII transliteration: the
    # fixture member is "Jānis Bērziņš", so a unicode slug or raw diacritic
    # would show up here.
    disposition = response["Content-Disposition"]
    assert "filename*=utf-8''" not in disposition
    assert disposition == (
        'attachment; filename="'
        "janis-berzins-electronic-copy-001-genereta-kopija.pdf"
        '"'
    )
    assert not provider["stream"].called
    assert not provider["create"].called
    assert not provider["request"].called
    event = AuditEvent.objects.get(
        action=str(AuditEvent.Action.DOCUMENT_DOWNLOADED)
    )
    metadata = event.metadata
    assert metadata["served_copy"] == "generated_unsigned"
    assert metadata["document_backend"] == "legacy_archive"
    serialized = json.dumps(metadata)
    assert "janis-berzins" not in serialized
    assert "submission-1" not in serialized


def test_signed_agreement_with_duplicate_unsigned_primaries_is_unavailable(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(archive, artifact_id="primary-a")
    _make_artifact(archive, body=_DECOY_BODY, artifact_id="primary-b")

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 404
    assert _PRIMARY_BODY not in _body(response)
    assert _DECOY_BODY not in _body(response)
    assert _COPY_HEADER not in response


def test_signed_agreement_with_duplicate_signed_artifacts_does_not_downgrade(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
        artifact_id="signed-a",
    )
    _make_artifact(
        archive,
        body=_DECOY_BODY,
        kind="signed",
        basis="provider_attested_signed",
        artifact_id="signed-b",
    )
    _make_artifact(archive, artifact_id="primary")

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 404
    assert _SIGNED_BODY not in _body(response)
    assert _DECOY_BODY not in _body(response)
    assert _PRIMARY_BODY not in _body(response)
    assert _COPY_HEADER not in response


def test_signed_agreement_with_corrupt_signed_artifact_does_not_downgrade(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    signed = _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )
    with open(signed.file.path, "wb") as handle:
        handle.write(_CORRUPT_BODY)
    _make_artifact(archive, artifact_id="primary")

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 404
    assert _SIGNED_BODY not in _body(response)
    assert _PRIMARY_BODY not in _body(response)
    assert _COPY_HEADER not in response


def test_void_agreement_with_signed_at_serves_labelled_copy(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member,
        state=_models().Agreement.State.VOID,
        signed_at=timezone.now(),
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(archive)

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement, disposition="attachment")
    )

    assert response.status_code == 200
    assert _body(response) == _PRIMARY_BODY
    assert response[_COPY_HEADER] == _COPY_HEADER_VALUE
    assert _COPY_FILENAME_SUFFIX in response["Content-Disposition"]


def test_void_agreement_without_signed_at_does_not_downgrade(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member,
        state=_models().Agreement.State.VOID,
        signed_at=None,
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(archive)

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 404
    assert _PRIMARY_BODY not in _body(response)
    assert _COPY_HEADER not in response


def test_unsigned_agreement_without_primary_artifact_is_unavailable(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.GENERATED
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 404
    assert _SIGNED_BODY not in _body(response)


def test_signed_agreement_with_ambiguous_signed_artifacts_is_unavailable(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
        artifact_id="signed-a",
    )
    _make_artifact(
        archive,
        body=_DECOY_BODY,
        kind="signed",
        basis="provider_attested_signed",
        artifact_id="signed-b",
    )

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 404
    assert _SIGNED_BODY not in _body(response)
    assert _DECOY_BODY not in _body(response)


@pytest.mark.parametrize(
    "kind,basis,body",
    [
        ("unknown", "unknown", _DECOY_BODY),
        ("signed", "provider_attested_signed", _NON_PDF_BODY),
    ],
)
def test_staff_download_refuses_unknown_or_non_pdf_artifacts(
    agreement_member, archive_staff, settings, kind, basis, body
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    _make_artifact(archive, body=body, kind=kind, basis=basis)

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 404
    assert body not in _body(response)


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_staff_download_fails_closed_for_unavailable_archive_bytes(
    agreement_member, archive_staff, settings, damage
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement, submission_id="submission-1")
    artifact = _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )
    if damage == "missing":
        artifact.file.storage.delete(artifact.file.name)
    else:
        with open(artifact.file.path, "wb") as handle:
            handle.write(_CORRUPT_BODY)

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 404
    assert _SIGNED_BODY not in _body(response)


def test_staff_download_requires_an_exact_archive_identity(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member,
        state=_models().Agreement.State.SIGNED,
        external_id="submission-1",
    )
    decoy = _make_agreement(
        agreement_member, external_id="other-submission"
    )
    _make_artifact(
        _make_archive(decoy, submission_id="submission-1"),
        body=_DECOY_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )
    # The target agreement has a linked archive with the wrong submission ID;
    # its signed bytes must not be served for the requested submission.
    _make_artifact(
        _make_archive(agreement, submission_id="mismatched-submission"),
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )

    response = _client_for(archive_staff).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code == 404
    assert _SIGNED_BODY not in _body(response)
    assert _DECOY_BODY not in _body(response)


def test_staff_download_requires_archive_view_permission(
    agreement_member,
    staff_without_archive_permission,
    settings,
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement)
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )

    response = _client_for(staff_without_archive_permission).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code in (403, 404)
    assert _SIGNED_BODY not in _body(response)


def test_generated_copy_still_requires_archive_view_permission(
    agreement_member,
    staff_without_archive_permission,
    settings,
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    _make_artifact(_make_archive(agreement), artifact_id="primary")

    response = _client_for(staff_without_archive_permission).get(
        _agreement_document_url(agreement)
    )

    assert response.status_code in (403, 404)
    assert _PRIMARY_BODY not in _body(response)
    assert _COPY_HEADER not in response


def test_shadow_original_route_is_not_labelled_as_generated_copy(
    agreement_member, archive_staff, settings
):
    identity = _former_identity(settings)
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    _make_artifact(_make_archive(agreement, submission_id="submission-1"))
    shadow = _make_shadow(agreement, provenance=_provenance(identity))

    response = _client_for(archive_staff).get(
        _shadow_url(shadow, disposition="attachment")
    )

    assert response.status_code == 200
    assert _body(response) == _PRIMARY_BODY
    _assert_not_labelled_copy(response)


def test_enabled_provider_mode_keeps_the_provider_as_the_only_source(
    agreement_member, archive_staff, settings
):
    from apps.integrations import agreement_platform as ap

    settings.AGREEMENT_PROVIDER_MODE = "docuseal"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    _make_artifact(_make_archive(agreement), artifact_id="primary")
    fake = ap.DocumentStream(
        filename="",
        content_type="application/pdf",
        chunks=iter([b"%PDF-provider-bytes"]),
    )
    client = _client_for(archive_staff)

    with (
        patch(
            "apps.agreements.document_proxy.select_staff_pdf_artifact"
        ) as proxy_selector,
        patch(
            "apps.agreements.admin.select_staff_pdf_artifact"
        ) as admin_selector,
        patch(
            "apps.integrations.agreement_platform.stream_submission_document",
            return_value=fake,
        ) as stream,
    ):
        response = client.get(_agreement_document_url(agreement))
        change_page = client.get(_agreement_change_url(agreement))

    assert response.status_code == 200
    assert _body(response) == b"%PDF-provider-bytes"
    assert _COPY_HEADER not in response
    stream.assert_called_once_with("submission-1")
    # Enabled mode never reaches archive selection, including on the change
    # page, where no generated-copy notice may appear.
    proxy_selector.assert_not_called()
    admin_selector.assert_not_called()
    assert change_page.status_code == 200
    assert _COPY_NOTICE not in change_page.content.decode()


# ---------------------------------------------------------------------------
# Admin change page: generated-copy notice above the preview iframe
# ---------------------------------------------------------------------------


def test_change_page_shows_copy_notice_above_the_preview_iframe(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    _make_artifact(_make_archive(agreement), artifact_id="primary")

    with _forbid_provider_calls() as provider:
        response = _client_for(archive_staff).get(
            _agreement_change_url(agreement)
        )

    assert response.status_code == 200
    html = response.content.decode()
    assert _COPY_NOTICE in html
    assert html.index(_COPY_NOTICE) < html.index(
        "mms-agreement-document-iframe"
    )
    assert not provider["stream"].called
    assert not provider["create"].called
    assert not provider["request"].called


def test_change_page_omits_copy_notice_when_signed_artifact_exists(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    _make_artifact(
        _make_archive(agreement),
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )

    response = _client_for(archive_staff).get(
        _agreement_change_url(agreement)
    )

    assert response.status_code == 200
    assert _COPY_NOTICE not in response.content.decode()


def test_change_page_omits_copy_notice_for_unsigned_agreement(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SENT
    )
    _make_artifact(_make_archive(agreement), artifact_id="primary")

    response = _client_for(archive_staff).get(
        _agreement_change_url(agreement)
    )

    assert response.status_code == 200
    assert _COPY_NOTICE not in response.content.decode()


def test_staff_download_does_not_open_a_parent_route(
    agreement_member, verified_client, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement)
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )

    response = verified_client.get(_agreement_document_url(agreement))

    assert response.status_code in (302, 403)
    assert _SIGNED_BODY not in _body(response)
    assert not AuditEvent.objects.filter(
        action__in=[
            str(AuditEvent.Action.DOCUMENT_PREVIEWED),
            str(AuditEvent.Action.DOCUMENT_DOWNLOADED),
        ]
    ).exists()


def test_staff_download_refuses_bytes_when_audit_fails(
    agreement_member, archive_staff, settings, monkeypatch
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(
        agreement_member, state=_models().Agreement.State.SIGNED
    )
    archive = _make_archive(agreement)
    _make_artifact(
        archive,
        body=_SIGNED_BODY,
        kind="signed",
        basis="provider_attested_signed",
    )
    _force_audit_failure(monkeypatch)
    client = Client(raise_request_exception=False)
    client.force_login(archive_staff)

    with _forbid_provider_calls() as provider:
        response = client.get(_agreement_document_url(agreement))

    assert response.status_code == 500
    assert _SIGNED_BODY not in _body(response)
    assert not provider["stream"].called


# ---------------------------------------------------------------------------
# Shadow local PDF stays readable; disabled work fails without mutation
# ---------------------------------------------------------------------------


def test_ready_shadow_local_pdf_remains_readable_in_disabled_mode(
    agreement_member, archive_staff, settings
):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    agreement = _make_agreement(agreement_member)
    shadow = _make_shadow(agreement, provenance={})
    body = _ready_shadow_with_local_file(shadow)

    with _forbid_provider_calls() as provider:
        response = _client_for(archive_staff).get(
            _shadow_url(shadow, source="local")
        )

    assert response.status_code == 200
    assert _body(response) == body
    assert "no-store" in response["Cache-Control"]
    assert response["X-Content-Type-Options"] == "nosniff"
    assert not provider["stream"].called


def test_disabled_mode_blocks_new_shadow_forwarding(
    agreement_member, settings
):
    from apps.agreements.models import AgreementPDFShadow
    from apps.agreements.shadow import enqueue_agreement_pdf_shadow
    from apps.agreements.pdf_rendering import validate_snapshot
    from apps.integrations.agreement_platform import SubmissionResult
    from apps.integrations.docuseal import _build_field_payload

    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    settings.AGREEMENT_PDF_SHADOW_ENABLED = True
    agreement = _make_agreement(agreement_member)
    snapshot = validate_snapshot(
        {
            "fields": _build_field_payload(agreement),
            "signing_path": agreement.signing_path,
        }
    )
    result = SubmissionResult(
        "submission-1", "", "pending", snapshot
    )

    with _forbid_provider_calls() as provider:
        with patch("apps.agreements.shadow.async_task") as queue:
            with pytest.raises(_disabled_errors()):
                enqueue_agreement_pdf_shadow(agreement, result)

    assert not AgreementPDFShadow.objects.exists()
    assert not queue.called
    assert not provider["stream"].called
    assert not provider["create"].called


def test_disabled_mode_blocks_shadow_retry_without_pending_mutation(
    agreement_member, settings
):
    from apps.agreements.models import AgreementPDFShadow
    from apps.agreements.shadow import retry_pdf_shadow

    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    settings.AGREEMENT_PDF_SHADOW_ENABLED = True
    agreement = _make_agreement(agreement_member)
    shadow = _make_shadow(
        agreement,
        status="failed",
        snapshot={"fields": {"member_full_name": "Jānis Bērziņš"}},
    )
    AgreementPDFShadow.objects.filter(pk=shadow.pk).update(
        error_code="render_failed"
    )
    shadow.refresh_from_db()

    with _forbid_provider_calls() as provider:
        with patch("apps.agreements.shadow.async_task") as queue:
            with pytest.raises(_disabled_errors()):
                retry_pdf_shadow(shadow)

    shadow.refresh_from_db()
    assert shadow.status == "failed"
    assert shadow.error_code == "render_failed"
    assert not queue.called
    assert not provider["stream"].called


def test_disabled_mode_blocks_delayed_worker_without_pending_mutation(
    agreement_member, settings
):
    from apps.agreements.shadow_tasks import render_agreement_pdf_shadow

    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    settings.AGREEMENT_PDF_SHADOW_ENABLED = True
    agreement = _make_agreement(agreement_member)
    frozen = {"fields": {"member_full_name": "Jānis Bērziņš"}}
    shadow = _make_shadow(agreement, status="pending", snapshot=frozen)

    with _forbid_provider_calls() as provider:
        with patch(
            "apps.agreements.shadow_tasks.render_shadow_pdf"
        ) as render:
            with pytest.raises(_disabled_errors()):
                render_agreement_pdf_shadow(shadow.pk)

    shadow.refresh_from_db()
    assert shadow.status == "pending"
    assert shadow.snapshot == frozen
    assert not shadow.file
    assert not render.called
    assert not provider["stream"].called
