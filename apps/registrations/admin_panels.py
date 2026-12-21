"""Review-context builders for the admin registration change page.

Hosts the document-preview classification and per-kind panel builder
(formerly private helpers in ``views.py``) plus ``build_review_context``
which assembles the full panels + agreement + training-group context.
"""

from django.db.models import F, Q
from django.urls import reverse

from apps.agreements.messages import get_agreement_error_message
from apps.agreements.models import Agreement
from apps.agreements.presentation import build_agreement_document_links
from apps.core.admin_links import admin_link, admin_links
from apps.agreements.services import get_current_agreement
from apps.billing.models import (
    BillingAdjustment,
    BillingInvoice,
    BillingRecord,
    MembershipPlan,
    NativeInvoiceDocument,
    PaymentStatus,
)
from apps.members.models import Member
from apps.documents.models import Document
from apps.documents.medical_permits import (
    medical_permit_status,
    medical_permit_status_label,
)
from apps.documents.ocr import decrypt_json
from apps.integrations.invoice_platform import native_only
from apps.members.models import TrainingGroup
from apps.registrations.models import RegistrationApplication
from apps.registrations.presentation import (
    DOCUMENT_KIND_LABELS,
    OCR_FIELD_LABELS,
    parse_ocr_summary,
)

_IMAGE_PREVIEW_EXTENSIONS = frozenset({"jpg", "jpeg", "png", "webp", "heic"})
_PDF_PREVIEW_EXTENSIONS = frozenset({"pdf"})


def doc_preview_kind(document: object) -> str:
    """Classify a Document by file extension for inline-preview rendering.

    Returns ``"image"`` for image extensions (jpg/jpeg/png/webp/heic),
    ``"pdf"`` for PDF, and ``"other"`` for everything else (including missing
    or empty filenames). Uses ``original_filename`` when present, else
    ``document.file.name``. Comparison is case-insensitive.
    """
    filename = getattr(document, "original_filename", "") or ""
    if not filename:
        file_obj = getattr(document, "file", None)
        filename = getattr(file_obj, "name", "") or ""
    if "." not in filename:
        return "other"
    extension = filename.rsplit(".", 1)[1].lower()
    if extension in _IMAGE_PREVIEW_EXTENSIONS:
        return "image"
    if extension in _PDF_PREVIEW_EXTENSIONS:
        return "pdf"
    return "other"


def build_doc_panel(
    application: RegistrationApplication, kind: str
) -> dict[str, object]:
    """Build the per-kind panel context dict consumed by _doc_panel.html."""
    documents = application.documents.filter(kind=kind)
    active = (
        documents.filter(deleted_at__isnull=True)
        .select_related("extraction")
        .first()
    )
    replaced = list(
        documents.filter(deleted_at__isnull=False).order_by("-created_at")
    )
    for replaced_doc in replaced:
        replaced_doc.preview_kind = doc_preview_kind(replaced_doc)

    ocr_summary: list[tuple[str, str]] = []
    ocr_confidence_items: list[tuple[str, object]] = []
    if active is not None and kind != Document.Kind.MEMBER_PORTRAIT:
        extraction = getattr(active, "extraction", None)
        if extraction is not None:
            try:
                summary_value = decrypt_json(extraction.encrypted_summary)
                if isinstance(summary_value, str):
                    ocr_summary = parse_ocr_summary(summary_value)
                payload_value = decrypt_json(extraction.encrypted_payload)
                if isinstance(payload_value, dict):
                    confidence = payload_value.get("confidence")
                    if isinstance(confidence, dict):
                        ocr_confidence_items = [
                            (
                                OCR_FIELD_LABELS.get(
                                    str(key), str(key).replace("_", " ").title()
                                ),
                                value,
                            )
                            for key, value in confidence.items()
                        ]
            except Exception:
                ocr_summary = []
                ocr_confidence_items = []

    return {
        "kind": kind,
        "panel_title": DOCUMENT_KIND_LABELS.get(kind, kind),
        "active": active,
        "replaced": replaced,
        "ocr_summary": ocr_summary,
        "ocr_confidence_items": ocr_confidence_items,
        "preview_kind": doc_preview_kind(active) if active is not None else "",
    }


