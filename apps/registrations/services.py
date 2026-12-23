"""Service functions for registration workflow."""

import logging
from collections.abc import Mapping
from typing import Any, cast

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.accounts.models import ParentAccount
from apps.agreements.models import Agreement
from apps.agreements.services import create_agreement_for_member
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent
from apps.documents.models import Document, DocumentExtraction
from apps.integrations import ocr as _ocr
from apps.integrations.name_normalization import normalize_latvian_name
from apps.integrations.ocr import OCR_SUPPORTED_KINDS
from apps.integrations.tasks import enqueue_ocr_job
from apps.members.models import Guardian, KitSizeOption, Member, TrainingGroup
from apps.members.services import resolve_guardian_for_account
from apps.registrations.imported_members import (
    ImportedMemberMatchError,
    imported_member_candidate,
    normalized_id,
)
from apps.registrations.validators import (
    PERSONAL_ID_FORMAT_MESSAGE,
    is_valid_personal_id,
)
from apps.registrations.forms import RegistrationApplicationForm
from apps.registrations.models import (
    PERSONAL_DATA_CONSENT_VERSION,
    ApplicationCorrectionMessage,
    RegistrationApplication,
)

logger = logging.getLogger(__name__)

# Module-level wrapper for monkeypatch compatibility.
# Tests patch both apps.registrations.services.extract_document_data and
# apps.integrations.ocr.extract_document_data, so calls must flow through both.
def extract_document_data(*args, **kwargs):
    return _ocr.extract_document_data(*args, **kwargs)


def safe_extract_document_data(*args, **kwargs):
    """Wrapper so monkeypatches on apps.registrations.services intercept."""
    return _ocr.safe_extract_document_data(*args, **kwargs)

REQUIRED_SUBMIT_FIELDS = (
    "guardian_first_name",
    "guardian_family_name",
    "guardian_personal_id",
    "guardian_email",
    "guardian_phone",
    "guardian_declared_address",
    "member_full_name",
    "member_personal_id",
    "member_birth_date",
    "member_actual_address",
    "member_same_address_as_guardian",
    "preferred_agreement_signing",
)

# Slice B2 / P13: guardian fields in REQUIRED_SUBMIT_FIELDS map to model
# accessors; the read path lives on the linked Guardian, not on legacy
# RegistrationApplication columns.
_GUARDIAN_SUBMIT_ACCESSORS = {
    "guardian_first_name": "guardian_first_name",
    "guardian_family_name": "guardian_family_name",
    "guardian_personal_id": "guardian_pid",
    "guardian_email": "guardian_contact_email",
    "guardian_phone": "guardian_contact_phone",
    "guardian_declared_address": "guardian_address",
}

# Manual P1 form-field names used as field_sources keys (guardian fields now
# live on the Guardian row; guardian_email is derived from ParentAccount).
MANUAL_P1_FIELDS = (
    "guardian_first_name",
    "guardian_family_name",
    "guardian_personal_id",
    "guardian_phone",
    "guardian_declared_address",
    "member_full_name",
    "member_personal_id",
    "member_birth_date",
    "member_actual_address",
    "member_same_address_as_guardian",
    "preferred_agreement_signing",
    "support_club_instead_of_multi_child_discount",
    "preferred_payment_mode",
)


# ---------------------------------------------------------------------------
# Prefill helpers
# ---------------------------------------------------------------------------


def _decrypt_extraction_payload(extraction: DocumentExtraction) -> dict[str, Any] | None:
    """Decrypt an extraction payload, returning None on failure."""
    try:
        from apps.documents.ocr import decrypt_json

        payload = decrypt_json(extraction.encrypted_payload)
        if isinstance(payload, dict):
            return payload
        return None
    except Exception:
        return None


def get_application_prefill(account: ParentAccount | None) -> dict[str, object]:
    """Return prefilled field values for a new registration form.

    Guardian fields are read from the canonical Guardian row linked to the
    verified account (email/phone live on the shared ParentAccount), so an
    existing parent profile is prefilled even when the account has no
    application yet and is never blanked by starting a new registration.
    Member/child fields are NOT prefilled — the user enters a new child each time.

    OCR extraction data from prior apps only fills prefill keys whose canonical
    value is still blank, so a corrected profile is never reverted by a stale
    extraction from an older identity document.
    """
    if account is None:
        return {}

    prefill: dict[str, object] = {
        "guardian_email": account.email,
        "guardian_phone": account.phone,
    }
    guardian = Guardian.objects.filter(parent_account=account).first()
    if guardian is not None:
        prefill.update(
            {
                "guardian_first_name": guardian.first_name,
                "guardian_family_name": guardian.family_name,
                "guardian_personal_id": guardian.personal_id,
                "guardian_declared_address": guardian.address,
            }
        )

    # Canonical profile values win. OCR only fills fields the canonical profile
    # has not filled yet (blank/whitespace), so a stale extraction from an older
    # identity document can never revert corrected guardian data on a new app.
    ocr_prefill = _merge_ocr_extractions(account)
    for key, value in ocr_prefill.items():
        if not str(prefill.get(key, "") or "").strip():
            prefill[key] = value

    return prefill


def _merge_ocr_extractions(account: ParentAccount) -> dict[str, str]:
    """Extract OCR person fields from prior guardian documents and return prefill values.

    Member fields are intentionally excluded — each new registration is for a
    different child so member values must not carry over (see get_application_prefill).
    """
    result: dict[str, str] = {}

    prior_apps = list(account.applications.order_by("-created_at"))

    for prior_app in prior_apps:
        guardian_identity_doc = prior_app.documents.filter(
            kind=Document.Kind.GUARDIAN_IDENTITY,
            deleted_at__isnull=True,
            ocr_status=Document.OcrStatus.COMPLETED,
        ).select_related("extraction").first()
        if guardian_identity_doc is None:
            continue
        extraction = getattr(guardian_identity_doc, "extraction", None)
        payload = _decrypt_extraction_payload(extraction) if extraction is not None else None
        if not payload:
            continue
        person_fields = payload.get("person_fields", {})
        if not isinstance(person_fields, dict):
            continue
        fn = normalize_latvian_name(person_fields.get("first_name", ""))
        ln = normalize_latvian_name(person_fields.get("last_name", ""))
        pid = str(person_fields.get("personal_id", "")).strip()
        if fn:
            result["guardian_first_name"] = fn
        if ln:
            result["guardian_family_name"] = ln
        if pid:
            result["guardian_personal_id"] = pid
        break  # Found usable guardian OCR — stop scanning older apps

    return result


