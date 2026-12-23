"""Background-job functions for the OCR pipeline.

`ocr_extract_job(document_id)` is the django-q2 job body. It calls the
existing `safe_extract_document_data` wrapper and persists results with
the same contract the synchronous P3 path used — only the call site
moved off the request thread.

`enqueue_ocr_job(document_id)` is the thin enqueue helper used by
`apps.registrations.services._handle_document_upload`. Keeping it
separate makes spying in tests trivial.
"""

from __future__ import annotations

import logging
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django_q.tasks import async_task

from apps.agreements.models import Agreement
from apps.agreements.services import mark_agreement_signed
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent
from apps.documents.models import Document, DocumentExtraction
from apps.documents.ocr import encrypt_json
from apps.integrations import agreement_platform
from apps.integrations import invoice_platform
from apps.integrations.name_normalization import normalize_latvian_name
from apps.integrations.ocr import OCR_SUPPORTED_KINDS, safe_extract_document_data
from apps.registrations.models import RegistrationApplication

logger = logging.getLogger(__name__)


class RetryableOCRError(Exception):
    """Raised by ocr_extract_job for transient classified failures.

    django-q2 retries the job up to `Q_CLUSTER.max_attempts` times when
    the job raises. Terminal failures (auth_failed, invalid_response,
    provider_misconfigured) persist FAILED and return normally so the
    runner does not retry them.
    """


_TRANSIENT_OCR_ERROR_CODES = frozenset(
    {"request_timeout", "provider_unavailable", "rate_limited"}
)

# Person-field keys whose values are Latvian person names and therefore
# need title-case normalization when shown in the encrypted_summary. The
# parent registration form intentionally has no middle_name field, so
# middle_name is normalized for summary display only (no prefill read).
_NAME_KEYS = ("first_name", "last_name", "middle_name")


_OCR_FIELD_SOURCE_MAP: dict[str, dict[str, str]] = {
    "guardian_identity": {
        "guardian_first_name": "ocr_guardian_identity",
        "guardian_family_name": "ocr_guardian_identity",
        "guardian_personal_id": "ocr_guardian_identity",
    },
    "member_identity": {
        "member_full_name": "ocr_member_identity",
        "member_personal_id": "ocr_member_identity",
    },
}


def enqueue_ocr_job(document_id: int) -> None:
    """Hand the OCR job to django-q2.

    In async mode (production cluster) async_task returns immediately and
    the worker handles any RetryableOCRError raised by the job. In sync
    mode (tests / DEBUG sync=True) the job runs in-process and any raise
    bubbles up here — that's a retry signal for the runner, not an error
    for the caller, so swallow it.
    """
    try:
        async_task("apps.integrations.tasks.ocr_extract_job", document_id)
    except RetryableOCRError:
        return


def ocr_extract_job(document_id: int) -> None:
    """Run OCR against a stored Document and persist the result.

    No-op for kinds outside OCR_SUPPORTED_KINDS.
    """
    try:
        document = Document.objects.select_related("application").get(pk=document_id)
    except Document.DoesNotExist:
        return

    if document.kind not in OCR_SUPPORTED_KINDS:
        return

    with document.file.open("rb") as fh:
        content = fh.read()

    result, error_code = safe_extract_document_data(
        kind=document.kind,
        file_name=document.original_filename,
        content=content,
        content_type=document.content_type,
    )

    if result is None:
        classified = error_code or "provider_unavailable"
        document.ocr_status = Document.OcrStatus.FAILED
        document.ocr_error_code = classified
        document.save(update_fields=["ocr_status", "ocr_error_code", "updated_at"])
        if classified in _TRANSIENT_OCR_ERROR_CODES:
            raise RetryableOCRError(classified)
        return

    encrypted_payload = encrypt_json(
        {
            "subject": result.subject,
            "person_fields": result.person_fields,
            "document_metadata": result.document_metadata,
            "confidence": result.confidence,
            "flags": result.flags,
            "raw_reference": result.raw_reference,
        }
    )
    summary_lines: list[str] = []
    for key, value in result.person_fields.items():
        display_value = normalize_latvian_name(value) if key in _NAME_KEYS else value
        summary_lines.append(f"{key}: {display_value}")
    for key, value in result.document_metadata.items():
        summary_lines.append(f"{key}: {value}")
    encrypted_summary = encrypt_json("\n".join(summary_lines))

    DocumentExtraction.objects.create(
        document=document,
        subject_role=result.subject,
        provider=str(result.raw_reference.get("provider", "")),
        extraction_schema_version="v1",
        encrypted_payload=encrypted_payload,
        encrypted_summary=encrypted_summary,
    )
    document.ocr_status = Document.OcrStatus.COMPLETED
    document.ocr_provider = str(result.raw_reference.get("provider", ""))
    document.ocr_last_processed_at = timezone.now()
    document.save(
        update_fields=[
            "ocr_status",
            "ocr_provider",
            "ocr_last_processed_at",
            "updated_at",
        ]
    )
    _apply_field_sources(document.application, document.kind)


