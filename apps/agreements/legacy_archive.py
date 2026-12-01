"""Provider-independent inventory and private import for legacy agreements.

This module never contacts DocuSeal (or any provider), never sends mail and
never changes signing, billing or lifecycle state. It accepts normalized
capture input from trusted offline tooling, publishes exact private bytes with
verified metadata, and exposes safe inventory rows for reconciliation.

Publication is deliberately refused while a caller-owned database transaction
is open: this function cannot observe a later outer rollback, so returning
success there could leave private bytes without a database row. Callers must
supply one artifact per call at autocommit scope and replay stable keys.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import BinaryIO, Iterable, cast

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Count
from django.utils import timezone

from apps.agreements.models import (
    MAX_LEGACY_ARTIFACT_BYTES,
    Agreement,
    AgreementPDFShadow,
    LegacyAgreementArchive,
    LegacyAgreementArtifact,
    LegacyArtifactKind,
    LegacyClassificationBasis,
)

logger = logging.getLogger(__name__)

# Deployment namespace is deliberately distinct from the provider marker
# (``Agreement.external_provider``). One deployment may point at many provider
# environments, so captures are accepted only for the configured namespace.
DEFAULT_SOURCE_NAMESPACE = "docuseal"
DOCUSEAL_PROVIDER_MARKER = "docuseal"
_SOURCE_NAMESPACE_PATTERN = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}\Z"
)

# Derive identifier bounds from the durable model fields rather than guessing
# a provider format. Identifiers may contain Unicode text; only length,
# leading/trailing whitespace and control characters are rejected.
_SUBMISSION_ID_MAX_LENGTH = int(
    LegacyAgreementArchive._meta.get_field("source_submission_id").max_length
    or 0
)
_ARTIFACT_ID_MAX_LENGTH = int(
    LegacyAgreementArtifact._meta.get_field("source_artifact_id").max_length
    or 0
)

# Capture-side failure codes are generic and contain no filenames or payloads.
INVALID_CAPTURE = "invalid_capture"
INVALID_CLASSIFICATION = "invalid_classification"
SOURCE_NAMESPACE_MISMATCH = "source_namespace_mismatch"
ARTIFACT_TOO_LARGE = "artifact_too_large"
SIZE_MISMATCH = "size_mismatch"
HASH_MISMATCH = "hash_mismatch"
SOURCE_READ_FAILED = "source_read_failed"
STORAGE_FAILED = "storage_failed"
PUBLICATION_FAILED = "publication_failed"
ARTIFACT_CONFLICT = "artifact_conflict"
AGREEMENT_MISMATCH = "agreement_mismatch"
AMBIGUOUS_ASSOCIATION = "ambiguous_association"
CALLER_TRANSACTION = "caller_transaction"

_KIND_BASIS = {
    "signed": "provider_attested_signed",
    "unsigned": "provider_attested_unsigned",
    "evidence": "provider_attested_evidence",
    "unknown": "unknown",
}

# ``unsigned`` accepts the generic provider-attested basis as well as the
# stricter original-primary basis. No other kind may claim the latter.
_UNSIGNED_BASES = {
    LegacyClassificationBasis.PROVIDER_ATTESTED_UNSIGNED,
    LegacyClassificationBasis.ATTESTED_PRIMARY_UNSIGNED,
}


class LegacyImportOutcome(str, Enum):
    WOULD_IMPORT = "would_import"
    IMPORTED = "imported"
    UNCHANGED = "unchanged"
    CONFLICT = "conflict"
    INVALID = "invalid"
    FAILED = "failed"


@dataclass(frozen=True)
class LegacyArtifactCapture:
    """One normalized provider artifact, already identified by offline tooling."""

    source_namespace: str
    source_submission_id: str
    source_artifact_id: str
    kind: str
    classification_basis: str
    captured_at: datetime
    size_bytes: int
    sha256: str
    source: BinaryIO


@dataclass(frozen=True)
class LegacyImportResult:
    outcome: LegacyImportOutcome
    archive_id: int | None = None
    artifact_id: int | None = None
    error_code: str = ""


@dataclass(frozen=True)
class LegacyInventoryRow:
    agreement_id: int
    state: str
    is_current: bool
    external_provider: str
    external_id: str
    external_state: str
    has_external_id: bool
    external_error_code: str
    has_signed_artifact: bool
    has_generated_document: bool
    # Exactly one linked archive keeps ``archive_id``; multiple linked archives
    # are reported through ``archive_ids`` instead of silently choosing one.
    archive_id: int | None
    archive_ids: tuple[int, ...]
    artifact_count: int
    duplicate_external_id: bool


@dataclass(frozen=True)
class LegacyInventoryPage:
    rows: tuple[LegacyInventoryRow, ...]
    next_cursor: int | None


@dataclass(frozen=True)
class StaffPdfSelection:
    """One staff PDF artifact plus whether it is a generated copy.

    ``served_copy`` is true only for the unsigned primary fallback used when a
    signed agreement has no eligible signed artifact. The signed artifact is
    never labelled as a copy.
    """

    artifact: LegacyAgreementArtifact
    served_copy: bool


class LegacyArchiveError(Exception):
    """Fail-closed archive read error with a generic code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _SourceReadError(Exception):
    pass


