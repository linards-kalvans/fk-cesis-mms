"""Approve local billing for an active member with an outstanding agreement."""

from dataclasses import dataclass

from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import OuterRef, Subquery

from apps.agreements.models import Agreement
from apps.billing import native_issuance as issuance
from apps.billing.controls import require_planning_open
from apps.billing.models import BillingRecord, UnsignedBillingApproval
from apps.billing.services import _plan_season_start_year
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent
from apps.members.models import Member

_PERMISSION = "billing.approve_unsigned"
_SALT = "billing.unsigned-approval.preview"
_MAX_AGE = 15 * 60
_STALE = "Norēķinu dati ir mainījušies. Pārskatiet ierakstu vēlreiz."
_PENDING_STATES = (Agreement.State.GENERATED, Agreement.State.SENT)


@dataclass(frozen=True)
class PendingApproval:
    record: BillingRecord
    token: str


def user_can_approve_unsigned(actor) -> bool:
    return bool(
        settings.LOCAL_BILLING_ENABLED
        and getattr(actor, "is_authenticated", False)
        and actor.is_active
        and actor.is_staff
        and actor.has_perms((_PERMISSION, "billing.change_billingrecord", "members.view_member"))
    )


def _snapshot(record: BillingRecord, agreement: Agreement | None) -> dict | None:
    if (
        not settings.LOCAL_BILLING_ENABLED
        or record.status != BillingRecord.Status.CONFIRMED
        or record.external_membership_id is not None
        or record.member.status != Member.Status.ACTIVE
        or record.member.discontinued_at is not None
        or record.member.discontinued_effective_date is not None
        or agreement is None
        or agreement.pk != record.agreement_id
        or agreement.member_id != record.member_id
        or not agreement.is_current
        or agreement.state not in _PENDING_STATES
        or agreement.signed_at is not None
        or agreement.voided_at is not None
        or agreement.billing_plan_id is None
        or issuance.has_record_history(record)
    ):
        return None

    plan = record.plan
    if (
        record.season != plan.season
        or plan.currency != "EUR"
        or not record.final_amount.is_finite()
        or record.final_amount < 0
        or not issuance.valid_skip_months(plan.skip_months)
    ):
        return None

    try:
        record_month = issuance.parse_month(record.first_billing_month)
        agreement_month = issuance.parse_month(agreement.first_billing_month)
        record_year = _plan_season_start_year(plan)
        agreement_year = _plan_season_start_year(agreement.billing_plan)
    except ValueError:
        return None

    if (
        int(record_month[:4]) != record_year
        or int(agreement_month[:4]) != agreement_year
        or record_month < agreement_month
        or (record_year == agreement_year and (
            plan.pk != agreement.billing_plan_id or record_month != agreement_month
        ))
        or int(record_month[-2:]) in issuance.EXCLUDED_MONTHS.union(plan.skip_months_list)
    ):
        return None

    return {
        "version": 1,
        "record": record.pk,
        "member": record.member_id,
        "guardian": record.member.guardian_id,
        "agreement": agreement.pk,
        "agreement_plan": agreement.billing_plan_id,
        "agreement_season": agreement.billing_plan.season,
        "agreement_first_month": agreement_month,
        "plan": plan.pk,
        "season": plan.season,
        "currency": plan.currency,
        "first_month": record_month,
        "payment_mode": record.payment_mode,
        "base_amount": issuance._money_text(record.base_amount),
        "discount_amount": issuance._money_text(record.discount_amount),
        "final_amount": issuance._money_text(record.final_amount),
        "installment_count": record.scheduled_installment_count,
        "plan_count": plan.installment_count,
        "plan_due_day": plan.payment_due_day,
        "plan_skip_months": sorted(plan.skip_months_list),
    }


def _latest(record: BillingRecord) -> UnsignedBillingApproval | None:
    latest: UnsignedBillingApproval | None = (
        UnsignedBillingApproval.objects.filter(billing_record=record).order_by("-pk").first()
    )
    return latest