def _apply_field_sources(application: RegistrationApplication, kind: str) -> None:
    field_map = _OCR_FIELD_SOURCE_MAP.get(kind)
    if not field_map:
        return
    # Submit-while-OCR-pending: once the application leaves DRAFT, its
    # captured data is frozen. Late job completions still write
    # DocumentExtraction (so admin sees the data) but must not mutate
    # field_sources on the submitted record.
    if application.status != RegistrationApplication.Status.DRAFT:
        return
    sources = dict(application.field_sources) if application.field_sources else {}
    sources.update(field_map)
    application.field_sources = sources
    application.save(update_fields=["field_sources", "updated_at"])


# ---------------------------------------------------------------------------
# Agreement-platform (DocuSeal) pipeline — P5 Slice D
# ---------------------------------------------------------------------------


class RetryableAgreementError(Exception):
    """Raised for transient agreement-platform failures so django-q2 retries."""


_AGREEMENT_ERROR_CODES: dict[type[Exception], tuple[str, bool]] = {
    agreement_platform.AgreementPlatformTransientError: ("unavailable", True),
    agreement_platform.AgreementPlatformAuthError: ("auth_failed", False),
    agreement_platform.AgreementPlatformConfigError: ("misconfigured", False),
    agreement_platform.AgreementPlatformNotFoundError: ("not_found", False),
}


def _classify_agreement_error(exc: Exception) -> tuple[str, bool]:
    for exc_type, mapping in _AGREEMENT_ERROR_CODES.items():
        if isinstance(exc, exc_type):
            return mapping
    return ("provider_error", False)


def _mark_agreement_failed(agreement: Agreement, code: str) -> None:
    agreement.external_state = "failed"
    agreement.external_error_code = code
    agreement.save(
        update_fields=["external_state", "external_error_code", "updated_at"]
    )
    record_audit_event(
        action=str(AuditEvent.Action.AGREEMENT_SYNC_FAILED),
        actor_label="system: docuseal_sync",
        target=agreement,
        metadata={"error_code": code},
    )


def _docuseal_create_enabled() -> bool:
    enabled: object = getattr(
        settings, "AGREEMENT_DOCUSEAL_CREATE_ENABLED", True
    )
    return enabled is not False


def _local_agreement(agreement: Agreement) -> bool:
    backend: str = agreement.document_backend
    return backend == str(Agreement.DocumentBackend.LOCAL)


def enqueue_create_agreement_submission(
    agreement_id: int, send_email: bool = True
) -> None:
    """Hand the agreement-submission job to django-q2.

    ``send_email`` is passed through to ``create_submission`` as the
    DocuSeal ``send_email`` flag (electronic path: True; paper path: False —
    the club's own Latvian email already informed the guardian). It rides
    as a positional argument to ``async_task`` so the job body picks it up
    by position, matching the ``create_agreement_submission(agreement_id,
    send_email=...)`` signature.

    Local rows and the closed cutoff produce no queued work at all, but the
    explicit disabled mode refuses before any queue write.
    """
    agreement_platform.ensure_provider_enabled()
    try:
        agreement = Agreement.objects.only(
            "document_backend", "external_id"
        ).get(pk=agreement_id)
    except Agreement.DoesNotExist:
        # Preserve the historical enqueue contract: a missing row is the
        # worker's concern, not the caller's.
        agreement = None
    if agreement is not None and (
        _local_agreement(agreement) or not _docuseal_create_enabled()
    ):
        return
    try:
        async_task(
            "apps.integrations.tasks.create_agreement_submission",
            agreement_id,
            send_email,
        )
    except RetryableAgreementError:
        return


def enqueue_sync_agreement_submission(agreement_id: int) -> None:
    agreement_platform.ensure_provider_enabled()
    try:
        agreement = Agreement.objects.only("document_backend").get(
            pk=agreement_id
        )
    except Agreement.DoesNotExist:
        agreement = None
    if agreement is not None and _local_agreement(agreement):
        return
    try:
        async_task(
            "apps.integrations.tasks.sync_agreement_submission", agreement_id
        )
    except RetryableAgreementError:
        return


