"""Billing for members whose existing signed agreement was confirmed by staff."""

from __future__ import annotations

from decimal import Decimal
from typing import cast

from django.conf import settings
from django.db import transaction

from apps.billing import services
from apps.billing.controls import require_planning_open
from apps.billing.models import BillingRecord, MembershipPlan
from apps.billing.native_issuance import EXCLUDED_MONTHS, valid_skip_months
from apps.members.models import Guardian


def _schedule(plan, first_month: str) -> tuple[int, Decimal]:
    year_month = services.parse_first_billing_month(first_month)
    if (
        year_month is None
        or not plan.is_active
        or plan.installment_count < 1
        or plan.currency != "EUR"
        or not plan.annual_amount.is_finite()
        or plan.annual_amount < 0
        or not valid_skip_months(plan.skip_months)
        or year_month[0] != services._plan_season_start_year(plan)
        or year_month[1] in EXCLUDED_MONTHS
        or services.normalize_first_billing_month(plan, first_month) != first_month
    ):
        raise ValueError("invalid local billing plan or first month")
    count = services.count_calendar_year_billable_installments(plan, first_month)
    schedule = services.derive_installment_schedule(
        plan, Decimal("0.00"), first_billing_month=first_month, installment_count=count
    )
    if count < 1 or any(due.month in EXCLUDED_MONTHS for due, _ in schedule):
        raise ValueError("invalid installments in the selected year")
    return count, services.partial_base_amount(plan, count)


def _amounts(base: Decimal, rank: int) -> services.BillingAmounts:
    percent = services.TIER_DISCOUNT_PERCENT[min(rank, max(services.TIER_DISCOUNT_PERCENT))]
    discount = services._money(base * percent / Decimal("100"))
    return services.BillingAmounts(
        base_amount=base,
        is_full_price=percent == 0,
        discount_percent_applied=percent,
        discount_amount=discount,
        final_amount=base - discount,
    )


def preview_external_billing(plan, first_month: str, rank: int) -> tuple[Decimal, Decimal]:
    count, base = _schedule(plan, first_month)
    amounts = _amounts(base, rank)
    schedule = services.derive_installment_schedule(
        plan, amounts.final_amount, first_billing_month=first_month, installment_count=count
    )
    return schedule[0][1], amounts.discount_percent_applied


def external_family_size(guardian, plan, first_month: str) -> int:
    _schedule(plan, first_month)
    return len(services._ordered_family(
        guardian.pk, plan, services._first_billable_due_date(plan, first_month), season_scoped=True
    ))


@transaction.atomic
def create_external_billing(member, plan, first_month: str) -> BillingRecord:
    """Confirm and snapshot the billing schedule as part of CSV confirmation."""
    from apps.members.models import ExternalMembership

    if not settings.LOCAL_BILLING_ENABLED:
        raise ValueError("local billing required")
    require_planning_open()
    Guardian.objects.select_for_update().get(pk=member.guardian_id)
    evidence = ExternalMembership.objects.select_for_update().get(member=member)
    if evidence.replaced_at is not None or not evidence.owns(member):
        raise ValueError("external agreement unavailable")
    if evidence.billing_record_id is not None:
        existing = cast(BillingRecord, evidence.billing_record)
        if existing.plan_id != plan.pk or existing.first_billing_month != first_month:
            raise ValueError("external billing already configured")
        return existing

    return _create_season(member, evidence, plan, first_month)


def renew_external_billing(member, plan, first_month: str) -> BillingRecord | None:
    """Renew an imported membership under the guardian lock held by renewal."""
    from apps.members.models import ExternalMembership

    evidence = ExternalMembership.objects.select_for_update().filter(
        member=member, replaced_at__isnull=True, billing_record__isnull=False,
    ).first()
    if evidence is None:
        return None
    require_planning_open()
    if not settings.LOCAL_BILLING_ENABLED or not evidence.owns(member):
        raise ValueError("external agreement unavailable")
    previous = cast(BillingRecord, evidence.billing_record)
    year = services._plan_season_start_year(plan)
    if year <= services._plan_season_start_year(previous.plan):
        raise ValueError("external renewal must advance the billing year")
    if not first_month:
        first_month = services.normalize_first_billing_month(
            plan, f"{year:04d}-{plan.first_installment_month:02d}"
        )
    return _create_season(member, evidence, plan, first_month, renewal=True)


def _create_season(member, evidence, plan, first_month: str, *, renewal: bool = False) -> BillingRecord:
    plan = MembershipPlan.objects.select_for_update(no_key=True).get(pk=plan.pk)
    count, base = _schedule(plan, first_month)
    ordered = services._ordered_family(
        member.guardian_id,
        plan,
        services._first_billable_due_date(plan, first_month),
        season_scoped=not renewal,
        importing=evidence,
    )
    amounts = _amounts(base, ordered.index(member.pk))
    record: BillingRecord = BillingRecord.objects.create(
        member=member,
        plan=plan,
        external_membership=evidence,
        season=plan.season,
        base_amount=amounts.base_amount,
        is_full_price=amounts.is_full_price,
        sibling_discount_percent_applied=amounts.discount_percent_applied,
        discount_amount=amounts.discount_amount,
        final_amount=amounts.final_amount,
        first_billing_month=first_month,
        scheduled_installment_count=count,
        status=BillingRecord.Status.DRAFT if renewal else BillingRecord.Status.CONFIRMED,
    )
    services.materialize_installments(record)
    evidence.billing_record = record
    evidence.save(update_fields=["billing_record"])
    return record


def pending_external_billing(member_id: int) -> BillingRecord | None:
    from apps.members.models import ExternalMembership

    evidence = ExternalMembership.objects.filter(
        member_id=member_id, replaced_at__isnull=True, billing_record__isnull=False,
    ).select_related("billing_record__plan").first()
    return evidence.billing_record if evidence is not None else None


def lock_external_billing_for_signature(member_id: int) -> list[BillingRecord]:
    """Lock the imported financial records before the signing agreement row."""
    return list(
        BillingRecord.objects.select_for_update(of=("self",))
        .filter(member_id=member_id, external_membership__replaced_at__isnull=True)
        .exclude(external_membership_id=None)
        .order_by("pk")
    )


def replace_external_agreement(agreement, records: list[BillingRecord]) -> None:
    """Accept frozen terms and apply the signature to the covered seasons."""
    from apps.members.models import ExternalMembership

    evidence_id = records[0].external_membership_id
    evidence = ExternalMembership.objects.select_for_update().filter(
        pk=evidence_id, member_id=agreement.member_id, replaced_at__isnull=True,
    ).first()
    if evidence is None or not evidence.owns(agreement.member):
        raise ValueError("external agreement unavailable")
    current = set(BillingRecord.objects.filter(
        member_id=agreement.member_id, external_membership_id=evidence_id,
    ).values_list("pk", flat=True))
    if current != {record.pk for record in records}:
        raise ValueError("external billing changed during signing")
    source = next((
        record for record in records
        if record.plan_id == agreement.billing_plan_id
        and record.first_billing_month == agreement.first_billing_month
    ), None)
    if source is None or any(record.agreement_id is not None for record in records) or not agreement.is_current:
        raise ValueError("replacement agreement must preserve imported billing terms")
    source_year = services._plan_season_start_year(source.plan)
    covered = [
        record.pk for record in records
        if services._plan_season_start_year(record.plan) >= source_year
    ]
    BillingRecord.objects.filter(pk__in=covered).update(
        agreement=agreement, updated_at=agreement.signed_at,
    )
    evidence.replaced_at = agreement.signed_at
    evidence.save(update_fields=["replaced_at"])
