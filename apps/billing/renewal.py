"""Staff-confirmed local billing for a new calendar year."""

from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction

from apps.agreements.models import Agreement
from apps.billing import external_members, native_issuance, services
from apps.billing.controls import require_planning_open
from apps.billing.models import BillingRecord, MembershipPlan
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent
from apps.members.models import Member

SALT = "billing.season-renewal.v1"
STALE = "Dati ir mainījušies. Sagatavojiet jaunu priekšskatījumu."


@dataclass(frozen=True)
class Row:
    member: Member
    note: str
    base: Decimal | None = None
    discount: Decimal | None = None
    amount: Decimal | None = None
    mode: str = ""

    @property
    def skipped(self):
        return self.amount is None


@dataclass(frozen=True)
class Preview:
    rows: list[Row]
    token: str

    @property
    def count(self):
        return sum(not row.skipped for row in self.rows)

    @property
    def total(self):
        return sum(
            (row.amount for row in self.rows if row.amount is not None), Decimal(0)
        )


def user_can_renew(actor):
    return (
        settings.LOCAL_BILLING_ENABLED
        and getattr(actor, "is_authenticated", False)
        and actor.is_active
        and actor.is_staff
        and actor.has_perms(
            [
                "members.view_member",
                "billing.add_billingrecord",
                "billing.change_billingrecord",
            ]
        )
    )


def _access(actor):
    if not user_can_renew(actor):
        raise PermissionDenied
    if not native_issuance.configured_series():
        raise ValueError("Invalid invoice series")
    require_planning_open()


def _quote(member, agreement, plan, month, base):
    year = services._plan_season_start_year(plan)
    external = getattr(member, "external_membership", None)
    if external and external.replaced_at is None:
        previous = external.billing_record
        if not (
            external.owns(member)
            and previous
            and previous.member_id == member.pk
            and year > services._plan_season_start_year(previous.plan)
        ):
            return Row(member, "Jāpārbauda ārējais līgums.")
        family = services._ordered_family(
            member.guardian_id,
            plan,
            services._first_billable_due_date(plan, month),
            season_scoped=False,
            importing=external,
        )
        amounts = external_members._amounts(base, family.index(member.pk))
        mode = BillingRecord.PaymentMode.INSTALLMENTS
        note = "Ārējais līgums"
    else:
        if agreement is None:
            if member.agreements.exists():
                return Row(member, "Nav spēkā esoša līguma.")
            note = "Nav līgumu vēstures. Varēs izrakstīt rēķinus."
        else:
            if not agreement.billing_plan_id or agreement.voided_at:
                return Row(member, "Līgumā nav plāna.")
            origin = services._plan_season_start_year(agreement.billing_plan)
            start = services.parse_first_billing_month(agreement.first_billing_month)
            if (
                (start and start[0] != origin)
                or origin > year
                or (
                    origin == year
                    and (
                        agreement.billing_plan_id != plan.pk
                        or agreement.first_billing_month != month
                    )
                )
            ):
                return Row(member, "Līguma periods vai plāns neatbilst.")
            if agreement.state == Agreement.State.SIGNED and agreement.signed_at:
                if origin == year:
                    return Row(
                        member, "Atjaunojiet trūkstošo ierakstu no parakstītā līguma."
                    )
                note = "Parakstīts līgums"
            elif (
                agreement.state in (Agreement.State.GENERATED, Agreement.State.SENT)
                and not agreement.signed_at
                and agreement.first_billing_month
            ):
                note = "Nav parakstīts. Rēķiniem vajag atsevišķu atļauju."
            else:
                return Row(member, "Jāpārbauda līgums.")
        amounts, _, mode = services.renewal_terms(
            member, plan, month, calendar_year=True
        )
    return Row(
        member,
        note,
        amounts.base_amount,
        amounts.discount_amount,
        amounts.final_amount,
        BillingRecord.PaymentMode(mode).label,
    )