def enqueue_archive_agreement_submission(external_id: str) -> None:
    agreement_platform.ensure_provider_enabled()
    async_task(
        "apps.integrations.tasks.archive_agreement_submission", external_id
    )


def create_agreement_submission(agreement_id: int, send_email: bool = True) -> None:
    agreement_platform.ensure_provider_enabled()
    try:
        agreement = Agreement.objects.select_related(
            "member__guardian__parent_account"
        ).get(
            pk=agreement_id
        )
    except Agreement.DoesNotExist:
        return
    if _local_agreement(agreement) or not _docuseal_create_enabled():
        return
    try:
        result = agreement_platform.create_submission(
            agreement, send_email=send_email
        )
    except agreement_platform.AgreementPlatformDisabledError:
        # A disabled provider is a permanent refusal, never a legacy failure
        # state: propagate without touching the row.
        raise
    except Exception as exc:
        code, retry = _classify_agreement_error(exc)
        _mark_agreement_failed(agreement, code)
        if retry:
            raise RetryableAgreementError(code) from exc
        return
    agreement.external_provider = "docuseal"
    agreement.external_id = result.external_id
    agreement.external_url = result.external_url
    agreement.external_state = result.external_state
    agreement.external_error_code = ""
    agreement.save(
        update_fields=[
            "external_provider",
            "external_id",
            "external_url",
            "external_state",
            "external_error_code",
            "updated_at",
        ]
    )

    if getattr(settings, "AGREEMENT_PDF_SHADOW_ENABLED", False):
        # Primary result is already persisted. Comparison failures cannot change it.
        try:
            from apps.agreements.shadow import enqueue_agreement_pdf_shadow

            enqueue_agreement_pdf_shadow(agreement, result)
        except Exception:
            logger.warning("Agreement PDF shadow forwarding unavailable")


def sync_agreement_submission(agreement_id: int) -> None:
    agreement_platform.ensure_provider_enabled()
    try:
        agreement = Agreement.objects.get(pk=agreement_id)
    except Agreement.DoesNotExist:
        return
    if _local_agreement(agreement):
        return
    if not agreement.external_id:
        return
    try:
        result = agreement_platform.sync_submission(agreement.external_id)
    except agreement_platform.AgreementPlatformDisabledError:
        raise
    except Exception as exc:
        code, retry = _classify_agreement_error(exc)
        _mark_agreement_failed(agreement, code)
        if retry:
            raise RetryableAgreementError(code) from exc
        return
    agreement.external_state = result.external_state
    agreement.external_error_code = ""
    agreement.save(
        update_fields=["external_state", "external_error_code", "updated_at"]
    )
    agreement.refresh_from_db(fields=["state"])
    if result.external_state == "completed" and agreement.state in (
        Agreement.State.GENERATED,
        Agreement.State.SENT,
    ):
        mark_agreement_signed(agreement, actor=None)


def archive_agreement_submission(external_id: str) -> None:
    agreement_platform.ensure_provider_enabled()
    try:
        agreement_platform.archive_submission(external_id)
    except agreement_platform.AgreementPlatformDisabledError:
        raise
    except Exception:
        logger.warning("DocuSeal archive failed for %s", external_id, exc_info=True)


# ---------------------------------------------------------------------------
# Invoicing (Invoice Ninja) push pipeline — P6 Slice B
# ---------------------------------------------------------------------------


class RetryableInvoiceError(Exception):
    """Raised for transient invoicing failures so django-q2 retries."""


_INVOICE_ERROR_CODES: dict[type[Exception], tuple[str, bool]] = {
    invoice_platform.InvoicePlatformTransientError: ("unavailable", True),
    invoice_platform.InvoicePlatformAuthError: ("auth_failed", False),
    invoice_platform.InvoicePlatformConfigError: ("misconfigured", False),
    invoice_platform.InvoicePlatformConflictError: ("due_date_conflict", False),
    invoice_platform.InvoicePlatformNotFoundError: ("not_found", False),
}


def _classify_invoice_error(exc: Exception) -> tuple[str, bool]:
    for exc_type, mapping in _INVOICE_ERROR_CODES.items():
        if isinstance(exc, exc_type):
            return mapping
    return ("provider_error", False)


def _legacy_invoice_job_blocked(task_name: str) -> bool:
    # Old task names remain importable so a restored queue cannot replay
    # legacy operations. Avoid touching billing state when consuming them.
    if invoice_platform.legacy_billing_blocked():
        logger.info("Legacy invoice task blocked: %s", task_name)
        return True
    return False