def active_approval_id(record: BillingRecord, agreement: Agreement | None) -> int | None:
    snapshot = _snapshot(record, agreement)
    if snapshot is None:
        return None
    latest = _latest(record)
    if latest and latest.agreement_id == record.agreement_id and latest.snapshot == snapshot:
        return int(latest.pk)
    return None


def _preview_payload(actor, record, snapshot) -> dict:
    return {
        "actor": actor.pk,
        "record": record.pk,
        "state": issuance.state_fingerprint({
            "terms": snapshot,
            "agreement_state": record.agreement.state,
            "agreement_revision": record.agreement.updated_at.isoformat(),
            "record_revision": record.updated_at.isoformat(),
            "plan_revision": record.plan.updated_at.isoformat(),
        }),
    }


def pending_approvals(actor) -> list[PendingApproval]:
    return approval_lists(actor)[0]


def approval_lists(actor) -> tuple[list[PendingApproval], list[BillingRecord]]:
    if not user_can_approve_unsigned(actor):
        raise PermissionDenied
    latest = UnsignedBillingApproval.objects.filter(billing_record_id=OuterRef("pk")).order_by("-pk")
    records = BillingRecord.objects.filter(
        status=BillingRecord.Status.CONFIRMED,
        member__status=Member.Status.ACTIVE,
        agreement__state__in=_PENDING_STATES,
        agreement__is_current=True,
        agreement__signed_at__isnull=True,
        external_membership__isnull=True,
    ).select_related("member", "plan", "agreement__billing_plan").annotate(
        latest_approval_snapshot=Subquery(latest.values("snapshot")[:1]),
    ).order_by("member__full_name", "pk")

    result = []
    approved = []
    for record in records.iterator():
        snapshot = _snapshot(record, record.agreement)
        if snapshot is None:
            continue
        if record.latest_approval_snapshot == snapshot:
            approved.append(record)
            continue
        token = signing.dumps(_preview_payload(actor, record, snapshot), salt=_SALT)
        result.append(PendingApproval(record, token))
    return result, approved


@transaction.atomic
def approve_unsigned(actor, record_id: int, reason: str, token: str) -> UnsignedBillingApproval:
    if not user_can_approve_unsigned(actor):
        raise PermissionDenied
    reason = reason.strip()
    if not reason or len(reason) > 240:
        raise ValueError("Norādiet pamatojumu līdz 240 rakstzīmēm.")
    require_planning_open()
    try:
        preview = signing.loads(token, salt=_SALT, max_age=_MAX_AGE)
        if not isinstance(preview, dict) or preview.get("record") != record_id or preview.get("actor") != actor.pk:
            raise ValueError(_STALE)
        record = issuance.lock_issuance_records([record_id])[record_id]
    except (signing.BadSignature, issuance.StalePreview) as exc:
        raise ValueError(_STALE) from exc

    snapshot = _snapshot(record, record.agreement)
    if snapshot is None or preview != _preview_payload(actor, record, snapshot):
        raise ValueError(_STALE)
    latest = _latest(record)
    if latest and latest.agreement_id == record.agreement_id and latest.snapshot == snapshot:
        return latest

    require_planning_open()
    approval: UnsignedBillingApproval = UnsignedBillingApproval.objects.create(
        billing_record=record,
        agreement=record.agreement,
        actor=actor,
        reason=reason,
        snapshot=snapshot,
    )
    event = record_audit_event(
        action=str(AuditEvent.Action.UNSIGNED_BILLING_APPROVED),
        actor=actor,
        target_type="billingrecord",
        target_id=str(record.pk),
        metadata={"approval": approval.pk, "agreement": approval.agreement_id},
    )
    if event is None:
        raise ValueError("Apstiprinājumu nevarēja saglabāt audita žurnālā.")
    return approval
