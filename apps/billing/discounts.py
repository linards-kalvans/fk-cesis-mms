"""Plan individual reductions of local charges without rewriting a confirmed schedule."""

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
REVISION_SALT = "billing.local-discount-revision.v1"
STALE = "Priekšskatījums vairs nav derīgs. Pārbaudiet datus un sagatavojiet to vēlreiz."


class DiscountError(ValueError):
    """A staff-safe refusal."""


@dataclass(frozen=True)
class DiscountRow:
    record: BillingRecord
    month: str
    original_amount: Decimal
    amount: Decimal
    previous_discount_id: int | None = None

    @property
    def upfront_months(self) -> list[str]:
        if self.record.payment_mode == BillingRecord.PaymentMode.UPFRONT:
            return native_issuance.upfront_coverage(self.record)
        return []


@dataclass(frozen=True)
class Preview:
    rows: list[DiscountRow]
    token: str
    value: Decimal
    reason: str
    start: str
    end: str


@dataclass(frozen=True)
class RevisionPreview:
    discount: LocalDiscount
    token: str
    value: Decimal | None
    reason: str
    amount: Decimal
    upfront_months: list[str]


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
        payment_mode__in=BillingRecord.PaymentMode.values,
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
    if start > end:
        raise DiscountError("Perioda sākums nedrīkst būt pēc perioda beigām.")
    if start < timezone.localdate().strftime("%Y-%m") and any(
        record.payment_mode == BillingRecord.PaymentMode.INSTALLMENTS for record in records
    ):
        raise DiscountError(
            "Izvēlieties periodu, sākot ar pašreizējo vai vēlāku mēnesi."
        )

    rows = []
    for record in records:
        history = list(
            record.local_discounts.filter(month__range=(start, end))
            .order_by("pk")
            .values_list("month", "pk", "revoked_at")
        )
        if any(revoked_at is None for _, _, revoked_at in history):
            raise DiscountError("Izvēlētajā periodā jau ir individuāla atlaide.")
        try:
            months = native_issuance.eligible_discount_months(record)
        except native_issuance.IneligibleInstallment as exc:
            raise DiscountError(
                "Pārbaudiet izvēlēto dalībnieku maksājumu plānus."
            ) from exc
        previous_ids = {month: pk for month, pk, _ in history}
        count = len(rows)
        for month, original in months.items():
            if not start <= month <= end:
                continue
            amount = _reduced_amount(original, value)
            rows.append(DiscountRow(record, month, original, amount, previous_ids.get(month)))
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
                    r.record.payment_mode,
                    r.upfront_months,
                    r.record.agreement_id,
                    r.record.external_membership_id,
                    r.month,
                    str(r.original_amount),
                    str(r.amount),
                    r.previous_discount_id,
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
    reason = _validated_reason(reason)
    if kind != LocalDiscount.Kind.PERCENT:
        raise DiscountError("Norādiet atlaidi no 0,01% līdz 100%.")
    _validate_percentage(value)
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
            payment_mode=row.record.payment_mode,
            original_amount=row.original_amount,
            amount=row.amount,
            series=native_issuance.configured_series(),
            actor=actor,
            kind=data["kind"],
            value=value,
            reason=data["reason"],
        )
        _record_audit(
            action=AuditEvent.Action.LOCAL_DISCOUNT_APPLIED,
            discount=discount, actor=actor, request=request,
        )


def _validated_reason(reason: str) -> str:
    reason = reason.strip()
    if not reason or len(reason) > 240 or "\x00" in reason:
        raise DiscountError("Norādiet pamatojumu līdz 240 rakstzīmēm.")
    return reason


def _validate_percentage(value: Decimal) -> None:
    try:
        DecimalValidator(8, 2)(value)
    except ValidationError as exc:
        raise DiscountError("Norādiet procentus ar ne vairāk kā divām zīmēm aiz komata.") from exc
    if not 0 < value <= 100:
        raise DiscountError("Norādiet atlaidi no 0,01% līdz 100%.")