def enqueue_push_billing_record(record_id: int) -> None:
    """Owns the pre-enqueue state transition for a BillingRecord push.

    Blank or failed confirmed records become ``external_status="pending"``
    (with the prior error code cleared) BEFORE the django-q task is queued,
    so the UI can immediately render the "Rēķini tiek sinhronizēti…" lane
    and hide the push action. A record already in ``pending`` or ``synced``
    is a no-op (idempotent re-enqueue is a no-op), and a non-confirmed record
    never reaches the worker.

    The state transition and ``async_task`` call share one DB transaction
    (django-q2's ORM broker writes its ``OrmQ`` row in the same atomic
    block), so a queue failure rolls the pending save back together — a
    committed pending record with no queued job cannot strand the UI in a
    no-retry state.
    """
    if _legacy_invoice_job_blocked("enqueue_push_billing_record"):
        return

    from apps.billing.models import BillingRecord

    with transaction.atomic():
        try:
            record = (
                BillingRecord.objects.select_for_update().get(pk=record_id)
            )
        except BillingRecord.DoesNotExist:
            return
        if record.status != BillingRecord.Status.CONFIRMED or record.external_membership_id is not None:
            return
        if record.external_status in ("synced", "pending"):
            return
        record.external_status = "pending"
        record.external_error_code = ""
        record.save(
            update_fields=["external_status", "external_error_code", "updated_at"]
        )

        try:
            async_task("apps.integrations.tasks.push_billing_record", record_id)
        except RetryableInvoiceError:
            return


def _ensure_product_id(plan_id: int) -> str:
    """Return the Invoice Ninja product id for a plan, creating it at most once.

    The check-and-create runs inside a ``select_for_update`` row lock and
    re-reads the locked row, so a product id committed by a concurrent sibling
    push is reused rather than duplicated. On Postgres the lock serialises
    concurrent django-q workers; the re-read picks up the committed value.
    """
    from apps.billing.models import MembershipPlan

    with transaction.atomic():
        plan = MembershipPlan.objects.select_for_update().get(pk=plan_id)
        if plan.external_product_id:
            return str(plan.external_product_id)
        external_id = invoice_platform.ensure_product(plan).external_id
        plan.external_product_id = external_id
        plan.save(update_fields=["external_product_id", "updated_at"])
        return external_id


def _is_invalid_client_error(exc: Exception) -> bool:
    """Detect Invoice Ninja 422 caused by a deleted/archived client id."""
    msg = str(exc)
    return (
        "client_id" in msg
        and "invalid" in msg.lower()
        and "selected client id is invalid" in msg.lower()
    )


def _recover_stale_client_id(record) -> str:
    """Clear a stale Guardian.external_client_id and recreate the client."""
    from apps.members.models import Guardian

    guardian_id = record.member.guardian_id
    Guardian.objects.filter(pk=guardian_id).update(external_client_id="")
    record.member.guardian.external_client_id = ""
    fresh_id = _ensure_client_id(guardian_id)
    record.member.guardian.external_client_id = fresh_id
    return fresh_id


def _create_invoice_with_stale_client_recovery(record, billing_invoice):
    """Create an invoice, recovering once from a stale client id."""
    try:
        return invoice_platform.create_invoice(record, billing_invoice)
    except Exception as exc:
        if not _is_invalid_client_error(exc):
            raise
        _recover_stale_client_id(record)
        return invoice_platform.create_invoice(record, billing_invoice)


def _ensure_client_id(guardian_id: int) -> str:
    """Return the Invoice Ninja client id for a guardian, creating it at most once.

    Same row-locked, re-read pattern as :func:`_ensure_product_id`. This is what
    makes the "one Invoice Ninja client per parent" guarantee hold when a
    parent's siblings are pushed concurrently: the second worker blocks on the
    lock, then reuses the client the first worker committed.
    """
    from apps.members.models import Guardian

    with transaction.atomic():
        guardian = (
            Guardian.objects.select_related("parent_account")
            .select_for_update()
            .get(pk=guardian_id)
        )
        if guardian.external_client_id:
            return str(guardian.external_client_id)
        external_id = invoice_platform.ensure_client(guardian).external_id
        guardian.external_client_id = external_id
        # Guardian has no updated_at — do not include it in update_fields.
        guardian.save(update_fields=["external_client_id"])
        return external_id