def can_edit_application(application: RegistrationApplication, actor_account: ParentAccount | None) -> bool:
    """Return True if the actor may edit the application.

    Allows editing for status `draft` and `fix_requested` only.
    """
    result: bool = application.is_editable_by(actor_account)
    return result


# ---------------------------------------------------------------------------
# Draft creation / update
# ---------------------------------------------------------------------------


def _set_ocr_field_sources(application: RegistrationApplication, kind: str) -> None:
    """Mark person fields as OCR-sourced.

    Used by the guardian-document-reuse path (synchronous copy of prior
    extraction). The OCR job in apps.integrations.tasks does its own
    field-source tagging at the end of a successful extraction.
    """
    sources = dict(application.field_sources) if application.field_sources else {}
    if kind == Document.Kind.GUARDIAN_IDENTITY:
        sources["guardian_first_name"] = "ocr_guardian_identity"
        sources["guardian_family_name"] = "ocr_guardian_identity"
        sources["guardian_personal_id"] = "ocr_guardian_identity"
    elif kind == Document.Kind.MEMBER_IDENTITY:
        sources["member_full_name"] = "ocr_member_identity"
        sources["member_personal_id"] = "ocr_member_identity"
    application.field_sources = sources
    application.save(update_fields=["field_sources", "updated_at"])


def _handle_document_upload(application: RegistrationApplication, upload, kind: str) -> None:
    """Soft-delete existing active docs of the same kind, create the new one, enqueue OCR.

    OCR runs in a django-q2 background job (see apps.integrations.tasks).
    """
    existing = application.documents.filter(
        kind=kind,
        deleted_at__isnull=True,
    ).first()
    if existing is not None:
        existing.deleted_at = timezone.now()
        existing.save(update_fields=["deleted_at", "updated_at"])
        record_audit_event(
            action=str(AuditEvent.Action.DOCUMENT_DELETED),
            actor_label=f"parent: {application.guardian_contact_email or application.claimed_email}",
            target=existing,
            metadata={"kind": kind, "reason": "replaced"},
        )

    from django.core.files.base import ContentFile

    upload_bytes = upload.read()
    initial_status = (
        Document.OcrStatus.PENDING
        if kind in OCR_SUPPORTED_KINDS
        else Document.OcrStatus.NOT_REQUESTED
    )
    document = Document.objects.create(
        application=application,
        kind=kind,
        file=ContentFile(upload_bytes, name=upload.name),
        original_filename=upload.name,
        content_type=getattr(upload, "content_type", "application/octet-stream"),
        file_size=upload.size,
        ocr_status=initial_status,
    )

    if kind in OCR_SUPPORTED_KINDS:
        enqueue_ocr_job(document.id)


def _apply_same_address_logic(application: RegistrationApplication, data: Mapping[str, Any]) -> None:
    """Apply same-address toggle: copy guardian address to member address."""
    same_address = data.get("member_same_address_as_guardian", False)
    sources = dict(application.field_sources) if application.field_sources else {}
    if same_address:
        application.member_actual_address = str(data.get("guardian_declared_address", "")).strip()
        sources["member_actual_address"] = "derived_system_filled"
    else:
        member_addr = str(data.get("member_actual_address", "")).strip()
        if not member_addr:
            member_addr = str(data.get("guardian_declared_address", "")).strip()
        application.member_actual_address = member_addr
        sources["member_actual_address"] = "manual_only"
    application.field_sources = sources


def _apply_field_sources_for_guardian_email(application: RegistrationApplication) -> None:
    """Mark guardian_email as derived_system_filled and all other manual P1
    fields as manual_only."""
    sources = dict(application.field_sources) if application.field_sources else {}
    sources["guardian_email"] = "derived_system_filled"
    for field_name in MANUAL_P1_FIELDS:
        if field_name not in sources:
            sources[field_name] = "manual_only"
    application.field_sources = sources


def _find_reusable_guardian_document(account: ParentAccount | None) -> Document | None:
    """Return most recent active guardian identity document for *account*."""
    if account is None:
        return None
    prior_app = (
        account.applications.exclude(status=RegistrationApplication.Status.REJECTED)
        .filter(
            documents__kind=Document.Kind.GUARDIAN_IDENTITY,
            documents__deleted_at__isnull=True,
        )
        .order_by("-created_at")
        .first()
    )
    if prior_app is None:
        return None
    doc = prior_app.documents.filter(
        kind=Document.Kind.GUARDIAN_IDENTITY,
        deleted_at__isnull=True,
    ).first()
    return doc if isinstance(doc, Document) else None