class _StorageFailure(Exception):
    pass


class _ArchiveConflict(Exception):
    def __init__(
        self, archive_id: int | None, artifact_id: int | None
    ) -> None:
        self.archive_id = archive_id
        self.artifact_id = artifact_id
        super().__init__(ARTIFACT_CONFLICT)


class _AssociationFailure(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def inventory_legacy_agreements(
    *, after_id: int = 0, limit: int = 100
) -> LegacyInventoryPage:
    """Return one frozen, keyset-paged page of non-local agreement rows."""
    if limit < 1:
        raise ValueError("limit must be positive")
    agreements = list(
        Agreement.objects.exclude(
            document_backend=Agreement.DocumentBackend.LOCAL
        )
        .filter(pk__gt=after_id)
        .order_by("pk")[: limit + 1]
    )
    has_more = len(agreements) > limit
    page_agreements = agreements[:limit]
    agreement_ids = [agreement.pk for agreement in page_agreements]

    duplicate_scopes = _duplicate_scopes_for_ids(
        [
            agreement.external_id
            for agreement in page_agreements
            if agreement.external_id
        ]
    )
    archives_by_agreement: dict[int, list[LegacyAgreementArchive]] = {}
    if agreement_ids:
        archives = (
            LegacyAgreementArchive.objects.filter(
                agreement_id__in=agreement_ids
            )
            .annotate(artifact_total=Count("artifacts"))
            .order_by("pk")
        )
        for archive in archives:
            if archive.agreement_id is not None:
                archives_by_agreement.setdefault(
                    archive.agreement_id, []
                ).append(archive)

    generated_ids = set(
        Agreement.objects.filter(
            pk__in=agreement_ids,
            generated_document__isnull=False,
        ).values_list("pk", flat=True)
    )

    rows: list[LegacyInventoryRow] = []
    for agreement in page_agreements:
        linked_archives = archives_by_agreement.get(agreement.pk, [])
        archive_ids = tuple(archive.pk for archive in linked_archives)
        rows.append(
            LegacyInventoryRow(
                agreement_id=agreement.pk,
                state=agreement.state,
                is_current=agreement.is_current,
                external_provider=agreement.external_provider,
                external_id=agreement.external_id,
                external_state=agreement.external_state,
                has_external_id=bool(agreement.external_id),
                external_error_code=agreement.external_error_code,
                has_signed_artifact=bool(agreement.signed_artifact),
                has_generated_document=agreement.pk in generated_ids,
                archive_id=(
                    archive_ids[0] if len(archive_ids) == 1 else None
                ),
                archive_ids=archive_ids,
                artifact_count=sum(
                    int(archive.artifact_total)
                    for archive in linked_archives
                ),
                duplicate_external_id=(
                    bool(agreement.external_id)
                    and agreement.external_provider
                    in duplicate_scopes.get(agreement.external_id, set())
                ),
            )
        )

    next_cursor = (
        page_agreements[-1].pk if has_more and page_agreements else None
    )
    return LegacyInventoryPage(rows=tuple(rows), next_cursor=next_cursor)


def count_duplicate_external_id_groups(
    *, external_ids: Iterable[str] | None = None
) -> int:
    """Count duplicate provider+submission groups for the requested IDs.

    Duplicate scope is ``(external_provider, external_id)`` to match import
    association. A blank provider is never treated as safely disjoint: for one
    submission ID it makes every provider row ambiguous and is counted once.
    Passing ``external_ids`` keeps a command page consistently page-scoped;
    omitting it counts the whole non-local domain.
    """
    queryset = Agreement.objects.exclude(
        document_backend=Agreement.DocumentBackend.LOCAL
    ).exclude(external_id="")
    if external_ids is not None:
        identifiers = {identifier for identifier in external_ids if identifier}
        if not identifiers:
            return 0
        queryset = queryset.filter(external_id__in=identifiers)
    scopes = _duplicate_scopes(
        queryset.values_list("external_id", "external_provider")
    )
    return sum(
        1 if "" in providers else len(providers)
        for providers in scopes.values()
    )


def _duplicate_scopes_for_ids(
    external_ids: Iterable[str],
) -> dict[str, set[str]]:
    identifiers = {identifier for identifier in external_ids if identifier}
    if not identifiers:
        return {}
    return _duplicate_scopes(
        Agreement.objects.exclude(
            document_backend=Agreement.DocumentBackend.LOCAL
        )
        .exclude(external_id="")
        .filter(external_id__in=identifiers)
        .values_list("external_id", "external_provider")
    )


def _duplicate_scopes(
    rows: Iterable[tuple[str, str]],
) -> dict[str, set[str]]:
    grouped: dict[str, list[str]] = {}
    for external_id, provider in rows:
        if not external_id:
            continue
        grouped.setdefault(external_id, []).append(provider or "")

    scopes: dict[str, set[str]] = {}
    for external_id, providers in grouped.items():
        if len(providers) < 2:
            continue
        if "" in providers:
            # An empty provider could belong to any provider. Keep every row
            # for this submission ambiguous instead of assuming disjointness.
            scopes[external_id] = set(providers) | {""}
            continue
        counts = Counter(providers)
        duplicate_providers = {
            provider for provider, total in counts.items() if total > 1
        }
        if duplicate_providers:
            scopes[external_id] = duplicate_providers
    return scopes


def import_legacy_artifact(
    capture: LegacyArtifactCapture,
    *,
    agreement_id: int | None = None,
    dry_run: bool = True,
) -> LegacyImportResult:
    """Validate and optionally publish one normalized legacy artifact.

    Dry-run is the default and writes nothing. Real publication is refused in
    a caller-owned atomic transaction so a later outer rollback can never
    orphan private bytes. Replayed keys compare metadata and bytes instead of
    overwriting or silently attaching an unlinked archive.
    """
    invalid_code = _validation_error(capture)
    if invalid_code:
        return _result(LegacyImportOutcome.INVALID, error_code=invalid_code)

    try:
        data = _read_capture_bytes(capture)
    except _SourceReadError:
        return _result(
            LegacyImportOutcome.FAILED, error_code=SOURCE_READ_FAILED
        )
    if len(data) != capture.size_bytes:
        return _result(LegacyImportOutcome.INVALID, error_code=SIZE_MISMATCH)
    if hashlib.sha256(data).hexdigest() != capture.sha256:
        return _result(LegacyImportOutcome.INVALID, error_code=HASH_MISMATCH)

    agreement: Agreement | None = None
    if agreement_id is not None:
        try:
            agreement = Agreement.objects.get(pk=agreement_id)
        except Agreement.DoesNotExist:
            return _result(
                LegacyImportOutcome.INVALID,
                error_code=AGREEMENT_MISMATCH,
            )

    archive = LegacyAgreementArchive.objects.filter(
        source_namespace=capture.source_namespace,
        source_submission_id=capture.source_submission_id,
    ).first()

    if archive is not None:
        # Explicit link state is immutable on replay. A mismatched caller is a
        # conflict even when the requested agreement itself looks unrelated.
        if agreement_id is not None and archive.agreement_id != agreement_id:
            return _result(
                LegacyImportOutcome.CONFLICT,
                archive_id=archive.pk,
                artifact_id=_existing_artifact_id(archive, capture),
                error_code=ARTIFACT_CONFLICT,
            )
        existing = LegacyAgreementArtifact.objects.filter(
            archive=archive,
            source_artifact_id=capture.source_artifact_id,
        ).first()
        if existing is not None:
            return _replay_result(existing, capture)
    elif agreement is not None:
        association_error = _association_error(capture, agreement)
        if association_error:
            return _result(
                LegacyImportOutcome.INVALID, error_code=association_error
            )

    if dry_run:
        return _result(LegacyImportOutcome.WOULD_IMPORT)

    if connection.in_atomic_block:
        return _result(
            LegacyImportOutcome.FAILED, error_code=CALLER_TRANSACTION
        )

    return _publish(capture, data, agreement_id)


def open_verified_legacy_artifact(
    artifact: LegacyAgreementArtifact,
) -> BinaryIO:
    """Open, verify and return the same bounded stream for private serving.

    Missing or corrupt bytes fail closed; the caller never receives a second,
    unverified stream and there is no provider fallback.
    """
    if not artifact.file or not artifact.file.name:
        raise LegacyArchiveError("artifact_missing")
    expected_size = int(artifact.size_bytes or 0)
    if (
        expected_size <= 0
        or expected_size > MAX_LEGACY_ARTIFACT_BYTES
        or len(artifact.sha256 or "") != 64
    ):
        raise LegacyArchiveError("artifact_corrupt")
    storage = artifact.file.storage
    try:
        handle = storage.open(artifact.file.name, "rb")
    except FileNotFoundError:
        raise LegacyArchiveError("artifact_missing") from None
    except Exception:
        raise LegacyArchiveError("artifact_unavailable") from None
    try:
        data = handle.read(MAX_LEGACY_ARTIFACT_BYTES + 1)
    except Exception:
        handle.close()
        raise LegacyArchiveError("artifact_unavailable") from None
    if (
        len(data) != expected_size
        or len(data) > MAX_LEGACY_ARTIFACT_BYTES
        or hashlib.sha256(data).hexdigest() != artifact.sha256
    ):
        handle.close()
        raise LegacyArchiveError("artifact_corrupt")
    try:
        handle.seek(0)
    except Exception:
        handle.close()
        raise LegacyArchiveError("artifact_unavailable") from None
    return cast(BinaryIO, handle)


# States that prove the agreement was signed at some point. A void row is
# deliberately NOT in this set: void alone says nothing about prior signing,
# so it is resolved separately from the explicit ``signed_at`` timestamp.
_SIGNED_STATES = {
    Agreement.State.SIGNED,
    Agreement.State.SUPERSEDED,
    Agreement.State.DISCONTINUED,
}
_UNSIGNED_STATES = {Agreement.State.GENERATED, Agreement.State.SENT}


def configured_source_namespace() -> str:
    """The single deployment namespace accepted for archive identity."""
    return _configured_source_namespace()


def is_legacy_agreement(agreement: Agreement) -> bool:
    """True only for a DocuSeal-backed row with the durable provider marker."""
    return bool(
        agreement.document_backend == Agreement.DocumentBackend.DOCUSEAL
        and agreement.external_provider == DOCUSEAL_PROVIDER_MARKER
    )


def resolve_staff_pdf_artifact(
    agreement: Agreement,
) -> LegacyAgreementArtifact:
    """Compatibility wrapper returning only the selected artifact.

    Existing direct callers keep their old contract: generated-copy fallback
    follows the current provider posture, so enabled mode still requires the
    signed artifact for signed rows. New offline callers must use
    :func:`select_staff_pdf_artifact`, which is disabled-mode-only.
    """
    return _select_staff_pdf_artifact(
        agreement, allow_generated_copy=_provider_disabled()
    ).artifact


def select_staff_pdf_artifact(
    agreement: Agreement,
) -> StaffPdfSelection:
    """Disabled-mode entry point: select archive metadata, not bytes.

    Fenced at entry so an enabled provider mode never reads the archive.
    Returns the single eligible artifact row and whether it must be served as
    a generated copy. Byte size/hash/PDF validity are verified later by
    ``read_verified_pdf_artifact``; selection never reads document content.

    * signed / superseded / discontinued -> the provider-attested signed PDF;
    * void -> the same precedence as the signed family only when ``signed_at``
      proves prior signing, otherwise unavailable (never downgraded);
    * signed-like rows with no signed artifact -> the independently attested
      ORIGINAL unsigned PDF as a labelled generated copy;
    * generated / sent -> the independently attested ORIGINAL unsigned PDF,
      not a copy;
    * everything else -> unavailable.

    The signed artifact always wins when it exists. Zero signed candidates only
    falls back to the unsigned primary in disabled mode; duplicate signed
    candidates, duplicate unsigned primaries or missing identity raise instead
    of guessing. The archive must be explicitly linked to this agreement and
    match the configured source namespace and the agreement's own submission
    id.
    """
    if not _provider_disabled():
        raise LegacyArchiveError("artifact_unavailable")
    return _select_staff_pdf_artifact(agreement, allow_generated_copy=True)


def _select_staff_pdf_artifact(
    agreement: Agreement,
    *,
    allow_generated_copy: bool,
) -> StaffPdfSelection:
    """Shared selection policy; callers own the generated-copy posture."""
    if not is_legacy_agreement(agreement) or not agreement.external_id:
        raise LegacyArchiveError("artifact_unavailable")
    if agreement.state in _SIGNED_STATES:
        signed_like = True
    elif agreement.state in _UNSIGNED_STATES:
        signed_like = False
    elif agreement.state == Agreement.State.VOID:
        if agreement.signed_at is None:
            raise LegacyArchiveError("artifact_unavailable")
        signed_like = True
    else:
        raise LegacyArchiveError("artifact_unavailable")

    unsigned_kind = str(LegacyArtifactKind.UNSIGNED)
    unsigned_basis = str(LegacyClassificationBasis.ATTESTED_PRIMARY_UNSIGNED)
    if not signed_like:
        return StaffPdfSelection(
            artifact=_resolve_exactly_one(
                agreement,
                agreement.external_id,
                kind=unsigned_kind,
                basis=unsigned_basis,
            ),
            served_copy=False,
        )

    signed = _resolve_at_most_one(
        agreement,
        agreement.external_id,
        kind=str(LegacyArtifactKind.SIGNED),
        basis=str(LegacyClassificationBasis.PROVIDER_ATTESTED_SIGNED),
    )
    if signed is not None:
        return StaffPdfSelection(artifact=signed, served_copy=False)
    if not allow_generated_copy:
        raise LegacyArchiveError("artifact_unavailable")
    return StaffPdfSelection(
        artifact=_resolve_exactly_one(
            agreement,
            agreement.external_id,
            kind=unsigned_kind,
            basis=unsigned_basis,
        ),
        served_copy=True,
    )


def resolve_shadow_pdf_artifact(
    shadow: AgreementPDFShadow,
) -> LegacyAgreementArtifact:
    """Select the confirmed unsigned original for one shadow submission.

    Identity is the shadow's saved submission id (not the agreement's current
    provider id) plus the explicit agreement link and configured namespace.
    A signed artifact is never an eligible substitute.
    """
    agreement = shadow.agreement
    if not is_legacy_agreement(agreement) or not shadow.primary_external_id:
        raise LegacyArchiveError("artifact_unavailable")
    return _resolve_exactly_one(
        agreement,
        shadow.primary_external_id,
        kind=str(LegacyArtifactKind.UNSIGNED),
        basis=str(LegacyClassificationBasis.ATTESTED_PRIMARY_UNSIGNED),
    )


def _provider_disabled() -> bool:
    """Read the explicit offline posture without contacting any provider."""
    from apps.integrations import agreement_platform

    return agreement_platform.provider_disabled()


def _resolve_at_most_one(
    agreement: Agreement,
    submission_id: str,
    *,
    kind: str,
    basis: str,
) -> LegacyAgreementArtifact | None:
    artifacts = list(
        LegacyAgreementArtifact.objects.filter(
            archive__agreement_id=agreement.pk,
            archive__source_namespace=configured_source_namespace(),
            archive__source_submission_id=submission_id,
            kind=kind,
            classification_basis=basis,
        ).order_by("pk")[:2]
    )
    if len(artifacts) > 1:
        raise LegacyArchiveError("artifact_unavailable")
    return artifacts[0] if artifacts else None


def _resolve_exactly_one(
    agreement: Agreement,
    submission_id: str,
    *,
    kind: str,
    basis: str,
) -> LegacyAgreementArtifact:
    artifact = _resolve_at_most_one(
        agreement, submission_id, kind=kind, basis=basis
    )
    if artifact is None:
        raise LegacyArchiveError("artifact_unavailable")
    return artifact


def read_verified_pdf_artifact(
    artifact: LegacyAgreementArtifact,
) -> bytes:
    """Return the verified bytes of one bounded, functioning PDF artifact.

    Hash/size come from the existing archive verification; the PDF itself is
    then opened with the bundled PyMuPDF dependency so a bare ``%PDF-`` header
    cannot pass as a working document. Bytes are never rewritten.

    ``open_verified_legacy_artifact`` rewinds the same handle it verified, so
    an in-place change between the two reads could otherwise return unverified
    bytes. The exact bytes handed to the caller are therefore re-checked against
    the recorded length and SHA-256 before the PDF is parsed.
    """
    expected_size = int(artifact.size_bytes or 0)
    expected_sha256 = str(artifact.sha256 or "")
    stream = open_verified_legacy_artifact(artifact)
    try:
        data = stream.read(MAX_LEGACY_ARTIFACT_BYTES + 1)
    except Exception:
        raise LegacyArchiveError("artifact_unavailable") from None
    finally:
        stream.close()
    if (
        len(data) != expected_size
        or len(data) > MAX_LEGACY_ARTIFACT_BYTES
        or hashlib.sha256(data).hexdigest() != expected_sha256
    ):
        raise LegacyArchiveError("artifact_corrupt")
    if not _is_valid_pdf(data):
        raise LegacyArchiveError("artifact_invalid")
    return data


def _is_valid_pdf(data: bytes) -> bool:
    if not data:
        return False
    try:
        import pymupdf
    except Exception:
        return False
    try:
        with pymupdf.open(stream=data, filetype="pdf") as document:
            return bool(document.page_count > 0)
    except Exception:
        return False


def _configured_source_namespace() -> str:
    return str(
        getattr(
            settings,
            "LEGACY_ARCHIVE_SOURCE_NAMESPACE",
            DEFAULT_SOURCE_NAMESPACE,
        )
        or DEFAULT_SOURCE_NAMESPACE
    )


def _invalid_identifier(value: object, max_length: int) -> bool:
    if not isinstance(value, str) or not value:
        return True
    if value != value.strip():
        return True
    if len(value) > max_length:
        return True
    return any(
        unicodedata.category(character) == "Cc" for character in value
    )


def _validation_error(capture: LegacyArtifactCapture) -> str | None:
    if not isinstance(capture.source_namespace, str) or not (
        capture.source_namespace.strip()
    ):
        return INVALID_CAPTURE
    if not _SOURCE_NAMESPACE_PATTERN.fullmatch(capture.source_namespace):
        return INVALID_CAPTURE
    if capture.source_namespace != _configured_source_namespace():
        return SOURCE_NAMESPACE_MISMATCH
    if _invalid_identifier(
        capture.source_submission_id, _SUBMISSION_ID_MAX_LENGTH
    ):
        return INVALID_CAPTURE
    if _invalid_identifier(capture.source_artifact_id, _ARTIFACT_ID_MAX_LENGTH):
        return INVALID_CAPTURE
    if (
        not isinstance(capture.captured_at, datetime)
        or not timezone.is_aware(capture.captured_at)
    ):
        return INVALID_CAPTURE
    if not isinstance(capture.size_bytes, int) or isinstance(
        capture.size_bytes, bool
    ):
        return INVALID_CAPTURE
    if capture.size_bytes <= 0:
        return INVALID_CAPTURE
    if capture.size_bytes > MAX_LEGACY_ARTIFACT_BYTES:
        return ARTIFACT_TOO_LARGE
    if not isinstance(capture.sha256, str) or len(capture.sha256) != 64:
        return INVALID_CAPTURE
    if capture.kind not in LegacyArtifactKind.values:
        return INVALID_CAPTURE
    if capture.classification_basis not in LegacyClassificationBasis.values:
        return INVALID_CLASSIFICATION
    if capture.kind == "unsigned":
        if capture.classification_basis not in _UNSIGNED_BASES:
            return INVALID_CLASSIFICATION
    elif _KIND_BASIS[capture.kind] != capture.classification_basis:
        return INVALID_CLASSIFICATION
    if not hasattr(capture.source, "read"):
        return INVALID_CAPTURE
    return None


def _read_capture_bytes(capture: LegacyArtifactCapture) -> bytes:
    try:
        data = capture.source.read(MAX_LEGACY_ARTIFACT_BYTES + 1)
    except Exception:
        raise _SourceReadError from None
    if not isinstance(data, (bytes, bytearray)):
        raise _SourceReadError
    return bytes(data)


def _association_error(
    capture: LegacyArtifactCapture, agreement: Agreement
) -> str | None:
    if agreement.document_backend != Agreement.DocumentBackend.DOCUSEAL:
        return AGREEMENT_MISMATCH
    # ``external_provider`` is the provider marker, not the deployment
    # namespace. A configured namespace such as ``prod-docuseal`` still links
    # to rows whose provider marker remains ``docuseal``.
    if agreement.external_provider != DOCUSEAL_PROVIDER_MARKER:
        return AGREEMENT_MISMATCH
    if (
        not agreement.external_id
        or agreement.external_id != capture.source_submission_id
    ):
        return AGREEMENT_MISMATCH
    providers = (
        Agreement.objects.exclude(
            document_backend=Agreement.DocumentBackend.LOCAL
        )
        .filter(external_id=capture.source_submission_id)
        .values_list("external_provider", flat=True)
    )
    matching = sum(
        1
        for provider in providers
        if (provider or "") in ("", DOCUSEAL_PROVIDER_MARKER)
    )
    if matching > 1:
        return AMBIGUOUS_ASSOCIATION
    return None


def _existing_artifact_id(
    archive: LegacyAgreementArchive, capture: LegacyArtifactCapture
) -> int | None:
    artifact_id = (
        LegacyAgreementArtifact.objects.filter(
            archive=archive,
            source_artifact_id=capture.source_artifact_id,
        )
        .values_list("pk", flat=True)
        .first()
    )
    return int(artifact_id) if artifact_id is not None else None


def _artifact_conflicts(
    artifact: LegacyAgreementArtifact, capture: LegacyArtifactCapture
) -> bool:
    return bool(
        artifact.sha256 != capture.sha256
        or artifact.size_bytes != capture.size_bytes
        or artifact.kind != capture.kind
        or artifact.classification_basis != capture.classification_basis
    )


def _replay_result(
    artifact: LegacyAgreementArtifact, capture: LegacyArtifactCapture
) -> LegacyImportResult:
    if _artifact_conflicts(artifact, capture):
        return _result(
            LegacyImportOutcome.CONFLICT,
            archive_id=artifact.archive_id,
            artifact_id=artifact.pk,
            error_code=ARTIFACT_CONFLICT,
        )
    try:
        stream = open_verified_legacy_artifact(artifact)
    except LegacyArchiveError as exc:
        # A metadata match is not idempotent success when the stored bytes are
        # missing or corrupt; never auto-repair by overwriting.
        return _result(
            LegacyImportOutcome.FAILED,
            archive_id=artifact.archive_id,
            artifact_id=artifact.pk,
            error_code=exc.code,
        )
    stream.close()
    return _result(
        LegacyImportOutcome.UNCHANGED,
        archive_id=artifact.archive_id,
        artifact_id=artifact.pk,
    )


def _revalidate_linked_association(
    capture: LegacyArtifactCapture,
    agreement_id: int | None,
) -> None:
    """Recheck the link under the agreement row lock before publication.

    The caller takes this lock before the archive lock to prevent the linked
    agreement changing after preflight. Django deletion may detach archives
    first, so competing deletion can abort publication. Other writers are not
    otherwise serialized; duplicates still require reconciliation.
    """
    if agreement_id is None:
        return
    agreement = (
        Agreement.objects.select_for_update(of=("self",))
        .filter(pk=agreement_id)
        .first()
    )
    if agreement is None:
        raise _AssociationFailure(AGREEMENT_MISMATCH)
    error = _association_error(capture, agreement)
    if error is not None:
        raise _AssociationFailure(error)


def _publish(
    capture: LegacyArtifactCapture,
    data: bytes,
    agreement_id: int | None,
) -> LegacyImportResult:
    storage = LegacyAgreementArtifact._meta.get_field("file").storage
    saved_name = ""
    keep_file = True
    archive_id: int | None = None
    artifact_id: int | None = None
    try:
        with transaction.atomic():
            _revalidate_linked_association(capture, agreement_id)
            archive, created = LegacyAgreementArchive.objects.get_or_create(
                source_namespace=capture.source_namespace,
                source_submission_id=capture.source_submission_id,
                defaults={"agreement_id": agreement_id},
            )
            archive_id = archive.pk
            if not created:
                archive = LegacyAgreementArchive.objects.select_for_update().get(
                    pk=archive.pk
                )
                if (
                    agreement_id is not None
                    and archive.agreement_id != agreement_id
                ):
                    raise _ArchiveConflict(
                        archive.pk, _existing_artifact_id(archive, capture)
                    )
            artifact = (
                LegacyAgreementArtifact.objects.select_for_update()
                .filter(
                    archive=archive,
                    source_artifact_id=capture.source_artifact_id,
                )
                .first()
            )
            if artifact is not None:
                artifact_id = artifact.pk
                if _artifact_conflicts(artifact, capture):
                    raise _ArchiveConflict(archive.pk, artifact.pk)
                try:
                    stream = open_verified_legacy_artifact(artifact)
                except LegacyArchiveError as exc:
                    raise _StorageFailure(exc.code) from None
                stream.close()
                return _result(
                    LegacyImportOutcome.UNCHANGED,
                    archive_id=archive.pk,
                    artifact_id=artifact.pk,
                )

            artifact = LegacyAgreementArtifact(
                archive=archive,
                source_artifact_id=capture.source_artifact_id,
                kind=capture.kind,
                classification_basis=capture.classification_basis,
                captured_at=capture.captured_at,
                size_bytes=capture.size_bytes,
                sha256=capture.sha256,
            )
            artifact.file.save(
                f"{uuid.uuid4().hex}.bin", io.BytesIO(data), save=False
            )
            saved_name = artifact.file.name
            artifact.save()
            artifact_id = artifact.pk
            try:
                stream = open_verified_legacy_artifact(artifact)
            except LegacyArchiveError as exc:
                raise _StorageFailure(exc.code) from None
            stream.close()
        keep_file = False
    except _AssociationFailure as exc:
        return _result(LegacyImportOutcome.INVALID, error_code=exc.code)
    except _ArchiveConflict as exc:
        return _result(
            LegacyImportOutcome.CONFLICT,
            archive_id=exc.archive_id,
            artifact_id=exc.artifact_id,
            error_code=ARTIFACT_CONFLICT,
        )
    except _StorageFailure:
        return _failed_after_rollback(
            saved_name, error_code=STORAGE_FAILED
        )
    except OSError:
        return _failed_after_rollback(
            saved_name, error_code=STORAGE_FAILED
        )
    except Exception:
        return _failed_after_rollback(
            saved_name, error_code=PUBLICATION_FAILED
        )
    finally:
        if saved_name and keep_file:
            _cleanup_if_uncommitted(storage, saved_name)

    return _result(
        LegacyImportOutcome.IMPORTED,
        archive_id=archive_id,
        artifact_id=artifact_id,
    )


def _failed_after_rollback(
    saved_name: str,
    *,
    error_code: str,
) -> LegacyImportResult:
    # The caller's ``finally`` resolves committed-vs-orphan when a name was
    # obtained. If the outcome is unknowable the file is left for operator
    # reconciliation rather than deleting a possible winner.
    return _result(LegacyImportOutcome.FAILED, error_code=error_code)


def _cleanup_if_uncommitted(storage, name: str) -> None:
    """Delete only a file we can prove has no committed database reference."""
    try:
        committed = LegacyAgreementArtifact.objects.filter(file=name).exists()
    except Exception:
        # Commit state is unknowable; deleting could destroy a published file.
        logger.warning("Legacy archive publication outcome unknown")
        return
    if committed:
        return
    try:
        storage.delete(name)
    except Exception:
        logger.warning("Legacy archive file cleanup unavailable")


def _result(
    outcome: LegacyImportOutcome,
    *,
    archive_id: int | None = None,
    artifact_id: int | None = None,
    error_code: str = "",
) -> LegacyImportResult:
    return LegacyImportResult(
        outcome=outcome,
        archive_id=archive_id,
        artifact_id=artifact_id,
        error_code=error_code,
    )