def push_billing_record(record_id: int) -> None:
    if _legacy_invoice_job_blocked("push_billing_record"):
        return

    from apps.billing.models import BillingRecord
    from apps.billing.services import (
        ScheduleUnavailableError,
        materialize_installments,
        roll_forward_past_due_installments,
    )

    try:
        # Claim the record under its row lock: re-read the status, refuse a
        # stale/unconfirmed row, and commit ``pending`` in the same atomic
        # block. A concurrent draft reassignment therefore either finishes
        # before this claim (and is never seen as confirmed) or is refused by
        # its own ``pending`` fence while this push is in flight.
        with transaction.atomic():
            record = (
                BillingRecord.objects.select_related("plan", "member__guardian")
                .select_for_update()
                .get(pk=record_id)
            )
            if record.status != BillingRecord.Status.CONFIRMED or record.external_membership_id is not None:
                return
            if record.external_status == "synced":
                return

            # P14: a 100 % tier record (final_amount == 0) is a local-only row —
            # it must not touch the provider, the client, the product, or the
            # invoice list. Mark it locally synced and return.
            if record.final_amount == Decimal("0.00"):
                record.external_status = "synced"
                record.external_error_code = ""
                record.save(
                    update_fields=[
                        "external_status",
                        "external_error_code",
                        "updated_at",
                    ]
                )
                return

            record.external_status = "pending"
            record.external_error_code = ""
            record.save(
                update_fields=["external_status", "external_error_code", "updated_at"]
            )
    except BillingRecord.DoesNotExist:
        return

    # Step 1: materialize the installment rows and apply the past-due catch-up.
    #
    # This is deliberately the FIRST provider-independent step. A plan whose
    # every month is skipped cannot produce any date, so materialization or
    # catch-up raises ScheduleUnavailableError before a product, a client or an
    # invoice is touched — which is what makes the recorded failure provably
    # local. It is permanent (a retry cannot fix a plan configuration) and it
    # must never leave the record in ``pending``: that hides the push action and
    # strands the record with no retry path.
    #
    # The code names the local schedule problem only. Earlier attempts may
    # already have reached the provider, so nothing here claims a remote state.
    try:
        rows = materialize_installments(record)
        # Catch-up policy — every still-unpushed row that is already past due is
        # moved onto the plan's next regular billable due date BEFORE any remote
        # invoice exists, so a push can never hand Invoice Ninja an installment
        # that is already overdue on arrival. The rows are re-read afterwards so
        # the creates below use the persisted (rolled-forward) dates. The
        # covered month of each row is snapshotted at materialization and is
        # deliberately left untouched.
        roll_forward_past_due_installments(record)
        rows = list(record.invoices.order_by("sequence"))
    except ScheduleUnavailableError:
        record.external_status = "failed"
        record.external_error_code = "schedule_unavailable"
        record.save(
            update_fields=["external_status", "external_error_code", "updated_at"]
        )
        record_audit_event(
            action=str(AuditEvent.Action.INVOICE_PUSH_FAILED),
            actor_label="system: push_billing_record",
            target=record,
            metadata={"error_code": "schedule_unavailable"},
        )
        return

    # Steps 2-3: ensure product + client. Each is created at most once under a
    # row lock so concurrent sibling pushes (separate django-q workers, same
    # guardian/plan) reuse the shared id instead of creating duplicates. The
    # returned ids are written back onto the in-memory record so the downstream
    # invoice build uses them.
    try:
        record.plan.external_product_id = _ensure_product_id(record.plan_id)
        record.member.guardian.external_client_id = _ensure_client_id(
            record.member.guardian_id
        )
    except Exception as exc:
        code, retry = _classify_invoice_error(exc)
        record.external_status = "failed"
        record.external_error_code = code
        record.save(update_fields=["external_status", "external_error_code", "updated_at"])
        record_audit_event(
            action=str(AuditEvent.Action.INVOICE_PUSH_FAILED),
            actor_label="system: push_billing_record",
            target=record, metadata={"error_code": code},
        )
        if retry:
            raise RetryableInvoiceError(code) from exc
        return

    # Step 4: create one invoice per row lacking an external id.

    failed_code = ""
    for billing_invoice in rows:
        if billing_invoice.cancelled_at is not None:
            continue
        if billing_invoice.external_invoice_id:
            continue
        try:
            result = _create_invoice_with_stale_client_recovery(record, billing_invoice)
        except Exception as exc:
            code, retry = _classify_invoice_error(exc)
            billing_invoice.external_status = "failed"
            billing_invoice.external_error_code = code
            billing_invoice.save(
                update_fields=["external_status", "external_error_code", "updated_at"]
            )
            record_audit_event(
                action=str(AuditEvent.Action.INVOICE_PUSH_FAILED),
                actor_label="system: push_billing_record",
                target=record, metadata={"error_code": code},
            )
            if retry:
                record.external_status = "failed"
                record.external_error_code = code
                record.save(
                    update_fields=["external_status", "external_error_code", "updated_at"]
                )
                raise RetryableInvoiceError(code) from exc
            failed_code = failed_code or code
            continue
        billing_invoice.external_invoice_id = result.external_id
        billing_invoice.external_status = "created"
        billing_invoice.external_error_code = ""
        billing_invoice.save(
            update_fields=[
                "external_invoice_id",
                "external_status",
                "external_error_code",
                "updated_at",
            ]
        )

    # Step 5: roll up.
    if failed_code:
        record.external_status = "failed"
        record.external_error_code = failed_code
    else:
        record.external_status = "synced"
        record.external_error_code = ""
    record.save(update_fields=["external_status", "external_error_code", "updated_at"])