def _reduced_amount(original: Decimal, value: Decimal) -> Decimal:
    reduction = (original * value / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if reduction == 0:
        raise DiscountError("Pēc noapaļošanas atlaide ir mazāka par vienu centu.")
    return original - reduction


def _record_audit(*, action, discount, actor, request, previous_id=None):
    metadata = {"billing_record_id": discount.billing_record_id, "month": discount.month}
    if previous_id is not None:
        metadata["previous_discount_id"] = previous_id
    if record_audit_event(action=action, actor=actor, target=discount, request=request, metadata=metadata) is None:
        raise DiscountError("Neizdevās reģistrēt darbību. Atlaides nav saglabātas.")


def _require_revisable(discount: LocalDiscount, record: BillingRecord) -> None:
    message = "Šo atlaidi vairs nevar mainīt vai atsaukt."
    if (
        discount.revoked_at is not None
        or not native_issuance.series_allowed(discount.series)
        or discount.payment_mode != record.payment_mode
    ):
        raise DiscountError(message)
    try:
        eligibility = native_issuance.InstallmentEligibility(record, timezone.localdate())
        amount = eligibility.eligible_amount(discount.month)
    except (native_issuance.IneligibleInstallment, native_issuance.InvalidMonth) as exc:
        raise DiscountError(message) from exc
    if amount != discount.amount:
        raise DiscountError(message)


def revision_target(*, actor, discount_id: int) -> LocalDiscount:
    _require_access(actor)
    discount: LocalDiscount | None = (
        LocalDiscount.objects.filter(pk=discount_id, series__in=native_issuance.local_series_scope())
        .select_related("billing_record__member", "billing_record__plan")
        .first()
    )
    if discount is None:
        raise DiscountError("Atlaide nav pieejama.")
    _require_revisable(discount, discount.billing_record)
    return discount


def _revision_row(discount: LocalDiscount, record: BillingRecord, value: Decimal | None) -> DiscountRow:
    original = discount.original_amount
    if value is not None:
        _validate_percentage(value)
        if discount.kind == LocalDiscount.Kind.PERCENT and discount.value == value:
            raise DiscountError("Norādiet citu atlaides procentu.")
    amount = original if value is None else _reduced_amount(original, value)
    return DiscountRow(record, discount.month, discount.amount, amount, discount.pk)


def preview_revision(*, actor, discount_id: int, value: Decimal | None, reason: str) -> RevisionPreview:
    reason = _validated_reason(reason)
    discount = revision_target(actor=actor, discount_id=discount_id)
    row = _revision_row(discount, discount.billing_record, value)
    token = signing.dumps(
        {
            "actor": actor.pk,
            "record_id": row.record.pk,
            "discount_id": discount.pk,
            "value": None if value is None else str(value),
            "reason": reason,
            "state": _fingerprint([row]),
        },
        salt=REVISION_SALT,
    )
    return RevisionPreview(discount, token, value, reason, row.amount, row.upfront_months)


@transaction.atomic
def confirm_revision(*, actor, token: str, request=None) -> None:
    _require_access(actor)
    try:
        data = signing.loads(token, salt=REVISION_SALT, max_age=native_issuance.PREVIEW_MAX_AGE_SECONDS)
    except signing.BadSignature as exc:
        raise DiscountError(STALE) from exc
    if data["actor"] != actor.pk:
        raise DiscountError(STALE)
    try:
        record = native_issuance.lock_issuance_records([data["record_id"]])[data["record_id"]]
        discount = record.local_discounts.get(pk=data["discount_id"])
    except (BillingRecord.DoesNotExist, LocalDiscount.DoesNotExist, native_issuance.StalePreview) as exc:
        raise DiscountError(STALE) from exc
    _require_revisable(discount, record)
    value = None if data["value"] is None else Decimal(data["value"])
    row = _revision_row(discount, record, value)
    if _fingerprint([row]) != data["state"]:
        raise DiscountError(STALE)
    _require_access(actor)
    discount.revoked_at = timezone.now()
    discount.revoked_by = actor
    discount.revocation_reason = data["reason"]
    discount.save(update_fields=["revoked_at", "revoked_by", "revocation_reason"])
    if value is None:
        _record_audit(
            action=AuditEvent.Action.LOCAL_DISCOUNT_REVOKED,
            discount=discount, actor=actor, request=request,
        )
    else:
        replacement = LocalDiscount.objects.create(
            billing_record=record,
            month=discount.month,
            payment_mode=discount.payment_mode,
            original_amount=discount.original_amount,
            amount=row.amount,
            series=discount.series,
            actor=actor,
            kind=LocalDiscount.Kind.PERCENT,
            value=value,
            reason=data["reason"],
            replaces=discount,
        )
        _record_audit(
            action=AuditEvent.Action.LOCAL_DISCOUNT_CHANGED,
            discount=replacement, actor=actor, request=request, previous_id=discount.pk,
        )