def _handle_guardian_doc_reuse(
    application: RegistrationApplication,
    verified_account: ParentAccount | None,
    reusable_guardian_document: Document | None = None,
) -> None:
    """Copy reusable guardian document and extraction onto *application*."""
    if application.pk is None:
        return
    if application.documents.filter(
        kind=Document.Kind.GUARDIAN_IDENTITY,
        deleted_at__isnull=True,
    ).exists():
        return

    prior_doc = reusable_guardian_document or _find_reusable_guardian_document(verified_account)
    if prior_doc is None:
        return

    try:
        import os
        from django.core.files.base import ContentFile
        file_content = prior_doc.file.read()
    except FileNotFoundError:
        return

    # Use only the basename — Document.file has upload_to="private/documents/"
    # which prepends the prefix again. Passing prior_doc.file.name (which
    # already includes the prefix) would double it on every reuse.
    new_doc = Document.objects.create(
        application=application,
        kind=prior_doc.kind,
        file=ContentFile(file_content, name=os.path.basename(prior_doc.original_filename or prior_doc.file.name)),
        original_filename=prior_doc.original_filename,
        content_type=prior_doc.content_type,
        file_size=prior_doc.file_size,
        ocr_status=prior_doc.ocr_status,
        ocr_provider=prior_doc.ocr_provider,
        ocr_last_processed_at=prior_doc.ocr_last_processed_at,
        ocr_error_code=prior_doc.ocr_error_code,
        ocr_error_detail_redacted=prior_doc.ocr_error_detail_redacted,
    )

    extraction = getattr(prior_doc, "extraction", None)
    if extraction is not None:
        DocumentExtraction.objects.create(
            document=new_doc,
            subject_role=extraction.subject_role,
            provider=extraction.provider,
            extraction_schema_version=extraction.extraction_schema_version,
            encrypted_payload=extraction.encrypted_payload,
            encrypted_summary=extraction.encrypted_summary,
        )
        _set_ocr_field_sources(application, prior_doc.kind)
    else:
        sources = dict(application.field_sources) if application.field_sources else {}
        sources["guardian_first_name"] = "manual_only"
        sources["guardian_family_name"] = "manual_only"
        sources["guardian_personal_id"] = "manual_only"
        application.field_sources = sources
        application.save(update_fields=["field_sources", "updated_at"])


def create_or_update_draft(
    *,
    data: Mapping[str, Any],
    files: Mapping[str, Any],
    application: RegistrationApplication | None = None,
    verified_account: ParentAccount | None = None,
    reusable_guardian_document: Document | None = None,
    referral_code: str = "",
    update_guardian: bool = True,
) -> RegistrationApplication:
    """Create or update a draft registration application.

    Drafts store the typed email as claimed_email. A draft_session_key is
    assigned for same-browser access. Typed email is a claim only, so no
    ParentAccount lookup or linking happens here.

    When creating a new application with a reusable guardian document
    from a prior app, the document is copied and field_sources are set
    from the prior OCR extraction.

    `referral_code` is persisted ONLY on the first save of a brand-new
    application (P10): subsequent saves of an existing application ignore
    the value so the attribution can never be mutated via the form.
    """
    email = str(data.get("guardian_email", "")).strip().lower()
    if not email:
        raise ValueError("guardian_email is required to save draft")

    if application is None:
        application = RegistrationApplication()
        application.claimed_email = email
        application.referral_code = referral_code
    else:
        if application.parent_account_id is not None and application.claimed_email.lower() != email:
            raise ValueError("application email cannot change verified owner")
        if application.parent_account_id is None:
            application.claimed_email = email

    if verified_account is not None:
        if verified_account.email.lower() != email:
            raise ValueError("verified account email must match claimed email")
        application.parent_account = verified_account
        application.guardian = resolve_guardian_for_account(verified_account)

    # Backward-compat aliases for old field names. "guardian_address" feeds the
    # verified-path Guardian write below; the child_* entries feed member fields.
    _alias = {
        "guardian_address": "guardian_declared_address",
        "child_full_name": "member_full_name",
        "child_personal_id": "member_personal_id",
        "child_birth_date": "member_birth_date",
    }
    for old, new in _alias.items():
        if old in data and new not in data:
            data = dict(data)
            data[new] = data[old]

    # Slice B2: when a Guardian is linked, write only the canonical Guardian
    # row; the legacy columns are not written. Unverified drafts hold only
    # claimed_email — no guardian_* column writes.
    if update_guardian and application.guardian_id is not None:
        _guardian = application.guardian
        _guardian.first_name = str(data.get("guardian_first_name", "")).strip()
        _guardian.family_name = str(data.get("guardian_family_name", "")).strip()
        _guardian.personal_id = str(data.get("guardian_personal_id", "")).strip()
        _guardian.address = str(data.get("guardian_declared_address", "")).strip()
        _guardian.save(
            update_fields=["first_name", "family_name", "personal_id", "address"]
        )
        account = _guardian.parent_account
        new_phone = str(data.get("guardian_phone", "")).strip()
        if account is not None and new_phone and account.phone != new_phone:
            account.phone = new_phone
            account.save(update_fields=["phone", "updated_at"])
    application.member_full_name = str(data.get("member_full_name", "")).strip()
    application.member_personal_id = str(data.get("member_personal_id", "")).strip()
    application.member_birth_date = data.get("member_birth_date") or None
    application.member_same_address_as_guardian = bool(data.get("member_same_address_as_guardian", False))
    preferred = str(data.get("preferred_agreement_signing", "")).strip()
    if not preferred:
        preferred = "electronic"
    application.preferred_agreement_signing = preferred
    if "support_club_instead_of_multi_child_discount" in data:
        raw = data["support_club_instead_of_multi_child_discount"]
        application.support_club_instead_of_multi_child_discount = bool(raw) if raw is not None else None
    else:
        application.support_club_instead_of_multi_child_discount = None
    payment_mode = str(data.get("preferred_payment_mode", "")).strip()
    if not payment_mode:
        payment_mode = "installments"
    application.preferred_payment_mode = payment_mode

    # Kit size — member_kit_size_shirt is the canonical single "Formas izmērs" field.
    kit_size_id = data.get("member_kit_size_shirt")
    if kit_size_id is not None:
        try:
            application.member_kit_size_shirt = KitSizeOption.objects.get(pk=kit_size_id)
        except (KitSizeOption.DoesNotExist, ValueError, TypeError):
            application.member_kit_size_shirt = None
    else:
        application.member_kit_size_shirt = None

    # Same-address logic
    _apply_same_address_logic(application, data)

    # Field source for guardian_email
    _apply_field_sources_for_guardian_email(application)

    if application.status != RegistrationApplication.Status.FIX_REQUESTED:
        application.status = RegistrationApplication.Status.DRAFT

    # Personal-data-consent stamping. Once granted, never cleared by a later
    # save: the server holds the historical record. Re-stamp only when the
    # stored version differs from the current consent text version, so an
    # idempotent re-save does not refresh the timestamp.
    # Strict `is True` — callers must pass cleaned form data (Django BooleanField yields strict bool).
    if data.get("personal_data_consent") is True:
        if (
            application.personal_data_consent_at is None
            or application.personal_data_consent_version != PERSONAL_DATA_CONSENT_VERSION
        ):
            application.personal_data_consent_at = timezone.now()
            application.personal_data_consent_version = PERSONAL_DATA_CONSENT_VERSION

    application.save()

    # Handle reusable guardian document for new applications.
    _handle_guardian_doc_reuse(application, verified_account, reusable_guardian_document)

    # Handle document uploads
    guardian_doc = files.get("guardian_identity_document")
    if guardian_doc is not None:
        _handle_document_upload(application, guardian_doc, "guardian_identity")

    # Backward-compat: child_identity_document → member_identity_document
    member_doc = files.get("member_identity_document") or files.get("child_identity_document")
    if member_doc is not None:
        _handle_document_upload(application, member_doc, "member_identity")

    member_back_doc = files.get("member_identity_back_document")
    if member_back_doc is not None:
        _handle_document_upload(
            application, member_back_doc, str(Document.Kind.MEMBER_IDENTITY_BACK)
        )

    portrait_doc = files.get("member_portrait_document")
    if portrait_doc is not None:
        _handle_document_upload(application, portrait_doc, "member_portrait")

    # The OCR job (when it runs synchronously in tests or completes
    # before this point in dev) writes field_sources directly to the DB,
    # so reload to avoid clobbering its update with the stale in-memory
    # copy.
    if application.pk is not None:
        application.refresh_from_db(fields=["field_sources"])

    return application