def enqueue_archive_invoice(invoice_id: int) -> None:
    if _legacy_invoice_job_blocked("enqueue_archive_invoice"):
        return

    try:
        async_task("apps.integrations.tasks.archive_invoice_job", invoice_id)
    except RetryableInvoiceError:
        return


def enqueue_cancel_invoice(invoice_id: int) -> None:
    if _legacy_invoice_job_blocked("enqueue_cancel_invoice"):
        return

    try:
        async_task("apps.integrations.tasks.cancel_invoice_job", invoice_id)
    except RetryableInvoiceError:
        return


def _run_invoice_cancellation_job(
    invoice_id: int,
    action: str,
    platform_call,
) -> None:
    from apps.billing.models import BillingInvoice

    try:
        invoice = BillingInvoice.objects.get(pk=invoice_id)
    except BillingInvoice.DoesNotExist:
        return

    if not invoice.external_invoice_id:
        return

    try:
        platform_call(invoice.external_invoice_id)
    except Exception as exc:
        code, retry = _classify_invoice_error(exc)
        invoice.external_cancellation_status = "failed"
        invoice.external_cancellation_error_code = code
        invoice.save(
            update_fields=[
                "external_cancellation_status",
                "external_cancellation_error_code",
                "updated_at",
            ]
        )
        if retry:
            raise RetryableInvoiceError(code) from exc
        return

    invoice.external_cancellation_status = "done"
    invoice.external_cancellation_error_code = ""
    invoice.save(
        update_fields=[
            "external_cancellation_status",
            "external_cancellation_error_code",
            "updated_at",
        ]
    )


def archive_invoice_job(invoice_id: int) -> None:
    if _legacy_invoice_job_blocked("archive_invoice_job"):
        return

    _run_invoice_cancellation_job(
        invoice_id,
        action="archive",
        platform_call=invoice_platform.archive_invoice,
    )


def cancel_invoice_job(invoice_id: int) -> None:
    if _legacy_invoice_job_blocked("cancel_invoice_job"):
        return

    from apps.billing.models import BillingInvoice

    try:
        invoice = BillingInvoice.objects.get(pk=invoice_id)
    except BillingInvoice.DoesNotExist:
        return

    reason = invoice.cancellation_reason or ""

    def _call(ext_id: str) -> None:
        invoice_platform.cancel_invoice(ext_id, reason)

    _run_invoice_cancellation_job(
        invoice_id,
        action="cancel",
        platform_call=_call,
    )


# ---------------------------------------------------------------------------
# Payment sync pipeline — P6 Slice C
# ---------------------------------------------------------------------------


def _sync_invoice_payment(billing_invoice) -> None:
    """Fetch + write the payment projection for one invoice. Raises on
    provider error (caller decides isolation vs. surfacing)."""
    result = invoice_platform.fetch_invoice_payment(billing_invoice.external_invoice_id)
    billing_invoice.payment_status = result.payment_status
    billing_invoice.paid_to_date = result.paid_to_date
    billing_invoice.balance = result.balance
    billing_invoice.last_payment_date = result.last_payment_date
    billing_invoice.last_synced_at = timezone.now()
    update_fields = [
        "payment_status",
        "paid_to_date",
        "balance",
        "last_payment_date",
        "last_synced_at",
        "updated_at",
    ]
    # P12: save the provider-supplied URL only when non-empty. An empty
    # result preserves the previously-stored URL so a transient missing-field
    # response never wipes a valid one.
    if result.external_url:
        billing_invoice.external_url = result.external_url
        update_fields.append("external_url")
    billing_invoice.save(update_fields=update_fields)