def build_review_context(
    application: RegistrationApplication,
) -> dict[str, object]:
    """Assemble panels + agreement + training-group context for review."""
    guardian_panel = build_doc_panel(
        application, str(Document.Kind.GUARDIAN_IDENTITY)
    )
    member_panel = build_doc_panel(application, str(Document.Kind.MEMBER_IDENTITY))
    member_back_panel = build_doc_panel(
        application, str(Document.Kind.MEMBER_IDENTITY_BACK)
    )
    portrait_panel = build_doc_panel(
        application, str(Document.Kind.MEMBER_PORTRAIT)
    )

    active_training_groups = list(
        TrainingGroup.objects.filter(is_active=True).order_by("name")
    )

    current_inactive_group = None
    if application.approved_member_id is not None:
        assigned = application.approved_member.training_group
        if assigned is not None and not assigned.is_active:
            current_inactive_group = assigned

    agreement = None
    if application.approved_member_id is not None:
        agreement = get_current_agreement(application.approved_member)

    agreement_error_message = None
    if agreement is not None and agreement.external_state == "failed":
        agreement_error_message = get_agreement_error_message(
            agreement.external_error_code
        )

    # P23 — medical-permit status for the change-page module.
    medical_permit = getattr(application, "medical_permit", None)
    medical_permit_status_value = medical_permit_status(medical_permit)

    member = application.approved_member if application.approved_member_id else None
    billing_records = (
        list(member.billing_records.order_by("-created_at")) if member is not None else []
    )
    # The application's own guardian FK is often unset; resolve the canonical
    # guardian from the most reliable source available.
    guardian = application.guardian
    if guardian is None and member is not None:
        guardian = member.guardian
    if guardian is None and application.parent_account_id:
        guardian = getattr(application.parent_account, "guardian", None)
    related_links = {
        "Biedrs": admin_link(member),
        "Vecāks": admin_link(guardian),
        "Līgums": admin_link(agreement),
        "Rēķini": admin_links(billing_records),
    }

    agreement_lifecycle_events = []
    if agreement is not None:
        agreement_lifecycle_events = list(
            agreement.lifecycle_events.order_by("created_at")
        )

    # All agreements for the approved member that have a servable document —
    # non-empty DocuSeal external_id (legacy) or a local generated-document row
    # (ready, pending or failed) — current + history (generated, sent, signed,
    # void, superseded, discontinued). Ordered most-recent-first with pk as the
    # stable tie breaker. Powers the shared admin/_agreement_list.html partial
    # so staff can preview/download any document that ever reached a backend.
    document_links: list[dict] = []
    local_document = None
    if agreement is not None:
        from apps.agreements.models import GeneratedAgreementDocument

        local_document = GeneratedAgreementDocument.objects.filter(
            agreement=agreement
        ).first()

    # One shared policy decides whether the local-PDF controls are offered.
    from apps.agreements.document_generation import local_document_control_state

    local_controls = local_document_control_state(agreement, local_document)
    if member is not None:
        history_agreements = list(
            Agreement.objects.filter(member=member)
            .filter(Q(external_id__gt="") | Q(generated_document__isnull=False))
            .order_by("-generated_at", "-pk")
        )
        if history_agreements:

            def _url_builder(agreement_obj):
                return str(
                    reverse(
                        "admin:registrations_registrationapplication_docuseal_document",
                        args=[application.pk, agreement_obj.pk],
                    )
                )

            document_links = build_agreement_document_links(
                history_agreements, url_builder=_url_builder
            )

    # P16-A: every Agreement of the source member — current + history
    # (generated, sent, signed, void, superseded, discontinued) — newest
    # first, including rows without an artifact so staff can upload or
    # replace on any lifecycle state. Sensitive artifact coordinates are
    # never rendered: the template builds same-origin proxy URLs only.
    signed_artifact_agreements: list[Agreement] = []
    if member is not None:
        signed_artifact_agreements = list(
            Agreement.objects.filter(member=member).order_by(
                F("signed_artifact_updated_at").desc(nulls_last=True),
                "-generated_at",
                "-pk",
            )
        )

    discontinuation_invoice_candidates = []
    billing_adjustments = []
    discontinued_billing_invoices = []
    if member is not None and agreement is not None:
        if (
            agreement.state == Agreement.State.SIGNED
            and member.status == Member.Status.ACTIVE
        ):
            discontinuation_invoice_candidates = discontinuation_candidates(member)
            billing_adjustments = list(
                BillingAdjustment.objects.filter(
                    billing_record__member=member
                ).order_by("-created_at")
            )
        elif (
            agreement.state == Agreement.State.DISCONTINUED
            or member.status == Member.Status.DISCONTINUED
        ):
            discontinued_billing_invoices = list(
                BillingInvoice.objects.filter(
                    billing_record__member=member, cancelled_at__isnull=False
                ).order_by("due_date")
            )
            billing_adjustments = list(
                BillingAdjustment.objects.filter(
                    billing_record__member=member
                ).order_by("-created_at")
            )

    # Signed-only next-season billing: active plans whose season differs from
    # the current signed agreement's plan season (the current plan is the
    # agreement's locked billing history, never a renewal target). Plus the
    # recreate signal: the current agreement plan season has no record.
    next_season_membership_plans: list = []
    current_season_billing_missing = False
    if (
        agreement is not None
        and agreement.state == Agreement.State.SIGNED
        and member is not None
        and member.status == Member.Status.ACTIVE
        and agreement.billing_plan_id is not None
    ):
        next_season_membership_plans = list(
            MembershipPlan.objects.filter(is_active=True)
            .exclude(season=agreement.billing_plan.season)
            .order_by("season", "name")
        )
        current_season_billing_missing = not BillingRecord.objects.filter(
            member=member, season=agreement.billing_plan.season
        ).exists()

    return {
        "related_links": related_links,
        "guardian_panel": guardian_panel,
        "member_panel": member_panel,
        "member_back_panel": member_back_panel,
        "portrait_panel": portrait_panel,
        "active_training_groups": active_training_groups,
        "current_inactive_group": current_inactive_group,
        "agreement": agreement,
        "agreement_error_message": agreement_error_message,
        "local_document": local_document,
        "local_can_generate": local_controls["generate"],
        "local_can_retry": local_controls["retry"],
        "medical_permit_status": medical_permit_status_value,
        "medical_permit_status_label": medical_permit_status_label(
            medical_permit_status_value
        ),
        "medical_permit_has_file": bool(
            medical_permit is not None and medical_permit.file
        ),
        "agreement_lifecycle_events": agreement_lifecycle_events,
        "document_links": document_links,
        "signed_artifact_agreements": signed_artifact_agreements,
        "discontinuation_invoice_candidates": discontinuation_invoice_candidates,
        "discontinued_billing_invoices": discontinued_billing_invoices,
        "billing_adjustments": billing_adjustments,
        "membership_plans": list(
            MembershipPlan.objects.filter(is_active=True).order_by("season", "name")
        ),
        "next_season_membership_plans": next_season_membership_plans,
        "current_season_billing_missing": current_season_billing_missing,
    }