# ---------------------------------------------------------------------------
# Submit
# ---------------------------------------------------------------------------


def _has_prior_non_rejected_application(application: RegistrationApplication) -> bool:
    """Return True when the guardian has a prior non-rejected application."""
    acct = application.parent_account
    if acct is not None:
        has = RegistrationApplication.objects.filter(
            parent_account=acct,
        ).exclude(
            status=RegistrationApplication.Status.REJECTED,
        ).exclude(
            pk=application.pk,
        ).exists()
        return bool(has)

    email = application.claimed_email
    if email:
        has = RegistrationApplication.objects.filter(
            claimed_email__iexact=email,
            parent_account__isnull=True,
        ).exclude(
            status=RegistrationApplication.Status.REJECTED,
        ).exclude(
            pk=application.pk,
        ).exists()
        return bool(has)

    return False


def _require_complete_application(application: RegistrationApplication) -> None:
    boolean_fields = {
        "member_same_address_as_guardian",
        "support_club_instead_of_multi_child_discount",
    }
    missing = []
    for field in REQUIRED_SUBMIT_FIELDS:
        attr = _GUARDIAN_SUBMIT_ACCESSORS.get(field, field)
        val = getattr(application, attr)
        if field in boolean_fields:
            if val is None:
                missing.append(field)
        elif not val:
            missing.append(field)
    if missing:
        raise ValueError(f"missing required fields: {', '.join(missing)}")
    if (
        application.imported_member_id is not None
        and normalized_id(application.member_personal_id)
        != normalized_id(application.imported_member.personal_id)
    ):
        raise ValueError(
            "Bērna personas kods neatbilst izvēlētajam dalībniekam. Sazinieties ar klubu."
        )


def _require_active_guardian_identity_document(application: RegistrationApplication) -> None:
    exists = application.documents.filter(
        kind=Document.Kind.GUARDIAN_IDENTITY,
        deleted_at__isnull=True,
    ).exists()
    if not exists:
        raise ValueError("guardian identity document is required before submit")


def _require_active_member_identity_document(application: RegistrationApplication) -> None:
    exists = application.documents.filter(
        kind=Document.Kind.MEMBER_IDENTITY,
        deleted_at__isnull=True,
    ).exists()
    if not exists:
        raise ValueError("member identity document is required before submit")


def _require_active_member_portrait_document(application: RegistrationApplication) -> None:
    exists = application.documents.filter(
        kind=Document.Kind.MEMBER_PORTRAIT,
        deleted_at__isnull=True,
    ).exists()
    if not exists:
        raise ValueError("member portrait document is required before submit")


def _require_valid_kit_sizes(application: RegistrationApplication) -> None:
    if application.member_kit_size_shirt_id is None:
        raise ValueError("member kit size is required before submit")