def sync_billing_payments() -> None:
    """Scheduled nightly sweep: refresh the payment projection for every
    invoice with an external id. Per-row errors are logged and skipped so one
    bad row never aborts the run."""
    if _legacy_invoice_job_blocked("sync_billing_payments"):
        return

    from apps.billing.models import BillingInvoice
    from apps.billing.services import roll_up_payment_status

    invoices = BillingInvoice.objects.exclude(external_invoice_id="").select_related(
        "billing_record"
    )
    touched: dict[int, object] = {}
    for billing_invoice in invoices:
        try:
            _sync_invoice_payment(billing_invoice)
        except Exception as exc:  # noqa: BLE001 - batch sweep isolates per-row failures
            logger.warning(
                "payment sync failed for invoice %s: %s", billing_invoice.pk, exc
            )
            continue
        touched[billing_invoice.billing_record_id] = billing_invoice.billing_record
    for record in touched.values():
        roll_up_payment_status(record)


def send_due_invoices() -> None:
    """Scheduled nightly sweep: issue + email each Draft installment invoice
    on/after the 1st of its due month. Gated by BILLING_AUTOSEND_ENABLED.

    Emailing a Draft in Invoice Ninja flips it to Sent and delivers the
    invoice email. Per-row errors are recorded on the invoice and logged so one
    bad row never aborts the run; the row stays 'created' and is retried on the
    next nightly run (the cadence is the retry loop)."""
    if _legacy_invoice_job_blocked("send_due_invoices"):
        return

    from django.conf import settings

    if not getattr(settings, "BILLING_AUTOSEND_ENABLED", False):
        logger.info("send_due_invoices: BILLING_AUTOSEND_ENABLED is off; skipping")
        return

    from apps.billing.models import BillingInvoice
    from apps.billing.services import is_invoice_due_to_send

    today = timezone.localdate()
    invoices = (
        BillingInvoice.objects.filter(external_status="created")
        .exclude(external_invoice_id="")
        .filter(cancelled_at__isnull=True)
        .select_related("billing_record__member__guardian__parent_account")
    )
    for billing_invoice in invoices:
        if not is_invoice_due_to_send(billing_invoice, today):
            continue
        guardian = billing_invoice.billing_record.member.guardian
        if not guardian.email:
            logger.warning(
                "send_due_invoices: invoice %s skipped — guardian %s has no email",
                billing_invoice.pk,
                guardian.pk,
            )
            continue
        try:
            invoice_platform.email_invoice(billing_invoice.external_invoice_id)
        except Exception as exc:  # noqa: BLE001 - batch sweep isolates per-row failures
            code, _retry = _classify_invoice_error(exc)
            billing_invoice.external_error_code = code
            billing_invoice.save(update_fields=["external_error_code", "updated_at"])
            record_audit_event(
                action=str(AuditEvent.Action.INVOICE_SEND_FAILED),
                actor_label="system: send_due_invoices",
                target=billing_invoice.billing_record,
                metadata={"error_code": code},
            )
            logger.warning(
                "send_due_invoices: email failed for invoice %s: %s",
                billing_invoice.pk,
                exc,
            )
            continue
        billing_invoice.external_status = "sent"
        billing_invoice.sent_at = timezone.now()
        billing_invoice.external_error_code = ""
        billing_invoice.save(
            update_fields=["external_status", "sent_at", "external_error_code", "updated_at"]
        )


def enqueue_sync_billing_record_payments(record_id: int) -> None:
    if _legacy_invoice_job_blocked("enqueue_sync_billing_record_payments"):
        return
    from apps.billing.models import BillingRecord

    if BillingRecord.objects.filter(pk=record_id, external_membership__isnull=False).exists():
        return

    try:
        async_task(
            "apps.integrations.tasks.sync_billing_record_payments", record_id
        )
    except RetryableInvoiceError:
        return