def _calculate(actor, plan_id, month, groups, *, lock=False):
    group_ids = sorted(group.pk for group in groups)
    roster = Member.objects.order_by("pk")
    if group_ids:
        roster = roster.filter(training_group_id__in=group_ids)
    plans = MembershipPlan.objects.filter(is_active=True)
    if lock:
        # Match issuance/signing order. Never extend the selection after locking.
        ids = list(roster.values_list("pk", flat=True))
        try:
            native_issuance.lock_issuance_records(
                [], renewal_members=tuple(ids), renewal_plan_id=plan_id,
            )
        except native_issuance.StalePreview as exc:
            raise ValueError(STALE) from exc
        roster = roster.filter(pk__in=ids)
    plan = plans.filter(pk=plan_id).first()
    if not plan:
        raise ValueError(STALE)
    count, base = external_members._schedule(plan, month)
    coverage = {
        due.isoformat()[:7]
        for due, _ in services.derive_installment_schedule(
            plan, base, first_billing_month=month, installment_count=count,
        )
    }
    existing = set()
    conflicts = set()
    for prior in BillingRecord.objects.filter(member__in=roster).select_related("plan"):
        if prior.season == plan.season:
            existing.add(prior.member_id)
        else:
            months = native_issuance._potential_months(prior)
            if months is None or not months.isdisjoint(coverage):
                conflicts.add(prior.member_id)
    current = {
        a.member_id: a
        for a in Agreement.objects.filter(
            member__in=roster,
            is_current=True,
        ).select_related("billing_plan")
    }
    rows = []
    evidence = []
    for member in roster.select_related(
        "guardian",
        "training_group",
        "source_application",
        "external_membership__billing_record__plan",
    ):
        agreement = current.get(member.pk)
        if (
            member.status != Member.Status.ACTIVE
            or member.discontinued_at
            or member.discontinued_effective_date
        ):
            row = Row(member, "Dalība pārtraukta.")
        elif member.pk in existing:
            row = Row(member, "Šīs sezonas ieraksts jau pastāv.")
        elif member.pk in conflicts:
            row = Row(member, "Jāpārbauda iepriekšējā plāna mēneši. Iespējama pārklāšanās.")
        else:
            try:
                row = _quote(member, agreement, plan, month, base)
            except ValueError:
                row = Row(member, "Jāpārbauda iepriekšējā līguma dati.")
        rows.append(row)
        external = getattr(member, "external_membership", None)
        evidence.append(
            [
                member.pk,
                member.full_name,
                member.guardian_id,
                member.training_group_id,
                agreement
                and [
                    agreement.pk,
                    agreement.state,
                    agreement.billing_plan_id,
                    agreement.first_billing_month,
                    str(agreement.signed_at),
                ],
                external
                and [
                    external.pk,
                    external.billing_record_id,
                    str(external.replaced_at),
                ],
                row.note,
                str(row.base),
                str(row.discount),
                str(row.amount),
                row.mode,
                services._member_opted_out(member),
            ]
        )
    digest = native_issuance.state_fingerprint(
        {
            "actor": actor.pk,
            "groups": group_ids,
            "month": month,
            "members": evidence,
            "plan": [
                plan.pk,
                plan.name,
                plan.season,
                str(plan.annual_amount),
                plan.installment_count,
                count,
                plan.skip_months,
                plan.payment_due_day,
                plan.first_installment_month,
            ],
        }
    )
    return plan, rows, digest


def preview_renewal(actor, plan, first_month, groups):
    _access(actor)
    _, rows, digest = _calculate(actor, plan.pk, first_month, groups)
    return Preview(rows, signing.dumps(digest, salt=SALT))


@transaction.atomic
def confirm_renewal(actor, plan, first_month, groups, token):
    _access(actor)
    try:
        expected = signing.loads(
            token, salt=SALT, max_age=native_issuance.PREVIEW_MAX_AGE_SECONDS
        )
    except signing.BadSignature as exc:
        raise ValueError(STALE) from exc
    plan, rows, digest = _calculate(actor, plan.pk, first_month, groups, lock=True)
    if expected != digest:
        raise ValueError(STALE)
    created = 0
    for row in rows:
        if row.skipped:
            continue
        record = services.renew_member_billing(
            row.member,
            plan,
            first_billing_month=first_month,
            actor=actor,
            calendar_year=True,
        )
        if (
            record is None
            or record.base_amount != row.base
            or record.final_amount != row.amount
            or record.get_payment_mode_display() != row.mode
        ):
            raise ValueError(STALE)
        record.status = BillingRecord.Status.CONFIRMED
        record.save(update_fields=["status", "updated_at"])
        event = record_audit_event(
            action=str(AuditEvent.Action.BILLING_RECORD_CONFIRMED),
            actor=actor,
            target_type="billingrecord",
            target_id=str(record.pk),
            metadata={"plan_id": plan.pk, "season": plan.season},
        )
        if event is None:
            raise ValueError("Neizdevās saglabāt audita ierakstu.")
        created += 1
    return created