_NATIVE_ISSUED_REASON = (
    "Nevar atlasīt: šim mēnesim ir izsniegts TEST rēķins — "
    "izmantojiet TEST rēķinu korekciju"
)


def proposed_action_for_invoice(
    invoice: BillingInvoice, *, native_issued: bool = False
) -> str:
    """Human-readable outcome of selecting this invoice for discontinuation.

    Presentation only: the authoritative selection rules remain in
    ``apps.billing.services.create_discontinuation_adjustments``.
    """
    if invoice.cancelled_at is not None:
        return "Jau atcelts"
    if native_issued:
        return "Bloķē — ir izsniegts TEST rēķins"
    if invoice.external_invoice_id and native_only():
        return "Bloķē — Invoice Ninja darbības ir apturētas"
    if invoice.payment_status in (PaymentStatus.PAID, PaymentStatus.PARTIAL):
        return "Bloķē — jāapstrādā manuāli Invoice Ninja"
    if not invoice.external_invoice_id and invoice.sent_at is None:
        return "Atcelt lokāli"
    if invoice.external_invoice_id and invoice.external_status == "created":
        return "Arhivēt Invoice Ninja"
    if invoice.external_invoice_id and invoice.external_status == "sent":
        return "Atcelt Invoice Ninja"
    return "Nezināms stāvoklis — bloķēs"


