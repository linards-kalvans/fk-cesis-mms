"""Local and synthetic TEST native invoice corrections (W2 D4).

One shared lock order and one outstanding calculation are used by D4 and the
D5 ledger boundary:

1. affected billing records in ascending primary key;
2. issued native documents in ascending primary key;
3. payment receipt rows in ascending primary key (D5; none in D4);
4. associated correction/allocation rows in ascending primary key after their
   parent locks.

D3 delivery reservation and D4 void both acquire the billing-record lock and
then the document lock, and each rechecks the other under lock.

Nothing here calls a provider, mail, the queue or a payment service. The
synthetic payment-state evidence boundary is TEST-only, process-allowlisted and
default-closed. A missing or unverified payment state never equals zero.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from django.conf import settings
from django.core import signing
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.billing import native_issuance
from apps.billing.models import (
    BillingInvoice,
    BillingRecord,
    NativeInvoiceCorrection,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
    NativeInvoicePaymentEvidence,
    NativeInvoiceTerminationEvidence,
    NativePaymentAllocation,
    NativeReceiptClassification,
)
from apps.billing.native_balances import riga_today
from apps.billing.test_contract import EVIDENCE_UNKNOWN, EVIDENCE_VERIFIED_ZERO
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent

CORRECTION_PERMISSION = "billing.correct_native_invoice"

DOCUMENT_PREVIEW_SALT = "billing.native-correction.document-preview"
TERMINATION_PREVIEW_SALT = "billing.native-correction.termination-preview"
PREVIEW_MAX_AGE_SECONDS = 24 * 60 * 60
MAX_AMOUNT_RAW_LENGTH = 32
MAX_REASON_LENGTH = 2000

KIND_LABELS = {
    "credit": "Kredīts",
    "void": "Anulēšana",
    "cancel": "Atcelšana",
}

_CENTS = Decimal("0.01")
_AMOUNT_PATTERN = re.compile(r"^[0-9]+(\.[0-9]{1,2})?$")
_ID_PATTERN = re.compile(r"^[0-9]{1,19}$")
MAX_ID = 2**63 - 1
MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class CorrectionRejected(Exception):
    """A controlled refusal raised before any durable correction effect."""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class DocumentCorrectionPreview:
    document: NativeInvoiceDocument
    record: BillingRecord
    kind: str
    amount: Decimal
    amount_text: str
    amount_display: str
    reason: str
    token: str
    outstanding_text: str
    evidence_state: str
    kind_label: str = ""
    currency: str = "EUR"
    integer_text: str = ""
    current_balance_text: str = ""
    current_balance_display: str = ""
    resulting_balance_text: str = ""
    resulting_balance_display: str = ""
    result_label: str = ""


@dataclass(frozen=True)
class TerminationItem:
    month: str
    kind: str  # "credit" (issued document) or "cancel" (unissued obligation)
    amount: Decimal
    currency: str = "EUR"
    installment_id: int | None = None
    document_id: int | None = None
    document_number: str = ""
    description: str = ""
    current_balance_text: str = ""
    current_balance_display: str = ""
    resulting_balance_text: str = ""
    resulting_balance_display: str = ""

    @property
    def amount_text(self) -> str:
        return _money_text(self.amount)

    @property
    def amount_display(self) -> str:
        return native_issuance.format_money(self.amount, self.currency)

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)

    @property
    def expected_result(self) -> str:
        if self.kind == "credit":
            return "Pilns kredīts izsniegtajam rēķinam (0,00 € atlikums)"
        return "Neizsniegtā iemaksa tiek atcelta"


@dataclass(frozen=True)
class TerminationCorrectionPreview:
    record: BillingRecord
    actor: Any
    reason: str
    items: tuple[TerminationItem, ...]
    token: str


@dataclass(frozen=True)
class CorrectionResult:
    corrections: tuple[NativeInvoiceCorrection, ...]


# ---------------------------------------------------------------------------
# Configuration, permission and TEST-only evidence boundary
# ---------------------------------------------------------------------------


def corrections_enabled() -> bool:
    if settings.LOCAL_BILLING_ENABLED:
        return bool(native_issuance.configured_series())
    return bool(settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED)


def _staff_capability(user: Any, permission: str) -> bool:
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "is_staff", False)
        and user.has_perm(permission)
    )


def user_can_correct(user: Any) -> bool:
    permission = "billing.correct_local_invoice" if settings.LOCAL_BILLING_ENABLED else CORRECTION_PERMISSION
    return _staff_capability(user, permission)


def is_test_document(document: Any) -> bool:
    series = str(getattr(document, "series", "") or "").strip()
    return bool(native_issuance.SERIES_PATTERN.match(series)) and series.startswith("TEST-")


def is_correction_document(document: NativeInvoiceDocument) -> bool:
    return native_issuance.series_allowed(document.series)


def _local_series() -> str:
    return native_issuance.configured_series() if settings.LOCAL_BILLING_ENABLED else ""


def is_correction_record(record: BillingRecord, *, upfront: bool = False) -> bool:
    """Never use synthetic evidence, foreign invoices or provider mirrors locally."""
    if not settings.LOCAL_BILLING_ENABLED:
        return True
    scope = native_issuance.local_series_scope()
    return bool(
        scope
        and record.status == BillingRecord.Status.CONFIRMED
        and record.payment_mode == (BillingRecord.PaymentMode.UPFRONT if upfront else BillingRecord.PaymentMode.INSTALLMENTS)
        and record.plan.currency == "EUR"
        and not native_issuance.has_record_history(record)
        and not record.native_invoices.exclude(series__in=scope).exists()
        and not record.native_corrections.exclude(local_series__in=scope).exists()
        and not record.termination_evidence.exists()
        and not any(native_issuance.has_invoice_history(row) for row in record.invoices.all())
    )


def _require_local_unpaid_check(confirmed: object) -> None:
    if settings.LOCAL_BILLING_ENABLED and confirmed is not True:
        raise CorrectionRejected("unverified_payment_evidence", 409)


def _require_operations_open() -> None:
    from apps.billing.controls import blocked_reason

    if reason := blocked_reason():
        raise CorrectionRejected(reason, 409)


def _require_correction_actor(actor: Any) -> None:
    if not corrections_enabled():
        raise CorrectionRejected("corrections_disabled", 403)
    if not user_can_correct(actor):
        raise CorrectionRejected("correction_forbidden", 403)


def _fixture_entries(document: Any) -> dict[str, str]:
    allowlist = getattr(settings, "NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES", {}) or {}
    if not isinstance(allowlist, dict):
        return {}
    entries = allowlist.get(str(getattr(document, "pk", "")))
    if not isinstance(entries, dict):
        return {}
    if getattr(settings, "W2_TEST_CONFIG_FILE", ""):
        from .w2_history import synthetic_fixture_document

        if not synthetic_fixture_document(document):
            return {}
    return {
        str(key): value
        for key, value in entries.items()
        if isinstance(key, str) and isinstance(value, str)
    }


def _require_allowlisted(document: Any, source_id: object, expected_state: str) -> str:
    if not isinstance(source_id, str) or not source_id.strip() or source_id != source_id.strip():
        raise ValueError("source_id_not_allowlisted")
    entries = _fixture_entries(document)
    state = entries.get(source_id)
    if state is None or state != expected_state:
        raise ValueError("source_id_not_allowlisted")
    return state


def _lock_record_and_document(document_pk: int) -> tuple[BillingRecord, NativeInvoiceDocument]:
    """Acquire the shared lock order for one document: record then document."""
    pointer = (
        NativeInvoiceDocument.objects.only("pk", "billing_record_id")
        .filter(pk=document_pk)
        .first()
    )
    if pointer is None:
        raise NativeInvoiceDocument.DoesNotExist("native invoice document")
    record = (
        BillingRecord.objects.select_for_update(of=("self",))
        .select_related("plan", "member__guardian", "agreement")
        .get(pk=pointer.billing_record_id)
    )
    document = (
        NativeInvoiceDocument.objects.select_for_update(of=("self",))
        .select_related(
            "billing_record__member__guardian__parent_account",
            "billing_record__plan",
        )
        .get(pk=document_pk)
    )
    return record, document


def _require_evidence_boundary(actor: Any) -> None:
    if settings.LOCAL_BILLING_ENABLED or not corrections_enabled():
        raise PermissionError("corrections_disabled")
    if not user_can_correct(actor):
        raise PermissionError("correction_forbidden")


def record_synthetic_zero_evidence(*, document, actor, source_id):
    """Create the only positive synthetic evidence of a verified zero state.

    The document/state/source binding must already be present in the
    process-owned allowlist and the TEST gate must be open.
    """
    _require_evidence_boundary(actor)
    if not is_test_document(document):
        raise ValueError("test_document_required")
    _require_allowlisted(document, source_id, EVIDENCE_VERIFIED_ZERO)
    with transaction.atomic():
        _record, locked = _lock_record_and_document(document.pk)
        _require_allowlisted(locked, source_id, EVIDENCE_VERIFIED_ZERO)
        _require_operations_open()
        evidence, _created = NativeInvoicePaymentEvidence.objects.get_or_create(
            document=locked,
            source_id=source_id,
            state=EVIDENCE_VERIFIED_ZERO,
            defaults={"actor": actor if getattr(actor, "pk", None) else None},
        )
        return evidence


def record_synthetic_payment_evidence(
    *, document, actor, source_id, state: str
):
    """Record synthetic contradictory/unknown payment-state evidence.

    It is never a positive zero assertion and can only block corrections.
    """
    _require_evidence_boundary(actor)
    if not is_test_document(document):
        raise ValueError("test_document_required")
    if state != EVIDENCE_UNKNOWN:
        raise ValueError("invalid_evidence_state")
    _require_allowlisted(document, source_id, state)
    with transaction.atomic():
        _record, locked = _lock_record_and_document(document.pk)
        _require_allowlisted(locked, source_id, state)
        _require_operations_open()
        evidence, _created = NativeInvoicePaymentEvidence.objects.get_or_create(
            document=locked,
            source_id=source_id,
            state=state,
            defaults={"actor": actor if getattr(actor, "pk", None) else None},
        )
        return evidence


def _termination_fixture_source(record: Any) -> str | None:
    mapping = getattr(settings, "NATIVE_INVOICE_TEST_TERMINATION_FIXTURES", {}) or {}
    if not isinstance(mapping, dict):
        return None
    source = mapping.get(str(getattr(record, "pk", "")))
    if not isinstance(source, str) or not source.strip() or source != source.strip():
        return None
    if getattr(settings, "W2_TEST_CONFIG_FILE", ""):
        from .w2_history import synthetic_fixture_record

        if not synthetic_fixture_record(record):
            return None
    return source


def record_synthetic_termination_evidence(*, record, actor, source_id):
    """Create durable, record-bound synthetic termination evidence (TEST only).

    No HTTP endpoint exists. Requires the correction gate, a valid configured
    TEST series, the dedicated correction capability, a confirmed local record
    and an exact process-owned allowlist match. Runs under the billing-record
    lock and preserves the record, actor and source ID.
    """
    _require_evidence_boundary(actor)
    if not native_issuance.configured_series():
        raise ValueError("valid_test_series_required")
    if not isinstance(source_id, str) or not source_id.strip() or source_id != source_id.strip():
        raise ValueError("termination_source_not_allowlisted")
    if str(getattr(record, "status", "")) != str(BillingRecord.Status.CONFIRMED):
        raise ValueError("record_not_confirmed")
    if _record_provider_conflict(record):
        raise ValueError("record_provider_state_conflict")
    if _termination_fixture_source(record) != source_id:
        raise ValueError("termination_source_not_allowlisted")
    with transaction.atomic():
        locked = (
            BillingRecord.objects.select_for_update(of=("self",))
            .select_related("plan", "member__guardian", "agreement")
            .get(pk=record.pk)
        )
        if str(locked.status) != str(BillingRecord.Status.CONFIRMED):
            raise CorrectionRejected("record_not_confirmed", 409)
        if _record_provider_conflict(locked):
            raise CorrectionRejected("record_provider_state_conflict", 409)
        if _termination_fixture_source(locked) != source_id:
            raise CorrectionRejected("termination_source_not_allowlisted", 409)
        conflicting = (
            NativeInvoiceTerminationEvidence.objects.filter(record_id=locked.pk)
            .exclude(source_id=source_id)
            .exists()
        )
        if conflicting:
            raise CorrectionRejected("termination_evidence_conflict", 409)
        _require_operations_open()
        evidence, _created = NativeInvoiceTerminationEvidence.objects.get_or_create(
            record=locked,
            source_id=source_id,
            defaults={"actor": actor if getattr(actor, "pk", None) else None},
        )
        return evidence


def _termination_evidence_state(record: Any) -> tuple[str, str, list[NativeInvoiceTerminationEvidence]]:
    rows = list(
        NativeInvoiceTerminationEvidence.objects.filter(
            record_id=record.pk
        ).order_by("pk")
    )
    if settings.LOCAL_BILLING_ENABLED:
        from apps.agreements.models import AgreementLifecycleEvent

        events = list(AgreementLifecycleEvent.objects.filter(
            agreement_id=record.agreement_id,
            event_type=AgreementLifecycleEvent.EventType.DISCONTINUED,
        ).values_list("pk", "effective_date")[:2])
        if rows or len(events) > 1:
            return ("conflicting", "", rows)
        if not events or not record.member.discontinued_at:
            return ("missing", "", rows)
        event_id, effective_date = events[0]
        if not effective_date or effective_date != record.member.discontinued_effective_date:
            return ("conflicting", "", rows)
        return ("verified", f"agreement-event:{event_id}", rows)
    source = _termination_fixture_source(record)
    if source is None:
        return ("revoked" if rows else "missing", "", rows)
    if not rows:
        return ("missing", source, rows)
    if any(row.source_id != source for row in rows):
        return ("conflicting", source, rows)
    return ("verified", source, rows)


def _require_termination_evidence(record: Any) -> str:
    if not native_issuance.configured_series():
        raise CorrectionRejected("valid_test_series_required", 409)
    if str(getattr(record, "status", "")) != str(BillingRecord.Status.CONFIRMED):
        raise CorrectionRejected("record_not_confirmed", 409)
    conflict = _record_provider_conflict(record)
    if conflict or not is_correction_record(record):
        raise CorrectionRejected("conflicting_provider_state", 409)
    state, source, _rows = _termination_evidence_state(record)
    if state != "verified":
        code = {
            "missing": "termination_evidence_missing",
            "revoked": "termination_evidence_revoked",
            "conflicting": "termination_evidence_conflicting",
        }.get(state, "termination_evidence_missing")
        raise CorrectionRejected(code, 409)
    return source


def _evidence_rows(document: Any) -> list[NativeInvoicePaymentEvidence]:
    return list(
        NativeInvoicePaymentEvidence.objects.filter(document_id=document.pk).order_by("pk")
    )


def evidence_state(document: Any) -> str:
    """Classify payment evidence conservatively: missing/conflicting/stale/verified."""
    if settings.LOCAL_BILLING_ENABLED and not is_correction_record(document.billing_record, upfront=bool(document.upfront_months)):
        return "conflicting"
    return _classify_evidence(document, _evidence_rows(document))


def _classify_evidence(document, rows: list[NativeInvoicePaymentEvidence]) -> str:
    if settings.LOCAL_BILLING_ENABLED:
        # Only the local ledger may establish the balance. Explicit staff
        # attestation is also mandatory before signing any issued correction.
        if rows or not is_correction_document(document):
            return "conflicting"
        return "verified"
    if not rows:
        return "missing"
    entries = _fixture_entries(document)
    for row in rows:
        if row.state != EVIDENCE_VERIFIED_ZERO:
            return "conflicting"
        if entries.get(row.source_id) != EVIDENCE_VERIFIED_ZERO:
            return "stale"
    return "verified"


def _require_verified_zero_evidence(document: Any) -> None:
    state = evidence_state(document)
    if state != "verified":
        raise CorrectionRejected(
            {
                "missing": "unverified_payment_evidence",
                "conflicting": "conflicting_payment_evidence",
                "stale": "stale_payment_evidence",
            }.get(state, "unverified_payment_evidence"),
            409,
        )


# ---------------------------------------------------------------------------
# One outstanding calculation and the D5 allocation hook
# ---------------------------------------------------------------------------


def _money(value: Any) -> Decimal:
    try:
        raw = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raw = Decimal(str(value))
    return raw.quantize(_CENTS)


def _money_text(value: Any) -> str:
    return f"{_money(value):.2f}"


def net_valid_allocations(document: Any) -> Decimal:
    """Net durable D5 allocations for one document, under the caller's locks.

    An allocation contributes while it has no linked reversal; reversing one
    releases the funds without deleting or mutating the original allocation.
    """
    total = NativePaymentAllocation.objects.filter(
        document_id=document.pk, reversal__isnull=True
    ).aggregate(total=models.Sum("amount"))["total"]
    if total is None:
        return Decimal("0.00")
    return _money(total)


def effective_signed_opening_adjustments(document: Any) -> Decimal:
    """D5 opening-adjustment hook. D4 has no opening adjustments."""
    return Decimal("0.00")


def _allocations_for(document: Any) -> Decimal:
    try:
        value = net_valid_allocations(document)
    except CorrectionRejected:
        raise
    except Exception:
        raise CorrectionRejected("allocation_state_invalid", 409) from None
    if value is None or isinstance(value, bool):
        raise CorrectionRejected("allocation_state_invalid", 409)
    if isinstance(value, Decimal):
        raw = value
    else:
        try:
            raw = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            raise CorrectionRejected("allocation_state_invalid", 409) from None
    if not raw.is_finite():
        raise CorrectionRejected("allocation_state_invalid", 409)
    result = _money(raw)
    if result < Decimal("0.00"):
        raise CorrectionRejected("allocation_state_invalid", 409)
    return result


def _outstanding_breakdown(
    document: Any, *, allocations: Decimal | None = None
) -> dict[str, Any]:
    if allocations is None:
        allocations = _allocations_for(document)
    voided = NativeInvoiceCorrection.objects.filter(
        document_id=document.pk, kind=NativeInvoiceCorrection.Kind.VOID
    ).exists()
    credits = sum(
        (
            _money(amount)
            for amount in NativeInvoiceCorrection.objects.filter(
                document_id=document.pk,
                kind=NativeInvoiceCorrection.Kind.CREDIT,
            ).values_list("amount", flat=True)
        ),
        Decimal("0.00"),
    )
    opening = _money(effective_signed_opening_adjustments(document))
    if voided:
        outstanding = Decimal("0.00")
    else:
        outstanding = _money(
            _money(document.amount) + opening - allocations - _money(credits)
        )
    return {
        "allocations": allocations,
        "opening": opening,
        "credits": _money(credits),
        "voided": voided,
        "outstanding": outstanding,
    }


def outstanding(document: Any) -> Decimal:
    """Original amount + opening adjustments - allocations - credits.

    A voided receivable contributes zero. The same calculation is used under
    lock for preview revalidation, confirmation and the future D5 ledger.
    """
    value = _outstanding_breakdown(document)["outstanding"]
    return value if isinstance(value, Decimal) else _money(value)


# ---------------------------------------------------------------------------
# Redacted audit (transaction failure injection point)
# ---------------------------------------------------------------------------


def append_correction_audit(
    correction: NativeInvoiceCorrection, *, actor=None, request=None
):
    """Append the one linked, redacted audit event for a committed correction.

    Deliberately never includes the free-text reason, party names, personal
    identifiers, document bytes or PDF content. Tests replace this function to
    inject a pre-commit transaction failure.
    """
    event = record_audit_event(
        action=str(AuditEvent.Action.NATIVE_INVOICE_CORRECTION),
        actor=actor if getattr(actor, "pk", None) else None,
        request=request,
        target=correction,
        target_type="native_invoice_correction",
        target_id=str(correction.pk),
        target_repr=(
            f"{correction.kind} {correction.covered_month} "
            f"{_money_text(correction.amount)}"
        ),
        metadata={
            "kind": correction.kind,
            "covered_month": correction.covered_month,
            "amount": _money_text(correction.amount),
            "billing_record_id": correction.billing_record_id,
            "document_id": correction.document_id,
            "installment_id": correction.installment_id,
            **({
                "local_series": correction.local_series,
                "unpaid_confirmed": correction.document_id is not None,
            } if correction.local_series else {}),
        },
    )
    if event is None:
        raise CorrectionRejected("correction_audit_unavailable", 409)
    return event


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _normalize_reason(reason: Any) -> str:
    if not isinstance(reason, str) or len(reason) > MAX_REASON_LENGTH:
        raise CorrectionRejected("reason_required", 400)
    if any(ord(char) < 32 and char not in "\n\r\t" for char in reason):
        raise CorrectionRejected("reason_invalid", 400)
    text = reason.strip()
    if not text:
        raise CorrectionRejected("reason_required", 400)
    if len(text) > MAX_REASON_LENGTH:
        raise CorrectionRejected("reason_required", 400)
    return text


def _parse_amount(amount: Any) -> Decimal:
    if isinstance(amount, Decimal):
        text = format(amount, "f")
    elif isinstance(amount, str):
        text = amount.strip()
    else:
        text = ""
    if not text or len(text) > MAX_AMOUNT_RAW_LENGTH:
        raise CorrectionRejected("amount_invalid", 422)
    if not _AMOUNT_PATTERN.match(text) or len(text) > 12:
        raise CorrectionRejected("amount_invalid", 422)
    try:
        raw = Decimal(text)
    except (InvalidOperation, ValueError):
        raise CorrectionRejected("amount_invalid", 422) from None
    if not raw.is_finite():
        raise CorrectionRejected("amount_invalid", 422)
    value = _money(raw)
    if value <= Decimal("0.00") or value > Decimal("999999.99"):
        raise CorrectionRejected("amount_invalid", 422)
    if value != raw:
        raise CorrectionRejected("amount_invalid", 422)
    return value


def _dt_text(value: Any) -> str | None:
    if not value:
        return None
    try:
        return str(value.astimezone(dt_timezone.utc).isoformat())
    except (AttributeError, ValueError):
        return str(value)


def _fingerprint(state: dict[str, Any]) -> str:
    canonical = json.dumps(
        state, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _record_fields(record: BillingRecord) -> dict[str, Any]:
    return {
        "id": record.pk,
        "status": record.status,
        "payment_mode": record.payment_mode,
        "base_amount": _money_text(record.base_amount),
        "discount_amount": _money_text(record.discount_amount),
        "final_amount": _money_text(record.final_amount),
        "first_billing_month": record.first_billing_month,
        "scheduled_installment_count": record.scheduled_installment_count,
        "season": record.season,
        "member_id": record.member_id,
        "agreement_id": record.agreement_id,
    }


def _plan_fields(record: BillingRecord) -> dict[str, Any]:
    plan = record.plan
    return {
        "id": plan.pk,
        "name": plan.name,
        "season": plan.season,
        "currency": plan.currency,
        "annual_amount": _money_text(plan.annual_amount),
        "installment_count": plan.installment_count,
        "first_installment_month": plan.first_installment_month,
        "payment_due_day": plan.payment_due_day,
        "skip_months": plan.skip_months,
        "is_active": plan.is_active,
    }


def _record_provider_conflict(record: Any) -> str:
    """A legacy/provider mirror cannot prove zero and conflicts with D4."""
    payment_status = str(getattr(record, "payment_status", "") or "")
    if payment_status in ("paid", "partial"):
        return "record_provider_paid_or_partial"
    if getattr(record, "external_status", ""):
        return "record_legacy_provider_state"
    if getattr(record, "external_error_code", ""):
        return "record_legacy_provider_error"
    if getattr(record, "payment_error_code", ""):
        return "record_provider_payment_error"
    return ""


def _invoice_payment_conflict(invoice: Any) -> str:
    """Any paid/partial/positive-payment mirror evidence is unsafe for D4."""
    payment_status = str(getattr(invoice, "payment_status", "") or "")
    if payment_status in ("paid", "partial"):
        return "installment_paid_or_partial"
    try:
        paid_to_date = Decimal(getattr(invoice, "paid_to_date", None) or "0.00")
    except (InvalidOperation, ValueError, TypeError):
        return "installment_payment_state_invalid"
    if paid_to_date > Decimal("0.00"):
        return "installment_positive_paid_to_date"
    balance = getattr(invoice, "balance", None)
    amount = getattr(invoice, "amount", None)
    if balance is not None:
        try:
            balance_value = Decimal(balance)
            amount_value = Decimal(amount) if amount is not None else None
        except (InvalidOperation, ValueError, TypeError):
            return "installment_balance_invalid"
        if amount_value is None or balance_value != amount_value:
            return "installment_balance_indicates_payment"
    if getattr(invoice, "last_payment_date", None) is not None:
        return "installment_payment_date_present"
    if payment_status and payment_status != "unpaid":
        return "installment_payment_state_conflict"
    return ""


def _document_linked_installments(document: Any) -> list[BillingInvoice]:
    rows: list[BillingInvoice] = []
    try:
        invoices = document.billing_record.invoices.all()
    except Exception:
        invoices = BillingInvoice.objects.filter(
            billing_record_id=document.billing_record_id
        )
    for invoice in invoices:
        if invoice_month(invoice) == document.covered_month:
            rows.append(invoice)
    return rows


def _document_provider_conflict(
    record: Any, document: Any, *, check_record: bool = True
) -> str:
    if check_record:
        conflict = _record_provider_conflict(record)
        if conflict:
            return conflict
    for invoice in _document_linked_installments(document):
        if (
            getattr(invoice, "external_invoice_id", "")
            or getattr(invoice, "external_status", "")
            or getattr(invoice, "sent_at", None) is not None
        ):
            return "installment_legacy_provider_state"
        conflict = _invoice_payment_conflict(invoice)
        if conflict:
            return conflict
    return ""


def presented_balance(document: Any) -> tuple[Decimal, Decimal]:
    """Return recognized outstanding and reservations against that balance."""
    totals = NativePaymentAllocation.objects.filter(
        document_id=document.pk, reversal__isnull=True
    ).aggregate(
        total=models.Sum("amount"),
        reserved=models.Sum("amount", filter=Q(receipt__value_date__gt=riga_today())),
    )
    allocations = _money(totals["total"] or Decimal("0.00"))
    reserved = _money(totals["reserved"] or Decimal("0.00"))
    if not Decimal("0.00") <= reserved <= allocations:
        raise CorrectionRejected("allocation_state_invalid", 409)
    breakdown = _outstanding_breakdown(document, allocations=allocations)
    available = _money(breakdown["outstanding"])
    if breakdown["voided"]:
        return available, Decimal("0.00")
    return available + reserved, reserved


def document_balance_context(document: Any) -> dict[str, Any]:
    """Fresh, evidence-gated balance presentation for the correction GET."""
    state = evidence_state(document)
    if state != "verified":
        return {
            "verified": False,
            "state": state,
            "outstanding_text": "",
            "outstanding_display": "",
            "display": "Nav pārbaudīts",
        }
    try:
        conflict = _document_provider_conflict(document.billing_record, document)
    except Exception:
        conflict = "provider_state_unavailable"
    if conflict:
        return {
            "verified": False,
            "state": "conflicting_provider_state",
            "outstanding_text": "",
            "outstanding_display": "",
            "display": "Nav pārbaudīts",
        }
    try:
        value, reserved = presented_balance(document)
    except CorrectionRejected:
        return {
            "verified": False,
            "state": "balance_unavailable",
            "outstanding_text": "",
            "outstanding_display": "",
            "display": "Nav pieejams",
        }
    if value - reserved < Decimal("0.00"):
        return {
            "verified": False,
            "state": "corrupt_negative_balance",
            "outstanding_text": "",
            "outstanding_display": "",
            "display": "Nav pieejams",
        }
    text = _money_text(value)
    return {
        "verified": True,
        "state": "verified",
        "outstanding_text": text,
        "reserved_text": _money_text(reserved) if reserved else "",
        "outstanding_display": native_issuance.format_money(
            value, document.currency or "EUR"
        ),
        "display": text,
    }


def _document_financial_state(record: BillingRecord, document: NativeInvoiceDocument) -> dict[str, Any]:
    evidence_rows = _evidence_rows(document)
    if settings.LOCAL_BILLING_ENABLED:
        from apps.billing.native_delivery import DeliveryRejected, canonical_pdf

        _require_operations_open()
        if document.currency != "EUR" or not is_correction_record(record, upfront=bool(document.upfront_months)):
            raise CorrectionRejected("conflicting_provider_state", 409)
        try:
            canonical_pdf(document)
        except DeliveryRejected:
            raise CorrectionRejected("evidence_integrity", 409) from None
    ev_status = _classify_evidence(document, evidence_rows)
    breakdown = _outstanding_breakdown(document)
    corrections = list(
        NativeInvoiceCorrection.objects.filter(document_id=document.pk).order_by("pk")
    )
    attempt = (
        NativeInvoiceDeliveryAttempt.objects.filter(document_id=document.pk)
        .order_by("pk")
        .values_list("pk", "status")
        .first()
    )
    if (
        settings.LOCAL_BILLING_ENABLED
        and attempt
        and attempt[1] == NativeInvoiceDeliveryAttempt.Status.PENDING
    ):
        raise CorrectionRejected("delivery_pending", 409)
    linked = _document_linked_installments(document)
    return {
        "version": 1,
        "document_id": document.pk,
        "billing_record_id": record.pk,
        "series": document.series,
        "number": document.number,
        "covered_month": document.covered_month,
        "sha256": document.sha256 or "",
        "file_size": document.file_size,
        "document_amount": _money_text(document.amount),
        "currency": document.currency,
        "record": _record_fields(record),
        "plan": _plan_fields(record),
        "evidence_state": ev_status,
        "evidence": [
            [row.pk, row.source_id, row.state] for row in evidence_rows
        ],
        "allocations": _money_text(breakdown["allocations"]),
        "allocation_history": list(
            NativePaymentAllocation.objects.filter(document=document).order_by("pk")
            .values_list("pk", "receipt_id", "amount", "reversal__pk")
        ) if settings.LOCAL_BILLING_ENABLED else [],
        # A newly imported exact reference should prompt a fresh staff check.
        # Classification alone never counts as a payment.
        "receipt_reviews": list(
            NativeReceiptClassification.objects.filter(document=document)
            .order_by("pk").values_list("pk", flat=True)
        ) if settings.LOCAL_BILLING_ENABLED else [],
        "opening": _money_text(breakdown["opening"]),
        "credits": _money_text(breakdown["credits"]),
        "voided": breakdown["voided"],
        "outstanding": _money_text(breakdown["outstanding"]),
        "corrections": [
            [c.pk, c.kind, _money_text(c.amount)] for c in corrections
        ],
        "delivery_attempt": list(attempt) if attempt is not None else None,
        "provider_conflict": _document_provider_conflict(record, document),
        "linked_installments": [
            {
                "id": row.pk,
                "payment_status": row.payment_status,
                "paid_to_date": _money_text(row.paid_to_date or "0.00"),
                "balance": str(row.balance) if row.balance is not None else None,
                "amount": _money_text(row.amount),
                "cancelled_at": str(row.cancelled_at) if row.cancelled_at else None,
            }
            for row in linked
        ],
    }


def _document_state(
    record: BillingRecord,
    document: NativeInvoiceDocument,
    *,
    actor: Any,
    kind: str,
    amount_text: str,
    reason: str,
) -> dict[str, Any]:
    state = _document_financial_state(record, document)
    state.update(
        {
            "scope": "document-correction",
            "actor": getattr(actor, "pk", None),
            "kind": kind,
            "requested_amount": amount_text,
            "reason_hash": hashlib.sha256(reason.encode("utf-8")).hexdigest(),
        }
    )
    return state


def _validate_document_correction(
    document: NativeInvoiceDocument,
    *,
    kind: str,
    amount: Decimal,
    state: dict[str, Any],
) -> None:
    if state["evidence_state"] != "verified":
        raise CorrectionRejected(
            {
                "missing": "unverified_payment_evidence",
                "conflicting": "conflicting_payment_evidence",
                "stale": "stale_payment_evidence",
            }.get(state["evidence_state"], "unverified_payment_evidence"),
            409,
        )
    if state.get("provider_conflict"):
        raise CorrectionRejected("conflicting_provider_state", 409)
    allocations = Decimal(state["allocations"])
    if allocations > Decimal("0.00"):
        raise CorrectionRejected("allocation_conflict", 409)
    breakdown = _outstanding_breakdown(document)
    current = breakdown["outstanding"]
    if current < Decimal("0.00"):
        raise CorrectionRejected("corrupt_negative_balance", 409)
    if kind == NativeInvoiceCorrection.Kind.CREDIT:
        if amount > current or current <= Decimal("0.00"):
            raise CorrectionRejected("insufficient_outstanding", 409)
        return
    if kind == NativeInvoiceCorrection.Kind.VOID:
        if _money(document.amount) <= Decimal("0.00"):
            raise CorrectionRejected("void_requires_positive_invoice", 409)
        if current <= Decimal("0.00"):
            raise CorrectionRejected("void_not_outstanding", 409)
        if state["delivery_attempt"] is not None:
            raise CorrectionRejected("delivery_attempt_blocks_void", 409)
        if state["corrections"]:
            raise CorrectionRejected("existing_correction_blocks_void", 409)
        if amount != current:
            raise CorrectionRejected("void_amount_mismatch", 409)
        return
    raise CorrectionRejected("kind_invalid", 422)


# ---------------------------------------------------------------------------
# Document correction preview / confirm
# ---------------------------------------------------------------------------


def preview_document_correction(
    *,
    document: NativeInvoiceDocument,
    actor: Any,
    kind: str,
    amount: Any,
    reason: Any,
    unpaid_confirmed: bool = False,
    request=None,
) -> DocumentCorrectionPreview:
    _require_correction_actor(actor)
    if not is_correction_document(document):
        raise CorrectionRejected("not_test_series", 409)
    _require_local_unpaid_check(unpaid_confirmed)
    kind_text = str(kind or "").strip().lower()
    if kind_text not in (
        NativeInvoiceCorrection.Kind.CREDIT,
        NativeInvoiceCorrection.Kind.VOID,
    ):
        raise CorrectionRejected("kind_invalid", 422)
    reason_text = _normalize_reason(reason)
    amount_value = _parse_amount(amount)
    amount_text = _money_text(amount_value)
    record = BillingRecord.objects.select_related("plan", "member__guardian").get(
        pk=document.billing_record_id
    )
    state = _document_state(
        record,
        document,
        actor=actor,
        kind=kind_text,
        amount_text=amount_text,
        reason=reason_text,
    )
    _validate_document_correction(
        document, kind=kind_text, amount=amount_value, state=state
    )
    token = signing.dumps(
        {
            "version": 1,
            "scope": "document-correction",
            "actor": actor.pk,
            "document": document.pk,
            "record": record.pk,
            "kind": kind_text,
            "amount": amount_text,
            "reason": reason_text,
            "local_series": _local_series(),
            "unpaid_confirmed": unpaid_confirmed,
            "state_hash": _fingerprint(state),
        },
        salt=DOCUMENT_PREVIEW_SALT,
        compress=True,
    )
    currency = document.currency or record.plan.currency or "EUR"
    current = Decimal(state["outstanding"])
    if kind_text == NativeInvoiceCorrection.Kind.VOID:
        resulting = Decimal("0.00")
        result_label = "Rēķins tiek anulēts"
    else:
        resulting = _money(current - amount_value)
        result_label = "Kredīts tiek piemērots"
    if resulting < Decimal("0.00"):
        raise CorrectionRejected("corrupt_negative_balance", 409)
    return DocumentCorrectionPreview(
        document=document,
        record=record,
        kind=kind_text,
        amount=amount_value,
        amount_text=amount_text,
        amount_display=native_issuance.format_money(amount_value, currency),
        reason=reason_text,
        token=token,
        outstanding_text=_money_text(state["outstanding"]),
        evidence_state=state["evidence_state"],
        kind_label=KIND_LABELS.get(kind_text, kind_text),
        currency=currency,
        integer_text=amount_text,
        current_balance_text=_money_text(current),
        current_balance_display=native_issuance.format_money(current, currency),
        resulting_balance_text=_money_text(resulting),
        resulting_balance_display=native_issuance.format_money(resulting, currency),
        result_label=result_label,
    )


def confirm_document_correction(
    *,
    document_id: int,
    actor: Any,
    token: str,
    request=None,
) -> CorrectionResult:
    _require_correction_actor(actor)
    if not token:
        raise CorrectionRejected("preview_token", 400)
    try:
        payload = signing.loads(
            token, salt=DOCUMENT_PREVIEW_SALT, max_age=PREVIEW_MAX_AGE_SECONDS
        )
    except signing.BadSignature:
        raise CorrectionRejected("preview_token", 400) from None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != 1
        or payload.get("scope") != "document-correction"
    ):
        raise CorrectionRejected("preview_token", 400)
    if payload.get("document") != document_id:
        raise CorrectionRejected("preview_scope_mismatch", 409)
    if payload.get("local_series", "") != _local_series():
        raise CorrectionRejected("preview_scope_mismatch", 409)
    if payload.get("actor") != actor.pk:
        raise CorrectionRejected("preview_actor_mismatch", 409)
    _require_local_unpaid_check(payload.get("unpaid_confirmed"))
    kind = str(payload.get("kind") or "")
    if kind not in (
        NativeInvoiceCorrection.Kind.CREDIT,
        NativeInvoiceCorrection.Kind.VOID,
    ):
        raise CorrectionRejected("kind_invalid", 422)
    reason = _normalize_reason(payload.get("reason"))
    amount_text = str(payload.get("amount") or "")
    amount_value = _parse_amount(amount_text)
    state_hash = payload.get("state_hash")
    if not isinstance(state_hash, str):
        raise CorrectionRejected("preview_token", 400)

    with transaction.atomic():
        try:
            record, document = _lock_record_and_document(document_id)
        except NativeInvoiceDocument.DoesNotExist:
            raise CorrectionRejected("document_missing", 404) from None
        if payload.get("record") != record.pk:
            raise CorrectionRejected("preview_scope_mismatch", 409)
        list(
            NativeInvoiceCorrection.objects.select_for_update(of=("self",))
            .filter(document_id=document.pk)
            .order_by("pk")
        )
        if not is_correction_document(document):
            raise CorrectionRejected("not_test_series", 409)
        state = _document_state(
            record,
            document,
            actor=actor,
            kind=kind,
            amount_text=amount_text,
            reason=reason,
        )
        if _fingerprint(state) != state_hash:
            raise CorrectionRejected("stale_preview", 409)
        _validate_document_correction(
            document, kind=kind, amount=amount_value, state=state
        )
        _require_operations_open()
        correction = NativeInvoiceCorrection.objects.create(
            local_series=_local_series(),
            billing_record=record,
            covered_month=document.covered_month,
            document=document,
            installment=None,
            amount=amount_value,
            kind=kind,
            actor=actor if getattr(actor, "pk", None) else None,
            reason=reason,
        )
        append_correction_audit(correction, actor=actor, request=request)
    return CorrectionResult(corrections=(correction,))


# ---------------------------------------------------------------------------
# Termination corrections (selected unissued installments/months + full credit)
# ---------------------------------------------------------------------------


def _parse_id_list(values: Any) -> list[int]:
    if values is None:
        return []
    if isinstance(values, (str, int)):
        values = [values]
    ids: list[int] = []
    for value in values:
        text = str(value).strip()
        if not text:
            continue
        if len(text) > 19 or not _ID_PATTERN.match(text):
            raise CorrectionRejected("selection_invalid", 400)
        number = int(text)
        if number <= 0 or number > MAX_ID:
            raise CorrectionRejected("selection_invalid", 400)
        if number not in ids:
            ids.append(number)
    return ids


def _parse_month_list(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    months: list[str] = []
    for value in values:
        text = str(value).strip()
        if not text:
            continue
        if len(text) > 7 or not MONTH_PATTERN.match(text) or text.startswith("0000-"):
            raise CorrectionRejected("month_invalid", 400)
        if text not in months:
            months.append(text)
    return months


def invoice_month(invoice: BillingInvoice) -> str:
    """Covered month for a materialized installment.

    A stored covered_month snapshot always wins (including rolled due dates).
    Only a preexisting row with no covered_month snapshot falls back to its
    due-date month.
    """
    raw = invoice.covered_month
    if isinstance(raw, date):
        return f"{raw.year:04d}-{raw.month:02d}"
    text = str(raw or "").strip()
    if text:
        return text[:7]
    return f"{invoice.due_date.year:04d}-{invoice.due_date.month:02d}"


def _month_start(month: str) -> date:
    year, month_number = (int(part) for part in month.split("-"))
    return date(year, month_number, 1)


def _termination_prerequisites(record: BillingRecord, *, require_reached: bool) -> date:
    if settings.LOCAL_BILLING_ENABLED:
        _require_operations_open()
    _require_termination_evidence(record)
    member = record.member
    if str(member.status) != "discontinued":
        raise CorrectionRejected("member_not_discontinued", 409)
    effective_date = member.discontinued_effective_date
    if effective_date is None:
        raise CorrectionRejected("effective_date_missing", 409)
    if require_reached and riga_today() < effective_date:
        raise CorrectionRejected("effective_date_not_reached", 409)
    agreement = record.agreement
    if agreement is None:
        raise CorrectionRejected("agreement_missing", 409)
    if agreement.member_id != member.pk:
        raise CorrectionRejected("agreement_mismatch", 409)
    if str(agreement.state) != "discontinued":
        raise CorrectionRejected("agreement_not_discontinued", 409)
    if not agreement.is_current:
        raise CorrectionRejected("agreement_not_current", 409)
    current = agreement.__class__.objects.filter(
        member_id=member.pk, is_current=True
    ).first()
    if current is None or current.pk != agreement.pk:
        raise CorrectionRejected("agreement_changed", 409)
    return cast(date, effective_date)


def _resolve_termination_items(
    record: BillingRecord,
    *,
    installment_ids: list[int],
    covered_months: list[str],
    effective_date: date,
    require_reached: bool,
) -> list[TerminationItem]:
    rows = {
        row.pk: row
        for row in BillingInvoice.objects.filter(
            pk__in=installment_ids, billing_record=record
        )
    }
    if len(rows) != len(installment_ids):
        raise CorrectionRejected("foreign_installment", 409)
    month_to_installment: dict[str, int | None] = {}
    for invoice_id in installment_ids:
        month = invoice_month(rows[invoice_id])
        if month in month_to_installment:
            if month_to_installment[month] != invoice_id:
                raise CorrectionRejected("selection_invalid", 409)
        month_to_installment[month] = invoice_id
    for month in covered_months:
        if month in month_to_installment and month_to_installment[month] is not None:
            continue
        month_to_installment[month] = None
    if not month_to_installment:
        raise CorrectionRejected("selection_required", 400)

    if settings.LOCAL_BILLING_ENABLED:
        # A submitted month and a submitted row ID must resolve to the same
        # stored obligation. Never silently cancel all rows for an ambiguous month.
        seen: set[str] = set()
        for row in record.invoices.all():
            covered = invoice_month(row)
            if covered not in month_to_installment:
                continue
            if covered in seen:
                raise CorrectionRejected("selection_invalid", 409)
            seen.add(covered)
            rows[row.pk] = row
            month_to_installment[covered] = row.pk

    effective_month_start = date(effective_date.year, effective_date.month, 1)
    currency = record.plan.currency or "EUR"
    items: list[TerminationItem] = []
    obligations: dict[str, Decimal] | None = None
    for month in sorted(month_to_installment):
        if _month_start(month) <= effective_month_start:
            raise CorrectionRejected("month_not_after_termination", 409)
        installment_id = month_to_installment[month]
        invoice = rows.get(installment_id) if installment_id is not None else None
        document = NativeInvoiceDocument.objects.filter(
            billing_record=record, covered_month=month
        ).first()
        if document is not None:
            if not is_correction_document(document):
                raise CorrectionRejected("not_test_series", 409)
            doc_state = _document_financial_state(record, document)
            if doc_state["evidence_state"] != "verified":
                _require_verified_zero_evidence(document)
            if doc_state.get("provider_conflict"):
                raise CorrectionRejected("conflicting_provider_state", 409)
            if Decimal(doc_state["allocations"]) > Decimal("0.00"):
                raise CorrectionRejected("allocation_conflict", 409)
            if document.amount <= Decimal("0.00"):
                raise CorrectionRejected("void_requires_positive_invoice", 409)
            if doc_state["corrections"] or doc_state["outstanding"] == "0.00":
                raise CorrectionRejected("existing_correction_blocks_credit", 409)
            amount = Decimal(doc_state["outstanding"])
            if amount < Decimal("0.00"):
                raise CorrectionRejected("corrupt_negative_balance", 409)
            if amount <= Decimal("0.00"):
                raise CorrectionRejected("insufficient_outstanding", 409)
            doc_currency = document.currency or currency
            items.append(
                TerminationItem(
                    month=month,
                    kind="credit",
                    amount=amount,
                    currency=doc_currency,
                    installment_id=installment_id,
                    document_id=document.pk,
                    document_number=document.number_display,
                    description=(
                        f"Izsniegtais rēķins {document.number_display} — pilns kredīts"
                    ),
                    current_balance_text=_money_text(amount),
                    current_balance_display=native_issuance.format_money(
                        amount, doc_currency
                    ),
                    resulting_balance_text=_money_text(Decimal("0.00")),
                    resulting_balance_display=native_issuance.format_money(
                        Decimal("0.00"), doc_currency
                    ),
                )
            )
            continue

        if settings.LOCAL_BILLING_ENABLED:
            count = record.scheduled_installment_count
            if (record.plan.installment_count if count is None else count) < 1:
                raise CorrectionRejected("record_schedule_unavailable", 409)
            if obligations is None:
                try:
                    obligations = native_issuance.installment_obligations(record)
                except (ValueError, ArithmeticError):
                    raise CorrectionRejected("record_schedule_unavailable", 409) from None
            if month not in obligations or obligations[month] < 0:
                raise CorrectionRejected("month_not_billable", 409)

        if invoice is not None:
            if invoice.cancelled_at is not None:
                raise CorrectionRejected("already_cancelled", 409)
            if (
                getattr(invoice, "external_invoice_id", "")
                or getattr(invoice, "external_status", "")
                or getattr(invoice, "sent_at", None) is not None
            ):
                raise CorrectionRejected("unissued_native_required", 409)
            payment_conflict = _invoice_payment_conflict(invoice)
            if payment_conflict:
                raise CorrectionRejected("conflicting_provider_state", 409)
            existing = NativeInvoiceCorrection.objects.filter(
                billing_record=record,
                covered_month=month,
                kind=NativeInvoiceCorrection.Kind.CANCEL,
            ).exists()
            if existing:
                raise CorrectionRejected("already_cancelled", 409)
            amount = _money(obligations[month] if obligations is not None else invoice.amount)
            items.append(
                TerminationItem(
                    month=month,
                    kind="cancel",
                    amount=amount,
                    currency=currency,
                    installment_id=invoice.pk,
                    description=f"Neizsniegta iemaksa #{invoice.sequence} — atcelšana",
                )
            )
            continue

        if obligations is None:
            try:
                obligations = native_issuance.installment_obligations(record)
            except ValueError:
                raise CorrectionRejected("record_schedule_unavailable", 409) from None
        if month not in obligations:
            raise CorrectionRejected("month_not_billable", 409)
        existing = NativeInvoiceCorrection.objects.filter(
            billing_record=record,
            covered_month=month,
            kind=NativeInvoiceCorrection.Kind.CANCEL,
        ).exists()
        if existing:
            raise CorrectionRejected("already_cancelled", 409)
        items.append(
            TerminationItem(
                month=month,
                kind="cancel",
                amount=_money(obligations[month]),
                currency=currency,
                installment_id=None,
                description=f"Grafikā paredzētais maksājums par {month} — atcelšana",
            )
        )
    return items


def _termination_state(
    record: BillingRecord,
    items: list[TerminationItem],
    *,
    actor: Any,
    reason: str,
    effective_date: date,
) -> dict[str, Any]:
    member = record.member
    agreement = record.agreement
    installment_ids = sorted(
        {item.installment_id for item in items if item.installment_id is not None}
    )
    document_ids = sorted(
        {item.document_id for item in items if item.document_id is not None}
    )
    installment_rows = []
    for row in BillingInvoice.objects.filter(pk__in=installment_ids).order_by("pk"):
        installment_rows.append(
            {
                "id": row.pk,
                "billing_record_id": row.billing_record_id,
                "sequence": row.sequence,
                "due_date": str(row.due_date),
                "covered_month": (
                    str(row.covered_month) if row.covered_month is not None else None
                ),
                "amount": _money_text(row.amount),
                "cancelled_at": str(row.cancelled_at) if row.cancelled_at else None,
                "external_invoice_id": row.external_invoice_id,
                "external_status": row.external_status,
                "sent_at": str(row.sent_at) if row.sent_at else None,
            }
        )
    document_states = []
    for document in NativeInvoiceDocument.objects.filter(pk__in=document_ids).order_by("pk"):
        doc_state = _document_financial_state(record, document)
        document_states.append(doc_state)
    try:
        obligations = {
            key: _money_text(value)
            for key, value in native_issuance.installment_obligations(record).items()
        }
    except ValueError:
        obligations = {"__error__": "unavailable"}
    corrections = [
        {
            "id": c.pk,
            "kind": c.kind,
            "covered_month": c.covered_month,
            "amount": _money_text(c.amount),
            "document_id": c.document_id,
            "installment_id": c.installment_id,
        }
        for c in NativeInvoiceCorrection.objects.filter(
            billing_record=record
        ).order_by("pk")
    ]
    evidence_state, evidence_source, evidence_rows = _termination_evidence_state(record)
    from apps.agreements.models import Agreement

    current_agreement = (
        Agreement.objects.filter(member_id=member.pk, is_current=True)
        .order_by("pk")
        .first()
    )
    return {
        "version": 1,
        "scope": "termination-correction",
        "actor": getattr(actor, "pk", None),
        "reason_hash": hashlib.sha256(reason.encode("utf-8")).hexdigest(),
        "termination_evidence": {
            "state": evidence_state,
            "source_id": evidence_source,
            "rows": [
                [row.pk, row.record_id, row.source_id, row.actor_id]
                for row in evidence_rows
            ],
        },
        "record_provider_conflict": _record_provider_conflict(record),
        "record": _record_fields(record),
        "plan": _plan_fields(record),
        "member": {
            "id": member.pk,
            "status": member.status,
            "discontinued_effective_date": (
                str(member.discontinued_effective_date)
                if member.discontinued_effective_date
                else None
            ),
            "discontinued_at": _dt_text(member.discontinued_at),
        },
        "agreement": {
            "id": agreement.pk if agreement is not None else None,
            "state": agreement.state if agreement is not None else None,
            "is_current": agreement.is_current if agreement is not None else None,
            "member_id": agreement.member_id if agreement is not None else None,
        },
        "current_agreement_id": (
            current_agreement.pk if current_agreement is not None else None
        ),
        "effective_date": str(effective_date),
        "items": [
            {
                "month": item.month,
                "kind": item.kind,
                "amount": item.amount_text,
                "installment_id": item.installment_id,
                "document_id": item.document_id,
            }
            for item in sorted(items, key=lambda i: (i.month, i.kind))
        ],
        "installments": installment_rows,
        "documents": document_states,
        "obligations": obligations,
        "corrections": corrections,
    }


def preview_termination_correction(
    *,
    record: BillingRecord,
    actor: Any,
    installment_ids: Any = None,
    covered_months: Any = None,
    reason: Any,
    unpaid_confirmed: bool = False,
    request=None,
) -> TerminationCorrectionPreview:
    _require_correction_actor(actor)
    reason_text = _normalize_reason(reason)
    ids = _parse_id_list(installment_ids)
    months = _parse_month_list(covered_months)
    effective_date = _termination_prerequisites(record, require_reached=True)
    items = _resolve_termination_items(
        record,
        installment_ids=ids,
        covered_months=months,
        effective_date=effective_date,
        require_reached=False,
    )
    if any(item.document_id for item in items):
        _require_local_unpaid_check(unpaid_confirmed)
    state = _termination_state(
        record, items, actor=actor, reason=reason_text, effective_date=effective_date
    )
    token = signing.dumps(
        {
            "version": 1,
            "scope": "termination-correction",
            "actor": actor.pk,
            "record": record.pk,
            "installments": ids,
            "covered_months": months,
            "reason": reason_text,
            "local_series": _local_series(),
            "unpaid_confirmed": unpaid_confirmed,
            "state_hash": _fingerprint(state),
        },
        salt=TERMINATION_PREVIEW_SALT,
        compress=True,
    )
    return TerminationCorrectionPreview(
        record=record,
        actor=actor,
        reason=reason_text,
        items=tuple(items),
        token=token,
    )


def confirm_termination_correction(
    *,
    record_id: int,
    actor: Any,
    token: str,
    request=None,
) -> CorrectionResult:
    _require_correction_actor(actor)
    if not token:
        raise CorrectionRejected("preview_token", 400)
    try:
        payload = signing.loads(
            token, salt=TERMINATION_PREVIEW_SALT, max_age=PREVIEW_MAX_AGE_SECONDS
        )
    except signing.BadSignature:
        raise CorrectionRejected("preview_token", 400) from None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != 1
        or payload.get("scope") != "termination-correction"
    ):
        raise CorrectionRejected("preview_token", 400)
    if payload.get("record") != record_id:
        raise CorrectionRejected("preview_scope_mismatch", 409)
    if payload.get("local_series", "") != _local_series():
        raise CorrectionRejected("preview_scope_mismatch", 409)
    if payload.get("actor") != actor.pk:
        raise CorrectionRejected("preview_actor_mismatch", 409)
    reason = _normalize_reason(payload.get("reason"))
    ids = _parse_id_list(payload.get("installments"))
    months = _parse_month_list(payload.get("covered_months"))
    state_hash = payload.get("state_hash")
    if not isinstance(state_hash, str):
        raise CorrectionRejected("preview_token", 400)

    with transaction.atomic():
        try:
            record = (
                BillingRecord.objects.select_for_update(of=("self",))
                .select_related("plan", "member__guardian", "agreement")
                .get(pk=record_id)
            )
        except BillingRecord.DoesNotExist:
            raise CorrectionRejected("record_missing", 404) from None
        candidate_months = set(months)
        if ids:
            for row in BillingInvoice.objects.filter(
                pk__in=ids, billing_record=record
            ):
                candidate_months.add(invoice_month(row))
        affected_doc_ids = list(
            NativeInvoiceDocument.objects.filter(
                billing_record=record, covered_month__in=candidate_months
            )
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        # Lock affected issued documents in ascending primary key, then the
        # associated correction rows, after the parent record lock.
        if affected_doc_ids:
            list(
                NativeInvoiceDocument.objects.select_for_update(of=("self",))
                .filter(pk__in=affected_doc_ids)
                .order_by("pk")
            )
        # Lifecycle hierarchy after financial parents/documents: lock all
        # affected existing Agreement rows in ascending primary key, then the
        # Member row, before re-reading and validating lifecycle facts.
        from apps.agreements.models import Agreement
        from apps.members.models import Member

        agreement_filter = Q(member_id=record.member_id)
        if record.agreement_id is not None:
            agreement_filter |= Q(pk=record.agreement_id)
        agreement_ids = list(
            Agreement.objects.filter(agreement_filter)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        locked_agreements = {
            agreement.pk: agreement
            for agreement in Agreement.objects.select_for_update(of=("self",))
            .filter(pk__in=agreement_ids)
            .order_by("pk")
        }
        try:
            locked_member = Member.objects.select_for_update(of=("self",)).get(
                pk=record.member_id
            )
        except Member.DoesNotExist:
            raise CorrectionRejected("stale_lifecycle_lock", 409) from None
        if record.agreement_id is not None:
            locked_agreement = locked_agreements.get(record.agreement_id)
            if locked_agreement is None:
                # Never acquire an Agreement lock after locking the Member.
                raise CorrectionRejected("stale_lifecycle_lock", 409)
            record.agreement = locked_agreement
        # Re-read the authoritative current agreement under the Member lock.
        # It must have been in the Agreement set locked before the Member; a
        # row outside that set means the lifecycle changed concurrently.
        authoritative_current = (
            Agreement.objects.filter(member_id=record.member_id, is_current=True)
            .order_by("pk")
            .first()
        )
        if (
            authoritative_current is not None
            and authoritative_current.pk not in locked_agreements
        ):
            raise CorrectionRejected("stale_lifecycle_lock", 409)
        record.member = locked_member
        if settings.LOCAL_BILLING_ENABLED:
            list(record.invoices.select_for_update(of=("self",)).order_by("pk"))
        # Dependent correction rows lock after their parent locks.
        list(
            NativeInvoiceCorrection.objects.select_for_update(of=("self",))
            .filter(billing_record=record)
            .filter(
                Q(document_id__in=affected_doc_ids)
                | Q(installment_id__in=ids)
                | Q(covered_month__in=candidate_months)
            )
            .order_by("pk")
        )
        effective_date = _termination_prerequisites(record, require_reached=True)
        items = _resolve_termination_items(
            record,
            installment_ids=ids,
            covered_months=months,
            effective_date=effective_date,
            require_reached=True,
        )
        if any(item.document_id for item in items):
            _require_local_unpaid_check(payload.get("unpaid_confirmed"))
        state = _termination_state(
            record, items, actor=actor, reason=reason, effective_date=effective_date
        )
        if _fingerprint(state) != state_hash:
            raise CorrectionRejected("stale_preview", 409)

        _require_operations_open()
        created: list[NativeInvoiceCorrection] = []
        for item in items:
            if item.kind == NativeInvoiceCorrection.Kind.CREDIT:
                # Document row was already locked before the lifecycle locks.
                document = NativeInvoiceDocument.objects.get(pk=item.document_id)
                if not is_correction_document(document):
                    raise CorrectionRejected("not_test_series", 409)
                _require_verified_zero_evidence(document)
                if _document_provider_conflict(record, document):
                    raise CorrectionRejected("conflicting_provider_state", 409)
                if _allocations_for(document) > Decimal("0.00"):
                    raise CorrectionRejected("allocation_conflict", 409)
                if NativeInvoiceCorrection.objects.filter(
                    document=document,
                    kind__in=(
                        NativeInvoiceCorrection.Kind.CREDIT,
                        NativeInvoiceCorrection.Kind.VOID,
                    ),
                ).exists():
                    raise CorrectionRejected("existing_correction_blocks_credit", 409)
                current = outstanding(document)
                if current < Decimal("0.00"):
                    raise CorrectionRejected("corrupt_negative_balance", 409)
                if current <= Decimal("0.00") or _money(item.amount) != current:
                    raise CorrectionRejected("insufficient_outstanding", 409)
                correction = NativeInvoiceCorrection.objects.create(
                    local_series=_local_series(),
                    billing_record=record,
                    covered_month=item.month,
                    document=document,
                    installment_id=item.installment_id,
                    amount=current,
                    kind=NativeInvoiceCorrection.Kind.CREDIT,
                    actor=actor if getattr(actor, "pk", None) else None,
                    reason=reason,
                )
            else:
                if item.installment_id is not None:
                    # Installment writes happen under the already locked
                    # BillingRecord parent; never acquire a new lock here.
                    invoice = BillingInvoice.objects.get(
                        pk=item.installment_id, billing_record=record
                    )
                    if invoice.cancelled_at is not None:
                        raise CorrectionRejected("already_cancelled", 409)
                    invoice.cancelled_at = timezone.now()
                    invoice.cancellation_reason = reason
                    invoice.save(
                        update_fields=[
                            "cancelled_at",
                            "cancellation_reason",
                            "updated_at",
                        ]
                    )
                correction = NativeInvoiceCorrection.objects.create(
                    local_series=_local_series(),
                    billing_record=record,
                    covered_month=item.month,
                    document=None,
                    installment_id=item.installment_id,
                    amount=item.amount,
                    kind=NativeInvoiceCorrection.Kind.CANCEL,
                    actor=actor if getattr(actor, "pk", None) else None,
                    reason=reason,
                )
            append_correction_audit(correction, actor=actor, request=request)
            created.append(correction)
    return CorrectionResult(corrections=tuple(created))


__all__ = [
    "CORRECTION_PERMISSION",
    "CorrectionRejected",
    "CorrectionResult",
    "DocumentCorrectionPreview",
    "TerminationCorrectionPreview",
    "TerminationItem",
    "append_correction_audit",
    "confirm_document_correction",
    "confirm_termination_correction",
    "corrections_enabled",
    "effective_signed_opening_adjustments",
    "evidence_state",
    "invoice_month",
    "is_correction_document",
    "is_correction_record",
    "net_valid_allocations",
    "outstanding",
    "preview_document_correction",
    "preview_termination_correction",
    "record_synthetic_payment_evidence",
    "record_synthetic_zero_evidence",
    "user_can_correct",
]