def submit_application(
    application: RegistrationApplication,
    actor_account: ParentAccount | None,
) -> RegistrationApplication:
    """Submit a draft or fix_requested application. Raises ValueError on validation failure."""
    if application.parent_account_id is not None and (
        actor_account is None or application.parent_account_id != actor_account.id
    ):
        raise ValueError("not allowed to submit this application")
    if application.status not in (
        RegistrationApplication.Status.DRAFT,
        RegistrationApplication.Status.FIX_REQUESTED,
    ):
        raise ValueError("only draft or fix_requested applications can be submitted")

    _require_complete_application(application)

    if _has_prior_non_rejected_application(application):
        val = application.support_club_instead_of_multi_child_discount
        if val is None:
            raise ValueError(
                "support_club_instead_of_multi_child_discount is required "
                "when guardian has prior non-rejected applications"
            )

    _require_active_guardian_identity_document(application)
    _require_active_member_identity_document(application)
    _require_active_member_portrait_document(application)
    _require_valid_kit_sizes(application)

    # A successful resubmission answers the correction-request lifecycle:
    # every unresolved row (pending, failed, or sent) is resolved in the same
    # small DB transaction as the submission write. No SMTP runs here, and an
    # invalid submission or plain draft save never reaches this block.
    with transaction.atomic():
        # Re-read under a row lock so a parent submission that loses to a staff
        # manual resolution cannot overwrite that resolution or the digest flag.
        locked = cast(
            RegistrationApplication,
            RegistrationApplication.objects.select_for_update().get(
                pk=application.pk
            ),
        )
        if locked.status not in (
            RegistrationApplication.Status.DRAFT,
            RegistrationApplication.Status.FIX_REQUESTED,
        ):
            raise ValueError(
                "only draft or fix_requested applications can be submitted"
            )

        now = timezone.now()
        locked.status = RegistrationApplication.Status.SUBMITTED
        locked.submitted_at = now
        # Clear review metadata on resubmission
        locked.review_message = ""
        locked.reviewed_by = None
        locked.reviewed_at = None
        # P19: re-arm the per-row digest delivery flag so the next morning's
        # digest includes this newly-submitted event.
        locked.submission_digest_sent_at = None
        locked.save(update_fields=[
            "status",
            "submitted_at",
            "updated_at",
            "review_message",
            "reviewed_by_id",
            "reviewed_at",
            "submission_digest_sent_at",
        ])
        ApplicationCorrectionMessage.objects.filter(
            application=locked,
            resolved_at__isnull=True,
        ).update(
            resolved_at=now,
            resolution_source=(
                ApplicationCorrectionMessage.ResolutionSource.PARENT_RESUBMISSION
            ),
            resolved_by=None,
        )

    # Existing view callers ignore the return value and then read the passed
    # instance for parent analytics, so refresh its transition fields rather
    # than silently leaving it stale.
    application.refresh_from_db(
        fields=[
            "status",
            "submitted_at",
            "updated_at",
            "review_message",
            "reviewed_by",
            "reviewed_at",
            "submission_digest_sent_at",
        ]
    )
    return application


def resolve_application_corrections(
    application: RegistrationApplication,
    reviewer: settings.AUTH_USER_MODEL,
) -> RegistrationApplication:
    """Close all outstanding correction requests as a staff action.

    A real transition returns ``FIX_REQUESTED`` to ``SUBMITTED`` exactly as a
    parent resubmission would, but deliberately bypasses the parent submission
    completeness/document/kit gates: staff are closing corrections on an
    already submitted application. It approves nothing, creates no member or
    agreement, sends no email and emits no analytics event.

    ``SUBMITTED`` with no unresolved attempts is an idempotent no-op. A
    ``SUBMITTED`` application that still has unresolved attempts is rejected
    because silently closing it would contradict its state. Every other state
    is rejected without writes.
    """
    with transaction.atomic():
        fresh = cast(
            RegistrationApplication,
            RegistrationApplication.objects.select_for_update().get(
                pk=application.pk
            ),
        )
        unresolved = ApplicationCorrectionMessage.objects.filter(
            application=fresh,
            resolved_at__isnull=True,
        )

        if fresh.status == RegistrationApplication.Status.SUBMITTED:
            if unresolved.exists():
                raise ValueError(
                    "submitted application has unresolved corrections"
                )
            return fresh

        if fresh.status != RegistrationApplication.Status.FIX_REQUESTED:
            raise ValueError(
                "cannot resolve corrections in this application state"
            )

        from_status = str(fresh.status)
        now = timezone.now()

        fresh.status = RegistrationApplication.Status.SUBMITTED
        fresh.submitted_at = now
        fresh.review_message = ""
        fresh.reviewed_by = None
        fresh.reviewed_at = None
        fresh.submission_digest_sent_at = None
        fresh.save(update_fields=[
            "status",
            "submitted_at",
            "updated_at",
            "review_message",
            "reviewed_by_id",
            "reviewed_at",
            "submission_digest_sent_at",
        ])

        resolved_count = unresolved.update(
            resolved_at=now,
            resolution_source=(
                ApplicationCorrectionMessage.ResolutionSource.STAFF_MANUAL
            ),
            resolved_by=reviewer,
        )

        # Fail-safe and structural: no names, contacts, subjects or bodies.
        # on_commit keeps a rolled-back transition from leaving a success
        # audit behind and a retry from auditing twice.
        target_id = str(fresh.pk)
        metadata = {
            "from_status": from_status,
            "to_status": str(fresh.status),
            "resolved_count": resolved_count,
            "source": str(
                ApplicationCorrectionMessage.ResolutionSource.STAFF_MANUAL
            ),
        }

        def _audit_resolution() -> None:
            record_audit_event(
                action=str(
                    AuditEvent.Action.APPLICATION_CORRECTIONS_RESOLVED
                ),
                actor=reviewer,
                target_type="registrationapplication",
                target_id=target_id,
                target_repr="Registration application correction resolution",
                metadata=metadata,
            )

        transaction.on_commit(_audit_resolution)
        return fresh


# ---------------------------------------------------------------------------
# Post-verification: attach unverified applications to verified parent
# ---------------------------------------------------------------------------


def attach_claimed_email_apps_to_parent(email: str, parent_account: ParentAccount) -> int:
    """Attach drafts with matching claimed_email to the verified parent.

    Returns the number of applications attached.
    """
    count: int = RegistrationApplication.objects.filter(
        claimed_email__iexact=email,
        parent_account__isnull=True,
    ).update(parent_account=parent_account)
    return count


# ---------------------------------------------------------------------------
# Review actions
# ---------------------------------------------------------------------------


