"""Plan local monthly reductions without rewriting a confirmed schedule."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.validators import DecimalValidator
from django.db import transaction
from django.utils import timezone

from apps.billing import controls, native_issuance
from apps.billing.models import BillingRecord, LocalDiscount
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent
from apps.members.models import Member

SALT = "billing.local-discounts.v1"
STALE = "Priekšskatījums vairs nav derīgs. Pārbaudiet datus un sagatavojiet to vēlreiz."


class DiscountError(ValueError):
    """A staff-safe refusal."""


@dataclass(frozen=True)
class DiscountRow:
    record: BillingRecord
    month: str
    original_amount: Decimal
    amount: Decimal


@dataclass(frozen=True)
class Preview:
    rows: list[DiscountRow]
    token: str
    value: Decimal
    reason: str
    start: str
    end: str


def can_manage(user) -> bool:
    return bool(
        settings.LOCAL_BILLING_ENABLED
        and native_issuance.configured_series()
        and user.is_authenticated
        and user.is_active
        and user.is_staff
        and user.has_perm("billing.change_billingrecord")
    )


def selectable_records():
    return BillingRecord.objects.filter(
        status=BillingRecord.Status.CONFIRMED,
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        plan__currency="EUR",
        member__status=Member.Status.ACTIVE,
        member__discontinued_at__isnull=True,
        member__discontinued_effective_date__isnull=True,
    )


def _require_access(actor):
    if not can_manage(actor):
        raise DiscountError("Atlaides nav pieejamas.")
    if reason := controls.safety_blocked_reason():
        raise DiscountError(controls.staff_message(reason))


def _calculate(records, start, end, value):
    try:
        native_issuance.parse_month(start)
        native_issuance.parse_month(end)
    except native_issuance.InvalidMonth as exc:
        raise DiscountError("Norādiet derīgus mēnešus.") from exc
    if start < timezone.localdate().strftime("%Y-%m") or start > end:
        raise DiscountError(
            "Izvēlieties periodu, sākot ar pašreizējo vai vēlāku mēnesi."
        )

    rows = []
    for record in records:
        if record.local_discounts.filter(month__range=(start, end)).exists():
            raise DiscountError("Izvēlētajā periodā jau ir individuāla atlaide.")
        try:
            months = native_issuance.eligible_discount_months(record)
        except native_issuance.IneligibleInstallment as exc:
            raise DiscountError(
                "Pārbaudiet izvēlēto dalībnieku maksājumu plānus."
            ) from exc
        count = len(rows)
        for month, original in months.items():
            if not start <= month <= end:
                continue
            reduction = (original * value / 100).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if reduction == 0:
                raise DiscountError(
                    "Pēc noapaļošanas atlaide ir mazāka par vienu centu."
                )
            rows.append(DiscountRow(record, month, original, original - reduction))
        if len(rows) == count:
            raise DiscountError(
                f"{record.member.full_name} — izvēlētajā periodā nav piemērotu maksājumu."
            )
    return rows


def _fingerprint(rows):
    return native_issuance.state_fingerprint(
        {
            "series": native_issuance.configured_series(),
            "rows": [
                (
                    r.record.pk,
                    r.record.member_id,
                    r.record.member.full_name,
                    r.record.plan_id,
                    r.record.plan.name,
                    r.record.season,
                    r.record.agreement_id,
                    r.record.external_membership_id,
                    r.month,
                    str(r.original_amount),
                    str(r.amount),
                )
                for r in rows
            ],
        }
    )


def preview(
    *,
    actor,
    record_ids: list[int],
    start: str,
    end: str,
    kind: str,
    value: Decimal,
    reason: str,
) -> Preview:
    _require_access(actor)
    reason = reason.strip()
    if not reason or len(reason) > 240 or "\x00" in reason:
        raise DiscountError("Norādiet pamatojumu līdz 240 rakstzīmēm.")
    try:
        DecimalValidator(8, 2)(value)
    except ValidationError as exc:
        raise DiscountError(
            "Norādiet procentus ar ne vairāk kā divām zīmēm aiz komata."
        ) from exc
    if kind != LocalDiscount.Kind.PERCENT or not 0 < value <= 100:
        raise DiscountError("Norādiet atlaidi no 0,01% līdz 100%.")
    records = list(
        selectable_records()
        .filter(pk__in=record_ids)
        .select_related("member", "plan")
        .order_by("pk")
    )
    if not records or len(records) != len(record_ids):
        raise DiscountError("Pārbaudiet izvēlētos maksājumu plānus.")
    rows = _calculate(records, start, end, value)
    token = signing.dumps(
        {
            "actor": actor.pk,
            "ids": [r.pk for r in records],
            "start": start,
            "end": end,
            "kind": kind,
            "value": str(value),
            "reason": reason,
            "state": _fingerprint(rows),
        },
        salt=SALT,
    )
    return Preview(rows, token, value, reason, start, end)


@transaction.atomic
def confirm(*, actor, token: str, request=None) -> None:
    _require_access(actor)
    try:
        data = signing.loads(
            token, salt=SALT, max_age=native_issuance.PREVIEW_MAX_AGE_SECONDS
        )
    except signing.BadSignature as exc:
        raise DiscountError(STALE) from exc
    if data["actor"] != actor.pk or data["kind"] != LocalDiscount.Kind.PERCENT:
        raise DiscountError(STALE)
    try:
        locked = native_issuance.lock_issuance_records(data["ids"])
    except (BillingRecord.DoesNotExist, native_issuance.StalePreview) as exc:
        raise DiscountError(STALE) from exc
    value = Decimal(data["value"])
    rows = _calculate(
        [locked[pk] for pk in data["ids"]],
        data["start"],
        data["end"],
        value,
    )
    if _fingerprint(rows) != data["state"]:
        raise DiscountError(STALE)
    _require_access(actor)
    for row in rows:
        discount = LocalDiscount.objects.create(
            billing_record=row.record,
            month=row.month,
            original_amount=row.original_amount,
            amount=row.amount,
            series=native_issuance.configured_series(),
            actor=actor,
            kind=data["kind"],
            value=value,
            reason=data["reason"],
        )
        if (
            record_audit_event(
                action=str(AuditEvent.Action.LOCAL_DISCOUNT_APPLIED),
                actor=actor,
                target=discount,
                request=request,
                metadata={"billing_record_id": row.record.pk, "month": row.month},
            )
            is None
        ):
            raise DiscountError("Neizdevās reģistrēt darbību. Atlaides nav saglabātas.")