_CANCELLATION_ACTION_LABELS = {
    "archive": "Arhivēt Invoice Ninja",
    "cancel": "Atcelt Invoice Ninja",
}
_CANCELLATION_STATUS_LABELS = {
    "pending": "Ierindots",
    "done": "Pabeigts",
    "failed": "Neizdevās",
}


def _cancellation_outcome(invoice: BillingInvoice) -> str:
    """Explicit queued-versus-completed wording for one cancelled invoice."""
    if invoice.cancelled_at is None:
        return ""
    if not invoice.external_cancellation_action:
        return "Pabeigts lokāli"
    status = invoice.external_cancellation_status
    if status == "pending":
        return "Ierindots — gaida Invoice Ninja"
    if status == "done":
        return "Pabeigts Invoice Ninja"
    if status == "failed":
        return "Neizdevās — pārbaudiet Invoice Ninja"
    return "Statuss nav norādīts"


def _invoice_selectability(
    invoice: BillingInvoice, *, native_issued: bool = False
) -> tuple[bool, str]:
    """Whether staff may tick this row, plus the Latvian reason when not.

    Mirrors the checks the billing service performs; it does not replace
    them. A stale page or forged POST still has to satisfy the writer.
    """
    if invoice.cancelled_at is not None:
        return False, "Jau atcelts"
    if native_issued:
        return False, _NATIVE_ISSUED_REASON
    if invoice.external_invoice_id and native_only():
        return False, "Invoice Ninja darbības ir apturētas"
    if invoice.payment_status in (PaymentStatus.PAID, PaymentStatus.PARTIAL):
        return False, "Jāapstrādā manuāli Invoice Ninja"
    if not invoice.external_invoice_id and invoice.sent_at is not None:
        return False, "Nav derīga Invoice Ninja identifikatora"
    if invoice.external_invoice_id and invoice.external_status not in (
        "created",
        "sent",
    ):
        return False, "Nezināms Invoice Ninja statuss"
    return True, ""


def native_issued_keys_for_invoices(invoices) -> set[tuple[int, str]]:
    """Bulk-compute ``(billing_record_id, covered_month)`` keys with an issued
    native document, reusing the shared covered-month matching rules."""
    from apps.billing.native_corrections import invoice_month

    keys = {
        (invoice.billing_record_id, invoice_month(invoice))
        for invoice in invoices
    }
    if not keys:
        return set()
    record_ids = {record_id for record_id, _month in keys}
    months = {month for _record_id, month in keys}
    documents = NativeInvoiceDocument.objects.filter(
        billing_record_id__in=record_ids,
        covered_month__in=months,
    ).values_list("billing_record_id", "covered_month")
    return keys & set(documents)


def annotate_discontinuation_candidates(invoices) -> None:
    from apps.billing.native_corrections import invoice_month

    invoice_list = list(invoices)
    native_keys = native_issued_keys_for_invoices(invoice_list)
    for invoice in invoice_list:
        native_issued = (
            invoice.billing_record_id,
            invoice_month(invoice),
        ) in native_keys
        invoice.native_issued = native_issued
        invoice.proposed_action = proposed_action_for_invoice(
            invoice, native_issued=native_issued
        )
        invoice.selectable, invoice.selectable_reason = _invoice_selectability(
            invoice, native_issued=native_issued
        )


def discontinuation_candidates(member) -> list[BillingInvoice]:
    """Return the member's BillingInvoice rows for a discontinuation form.

    Each row is annotated with the presentation-only ``proposed_action``,
    ``selectable``/``selectable_reason`` plus cancellation action/status
    labels and the explicit queued-versus-completed ``cancellation_outcome``
    consumed by the Hub's read-only outcome table. Invoice ownership and
    allowed operations stay in ``apps.billing.services``.
    """
    invoices = list(
        BillingInvoice.objects.filter(billing_record__member=member)
        .select_related("billing_record", "billing_record__plan")
        .order_by("due_date")
    )
    annotate_discontinuation_candidates(invoices)
    for invoice in invoices:
        invoice.cancellation_action_label = _CANCELLATION_ACTION_LABELS.get(
            invoice.external_cancellation_action, "Tikai lokāli"
        )
        invoice.cancellation_status_label = _CANCELLATION_STATUS_LABELS.get(
            invoice.external_cancellation_status, "—"
        )
        invoice.cancellation_outcome = _cancellation_outcome(invoice)
    return invoices