def request_application_fix(
    application: RegistrationApplication,
    reviewer: settings.AUTH_USER_MODEL,
    message: str,
) -> RegistrationApplication:
    """Request fixes from the parent. Only allowed from submitted status."""
    if application.status != RegistrationApplication.Status.SUBMITTED:
        raise ValueError("can only request fix on submitted application")

    if not message or not message.strip():
        raise ValueError("fix message is required")

    application.status = RegistrationApplication.Status.FIX_REQUESTED
    application.review_message = message.strip()
    application.reviewed_by = reviewer
    application.reviewed_at = timezone.now()
    application.save(update_fields=["status", "review_message", "reviewed_by_id", "reviewed_at", "updated_at"])

    record_audit_event(
        action=str(AuditEvent.Action.APPLICATION_FIX_REQUESTED),
        actor=reviewer,
        target=application,
        metadata={"to_status": application.status, "has_message": bool(message)},
    )

    _render_and_send_notification(
        application,
        template_name="request_fix",
        subject="Jūsu pieteikums ir jālabo",
        correction_actor=reviewer,
    )
    return application


def reject_application(
    application: RegistrationApplication,
    reviewer: settings.AUTH_USER_MODEL,
    message: str,
) -> RegistrationApplication:
    """Reject an application. Only allowed from submitted status."""
    if application.status != RegistrationApplication.Status.SUBMITTED:
        raise ValueError("can only reject submitted application")

    if not message or not message.strip():
        raise ValueError("reject message is required")

    application.status = RegistrationApplication.Status.REJECTED
    application.review_message = message.strip()
    application.reviewed_by = reviewer
    application.reviewed_at = timezone.now()
    application.save(update_fields=["status", "review_message", "reviewed_by_id", "reviewed_at", "updated_at"])

    record_audit_event(
        action=str(AuditEvent.Action.APPLICATION_REJECTED),
        actor=reviewer,
        target=application,
        metadata={"to_status": application.status, "has_message": bool(message)},
    )

    _render_and_send_notification(
        application,
        template_name="reject",
        subject="Jūsu pieteikums ir noraidīts",
    )
    return application


@transaction.atomic
def approve_application(
    application: RegistrationApplication,
    reviewer: settings.AUTH_USER_MODEL,
    training_group: TrainingGroup | None = None,
    *,
    existing_member_id: int | None = None,
) -> RegistrationApplication:
    """Approve an application and create its agreement atomically.

    Assign a training group only when creating a new member. An imported
    member needs a confirmed match and keeps their training group.
    Repeated approval returns the already approved application.
    """
    from apps.members.external_import import lock_identity

    personal_id = normalized_id(application.member_personal_id)
    if personal_id:
        lock_identity(personal_id)
    application.refresh_from_db(
        from_queryset=RegistrationApplication.objects.select_for_update()
    )
    # Idempotent: if already approved with linked member, return as-is
    if application.approved_member_id is not None:
        return application

    if application.status != RegistrationApplication.Status.SUBMITTED:
        raise ValueError("can only approve submitted application")

    if training_group is not None and not training_group.is_active:
        raise ValueError("cannot assign inactive training group at approval time")

    if normalized_id(application.member_personal_id) != personal_id:
        raise ImportedMemberMatchError("application personal code changed during approval")
    candidate = imported_member_candidate(application)
    if (candidate.pk if candidate is not None else None) != existing_member_id:
        raise ImportedMemberMatchError("explicit existing member confirmation required")

    if candidate is not None:
        member = Member.objects.select_for_update().get(pk=candidate.pk)
        if (
            imported_member_candidate(application) is None
            or Agreement.objects.filter(member=member).exists()
        ):
            raise ImportedMemberMatchError("existing member relationship requires review")

    # Guardian is resolved at initiation and its profile is written at draft-save
    # (Slice B1), so approval just reuses it — no snapshot copy. The fallback
    # covers ORM-built applications that never went through create_or_update_draft.
    guardian = application.guardian
    if guardian is None:
        if application.parent_account_id is None:
            raise ValueError("Cannot approve an application without a parent account.")
        guardian = resolve_guardian_for_account(application.parent_account)
        application.guardian = guardian

    if candidate is None:
        member = Member.objects.create(
            full_name=application.member_full_name,
            personal_id=application.member_personal_id,
            birth_date=application.member_birth_date,
            guardian=guardian,
            training_group=training_group,
        )
    elif application.member_birth_date:
        # The canonical name, guardian and group remain the billing identity.
        member.birth_date = application.member_birth_date
        member.save(update_fields=["birth_date"])

    # P23 — carry the application's medical permit onto the member inside the
    # same atomic approval. No permit → no-op (the permit stays optional).
    from apps.documents.medical_permits import attach_application_medical_permit

    attach_application_medical_permit(application, member)

    create_agreement_for_member(
        member,
        signing_path=(
            application.preferred_agreement_signing
            or str(Agreement.SigningPath.ELECTRONIC)
        ),
    )

    application.status = RegistrationApplication.Status.APPROVED
    application.approved_member = member
    application.reviewed_by = reviewer
    application.reviewed_at = timezone.now()
    application.save(update_fields=["status", "approved_member_id", "guardian", "reviewed_by_id", "reviewed_at", "updated_at"])

    approval_metadata = {
        "to_status": application.status,
        "member_id": application.approved_member_id,
    }
    if candidate is not None:
        approval_metadata["external_membership_id"] = candidate.external_membership.pk
    record_audit_event(
        action=str(AuditEvent.Action.APPLICATION_APPROVED),
        actor=reviewer,
        target=application,
        metadata=approval_metadata,
    )

    _render_and_send_notification(
        application,
        template_name="approve",
        subject="Jūsu pieteikums ir apstiprināts",
    )
    return application


