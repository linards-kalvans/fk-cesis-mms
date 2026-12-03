"""Red-phase contract tests for WeasyPrint Slice B legacy archive (Task 1).

The module under test does not exist yet. These tests define the durable
domain shape, the import result contract and the inventory paging contract
before implementation:

* ``LegacyAgreementArchive`` / ``LegacyAgreementArtifact``
* ``LegacyArtifactCapture`` -> ``LegacyImportResult`` (string enum outcome)
* ``open_verified_legacy_artifact``
* ``inventory_legacy_agreements(*, after_id=0, limit=100)`` returning a frozen
  typed page with safe per-row fields and a keyset cursor
* ``manage.py inventory_legacy_agreements`` JSON summary

No provider, mail, billing or job behavior is exercised.
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.utils import timezone

pytestmark = pytest.mark.django_db

_CAPTURE_FIELDS = {
    "source_namespace",
    "source_submission_id",
    "source_artifact_id",
    "kind",
    "classification_basis",
    "captured_at",
    "size_bytes",
    "sha256",
    "source",
}
_RESULT_FIELDS = {"outcome", "archive_id", "artifact_id", "error_code"}
_PAGE_FIELDS = {"rows", "next_cursor"}
_ROW_FIELDS = {
    "agreement_id",
    "state",
    "is_current",
    "external_provider",
    "external_id",
    "external_state",
    "has_external_id",
    "external_error_code",
    "has_signed_artifact",
    "has_generated_document",
    "archive_id",
    "archive_ids",
    "artifact_count",
    "duplicate_external_id",
}
_SUMMARY_KEYS = {
    "scanned",
    "linked_archive_metadata",
    "unlinked_archive_metadata",
    "multiple_linked_archives",
    "duplicate_external_id",
    "missing_external_id",
    "failed_sync",
    "next_cursor",
}

_body = b"%PDF-1.7\nlegacy artifact body\n"


def _same_length_valid_pdfs() -> tuple[bytes, bytes]:
    """Two different working PDFs with identical byte length."""
    import pymupdf

    def build(label: str) -> bytes:
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((20, 100), label)
        data = bytes(document.tobytes())
        document.close()
        return data

    first = build("A" * 10)
    second = build("B" * 10)
    assert len(first) == len(second)
    assert first != second
    return first, second


def _legacy_module():
    from apps.agreements import legacy_archive

    return legacy_archive


def _agreement_model():
    from apps.agreements.models import Agreement

    return Agreement


def _make_agreement(member, **overrides):
    Agreement = _agreement_model()
    defaults = {
        "member": member,
        "state": Agreement.State.SIGNED,
        "is_current": True,
        "document_backend": Agreement.DocumentBackend.DOCUSEAL,
        "generated_at": timezone.now(),
        "external_provider": "docuseal",
        "external_id": "legacy-submission-1",
    }
    # The model enforces one current agreement per member. Fixtures that build
    # several rows for one member must keep only the first current unless a
    # test explicitly asks for another state.
    if "is_current" not in overrides and Agreement.objects.filter(
        member=member, is_current=True
    ).exists():
        defaults["is_current"] = False
    defaults.update(overrides)
    return Agreement.objects.create(**defaults)


def _capture(module, *, body: bytes = _body, **changes):
    values = {
        "source_namespace": "docuseal",
        "source_submission_id": "legacy-submission-1",
        "source_artifact_id": "artifact-1",
        "kind": module.LegacyArtifactKind.SIGNED,
        "classification_basis": (
            module.LegacyClassificationBasis.PROVIDER_ATTESTED_SIGNED
        ),
        "captured_at": timezone.now(),
        "size_bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "source": io.BytesIO(body),
    }
    values.update(changes)
    return module.LegacyArtifactCapture(**values)


def _make_archive(module, *, submission_id="legacy-submission-1", agreement=None):
    return module.LegacyAgreementArchive.objects.create(
        source_namespace="docuseal",
        source_submission_id=submission_id,
        agreement=agreement,
    )


def _make_artifact(module, archive, *, body: bytes = _body, artifact_id="artifact-1"):
    artifact = module.LegacyAgreementArtifact(
        archive=archive,
        source_artifact_id=artifact_id,
        kind=module.LegacyArtifactKind.SIGNED,
        classification_basis=(
            module.LegacyClassificationBasis.PROVIDER_ATTESTED_SIGNED
        ),
        captured_at=timezone.now(),
        size_bytes=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
    )
    artifact.file.save("legacy-artifact.bin", ContentFile(body), save=False)
    artifact.save()
    return artifact


def _read_verified(module, artifact) -> bytes:
    stream = module.open_verified_legacy_artifact(artifact)
    try:
        return bytes(stream.read())
    finally:
        stream.close()


@pytest.fixture(autouse=True)
def isolated_private_storage(settings, tmp_path):
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path


# ---------------------------------------------------------------------------
# Inventory: frozen typed page, safe rows, keyset paging
# ---------------------------------------------------------------------------


def test_inventory_page_is_frozen_typed_and_keyset_paged(agreement_member):
    module = _legacy_module()
    Agreement = _agreement_model()
    local = _make_agreement(
        agreement_member,
        document_backend=Agreement.DocumentBackend.LOCAL,
        external_id="local-1",
    )
    first = _make_agreement(agreement_member, external_id="legacy-1")
    second = _make_agreement(agreement_member, external_id="legacy-2")
    third = _make_agreement(agreement_member, external_id="legacy-3")

    page = module.inventory_legacy_agreements(after_id=0, limit=2)

    assert dataclasses.is_dataclass(page)
    assert set(page.__dataclass_fields__) == _PAGE_FIELDS
    assert isinstance(page.rows, tuple)
    assert [row.agreement_id for row in page.rows] == [first.pk, second.pk]
    assert page.next_cursor == second.pk
    with pytest.raises(dataclasses.FrozenInstanceError):
        page.next_cursor = third.pk

    next_page = module.inventory_legacy_agreements(
        after_id=page.next_cursor, limit=2
    )
    assert [row.agreement_id for row in next_page.rows] == [third.pk]
    assert next_page.next_cursor is None

    all_ids = {
        row.agreement_id
        for row in module.inventory_legacy_agreements(limit=100).rows
    }
    assert local.pk not in all_ids
    assert all_ids == {first.pk, second.pk, third.pk}


def test_inventory_row_shape_covers_states_ids_uploads_and_safe_flags(
    agreement_member,
):
    module = _legacy_module()
    Agreement = _agreement_model()
    failed = _make_agreement(
        agreement_member,
        state=Agreement.State.SENT,
        external_state="failed",
        external_error_code="provider_unavailable",
    )
    no_id = _make_agreement(
        agreement_member,
        state=Agreement.State.GENERATED,
        external_id="",
    )
    uploaded = _make_agreement(agreement_member, state=Agreement.State.SIGNED)
    uploaded.signed_artifact.save(
        "signed.pdf", ContentFile(b"signed-bytes"), save=True
    )
    from apps.agreements.models import GeneratedAgreementDocument

    GeneratedAgreementDocument.objects.create(
        agreement=uploaded,
        status=GeneratedAgreementDocument.Status.READY,
        template_version="v1",
        signing_path="electronic",
    )
    archived = _make_agreement(
        agreement_member, state=Agreement.State.VOID, is_current=False
    )
    archive = _make_archive(module, submission_id="archived-sub", agreement=archived)
    _make_artifact(module, archive, artifact_id="artifact-archived")

    page = module.inventory_legacy_agreements(limit=100)
    rows = {row.agreement_id: row for row in page.rows}

    for row in page.rows:
        assert set(row.__dataclass_fields__) == _ROW_FIELDS
        for forbidden in ("member", "guardian", "file", "filename", "url", "content"):
            assert not hasattr(row, forbidden)

    failed_row = rows[failed.pk]
    assert failed_row.state == Agreement.State.SENT
    assert failed_row.is_current is True
    assert failed_row.has_external_id is True
    assert failed_row.external_provider == "docuseal"
    assert failed_row.external_id == "legacy-submission-1"
    assert failed_row.external_state == "failed"
    assert failed_row.external_error_code == "provider_unavailable"
    assert failed_row.has_signed_artifact is False
    assert failed_row.has_generated_document is False
    assert failed_row.archive_id is None
    assert failed_row.archive_ids == ()
    assert failed_row.artifact_count == 0

    no_id_row = rows[no_id.pk]
    assert no_id_row.has_external_id is False
    assert no_id_row.external_id == ""
    assert no_id_row.state == Agreement.State.GENERATED

    uploaded_row = rows[uploaded.pk]
    assert uploaded_row.has_signed_artifact is True
    assert uploaded_row.has_generated_document is True

    archived_row = rows[archived.pk]
    assert archived_row.is_current is False
    assert archived_row.state == Agreement.State.VOID
    assert archived_row.archive_id == archive.pk
    assert archived_row.archive_ids == (archive.pk,)
    assert archived_row.artifact_count == 1


def test_inventory_flags_duplicate_external_ids_across_page_boundaries(
    agreement_member,
):
    module = _legacy_module()
    first = _make_agreement(agreement_member, external_id="duplicate-sub")
    second = _make_agreement(agreement_member, external_id="duplicate-sub")
    unique = _make_agreement(agreement_member, external_id="unique-sub")
    missing_a = _make_agreement(agreement_member, external_id="")
    missing_b = _make_agreement(agreement_member, external_id="")

    first_page = module.inventory_legacy_agreements(limit=1)
    second_page = module.inventory_legacy_agreements(
        after_id=first_page.next_cursor, limit=1
    )
    rest = module.inventory_legacy_agreements(
        after_id=second_page.next_cursor, limit=100
    )
    rows = {
        row.agreement_id: row
        for row in (*first_page.rows, *second_page.rows, *rest.rows)
    }

    assert rows[first.pk].duplicate_external_id is True
    assert rows[second.pk].duplicate_external_id is True
    assert rows[unique.pk].duplicate_external_id is False
    assert rows[missing_a.pk].duplicate_external_id is False
    assert rows[missing_b.pk].duplicate_external_id is False


def test_inventory_scopes_duplicates_by_provider_and_id(agreement_member):
    module = _legacy_module()
    docuseal_a = _make_agreement(
        agreement_member,
        external_provider="docuseal",
        external_id="shared-sub",
    )
    docuseal_b = _make_agreement(
        agreement_member,
        external_provider="docuseal",
        external_id="shared-sub",
    )
    other_a = _make_agreement(
        agreement_member,
        external_provider="other-provider",
        external_id="shared-sub",
    )
    other_b = _make_agreement(
        agreement_member,
        external_provider="other-provider",
        external_id="shared-sub",
    )

    page = module.inventory_legacy_agreements(limit=100)
    rows = {row.agreement_id: row for row in page.rows}

    assert rows[docuseal_a.pk].duplicate_external_id is True
    assert rows[docuseal_b.pk].duplicate_external_id is True
    assert rows[other_a.pk].duplicate_external_id is True
    assert rows[other_b.pk].duplicate_external_id is True

    single_provider = _make_agreement(
        agreement_member,
        external_provider="third-provider",
        external_id="provider-scoped-sub",
    )
    docuseal_only = _make_agreement(
        agreement_member,
        external_provider="docuseal",
        external_id="provider-scoped-sub",
    )
    page = module.inventory_legacy_agreements(limit=100)
    rows = {row.agreement_id: row for row in page.rows}
    assert rows[single_provider.pk].duplicate_external_id is False
    assert rows[docuseal_only.pk].duplicate_external_id is False


def test_inventory_treats_blank_provider_as_ambiguous_not_disjoint(
    agreement_member,
):
    module = _legacy_module()
    blank = _make_agreement(
        agreement_member,
        external_provider="",
        external_id="blank-provider-sub",
    )
    docuseal = _make_agreement(
        agreement_member,
        external_provider="docuseal",
        external_id="blank-provider-sub",
    )

    page = module.inventory_legacy_agreements(limit=100)
    rows = {row.agreement_id: row for row in page.rows}

    assert rows[blank.pk].duplicate_external_id is True
    assert rows[docuseal.pk].duplicate_external_id is True


def test_inventory_reports_every_linked_archive_without_collapsing(
    agreement_member,
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    first = _make_archive(
        module, submission_id="legacy-submission-1", agreement=agreement
    )
    second = _make_archive(
        module, submission_id="legacy-submission-2", agreement=agreement
    )
    _make_artifact(module, first, artifact_id="artifact-1")
    _make_artifact(module, second, artifact_id="artifact-2")

    page = module.inventory_legacy_agreements(limit=100)
    row = next(item for item in page.rows if item.agreement_id == agreement.pk)

    assert row.archive_ids == (first.pk, second.pk)
    assert row.archive_id is None
    assert row.artifact_count == 2


def test_inventory_command_emits_aggregate_counts_and_resume_cursor(
    agreement_member,
):
    module = _legacy_module()
    first = _make_agreement(agreement_member, external_id="shared-sub")
    second = _make_agreement(agreement_member, external_id="shared-sub")
    _make_agreement(agreement_member, external_id="unique-sub")
    failed = _make_agreement(
        agreement_member,
        external_id="",
        external_error_code="auth_failed",
    )
    _make_archive(module, submission_id="shared-sub", agreement=first)

    out = io.StringIO()
    call_command("inventory_legacy_agreements", limit=2, stdout=out)
    first_summary = json.loads(out.getvalue())

    assert set(first_summary) == _SUMMARY_KEYS
    assert first_summary == {
        "scanned": 2,
        "linked_archive_metadata": 1,
        "unlinked_archive_metadata": 1,
        "multiple_linked_archives": 0,
        "duplicate_external_id": 1,
        "missing_external_id": 0,
        "failed_sync": 0,
        "next_cursor": second.pk,
    }

    out = io.StringIO()
    call_command(
        "inventory_legacy_agreements",
        after_id=first_summary["next_cursor"],
        limit=100,
        stdout=out,
    )
    final_summary = json.loads(out.getvalue())

    assert final_summary == {
        "scanned": 2,
        "linked_archive_metadata": 0,
        "unlinked_archive_metadata": 2,
        "multiple_linked_archives": 0,
        "duplicate_external_id": 0,
        "missing_external_id": 1,
        "failed_sync": 1,
        "next_cursor": None,
    }
    assert failed.pk > second.pk


def test_inventory_command_reports_multiple_linked_archives(
    agreement_member,
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    _make_archive(
        module, submission_id="legacy-submission-1", agreement=agreement
    )
    _make_archive(
        module, submission_id="legacy-submission-2", agreement=agreement
    )

    out = io.StringIO()
    call_command("inventory_legacy_agreements", limit=100, stdout=out)
    summary = json.loads(out.getvalue())

    assert summary["scanned"] == 1
    assert summary["linked_archive_metadata"] == 1
    assert summary["unlinked_archive_metadata"] == 0
    assert summary["multiple_linked_archives"] == 1


# ---------------------------------------------------------------------------
# Durable archive identity
# ---------------------------------------------------------------------------


def test_archive_identity_is_unique_and_independent_of_agreement_detachment(
    agreement_member,
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    archive = _make_archive(module, agreement=agreement)
    artifact = _make_artifact(module, archive)

    with pytest.raises(IntegrityError), transaction.atomic():
        _make_archive(module, submission_id="legacy-submission-1")

    agreement.delete()

    archive.refresh_from_db()
    artifact.refresh_from_db()
    assert archive.agreement_id is None
    assert module.LegacyAgreementArtifact.objects.filter(pk=artifact.pk).exists()
    assert _read_verified(module, artifact) == _body

    archive.delete()
    assert not module.LegacyAgreementArtifact.objects.filter(pk=artifact.pk).exists()


def test_artifact_is_unique_per_archive_and_cascades(agreement_member):
    module = _legacy_module()
    archive = _make_archive(module)
    _make_artifact(module, archive, artifact_id="artifact-1")

    with pytest.raises(IntegrityError), transaction.atomic():
        _make_artifact(module, archive, artifact_id="artifact-1")

    archive.delete()
    assert module.LegacyAgreementArtifact.objects.count() == 0


# ---------------------------------------------------------------------------
# Import: result enum, dry-run, publication, replay
# ---------------------------------------------------------------------------


def test_import_result_is_frozen_string_enum_contract(agreement_member):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)

    capture = _capture(module)
    assert set(capture.__dataclass_fields__) == _CAPTURE_FIELDS
    with pytest.raises(dataclasses.FrozenInstanceError):
        capture.source_artifact_id = "changed"
    result = module.import_legacy_artifact(capture, agreement_id=agreement.pk)

    assert dataclasses.is_dataclass(result)
    assert set(result.__dataclass_fields__) == _RESULT_FIELDS
    assert result.outcome == "would_import"
    assert isinstance(result.outcome, str)
    assert type(result.outcome).__mro__[1].__name__ == "str"
    assert module.LegacyImportOutcome.WOULD_IMPORT == "would_import"
    assert module.LegacyImportOutcome.IMPORTED == "imported"
    assert module.LegacyImportOutcome.UNCHANGED == "unchanged"
    assert module.LegacyImportOutcome.CONFLICT == "conflict"
    assert module.LegacyImportOutcome.INVALID == "invalid"
    assert module.LegacyImportOutcome.FAILED == "failed"
    assert result.archive_id is None
    assert result.artifact_id is None
    assert result.error_code == ""

    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


def test_dry_run_is_default_and_writes_nothing(agreement_member):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)

    result = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk
    )

    assert result.outcome == module.LegacyImportOutcome.WOULD_IMPORT
    assert result.archive_id is None
    assert result.artifact_id is None
    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


def test_real_import_is_refused_inside_a_caller_owned_transaction(
    agreement_member,
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)

    with transaction.atomic():
        result = module.import_legacy_artifact(
            _capture(module), agreement_id=agreement.pk, dry_run=False
        )

    assert result.outcome == module.LegacyImportOutcome.FAILED
    assert result.error_code == "caller_transaction"
    assert result.archive_id is None
    assert result.artifact_id is None
    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_import_publishes_private_artifact_verifies_bytes_and_is_idempotent(
    agreement_member,
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)

    result = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )

    assert result.outcome == module.LegacyImportOutcome.IMPORTED
    assert result.error_code == ""
    archive = module.LegacyAgreementArchive.objects.get(pk=result.archive_id)
    artifact = module.LegacyAgreementArtifact.objects.get(pk=result.artifact_id)
    assert archive.agreement_id == agreement.pk
    assert archive.source_namespace == "docuseal"
    assert archive.source_submission_id == "legacy-submission-1"
    assert artifact.archive_id == archive.pk
    assert artifact.source_artifact_id == "artifact-1"
    assert artifact.kind == module.LegacyArtifactKind.SIGNED
    assert artifact.size_bytes == len(_body)
    assert artifact.sha256 == hashlib.sha256(_body).hexdigest()
    assert artifact.file
    assert _read_verified(module, artifact) == _body

    replay = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )
    assert replay.outcome == module.LegacyImportOutcome.UNCHANGED
    assert replay.archive_id == result.archive_id
    assert replay.artifact_id == result.artifact_id
    assert module.LegacyAgreementArtifact.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_import_preserves_each_artifact_in_a_multi_artifact_archive(
    agreement_member,
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    first_body = b"%PDF-1.7\nfirst legacy artifact\n"
    second_body = b"%PDF-1.7\nsecond legacy artifact\n"

    first = module.import_legacy_artifact(
        _capture(module, body=first_body, source_artifact_id="artifact-1"),
        agreement_id=agreement.pk,
        dry_run=False,
    )
    second = module.import_legacy_artifact(
        _capture(
            module,
            body=second_body,
            source_artifact_id="artifact-2",
            kind=module.LegacyArtifactKind.UNSIGNED,
            classification_basis=(
                module.LegacyClassificationBasis.PROVIDER_ATTESTED_UNSIGNED
            ),
        ),
        agreement_id=agreement.pk,
        dry_run=False,
    )

    assert first.outcome == module.LegacyImportOutcome.IMPORTED
    assert second.outcome == module.LegacyImportOutcome.IMPORTED
    assert first.archive_id == second.archive_id
    first_artifact = module.LegacyAgreementArtifact.objects.get(
        pk=first.artifact_id
    )
    second_artifact = module.LegacyAgreementArtifact.objects.get(
        pk=second.artifact_id
    )
    assert first_artifact.file.name != second_artifact.file.name
    assert _read_verified(module, first_artifact) == first_body
    assert _read_verified(module, second_artifact) == second_body
    assert module.LegacyAgreementArtifact.objects.count() == 2

    replay = module.import_legacy_artifact(
        _capture(module, body=second_body, source_artifact_id="artifact-2",
                 kind=module.LegacyArtifactKind.UNSIGNED,
                 classification_basis=(
                     module.LegacyClassificationBasis.PROVIDER_ATTESTED_UNSIGNED
                 )),
        agreement_id=agreement.pk,
        dry_run=False,
    )
    assert replay.outcome == module.LegacyImportOutcome.UNCHANGED
    assert replay.artifact_id == second.artifact_id


@pytest.mark.django_db(transaction=True)
def test_known_rollback_after_successful_storage_write_cleans_orphan_file(
    agreement_member, monkeypatch
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    field = module.LegacyAgreementArtifact._meta.get_field("file")
    storage = field.storage
    saved_names: list[str] = []

    def fail_after_file_save(self, *args, **kwargs):
        saved_names.append(self.file.name)
        raise OSError("database publication failed")

    monkeypatch.setattr(
        module.LegacyAgreementArtifact, "save", fail_after_file_save
    )

    result = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )

    assert result.outcome == module.LegacyImportOutcome.FAILED
    assert result.error_code == "storage_failed"
    assert saved_names
    assert not storage.exists(saved_names[0])
    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_member_cascade_detaches_archive_and_preserves_artifacts(
    agreement_member,
):
    module = _legacy_module()
    Agreement = _agreement_model()
    agreement = _make_agreement(agreement_member)
    agreement_id = agreement.pk
    result = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement_id, dry_run=False
    )
    artifact = module.LegacyAgreementArtifact.objects.get(
        pk=result.artifact_id
    )

    agreement_member.delete()

    assert not Agreement.objects.filter(pk=agreement_id).exists()
    archive = module.LegacyAgreementArchive.objects.get(pk=result.archive_id)
    artifact.refresh_from_db()
    assert archive.agreement_id is None
    assert _read_verified(module, artifact) == _body


@pytest.mark.django_db(transaction=True)
def test_replay_with_missing_bytes_is_not_an_idempotent_success(
    agreement_member,
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    first = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )
    artifact = module.LegacyAgreementArtifact.objects.get(pk=first.artifact_id)
    artifact.file.storage.delete(artifact.file.name)

    replay = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )

    assert replay.outcome == module.LegacyImportOutcome.FAILED
    assert replay.error_code == "artifact_missing"
    assert replay.archive_id == first.archive_id
    assert replay.artifact_id == first.artifact_id
    assert module.LegacyAgreementArtifact.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_divergent_replay_is_conflict_and_never_overwrites(agreement_member):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    first = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )
    artifact = module.LegacyAgreementArtifact.objects.get(pk=first.artifact_id)
    original_hash = artifact.sha256

    changed_bytes = module.import_legacy_artifact(
        _capture(module, body=b"different-bytes"),
        agreement_id=agreement.pk,
        dry_run=False,
    )
    assert changed_bytes.outcome == module.LegacyImportOutcome.CONFLICT
    assert changed_bytes.error_code == "artifact_conflict"
    assert changed_bytes.artifact_id == first.artifact_id
    artifact.refresh_from_db()
    assert artifact.sha256 == original_hash
    assert _read_verified(module, artifact) == _body
    assert module.LegacyAgreementArtifact.objects.count() == 1

    changed_kind = module.import_legacy_artifact(
        _capture(
            module,
            kind=module.LegacyArtifactKind.UNSIGNED,
            classification_basis=(
                module.LegacyClassificationBasis.PROVIDER_ATTESTED_UNSIGNED
            ),
        ),
        agreement_id=agreement.pk,
        dry_run=False,
    )
    assert changed_kind.outcome == module.LegacyImportOutcome.CONFLICT
    assert changed_kind.error_code == "artifact_conflict"
    artifact.refresh_from_db()
    assert artifact.kind == module.LegacyArtifactKind.SIGNED


@pytest.mark.django_db(transaction=True)
def test_changed_submission_id_between_preflight_and_publication_is_rejected(
    agreement_member, monkeypatch
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    original_publish = module._publish

    def publish_after_external_id_change(capture, data, agreement_id):
        Agreement = _agreement_model()
        Agreement.objects.filter(pk=agreement_id).update(
            external_id="changed-after-preflight"
        )
        return original_publish(capture, data, agreement_id)

    monkeypatch.setattr(module, "_publish", publish_after_external_id_change)

    result = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )

    assert result.outcome == module.LegacyImportOutcome.INVALID
    assert result.error_code == "agreement_mismatch"
    assert result.archive_id is None
    assert result.artifact_id is None
    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


@pytest.mark.parametrize(
    ("changes", "expected_code"),
    [
        (
            {"source_namespace": ""},
            "invalid_capture",
        ),
        (
            {"source_submission_id": ""},
            "invalid_capture",
        ),
        (
            {"source_artifact_id": ""},
            "invalid_capture",
        ),
        (
            {"kind": "not-a-kind"},
            "invalid_capture",
        ),
        (
            {
                "kind": "signed",
                "classification_basis": "provider_attested_unsigned",
            },
            "invalid_classification",
        ),
        (
            {
                "kind": "unknown",
                "classification_basis": "provider_attested_signed",
            },
            "invalid_classification",
        ),
        (
            {"source_namespace": "auth namespace"},
            "invalid_capture",
        ),
        (
            {"source_namespace": "n" * 33},
            "invalid_capture",
        ),
        (
            {"source_submission_id": " legacy-submission-1"},
            "invalid_capture",
        ),
        (
            {"source_submission_id": "legacy-submission-1 "},
            "invalid_capture",
        ),
        (
            {"source_submission_id": "x" * 129},
            "invalid_capture",
        ),
        (
            {"source_submission_id": "legacy-\x00submission-1"},
            "invalid_capture",
        ),
        (
            {"source_artifact_id": " artifact-1"},
            "invalid_capture",
        ),
        (
            {"source_artifact_id": "artifact-1\n"},
            "invalid_capture",
        ),
        (
            {"source_artifact_id": "x" * 129},
            "invalid_capture",
        ),
        (
            {"source_artifact_id": "artifact-\x01"},
            "invalid_capture",
        ),
        (
            {"captured_at": datetime(2026, 1, 1)},
            "invalid_capture",
        ),
        (
            {"size_bytes": 20 * 1024 * 1024 + 1},
            "artifact_too_large",
        ),
        (
            {"size_bytes": len(_body) + 1},
            "size_mismatch",
        ),
        (
            {"sha256": "0" * 64},
            "hash_mismatch",
        ),
    ],
)
def test_invalid_capture_contract(agreement_member, changes, expected_code):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    capture = dataclasses.replace(_capture(module), **changes)

    result = module.import_legacy_artifact(
        capture, agreement_id=agreement.pk, dry_run=False
    )

    assert result.outcome == module.LegacyImportOutcome.INVALID
    assert result.error_code == expected_code
    assert result.archive_id is None
    assert result.artifact_id is None
    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


def test_import_accepts_unicode_identifiers_at_model_max_length(
    agreement_member,
):
    module = _legacy_module()
    submission_id = "Ā" * 128
    artifact_id = "Š" * 128
    agreement = _make_agreement(agreement_member, external_id=submission_id)
    capture = _capture(
        module,
        source_submission_id=submission_id,
        source_artifact_id=artifact_id,
    )

    result = module.import_legacy_artifact(
        capture, agreement_id=agreement.pk
    )

    assert result.outcome == module.LegacyImportOutcome.WOULD_IMPORT
    assert result.error_code == ""


def test_empty_capture_is_rejected_before_reading_or_storage(
    agreement_member,
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    capture = _capture(
        module,
        body=b"",
        size_bytes=0,
        sha256=hashlib.sha256(b"").hexdigest(),
        source=_BrokenSource(),
    )

    result = module.import_legacy_artifact(
        capture, agreement_id=agreement.pk, dry_run=False
    )

    assert result.outcome == module.LegacyImportOutcome.INVALID
    assert result.error_code == "invalid_capture"
    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


def test_unlinked_capture_from_another_namespace_is_rejected(
    agreement_member,
):
    module = _legacy_module()
    capture = _capture(module, source_namespace="other-deployment")

    result = module.import_legacy_artifact(capture, dry_run=False)

    assert result.outcome == module.LegacyImportOutcome.INVALID
    assert result.error_code == "source_namespace_mismatch"
    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_configured_namespace_is_distinct_from_provider_marker(
    agreement_member, settings
):
    module = _legacy_module()
    settings.LEGACY_ARCHIVE_SOURCE_NAMESPACE = "prod-docuseal"
    agreement = _make_agreement(agreement_member, external_provider="docuseal")

    result = module.import_legacy_artifact(
        _capture(module, source_namespace="prod-docuseal"),
        agreement_id=agreement.pk,
        dry_run=False,
    )

    assert result.outcome == module.LegacyImportOutcome.IMPORTED
    archive = module.LegacyAgreementArchive.objects.get(pk=result.archive_id)
    assert archive.source_namespace == "prod-docuseal"
    assert archive.agreement_id == agreement.pk


class _BrokenSource:
    def read(self, *args, **kwargs):
        raise OSError("source unavailable")


def test_source_read_failure_is_failed_without_rows(agreement_member):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    capture = _capture(module, source=_BrokenSource())

    result = module.import_legacy_artifact(
        capture, agreement_id=agreement.pk, dry_run=False
    )

    assert result.outcome == module.LegacyImportOutcome.FAILED
    assert result.error_code == "source_read_failed"
    assert result.archive_id is None
    assert result.artifact_id is None
    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_storage_failure_is_failed_and_rolls_back_new_rows(
    agreement_member, monkeypatch
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    field = module.LegacyAgreementArtifact._meta.get_field("file")
    storage = field.storage

    def fail_save(*args, **kwargs):
        raise OSError("private storage unavailable")

    monkeypatch.setattr(storage, "save", fail_save)

    result = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )

    assert result.outcome == module.LegacyImportOutcome.FAILED
    assert result.error_code == "storage_failed"
    assert result.archive_id is None
    assert result.artifact_id is None
    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_replay_never_silently_attaches_an_explicitly_unlinked_archive(
    agreement_member,
):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    unlinked = module.import_legacy_artifact(_capture(module), dry_run=False)
    assert unlinked.outcome == module.LegacyImportOutcome.IMPORTED
    assert unlinked.archive_id is not None

    replay = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )

    assert replay.outcome == module.LegacyImportOutcome.CONFLICT
    assert replay.error_code == "artifact_conflict"
    archive = module.LegacyAgreementArchive.objects.get(pk=unlinked.archive_id)
    assert archive.agreement_id is None


@pytest.mark.django_db(transaction=True)
def test_replay_never_reassigns_a_linked_archive(agreement_member):
    module = _legacy_module()
    first = _make_agreement(agreement_member)
    second = _make_agreement(
        agreement_member, external_id="legacy-submission-2"
    )
    linked = module.import_legacy_artifact(
        _capture(module), agreement_id=first.pk, dry_run=False
    )
    assert linked.outcome == module.LegacyImportOutcome.IMPORTED

    reassigned = module.import_legacy_artifact(
        _capture(module), agreement_id=second.pk, dry_run=False
    )
    assert reassigned.outcome == module.LegacyImportOutcome.CONFLICT
    assert reassigned.error_code == "artifact_conflict"
    archive = module.LegacyAgreementArchive.objects.get(pk=linked.archive_id)
    assert archive.agreement_id == first.pk

    no_link = module.import_legacy_artifact(_capture(module), dry_run=False)
    assert no_link.outcome == module.LegacyImportOutcome.UNCHANGED
    archive.refresh_from_db()
    assert archive.agreement_id == first.pk


def test_import_rejects_local_or_mismatched_associations(agreement_member):
    module = _legacy_module()
    Agreement = _agreement_model()
    local = _make_agreement(
        agreement_member,
        document_backend=Agreement.DocumentBackend.LOCAL,
    )
    other_provider = _make_agreement(
        agreement_member, external_provider="other-provider"
    )
    other_id = _make_agreement(agreement_member, external_id="other-sub")

    cases = (local, other_provider, other_id)
    for agreement in cases:
        result = module.import_legacy_artifact(
            _capture(module), agreement_id=agreement.pk, dry_run=False
        )
        assert result.outcome == module.LegacyImportOutcome.INVALID
        assert result.error_code == "agreement_mismatch"

    assert module.LegacyAgreementArchive.objects.count() == 0
    assert module.LegacyAgreementArtifact.objects.count() == 0


def test_import_rejects_ambiguous_duplicate_submission_ids(agreement_member):
    module = _legacy_module()
    first = _make_agreement(agreement_member, external_id="ambiguous-sub")
    _make_agreement(agreement_member, external_id="ambiguous-sub")
    capture = _capture(module, source_submission_id="ambiguous-sub")

    result = module.import_legacy_artifact(
        capture, agreement_id=first.pk, dry_run=False
    )

    assert result.outcome == module.LegacyImportOutcome.INVALID
    assert result.error_code == "ambiguous_association"
    assert module.LegacyAgreementArchive.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_import_scopes_association_duplicates_by_provider_and_id(
    agreement_member,
):
    module = _legacy_module()
    target = _make_agreement(
        agreement_member,
        external_provider="docuseal",
        external_id="provider-scoped-sub",
    )
    _make_agreement(
        agreement_member,
        external_provider="other-provider",
        external_id="provider-scoped-sub",
    )
    capture = _capture(module, source_submission_id="provider-scoped-sub")

    result = module.import_legacy_artifact(
        capture, agreement_id=target.pk, dry_run=False
    )

    assert result.outcome == module.LegacyImportOutcome.IMPORTED


def test_import_treats_blank_provider_duplicate_as_ambiguous(
    agreement_member,
):
    module = _legacy_module()
    target = _make_agreement(
        agreement_member,
        external_provider="docuseal",
        external_id="blank-provider-sub",
    )
    _make_agreement(
        agreement_member,
        external_provider="",
        external_id="blank-provider-sub",
    )
    capture = _capture(module, source_submission_id="blank-provider-sub")

    result = module.import_legacy_artifact(
        capture, agreement_id=target.pk, dry_run=False
    )

    assert result.outcome == module.LegacyImportOutcome.INVALID
    assert result.error_code == "ambiguous_association"
    assert module.LegacyAgreementArchive.objects.count() == 0


# ---------------------------------------------------------------------------
# Verified reads fail closed
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_open_verified_fails_closed_for_missing_bytes(agreement_member):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    result = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )
    artifact = module.LegacyAgreementArtifact.objects.get(pk=result.artifact_id)
    artifact.file.storage.delete(artifact.file.name)

    with pytest.raises(module.LegacyArchiveError) as exc:
        module.open_verified_legacy_artifact(artifact)
    assert exc.value.code == "artifact_missing"


@pytest.mark.django_db(transaction=True)
def test_open_verified_fails_closed_for_corrupt_bytes(agreement_member):
    module = _legacy_module()
    agreement = _make_agreement(agreement_member)
    result = module.import_legacy_artifact(
        _capture(module), agreement_id=agreement.pk, dry_run=False
    )
    artifact = module.LegacyAgreementArtifact.objects.get(pk=result.artifact_id)
    with open(artifact.file.path, "wb") as handle:
        handle.write(b"corrupt replacement")

    with pytest.raises(module.LegacyArchiveError) as exc:
        module.open_verified_legacy_artifact(artifact)
    assert exc.value.code == "artifact_corrupt"


@pytest.mark.django_db(transaction=True)
def test_read_verified_pdf_detects_in_place_change_between_reads(
    agreement_member, monkeypatch
):
    """The returned bytes must still match the recorded length and hash.

    ``open_verified_legacy_artifact`` rewinds the same filesystem handle it
    verified, so an in-place rewrite of that inode between the two reads can
    otherwise hand the caller unverified bytes of the same length.
    """
    module = _legacy_module()
    original, replacement = _same_length_valid_pdfs()
    agreement = _make_agreement(agreement_member)
    result = module.import_legacy_artifact(
        _capture(module, body=original), agreement_id=agreement.pk, dry_run=False
    )
    artifact = module.LegacyAgreementArtifact.objects.get(pk=result.artifact_id)

    real_open = module.open_verified_legacy_artifact

    def open_then_rewrite_in_place(target):
        handle = real_open(target)
        # Same inode, same length, different valid PDF.
        with open(target.file.path, "wb") as replacement_handle:
            replacement_handle.write(replacement)
        return handle

    monkeypatch.setattr(
        module, "open_verified_legacy_artifact", open_then_rewrite_in_place
    )

    with pytest.raises(module.LegacyArchiveError) as exc:
        module.read_verified_pdf_artifact(artifact)
    assert exc.value.code == "artifact_corrupt"


# ---------------------------------------------------------------------------
# Actual PostgreSQL concurrent replay
# ---------------------------------------------------------------------------


def _set_pg_session_timeouts():
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute("SET statement_timeout = 20000")
        cursor.execute("SET lock_timeout = 10000")
        cursor.execute("SET idle_in_transaction_session_timeout = 20000")


def _in_worker(function):
    close_old_connections()
    try:
        _set_pg_session_timeouts()
        return function()
    finally:
        close_old_connections()


@pytest.mark.django_db(transaction=True)
def test_concurrent_replay_publishes_exactly_one_artifact(agreement_member):
    module = _legacy_module()
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row locks required")

    agreement = _make_agreement(agreement_member)
    barrier = Barrier(2)

    def worker():
        def run():
            barrier.wait(timeout=10)
            return module.import_legacy_artifact(
                _capture(module), agreement_id=agreement.pk, dry_run=False
            )

        return _in_worker(run)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [
            future.result(timeout=60)
            for future in [pool.submit(worker) for _ in range(2)]
        ]

    outcomes = sorted(result.outcome.value for result in results)
    assert outcomes == ["imported", "unchanged"]
    assert len({result.artifact_id for result in results}) == 1
    assert module.LegacyAgreementArchive.objects.count() == 1
    assert module.LegacyAgreementArtifact.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_linked_imports_with_distinct_artifact_ids_both_publish(
    agreement_member,
):
    module = _legacy_module()
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row locks required")

    agreement = _make_agreement(agreement_member)
    barrier = Barrier(2)

    def worker(artifact_id):
        def run():
            barrier.wait(timeout=10)
            return module.import_legacy_artifact(
                _capture(module, source_artifact_id=artifact_id),
                agreement_id=agreement.pk,
                dry_run=False,
            )

        return _in_worker(run)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [
            future.result(timeout=60)
            for future in [
                pool.submit(worker, "artifact-a"),
                pool.submit(worker, "artifact-b"),
            ]
        ]

    assert [result.outcome.value for result in results] == [
        "imported",
        "imported",
    ]
    assert len({result.archive_id for result in results}) == 1
    assert module.LegacyAgreementArchive.objects.count() == 1
    artifacts = module.LegacyAgreementArtifact.objects.order_by(
        "source_artifact_id"
    )
    assert [artifact.source_artifact_id for artifact in artifacts] == [
        "artifact-a",
        "artifact-b",
    ]
    assert module.LegacyAgreementArtifact.objects.count() == 2
