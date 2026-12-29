"""Pure context/status builders for the family admin action hub.

These helpers power both the queue (cross-guardian) and the per-family hub
pages. They are intentionally pure (no request/admin concerns) so the same
shapes can be reused from future server-rendered surfaces.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, cast

from django.db.models import Q
from django.utils import timezone
from django.utils.html import format_html

from apps.agreements.services import get_current_agreement
from apps.billing.models import BillingRecord
from apps.billing.messages import (
    PAYMENT_STATUS_LABELS,
    get_invoice_error_message,
)
from apps.registrations.models import RegistrationApplication

if TYPE_CHECKING:
    from apps.agreements.models import Agreement
    from apps.billing.models import BillingInvoice, NativeInvoiceDocument
    from apps.members.models import Guardian, Member

# Lane derivation moved to apps/members/lanes.py (2026-09-07). Re-exported so
# existing callers and tests keep their import path.
from apps.members.lanes import (  # noqa: F401
    _URGENCY_AGREEMENT_NEEDS_ACTION,
    _URGENCY_APPLICATION_SUBMITTED,
    _URGENCY_BILLING_DRAFT,
    _URGENCY_BILLING_PAYMENT_SYNC,
    _URGENCY_BILLING_PUSH,
    _URGENCY_INFORMATIONAL,
    FamilyLaneStatus,
    agreement_lane,
    application_lane,
    billing_lane,
    canonical_kit_size_label,
    membership_lane,
)


class _QueueRow(TypedDict):
    guardian: "Guardian"
    statuses: list[FamilyLaneStatus]
    needs_action: bool
    next_action: str
    highest_urgency: int


class _InvoiceRow(TypedDict):
    invoice: "BillingInvoice"
    due_date: object
    amount: object
    external_status: str
    payment_status_label: str
    external_invoice_id: str
    error_message: str
    selectable: bool
    selectable_reason: str
    proposed_action: str


class _BillingGroup(TypedDict):
    record: BillingRecord
    member: "Member"
    season: str
    status: FamilyLaneStatus
    invoices: list[_InvoiceRow]
    error_message: str
    deep_link: str
    correction_documents: list[NativeInvoiceDocument]
    termination_enabled: bool


class _Child(TypedDict):
    member: "Member | None"
    application: "RegistrationApplication | None"
    agreement: "Agreement | None"
    kit_size_label: str
    application_status: FamilyLaneStatus
    agreement_status: FamilyLaneStatus
    membership_status: FamilyLaneStatus
    billing_groups: list[_BillingGroup]
    deep_links: dict[str, str]
    anchor_id: str
    billing_setup_error: str
    local_document: object | None
    local_can_generate: bool
    local_can_retry: bool
    document_links: list[dict[str, object]]
    signed_artifact_links: list[dict[str, object]]
    medical_permit_status: str
    medical_permit_status_label: str
    medical_permit_has_file: bool


def _child_anchor_id(
    application: "RegistrationApplication | None",
    member: "Member | None",
) -> str:
    """Stable per-child DOM id used as URL fragment on the family hub.

    Source application wins when present (an approved application keeps its
    application anchor even though it created a Member). Otherwise the
    member pk is used.
    """
    if application is not None and getattr(application, "pk", None):
        return f"child-application-{application.pk}"
    if member is not None and getattr(member, "pk", None):
        return f"child-member-{member.pk}"
    return ""


# ---------------------------------------------------------------------------
# Family context builders
# ---------------------------------------------------------------------------


def _first_current_agreement(member: "Member") -> "Agreement | None":
    """Return the member's current agreement from the prefetched cache.

    Mirrors ``apps.agreements.services.get_current_agreement`` (current row is
    the only one with ``is_current=True``) but reads ``member.agreements.all()``
    instead of issuing a fresh query, so the queue path stays N+1-free.
    """
    for agreement in member.agreements.all():  # type: ignore[attr-defined]
        if agreement.is_current:
            return cast("Agreement", agreement)
    return None


def _row_for_guardian(guardian: "Guardian") -> _QueueRow | None:
    """Return one queue row for a guardian, or None when no action needed.

    A family is "needs action" if any of:
    - a submitted/fix_requested application exists;
    - a generated/sent agreement exists;
    - a draft or failed billing record exists.

    Consumes prefetched caches populated by ``build_family_queue_rows`` —
    do not add new per-row queries here.
    """
    applications = sorted(
        list(guardian.applications.all()),
        key=lambda a: a.created_at,
        reverse=True,
    )
    members = list(guardian.members.all())
    member_by_id = {m.pk: m for m in members}

    statuses: list[FamilyLaneStatus] = []
    needs_action = False
    next_action_parts: list[str] = []
    highest_urgency = _URGENCY_INFORMATIONAL

    for application in applications:
        lane = application_lane(application)
        statuses.append(lane)
        if lane.urgency > highest_urgency:
            highest_urgency = lane.urgency
        if lane.next_action and lane.next_action != "—":
            needs_action = True
            next_action_parts.append(lane.next_action)
        # Agreement for this application's member (if approved) — read the
        # prefetched `member.agreements` cache instead of running a fresh
        # `get_current_agreement` query per approved application.
        if application.approved_member_id is not None:
            member = member_by_id.get(application.approved_member_id)
            if member is not None:
                agreement = _first_current_agreement(member)
                if agreement is not None:
                    al = agreement_lane(agreement)
                    statuses.append(al)
                    if al.urgency > highest_urgency:
                        highest_urgency = al.urgency
                    if al.next_action and al.next_action != "—":
                        needs_action = True
                        next_action_parts.append(al.next_action)

    # Membership + billing across all members
    for member in members:
        ml = membership_lane(member)
        statuses.append(ml)
        if ml.urgency > highest_urgency:
            highest_urgency = ml.urgency
        if ml.next_action and ml.next_action != "—":
            needs_action = True
            next_action_parts.append(ml.next_action)
        for record in member.billing_records.all():
            bl = billing_lane(record)
            statuses.append(bl)
            if bl.urgency > highest_urgency:
                highest_urgency = bl.urgency
            if bl.next_action and bl.next_action != "—":
                needs_action = True
                next_action_parts.append(bl.next_action)

    if not needs_action:
        return None

    next_action = ", ".join(dict.fromkeys(next_action_parts)) or "—"
    return {
        "guardian": guardian,
        "statuses": statuses,
        "needs_action": needs_action,
        "next_action": next_action,
        "highest_urgency": highest_urgency,
    }


def build_family_queue_rows() -> list[_QueueRow]:
    """Return all families that need action, sorted by urgency + name + pk."""
    from apps.members.models import Guardian

    rows: list[_QueueRow] = []
    # Prefetch applications, members (with training_group), the members'
    # billing_records, and the members' agreements so the per-guardian inner
    # loop stays in-memory and avoids N+1s on the three relations it walks.
    guardian_qs = (
        Guardian.objects.all()
        .order_by("pk")
        .prefetch_related(
            "applications",
            "members__training_group",
            "members__billing_records",
            "members__agreements",
        )
    )
    for guardian in guardian_qs:
        row = _row_for_guardian(guardian)
        if row is not None:
            rows.append(row)
    rows.sort(
        key=lambda r: (
            -r["highest_urgency"],
            str(getattr(r["guardian"], "display_name", "")).lower(),
            int(r["guardian"].pk),
        )
    )
    return rows


def build_family_hub_context(
    guardian: "Guardian",
    billing_setup_errors: dict[int, str] | None = None,
    correction_series: tuple[str, ...] = (),
) -> dict[str, object]:
    """Return the full per-family hub context."""
    from apps.billing.models import MembershipPlan
    from apps.documents.medical_permits import (
        medical_permit_status,
        medical_permit_status_label,
    )
    from apps.members.models import TrainingGroup

    applications = list(
        guardian.applications.order_by("-created_at")
        .select_related("guardian", "parent_account", "approved_member")
    )
    members = list(
        guardian.members.all().select_related(
            "training_group", "source_application"
        )
    )
    # Prefetch each member's non-empty-external_id agreements once per
    # request so the per-child document list stays in-memory and the hub
    # does not N+1 over ``Agreement`` (it would otherwise issue one query
    # per child for the historical agreements). Ordering matches the
    # spec: most-recent first, ties broken by pk.
    members_with_agreements = (
        guardian.members.prefetch_related(
            "agreements",
        )
    )
    members_by_pk = {m.pk: m for m in members_with_agreements}
    # One query for every locally generated document in this family so the
    # per-child status and document list stay N+1-free.
    from apps.agreements.models import GeneratedAgreementDocument

    local_documents = {
        document.agreement_id: document
        for document in GeneratedAgreementDocument.objects.filter(
            agreement__member__guardian=guardian
        )
    }
    billing_records = list(
        BillingRecord.objects.filter(member__guardian=guardian)
        .select_related("member", "plan", "agreement")
        .prefetch_related("invoices")
        .order_by("member__full_name", "-season", "pk")
    )
    billing_setup_errors = billing_setup_errors or {}

    # P23 — one permit query for the whole hub, keyed by member and by
    # application, so the per-child status computation never N+1s.
    from apps.documents.models import MedicalPermit

    _permit_rows = list(
        MedicalPermit.objects.filter(
            Q(member__guardian=guardian) | Q(application__guardian=guardian)
        )
    )
    _permit_by_member = {p.member_id: p for p in _permit_rows if p.member_id}
    _permit_by_app = {p.application_id: p for p in _permit_rows}

    # Group billing records by member for the unified billing block
    from apps.registrations.admin_panels import annotate_discontinuation_candidates

    invoices_by_record = {
        record.pk: list(record.invoices.all().order_by("sequence"))
        for record in billing_records
    }
    all_billing_invoices = [
        invoice
        for record_invoices in invoices_by_record.values()
        for invoice in record_invoices
    ]
    annotate_discontinuation_candidates(all_billing_invoices)
    from apps.billing import native_corrections
    from apps.billing.models import NativeInvoiceDocument

    documents: dict[int, list[NativeInvoiceDocument]] = {}
    if correction_series:
        for document in NativeInvoiceDocument.objects.filter(
            billing_record__member__guardian=guardian,
            billing_record__status=BillingRecord.Status.CONFIRMED,
            series__in=correction_series,
        ).only("pk", "billing_record_id", "series", "number", "covered_month").order_by("-covered_month"):
            documents.setdefault(document.billing_record_id, []).append(document)

    billing_groups: list[_BillingGroup] = []
    for record in billing_records:
        member = record.member
        invoices = invoices_by_record[record.pk]
        billing_groups.append(
            {
                "record": record,
                "member": member,
                "season": record.season,
                "status": billing_lane(record),
                "invoices": [
                    _invoice_row(invoice) for invoice in invoices
                ],
                "error_message": (
                    get_invoice_error_message(record.external_error_code)
                    if record.external_error_code
                    else ""
                ),
                "deep_link": _billing_deep_link(record),
                "correction_documents": documents.get(record.pk, []),
                "termination_enabled": bool(correction_series) and native_corrections.is_correction_record(record),
            }
        )

    children: list[_Child] = []
    for member in members:
        application = getattr(member, "source_application", None)
        agreement = get_current_agreement(member)
        kit_size_label = canonical_kit_size_label(member) if application is None else canonical_kit_size_label(application)
        prefetched = members_by_pk.get(member.pk)
        child_local_document = (
            local_documents.get(agreement.pk) if agreement else None
        )
        # Same shared policy as the registration admin and Admin Hub.
        from apps.agreements.document_generation import (
            local_document_control_state,
        )

        child_local_controls = local_document_control_state(
            agreement, child_local_document
        )
        document_links = _build_member_document_links(
            prefetched, member, local_documents
        )
        signed_artifact_links = _build_member_signed_artifact_links(
            prefetched, member
        )
        permit = _permit_by_member.get(member.pk)
        if permit is None and application is not None:
            permit = _permit_by_app.get(application.pk)
        permit_status = medical_permit_status(permit)
        children.append(
            {
                "member": member,
                "application": application,
                "agreement": agreement,
                "local_document": child_local_document,
                "local_can_generate": child_local_controls["generate"],
                "local_can_retry": child_local_controls["retry"],
                "kit_size_label": kit_size_label,
                "application_status": application_lane(application) if application else application_lane(_blank_application()),
                "agreement_status": agreement_lane(agreement),
                "membership_status": membership_lane(member),
                "billing_groups": [g for g in billing_groups if g["member"].pk == member.pk],
                "deep_links": {
                    "member": _member_deep_link(member),
                    "application": _application_deep_link(application) if application else "",
                    "agreement": _agreement_deep_link(agreement) if agreement else "",
                },
                "anchor_id": _child_anchor_id(application, member),
                "billing_setup_error": billing_setup_errors.get(agreement.pk, "") if agreement else "",
                "document_links": document_links,
                "signed_artifact_links": signed_artifact_links,
                "medical_permit_status": permit_status,
                "medical_permit_status_label": medical_permit_status_label(
                    permit_status
                ),
                "medical_permit_has_file": bool(
                    permit is not None and permit.file
                ),
            }
        )

    # If the family has no Member yet but does have a submitted application,
    # surface that application as a "pending child" so staff can act on it.
    for application in applications:
        if application.approved_member_id is not None:
            continue
        permit = _permit_by_app.get(application.pk)
        permit_status = medical_permit_status(permit)
        children.append(
            {
                "member": None,
                "application": application,
                "agreement": None,
                "kit_size_label": canonical_kit_size_label(application),
                "application_status": application_lane(application),
                "agreement_status": agreement_lane(None),
                "membership_status": membership_lane(None),
                "billing_groups": [],
                "deep_links": {
                    "member": "",
                    "application": _application_deep_link(application),
                    "agreement": "",
                },
                "anchor_id": _child_anchor_id(application, None),
                "billing_setup_error": "",
                "local_document": None,
                "local_can_generate": False,
                "local_can_retry": False,
                "document_links": [],
                "signed_artifact_links": [],
                "medical_permit_status": permit_status,
                "medical_permit_status_label": medical_permit_status_label(
                    permit_status
                ),
                "medical_permit_has_file": bool(
                    permit is not None and permit.file
                ),
            }
        )

    statuses: list[FamilyLaneStatus] = []
    needs_action = False
    highest_urgency = _URGENCY_INFORMATIONAL
    next_action_parts: list[str] = []
    for child in children:
        for lane in (
            child["application_status"],
            child["agreement_status"],
            child["membership_status"],
        ):
            statuses.append(lane)
            if lane.urgency > highest_urgency:
                highest_urgency = lane.urgency
            if lane.next_action and lane.next_action != "—":
                needs_action = True
                next_action_parts.append(lane.next_action)
        for group in child["billing_groups"]:
            statuses.append(group["status"])
            if group["status"].urgency > highest_urgency:
                highest_urgency = group["status"].urgency
            if group["status"].next_action and group["status"].next_action != "—":
                needs_action = True
                next_action_parts.append(group["status"].next_action)

    return {
        "guardian": guardian,
        "members": members,
        "applications": applications,
        "children": children,
        "billing_groups": billing_groups,
        "statuses": statuses,
        "needs_action": needs_action,
        "highest_urgency": highest_urgency,
        "active_training_groups": list(
            TrainingGroup.objects.filter(is_active=True).order_by("name")
        ),
        "membership_plans": list(
            MembershipPlan.objects.filter(is_active=True).order_by("season", "name")
        ),
        "next_action": ", ".join(dict.fromkeys(next_action_parts)) or "—",
    }


def _build_member_document_links(
    prefetched_member: "Member | None",
    member: "Member | None",
    local_documents: dict[int, object] | None = None,
) -> list[dict[str, object]]:
    """Build the per-child document list.

    Includes legacy rows with a non-empty ``external_id`` **and** local rows
    that have a generated-document row (ready, pending or failed), so a
    local PDF stays reachable without a provider identifier and a failed
    local row still links to its visible error state.

    Reads from the prefetched ``member.agreements`` cache (populated by the
    hub builder) so this helper stays N+1-free. The list is built via
    :func:`apps.agreements.presentation.build_agreement_document_links` with
    a closure over the guardian id — every URL points at the family hub's
    own document route (with ``?disposition=attachment`` appended at the
    template layer).
    """
    if prefetched_member is None or member is None:
        return []
    from apps.agreements.models import Agreement
    from apps.agreements.presentation import build_agreement_document_links
    from django.urls import reverse

    local_documents = local_documents or {}
    guardian_id = member.guardian_id
    agreements = [
        a
        for a in prefetched_member.agreements.all()  # type: ignore[attr-defined]
        if a.external_id
        or (
            a.document_backend == Agreement.DocumentBackend.LOCAL
            and a.pk in local_documents
        )
    ]
    if not agreements:
        return []

    def _url_builder(agreement):
        return str(
            reverse(
                "admin:members_guardian_docuseal_document",
                args=[guardian_id, agreement.pk],
            )
        )

    return build_agreement_document_links(agreements, url_builder=_url_builder)


_ARTIFACT_SORT_FALLBACK = timezone.datetime(2000, 1, 1, tzinfo=timezone.UTC)


def _build_member_signed_artifact_links(
    prefetched_member: "Member | None", member: "Member | None"
) -> list[dict[str, object]]:
    """Build the per-child signed-artifact list (P16-A).

    Returns only ``Agreement`` rows with a non-empty ``signed_artifact`` across
    every lifecycle state (current, superseded, voided, discontinued), newest
    first by ``signed_artifact_updated_at`` (pk tie-break). Reads from the
    prefetched ``member.agreements`` cache so the hub stays N+1-free, and
    points every row at the guardian-scoped signed-artifact proxy route —
    never a raw storage URL. The DocuSeal ``document_links`` list is left
    untouched.
    """
    if prefetched_member is None or member is None:
        return []
    from django.urls import reverse

    agreements = [
        a
        for a in prefetched_member.agreements.all()  # type: ignore[attr-defined]
        if a.signed_artifact
    ]
    if not agreements:
        return []
    agreements = sorted(
        agreements,
        key=lambda a: (
            a.signed_artifact_updated_at or _ARTIFACT_SORT_FALLBACK,
            a.pk,
        ),
        reverse=True,
    )
    guardian_id = member.guardian_id
    return [
        {
            "agreement": agreement,
            "state_label": str(agreement.get_state_display()),
            "signing_path_label": str(agreement.get_signing_path_display()),
            "download_url": str(
                reverse(
                    "admin:members_guardian_signed_artifact",
                    args=[guardian_id, agreement.pk],
                )
            ),
        }
        for agreement in agreements
    ]


def _blank_application() -> RegistrationApplication:
    """A throwaway application shell used as a default for missing children."""
    app = RegistrationApplication()
    app.status = RegistrationApplication.Status.DRAFT
    return app


def _invoice_row(invoice: "BillingInvoice") -> _InvoiceRow:
    return {
        "invoice": invoice,
        "due_date": invoice.due_date,
        "amount": invoice.amount,
        "external_status": invoice.external_status or "—",
        "payment_status_label": PAYMENT_STATUS_LABELS.get(
            invoice.payment_status, "—"
        ),
        "external_invoice_id": invoice.external_invoice_id,
        "error_message": (
            get_invoice_error_message(invoice.external_error_code)
            if invoice.external_error_code
            else ""
        ),
        "selectable": bool(getattr(invoice, "selectable", True)),
        "selectable_reason": str(getattr(invoice, "selectable_reason", "") or ""),
        "proposed_action": str(getattr(invoice, "proposed_action", "") or ""),
    }


def _application_deep_link(application) -> str:
    if application is None or not getattr(application, "pk", None):
        return ""
    from django.urls import reverse

    return str(
        reverse(
            "admin:registrations_registrationapplication_change",
            args=[application.pk],
        )
    )


def _member_deep_link(member) -> str:
    if member is None or not getattr(member, "pk", None):
        return ""
    from django.urls import reverse

    return str(
        reverse("admin:members_member_change", args=[member.pk])
    )


def _agreement_deep_link(agreement) -> str:
    if agreement is None or not getattr(agreement, "pk", None):
        return ""
    from django.urls import reverse

    return str(
        reverse("admin:agreements_agreement_change", args=[agreement.pk])
    )


def _billing_deep_link(record) -> str:
    if record is None or not getattr(record, "pk", None):
        return ""
    from django.urls import reverse

    return str(
        reverse("admin:billing_billingrecord_change", args=[record.pk])
    )


def render_status_badge(status: FamilyLaneStatus):
    """Convenience renderer for the template layer."""
    from apps.core.admin_badges import status_badge

    return format_html("{} {}", status_badge(status.badge, status.level), status.label)