def _render_and_send_notification(
    application: RegistrationApplication,
    template_name: str,
    subject: str,
    extra_context: dict | None = None,
    *,
    correction_actor: Any = None,
) -> None:
    """Render a plain-text email template and send it to the guardian.

    Templates live under ``templates/emails/registrations/<template_name>.txt``.
    Absolute URLs are built from ``settings.SITE_URL`` so links work outside
    the request cycle (admin review actions run without a live request).

    Only the ``request_fix`` template is tracked in
    :class:`ApplicationCorrectionMessage`. The row is rendered once and
    persisted as ``pending`` before mail is attempted; the exact same subject
    and body are passed to ``send_mail``. A return value of 1 marks it
    ``sent``; 0 or an exception marks it ``failed`` (and the exception is
    re-raised unchanged). An interruption, or a failure while saving the
    outcome, leaves the row ``pending`` — uncertain, never retried here.
    SMTP and the outcome write are deliberately not atomic.
    """
    application_path = reverse(
        "registrations:application-workspace", args=[application.id]
    )
    portal_path = reverse("registrations:parent-portal")
    context: dict[str, Any] = {
        "application": application,
        "member_full_name": application.member_full_name,
        "guardian_display_name": application.guardian_name,
        "review_message": application.review_message or "",
        "application_url": f"{settings.SITE_URL}{application_path}",
        "portal_url": f"{settings.SITE_URL}{portal_path}",
    }
    if extra_context:
        context.update(extra_context)
    body = render_to_string(f"emails/registrations/{template_name}.txt", context)

    correction_message: ApplicationCorrectionMessage | None = None
    if template_name == "request_fix":
        correction_message = ApplicationCorrectionMessage.objects.create(
            application=application,
            actor=correction_actor,
            subject=subject,
            body=body,
            review_message=(application.review_message or "").strip(),
        )

    try:
        sent_count = send_mail(
            subject=subject,
            message=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[application.guardian_contact_email],
            fail_silently=False,
        )
    except Exception:
        if correction_message is not None:
            correction_message.status = ApplicationCorrectionMessage.Status.FAILED
            try:
                correction_message.save(update_fields=["status"])
            except Exception:
                # Never mask the original mail exception. The row stays
                # pending, which truthfully means "outcome unknown".
                logger.warning(
                    "Could not record correction-message failure outcome."
                )
        raise

    if correction_message is not None:
        if sent_count == 1:
            correction_message.status = ApplicationCorrectionMessage.Status.SENT
            correction_message.sent_at = timezone.now()
        else:
            correction_message.status = ApplicationCorrectionMessage.Status.FAILED
        correction_message.save(update_fields=["status", "sent_at"])

# ---------------------------------------------------------------------------
# Staff inline edit (Admin Hub cockpit)
# ---------------------------------------------------------------------------

# Fields a reviewer may correct in place. The parent's e-mail is deliberately
# absent: a non-null ``parent_account`` IS the proof the address is reachable
# (the one-time-code flow is what sets it), so silently rewriting it would
# invalidate the "Sistēma apstiprinājusi" claim the cockpit makes about it.
# Changing a verified e-mail has its own admin-initiated service.
EDITABLE_APPLICATION_FIELDS = (
    "member_full_name",
    "member_personal_id",
    "member_birth_date",
    "member_actual_address",
)
# "phone" is whitelisted here for the read-side comparison and because the
# cockpit groups it in the "Vecāks" (guardian) section — but it is not a
# Guardian column. Guardian.phone (apps/members/models.py) is a read-only
# @property proxying ParentAccount.phone: the phone number is contact
# information, not the verification anchor (a non-null parent_account is),
# so it has no setter. A correction is therefore written through to
# application.parent_account.phone, never assigned onto the Guardian row.
# guardian.parent_account and application.parent_account are two
# independently-nullable FKs that nothing enforces agree, so the write is
# refused (not guessed) whenever they disagree — see update_reviewed_fields.
EDITABLE_GUARDIAN_FIELDS = (
    "first_name",
    "family_name",
    "personal_id",
    "phone",
    "address",
)

# Approval COPIES the child's data onto a Member row, and agreement generation
# reads the Member - not the application. So a correction made after approval
# has to reach both, or regenerating the agreement would rebuild it from the
# stale snapshot and the fix would appear to do nothing. These are the fields
# that exist on both sides; the guardian's live on the shared Guardian row and
# so need no copying, and member_actual_address exists only on the application.
_MEMBER_MIRRORED_FIELDS = {
    "member_full_name": "full_name",
    "member_personal_id": "personal_id",
    "member_birth_date": "birth_date",
}

_PERSONAL_ID_FIELDS = {"member_personal_id", "personal_id"}

# Guardian-field name (as used in EDITABLE_GUARDIAN_FIELDS) -> the
# RegistrationApplicationForm field name it corresponds to. Lets the
# required-ness of a guardian edit be derived from the same
# submit_required_fields the parent-facing form already enforces, instead of
# a second hand-maintained list that could drift from it.
_GUARDIAN_FIELD_TO_FORM_NAME = {
    "first_name": "guardian_first_name",
    "family_name": "guardian_family_name",
    "personal_id": "guardian_personal_id",
    "phone": "guardian_phone",
    "address": "guardian_declared_address",
}

# Fields that were mandatory at submission time (RegistrationApplicationForm
# .submit_required_fields is the source of truth) and so must never be
# silently blanked by an in-place correction — a blank member_full_name or
# member_birth_date would mirror onto the Member and reach a regenerated
# agreement verbatim (apps.integrations.docuseal reads it unformatted).
# EDITABLE_APPLICATION_FIELDS already use the form's own field names verbatim;
# EDITABLE_GUARDIAN_FIELDS are translated through the map above. As it
# happens every field this endpoint whitelists turns out to be required at
# submit time — nothing is *made* required here that registration itself
# treats as optional, this set is derived, not asserted.
_REQUIRED_EDITABLE_FIELDS = frozenset(
    field
    for field in EDITABLE_APPLICATION_FIELDS
    if field in RegistrationApplicationForm.submit_required_fields
) | frozenset(
    field
    for field, form_name in _GUARDIAN_FIELD_TO_FORM_NAME.items()
    if form_name in RegistrationApplicationForm.submit_required_fields
)

_BLANK_REQUIRED_MESSAGE = "Šis lauks ir obligāts un nedrīkst būt tukšs."