def sync_billing_record_payments(record_id: int) -> None:
    """Manual single-record payment sync (admin action). Surfaces a terminal
    error on the record's payment_error_code; re-raises transient errors so
    the cluster retries."""
    if _legacy_invoice_job_blocked("sync_billing_record_payments"):
        return

    from apps.billing.models import BillingRecord
    from apps.billing.services import roll_up_payment_status

    try:
        record = BillingRecord.objects.get(pk=record_id)
    except BillingRecord.DoesNotExist:
        return

    if record.external_membership_id is not None:
        return
    for billing_invoice in record.invoices.exclude(external_invoice_id=""):
        try:
            _sync_invoice_payment(billing_invoice)
        except Exception as exc:
            code, retry = _classify_invoice_error(exc)
            record.payment_error_code = code
            record.save(update_fields=["payment_error_code", "updated_at"])
            record_audit_event(
                action=str(AuditEvent.Action.PAYMENT_SYNC_FAILED),
                actor_label="system: sync_billing_record_payments",
                target=record, metadata={"error_code": code},
            )
            if retry:
                raise RetryableInvoiceError(code) from exc
            return

    if record.payment_error_code:
        record.payment_error_code = ""
        record.save(update_fields=["payment_error_code", "updated_at"])
    roll_up_payment_status(record)


# ---------------------------------------------------------------------------
# Credit-note pipeline — P8 agreement lifecycle
# ---------------------------------------------------------------------------


def enqueue_create_credit_note(adjustment_id: int) -> None:
    if _legacy_invoice_job_blocked("enqueue_create_credit_note"):
        return

    try:
        async_task("apps.integrations.tasks.create_credit_note_job", adjustment_id)
    except RetryableInvoiceError:
        return


def create_credit_note_job(adjustment_id: int) -> None:
    """Create a credit note in Invoice Ninja and apply it to the target invoice.

    Terminal failures persist on the adjustment and audit the failure; transient
    failures raise RetryableInvoiceError so django-q2 retries.
    """
    if _legacy_invoice_job_blocked("create_credit_note_job"):
        return

    from apps.billing.models import BillingAdjustment

    try:
        adjustment = BillingAdjustment.objects.select_related(
            "billing_record__member__guardian__parent_account",
            "invoice__billing_record",
        ).get(pk=adjustment_id)
    except BillingAdjustment.DoesNotExist:
        return

    try:
        result = invoice_platform.create_credit_note(adjustment)
    except Exception as exc:
        code, retry = _classify_invoice_error(exc)
        adjustment.external_status = "failed"
        adjustment.external_error_code = code
        adjustment.save(update_fields=["external_status", "external_error_code", "updated_at"])
        record_audit_event(
            action=str(AuditEvent.Action.BILLING_CREDIT_FAILED),
            actor_label="system: create_credit_note_job",
            target=adjustment,
            metadata={"error_code": code},
        )
        if retry:
            raise RetryableInvoiceError(code) from exc
        return

    adjustment.external_credit_id = result.external_id
    adjustment.external_status = result.external_status
    adjustment.external_error_code = ""
    adjustment.save(
        update_fields=[
            "external_credit_id",
            "external_status",
            "external_error_code",
            "updated_at",
        ]
    )
    record_audit_event(
        action=str(AuditEvent.Action.BILLING_CREDIT_CREATED),
        actor_label="system: create_credit_note_job",
        target=adjustment,
        metadata={"external_credit_id": result.external_id},
    )

    invoice = adjustment.invoice
    if invoice is not None and invoice.external_invoice_id:
        try:
            apply_result = invoice_platform.apply_credit_to_invoice(
                result.external_id,
                invoice.external_invoice_id,
                adjustment.amount,
            )
        except Exception as exc:
            code, retry = _classify_invoice_error(exc)
            adjustment.external_status = "failed"
            adjustment.external_error_code = code
            adjustment.save(update_fields=["external_status", "external_error_code", "updated_at"])
            record_audit_event(
                action=str(AuditEvent.Action.BILLING_CREDIT_FAILED),
                actor_label="system: apply_credit_to_invoice",
                target=adjustment,
                metadata={"error_code": code},
            )
            if retry:
                raise RetryableInvoiceError(code) from exc
            return

        if apply_result.applied:
            adjustment.external_status = "applied"
            adjustment.applied_to_external_invoice_id = invoice.external_invoice_id
            adjustment.requires_staff_apply = False
            adjustment.save(
                update_fields=[
                    "external_status",
                    "applied_to_external_invoice_id",
                    "requires_staff_apply",
                    "updated_at",
                ]
            )
            record_audit_event(
                action=str(AuditEvent.Action.BILLING_CREDIT_APPLIED),
                actor_label="system: create_credit_note_job",
                target=adjustment,
                metadata={
                    "external_credit_id": result.external_id,
                    "applied_to_external_invoice_id": invoice.external_invoice_id,
                    "amount": str(adjustment.amount),
                },
            )
        else:
            adjustment.requires_staff_apply = True
            adjustment.save(update_fields=["requires_staff_apply", "updated_at"])