# Reviewer-facing reasons an attempted "phone" edit could not be written —
# surfaced by edit_fields_view instead of the field silently no-op'ing and
# reading, from the reviewer's side, exactly like an unchanged submission.
_PHONE_NO_ACCOUNT_MESSAGE = (
    "Tālruņa numuru nevarēja saglabāt — pieteikumam nav piesaistīts vecāka konts."
)
_PHONE_ACCOUNT_MISMATCH_MESSAGE = (
    "Tālruņa numuru nevarēja saglabāt — vecāka un pieteikuma piesaistītie "
    "konti nesakrīt. Labojiet ierakstu pilnajā administrācijā."
)


def _parse_edited_value(field: str, raw: str):
    """Coerce one submitted value, raising ValueError with a Latvian message."""
    value = (raw or "").strip()
    if not value and field in _REQUIRED_EDITABLE_FIELDS:
        raise ValueError(_BLANK_REQUIRED_MESSAGE)
    if field in _PERSONAL_ID_FIELDS and not is_valid_personal_id(value):
        raise ValueError(PERSONAL_ID_FORMAT_MESSAGE)
    if field == "member_birth_date":
        if not value:
            return None
        try:
            parsed = parse_date(value)
        except ValueError:
            parsed = None
        if parsed is None:
            raise ValueError("Ievadiet dzimšanas datumu formātā GGGG-MM-DD.")
        return parsed
    return value


def update_reviewed_fields(
    application, *, data, actor
) -> tuple[list[str], str | None]:
    """Apply a reviewer's in-place corrections to one application.

    Writes only whitelisted fields, only when the submitted value actually
    differs, and mirrors the child's fields onto an approved Member so a
    later agreement regeneration picks the correction up. A "phone"
    correction writes through to ``application.parent_account.phone``
    instead of the Guardian row (Guardian.phone has no setter).

    "phone" is displayed to the reviewer via ``guardian.phone`` — a
    read-only property proxying the *Guardian's own* ``parent_account`` —
    but the write target is ``application.parent_account``. Those are two
    independently-nullable FKs that nothing enforces agree, so an attempted
    edit is discarded (nothing written, nowhere) rather than guessing,
    whenever there is no linked ``application.parent_account`` or it
    disagrees with ``guardian.parent_account``. A correction must never
    land on an account the reviewer was not looking at.

    Returns a 2-tuple: the names of the fields that changed (also all the
    audit trail records — the values themselves are personal data and are
    deliberately not logged), and, when an attempted "phone" edit was
    discarded for one of the two reasons above, a reviewer-facing Latvian
    message explaining why (``None`` otherwise). The message is not part of
    the audit trail: nothing was written for it to describe.

    Raises ``ValueError`` with a reviewer-facing Latvian message when a
    submitted value fails validation, or when a field that was required at
    submission time (see ``_REQUIRED_EDITABLE_FIELDS``) is submitted blank.
    Nothing is written in that case.
    """
    guardian = application.guardian
    account = application.parent_account

    application_changes: dict[str, object] = {}
    for field in EDITABLE_APPLICATION_FIELDS:
        if field not in data:
            continue
        new_value = _parse_edited_value(field, data[field])
        if new_value != getattr(application, field):
            application_changes[field] = new_value

    guardian_changes: dict[str, object] = {}
    parent_account_changes: dict[str, object] = {}
    phone_discard_reason: str | None = None
    if guardian is not None:
        for field in EDITABLE_GUARDIAN_FIELDS:
            if field not in data:
                continue
            new_value = _parse_edited_value(field, data[field])
            # "did this change" is decided against guardian.phone even for
            # "phone" — that is what is actually displayed to the reviewer
            # (see cockpit.html) — but see the docstring for why the write
            # itself does not simply follow the same comparison.
            if new_value == getattr(guardian, field):
                continue
            if field != "phone":
                guardian_changes[field] = new_value
                continue
            if account is None:
                phone_discard_reason = _PHONE_NO_ACCOUNT_MESSAGE
            elif guardian.parent_account_id != account.id:
                phone_discard_reason = _PHONE_ACCOUNT_MISMATCH_MESSAGE
            else:
                parent_account_changes["phone"] = new_value

    if not application_changes and not guardian_changes and not parent_account_changes:
        return [], phone_discard_reason

    member = application.approved_member
    member_changes: dict[str, object] = {}
    if member is not None:
        for source, target in _MEMBER_MIRRORED_FIELDS.items():
            if source in application_changes:
                member_changes[target] = application_changes[source]

    with transaction.atomic():
        if application_changes:
            for field, value in application_changes.items():
                setattr(application, field, value)
            application.save(
                update_fields=[*application_changes, "updated_at"]
            )
        if guardian_changes:
            for field, value in guardian_changes.items():
                setattr(guardian, field, value)
            guardian.save(update_fields=list(guardian_changes))
        if parent_account_changes:
            for field, value in parent_account_changes.items():
                setattr(account, field, value)
            account.save(update_fields=[*parent_account_changes, "updated_at"])
        if member_changes:
            for field, value in member_changes.items():
                setattr(member, field, value)
            member.save(update_fields=list(member_changes))

    changed = [
        *sorted(application_changes),
        *(f"guardian.{name}" for name in sorted(guardian_changes)),
        # Named by destination, not by the whitelist key ("phone"), so the
        # audit trail does not imply a Guardian column that does not exist.
        *(f"parent_account.{name}" for name in sorted(parent_account_changes)),
    ]
    record_audit_event(
        action=str(AuditEvent.Action.APPLICATION_DATA_EDITED),
        actor=actor,
        target=application,
        # record_audit_event auto-fills target_repr from str(target) when the
        # caller omits it, and RegistrationApplication.__str__ returns
        # "{guardian_email} — {member_full_name}" — exactly the personal data
        # this audit entry must not carry (see the docstring above). An
        # explicit, non-PII target_repr is required here.
        target_repr=f"pieteikums #{application.pk}",
        metadata={
            # Field NAMES only. The values are personal data.
            "fields": changed,
            "mirrored_to_member": sorted(member_changes),
        },
    )
    return changed, phone_discard_reason

