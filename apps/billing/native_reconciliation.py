"""Local manual payment reconciliation (W2 D5).

This module owns the durable receipt ledger and its two dependent
append-only rows (:class:`NativePaymentReceipt`, :class:`NativePaymentAllocation`
and :class:`NativePaymentAllocationReversal`), the signed previews and the
single-writer allocation/reversal operations.

The shared D4/D5 lock order is:

1. affected ``BillingRecord`` rows in ascending primary key;
2. issued ``NativeInvoiceDocument`` rows in ascending primary key;
3. payment receipt rows in ascending primary key;
4. dependent correction/allocation/reversal rows in ascending primary key.

Nothing here calls a provider, mail, the queue or a payment service, and the
workflow never updates or deletes an existing receipt, allocation or reversal.
The raw reference, free-text reason, party/personal data and PDF bytes are
never copied into audit metadata or logs.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, cast

from django.conf import settings
from django.core import signing
from django.db import IntegrityError, connection, models, transaction
from django.db.models import Q

from apps.billing import native_corrections, native_issuance
from apps.billing.models import (
    BillingInvoice,
    BillingRecord,
    NativeInvoiceCorrection,
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentAllocationReversal,
    NativePaymentReceipt,
    NativeReceiptSource,
    NativeStatementImport,
)
from apps.billing.native_balances import riga_today
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent

READ_PERMISSION = "billing.view_nativepaymentreceipt"
RECORD_PERMISSION = "billing.record_native_payment_receipt"
ALLOCATE_PERMISSION = "billing.allocate_native_payment_receipt"
REVERSE_PERMISSION = "billing.reverse_native_payment_allocation"

GENERIC_NOT_FOUND_CODE = "not_found"
STALE_RECEIPT_SCOPE_CODE = "stale_receipt_scope"

ALLOCATION_PREVIEW_SALT = "billing.native-reconciliation.allocation-preview"
REVERSAL_PREVIEW_SALT = "billing.native-reconciliation.reversal-preview"
PREVIEW_MAX_AGE_SECONDS = 24 * 60 * 60
MAX_REASON_LENGTH = 2000
MAX_REFERENCE_LENGTH = 255
MAX_AMOUNT_RAW_LENGTH = 32

_CENTS = Decimal("0.01")
_MAX_AMOUNT = Decimal("999999.99")
_AMOUNT_PATTERN = re.compile(r"^[0-9]{1,9}(?:[.,][0-9]{1,2})?$")
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ID_PATTERN = re.compile(r"^[0-9]{1,19}$")
MAX_ID = 2**63 - 1
LOCAL_SOURCE_PREFIX = "local:"
_LOCAL_MANUAL_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,63}")
_SENSITIVE_REFERENCE = re.compile(r"[A-Za-z]{2}[0-9]{2}[A-Za-z0-9]{11,34}|[0-9]{11,34}")


class ReconciliationRejected(Exception):
    """A controlled refusal raised before any durable reconciliation effect."""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class PlannedAllocation:
    document: NativeInvoiceDocument
    amount: Decimal
    outstanding_before: Decimal
    outstanding_after: Decimal

    @property
    def amount_text(self) -> str:
        return _money_text(self.amount)

    @property
    def outstanding_after_text(self) -> str:
        return _money_text(self.outstanding_after)


@dataclass(frozen=True)
class AllocationPreview:
    receipt: NativePaymentReceipt
    planned: tuple[PlannedAllocation, ...]
    total: Decimal
    receipt_remaining_before: Decimal
    receipt_remaining_after: Decimal
    token: str
    operation_id: str

    @property
    def total_text(self) -> str:
        return _money_text(self.total)

    @property
    def receipt_remaining_after_text(self) -> str:
        return _money_text(self.receipt_remaining_after)


@dataclass(frozen=True)
class ReversalPreview:
    receipt: NativePaymentReceipt
    allocation: NativePaymentAllocation
    reason: str
    token: str
    operation_id: str


# ---------------------------------------------------------------------------
# Configuration, permissions and boundary checks
# ---------------------------------------------------------------------------


def reconciliation_enabled() -> bool:
    return bool(
        getattr(settings, "NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED", False)
    )


def configured_sources() -> dict[str, str]:
    raw = getattr(settings, "NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES", {}) or {}
    if not isinstance(raw, dict):
        return {}
    result: dict[str, str] = {}
    for key, label in raw.items():
        if not isinstance(key, str) or not isinstance(label, str):
            continue
        if not key or key != key.strip() or len(key) > 255:
            continue
        if key.casefold().startswith(LOCAL_SOURCE_PREFIX) != settings.LOCAL_BILLING_ENABLED:
            continue
        if not label.strip():
            continue
        result[key] = label
    return result


def source_partition(queryset):
    """Keep real and synthetic receipt histories in separate namespaces."""
    namespace = {"source__istartswith": LOCAL_SOURCE_PREFIX}
    if settings.LOCAL_BILLING_ENABLED:
        return queryset.filter(**namespace)
    return queryset.exclude(**namespace)


def reconciliation_boundary_open() -> bool:
    """Require the feature gate, an invoice series and configured receipt sources."""
    return bool(
        reconciliation_enabled()
        and native_issuance.configured_series()
        and configured_sources()
    )


def _require_operations_open() -> None:
    from apps.billing.controls import blocked_reason

    if reason := blocked_reason():
        raise ReconciliationRejected(reason, 409)


def _require_boundary() -> None:
    if not reconciliation_enabled():
        raise ReconciliationRejected("reconciliation_disabled", 403)
    if not native_issuance.configured_series():
        raise ReconciliationRejected("valid_test_series_required", 403)
    if not configured_sources():
        raise ReconciliationRejected("sources_not_configured", 403)


def _staff_capability(user: Any, permission: str) -> bool:
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "is_staff", False)
        and user.has_perm(permission)
    )


def user_can_read(user: Any) -> bool:
    """Active staff with built-in view permission or any D5 write permission."""
    return bool(
        _staff_capability(user, READ_PERMISSION)
        or _staff_capability(user, RECORD_PERMISSION)
        or _staff_capability(user, ALLOCATE_PERMISSION)
        or _staff_capability(user, REVERSE_PERMISSION)
    )


def can_discover_reconciliation(user: Any) -> bool:
    """Whether the Hub navigation may expose the D5 reconciliation link."""
    return bool(reconciliation_boundary_open() and user_can_read(user))


def user_can_record(user: Any) -> bool:
    return _staff_capability(user, RECORD_PERMISSION)


def user_can_allocate(user: Any) -> bool:
    return _staff_capability(user, ALLOCATE_PERMISSION)


def user_can_reverse(user: Any) -> bool:
    return _staff_capability(user, REVERSE_PERMISSION)


def _require_permission(user: Any, permission: str, code: str) -> None:
    if not _staff_capability(user, permission):
        raise ReconciliationRejected(code, 403)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def _money(value: Any) -> Decimal:
    try:
        raw = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raw = Decimal(str(value))
    return raw.quantize(_CENTS)


def _money_text(value: Any) -> str:
    return f"{_money(value):.2f}"


def _parse_money(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        text = format(value, "f")
    elif isinstance(value, str):
        text = value.strip()
    else:
        text = ""
    if not text or len(text) > MAX_AMOUNT_RAW_LENGTH:
        raise ReconciliationRejected("amount_invalid", 422)
    if "," in text:
        if "." in text:
            raise ReconciliationRejected("amount_invalid", 422)
        text = text.replace(",", ".")
    if not _AMOUNT_PATTERN.match(text):
        raise ReconciliationRejected("amount_invalid", 422)
    try:
        raw = Decimal(text)
    except (InvalidOperation, ValueError):
        raise ReconciliationRejected("amount_invalid", 422) from None
    if not raw.is_finite():
        raise ReconciliationRejected("amount_invalid", 422)
    value_out = raw.quantize(_CENTS)
    if value_out <= Decimal("0.00") or value_out > _MAX_AMOUNT:
        raise ReconciliationRejected("amount_invalid", 422)
    if value_out != raw:
        raise ReconciliationRejected("amount_invalid", 422)
    return value_out


def parse_primary_key(value: Any, *, code: str = "selection_invalid") -> int:
    """Bounded primary-key parsing shared by GET/POST view paths and services."""
    return _parse_pk(value, code=code)


def _parse_pk(value: Any, *, code: str = "selection_invalid") -> int:
    if isinstance(value, bool):
        raise ReconciliationRejected(code, 400)
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        text = ""
    if not _ID_PATTERN.match(text or ""):
        raise ReconciliationRejected(code, 400)
    number = int(text)
    if number <= 0 or number > MAX_ID:
        raise ReconciliationRejected(code, 400)
    return number


def _parse_value_date(value: Any) -> date:
    if not isinstance(value, str):
        raise ReconciliationRejected("value_date_invalid", 422)
    text = value.strip()
    if not _DATE_PATTERN.match(text):
        raise ReconciliationRejected("value_date_invalid", 422)
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ReconciliationRejected("value_date_invalid", 422) from None


def _valid_reference(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ReconciliationRejected("reference_invalid", 422)
    if value != value.strip() or len(value) > MAX_REFERENCE_LENGTH:
        raise ReconciliationRejected("reference_invalid", 422)
    if any(ord(char) < 32 for char in value):
        raise ReconciliationRejected("reference_invalid", 422)
    if settings.LOCAL_BILLING_ENABLED:
        if (
            not _LOCAL_MANUAL_REFERENCE.fullmatch(value)
            or _SENSITIVE_REFERENCE.search(re.sub(r"[._/-]", "", value))
        ):
            raise ReconciliationRejected("reference_invalid", 422)
    elif not value.startswith("fixture:") or len(value) <= len("fixture:"):
        raise ReconciliationRejected("reference_invalid", 422)
    return value


def _normalize_reason(reason: Any) -> str:
    if not isinstance(reason, str) or len(reason) > MAX_REASON_LENGTH:
        raise ReconciliationRejected("reason_required", 400)
    if any(ord(char) < 32 and char not in "\n\r\t" for char in reason):
        raise ReconciliationRejected("reason_invalid", 400)
    text = reason.strip()
    if not text or len(text) > MAX_REASON_LENGTH:
        raise ReconciliationRejected("reason_required", 400)
    return text


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fingerprint(state: dict[str, Any]) -> str:
    canonical = json.dumps(
        state, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Durable ledger reads
# ---------------------------------------------------------------------------


def receipt_value_date_pending(receipt: NativePaymentReceipt) -> bool:
    return cast(date, receipt.value_date) > riga_today()


def _require_receipt_value_date(receipt: NativePaymentReceipt) -> None:
    if receipt_value_date_pending(receipt):
        raise ReconciliationRejected("receipt_value_date_pending", 409)


def receipt_remaining(receipt: Any) -> Decimal:
    """Receipt amount minus every allocation that has no linked reversal."""
    total = NativePaymentAllocation.objects.filter(
        receipt_id=receipt.pk, reversal__isnull=True
    ).aggregate(total=models.Sum("amount"))["total"]
    allocated = Decimal("0.00") if total is None else _money(total)
    return _money(_money(receipt.amount) - allocated)


def _safe_outstanding(document: Any) -> Decimal:
    try:
        return native_corrections.outstanding(document)
    except native_corrections.CorrectionRejected as exc:
        raise ReconciliationRejected(exc.code, exc.status) from None
    except Exception:
        raise ReconciliationRejected("outstanding_invalid", 409) from None


def _eligibility_error(
    document: NativeInvoiceDocument,
    record: BillingRecord,
    receipt: NativePaymentReceipt,
) -> str:
    series = native_issuance.configured_series()
    if not series:
        return "series_unavailable"
    if (
        not native_issuance.series_allowed(document.series)
        or (not settings.LOCAL_BILLING_ENABLED and document.series != series)
    ):
        return "wrong_series"
    if document.currency != receipt.currency:
        return "currency_mismatch"
    if str(record.status) != str(BillingRecord.Status.CONFIRMED):
        return "record_not_confirmed"
    try:
        conflict = native_corrections._document_provider_conflict(record, document)
    except Exception:
        conflict = "provider_state_unavailable"
    if conflict:
        return "conflicting_provider_state"
    if NativeInvoiceCorrection.objects.filter(
        document_id=document.pk, kind=NativeInvoiceCorrection.Kind.VOID
    ).exists():
        return "document_voided"
    return ""


def _scope_not_found() -> ReconciliationRejected:
    return ReconciliationRejected(GENERIC_NOT_FOUND_CODE, 404)


def _stale_receipt_scope() -> ReconciliationRejected:
    return ReconciliationRejected(STALE_RECEIPT_SCOPE_CODE, 409)


def _require_eligible(
    document: NativeInvoiceDocument,
    record: BillingRecord,
    receipt: NativePaymentReceipt,
) -> None:
    if _eligibility_error(document, record, receipt):
        raise _scope_not_found()


def document_eligible_for_receipt(
    document: NativeInvoiceDocument,
    record: BillingRecord,
    receipt: NativePaymentReceipt,
) -> bool:
    return not _eligibility_error(document, record, receipt)


# ---------------------------------------------------------------------------
# Redacted audit (transaction failure injection point)
# ---------------------------------------------------------------------------


def append_reconciliation_audit(
    *,
    action: str,
    actor: Any,
    target_type: str,
    target_id: str,
    target_repr: str,
    metadata: dict[str, Any],
    request: Any = None,
):
    """Append one redacted audit event inside the caller's transaction.

    The free-text reason, raw reference, party/personal data and PDF bytes are
    never included. Tests replace this function to inject a pre-commit failure.
    """
    event = record_audit_event(
        action=action,
        actor=actor if getattr(actor, "pk", None) else None,
        request=request,
        target_type=target_type,
        target_id=target_id,
        target_repr=target_repr,
        metadata=metadata,
    )
    if event is None:
        raise ReconciliationRejected("reconciliation_audit_unavailable", 409)
    return event


# ---------------------------------------------------------------------------
# State fingerprints
# ---------------------------------------------------------------------------


def _receipt_state(receipt: NativePaymentReceipt) -> dict[str, Any]:
    active = list(
        NativePaymentAllocation.objects.filter(
            receipt_id=receipt.pk, reversal__isnull=True
        )
        .order_by("pk")
        .values_list("pk", "document_id", "amount")
    )
    reversals = list(
        NativePaymentAllocationReversal.objects.filter(
            allocation__receipt_id=receipt.pk
        )
        .order_by("pk")
        .values_list("pk", "allocation_id")
    )
    return {
        "id": receipt.pk,
        "source": receipt.source,
        "reference_hash": _sha256_text(receipt.reference),
        "amount": _money_text(receipt.amount),
        "currency": receipt.currency,
        "value_date": receipt.value_date.isoformat(),
        "classification": receipt.classifications.values_list("pk", flat=True).first(),
        "remaining": _money_text(receipt_remaining(receipt)),
        "active_allocations": [
            [pk, document_id, _money_text(amount)]
            for pk, document_id, amount in active
        ],
        "reversals": [[pk, allocation_id] for pk, allocation_id in reversals],
    }


def _document_state(
    document: NativeInvoiceDocument, record: BillingRecord
) -> dict[str, Any]:
    try:
        breakdown = native_corrections._outstanding_breakdown(document)
    except native_corrections.CorrectionRejected as exc:
        raise ReconciliationRejected(exc.code, exc.status) from None
    except Exception:
        raise ReconciliationRejected("outstanding_invalid", 409) from None
    corrections = list(
        NativeInvoiceCorrection.objects.filter(document_id=document.pk)
        .order_by("pk")
        .values_list("pk", "kind", "amount")
    )
    allocations = list(
        NativePaymentAllocation.objects.filter(
            document_id=document.pk, reversal__isnull=True
        )
        .order_by("pk")
        .values_list("pk", "receipt_id", "amount")
    )
    reversals = list(
        NativePaymentAllocationReversal.objects.filter(
            allocation__document_id=document.pk
        )
        .order_by("pk")
        .values_list("pk", "allocation_id")
    )
    try:
        provider_conflict = native_corrections._document_provider_conflict(
            record, document
        )
    except Exception:
        provider_conflict = "provider_state_unavailable"
    return {
        "id": document.pk,
        "billing_record_id": document.billing_record_id,
        "member_id": record.member_id,
        "series": document.series,
        "number": document.number,
        "covered_month": document.covered_month,
        "issue_date": document.issue_date.isoformat(),
        "due_date": document.due_date.isoformat(),
        "amount": _money_text(document.amount),
        "currency": document.currency,
        "sha256": document.sha256 or "",
        "record_status": record.status,
        "record_payment_mode": record.payment_mode,
        "record_payment_status": record.payment_status,
        "record_external_status": record.external_status,
        "record_external_error_code": record.external_error_code,
        "record_payment_error_code": record.payment_error_code,
        "provider_conflict": provider_conflict,
        "allocations": _money_text(breakdown["allocations"]),
        "opening": _money_text(breakdown["opening"]),
        "credits": _money_text(breakdown["credits"]),
        "voided": bool(breakdown["voided"]),
        "outstanding": _money_text(breakdown["outstanding"]),
        "corrections": [
            [pk, kind, _money_text(amount)] for pk, kind, amount in corrections
        ],
        "document_allocations": [
            [pk, receipt_id, _money_text(amount)]
            for pk, receipt_id, amount in allocations
        ],
        "document_reversals": [[pk, allocation_id] for pk, allocation_id in reversals],
    }


def _allocation_state(
    *,
    actor: Any,
    operation_id: str,
    receipt: NativePaymentReceipt,
    selections: list[tuple[int, Decimal]],
    documents: dict[int, NativeInvoiceDocument],
    records: dict[int, BillingRecord],
) -> dict[str, Any]:
    return {
        "version": 1,
        "scope": "native-reconciliation",
        "kind": "allocation",
        "actor": getattr(actor, "pk", None),
        "operation_id": operation_id,
        "series": native_issuance.configured_series(),
        "receipt": _receipt_state(receipt),
        "selection": [
            [document_id, _money_text(amount)]
            for document_id, amount in sorted(selections, key=lambda pair: pair[0])
        ],
        "documents": [
            _document_state(
                documents[document_id],
                records[documents[document_id].billing_record_id],
            )
            for document_id, _amount in sorted(selections, key=lambda pair: pair[0])
        ],
    }


def _reversal_state(
    *,
    actor: Any,
    operation_id: str,
    receipt: NativePaymentReceipt,
    allocation: NativePaymentAllocation,
    document: NativeInvoiceDocument,
    record: BillingRecord,
    reason: str,
) -> dict[str, Any]:
    return {
        "version": 1,
        "scope": "native-reconciliation",
        "kind": "reversal",
        "actor": getattr(actor, "pk", None),
        "operation_id": operation_id,
        "series": native_issuance.configured_series(),
        "receipt": _receipt_state(receipt),
        "document": _document_state(document, record),
        "allocation": {
            "id": allocation.pk,
            "receipt_id": allocation.receipt_id,
            "document_id": allocation.document_id,
            "amount": _money_text(allocation.amount),
            "reversed": NativePaymentAllocationReversal.objects.filter(
                allocation_id=allocation.pk
            ).exists(),
        },
        "reason_hash": _sha256_text(reason),
    }


# ---------------------------------------------------------------------------
# Signed previews
# ---------------------------------------------------------------------------


def _sign(payload: dict[str, Any], salt: str) -> str:
    return cast(str, signing.dumps(payload, salt=salt, compress=True))


def _load_token(token: Any, salt: str, scope: str) -> dict[str, Any]:
    if not isinstance(token, str) or not token:
        raise ReconciliationRejected("preview_token", 400)
    try:
        payload = signing.loads(
            token, salt=salt, max_age=PREVIEW_MAX_AGE_SECONDS
        )
    except signing.BadSignature:
        raise ReconciliationRejected("preview_token", 400) from None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != 1
        or payload.get("scope") != scope
    ):
        raise ReconciliationRejected("preview_token", 400)
    return payload


def _token_selection(payload: dict[str, Any]) -> list[tuple[int, Decimal]]:
    raw = payload.get("selection")
    if not isinstance(raw, list) or not raw:
        raise ReconciliationRejected("preview_token", 400)
    pairs: dict[int, Decimal] = {}
    for item in raw:
        if not isinstance(item, list) or len(item) != 2:
            raise ReconciliationRejected("preview_token", 400)
        document_id = item[0]
        if isinstance(document_id, bool) or not isinstance(document_id, int):
            raise ReconciliationRejected("preview_token", 400)
        if document_id <= 0 or document_id > MAX_ID:
            raise ReconciliationRejected("preview_token", 400)
        if document_id in pairs:
            raise ReconciliationRejected("preview_token", 400)
        try:
            amount = _parse_money(item[1])
        except ReconciliationRejected:
            raise ReconciliationRejected("preview_token", 400) from None
        pairs[document_id] = amount
    return sorted(pairs.items(), key=lambda pair: pair[0])


def _parse_selection(
    documents: Any, amounts: Any, *, code: str = "selection_invalid"
) -> list[tuple[int, Decimal]]:
    docs_raw = list(documents or [])
    amounts_raw = list(amounts or [])
    if not docs_raw or len(docs_raw) != len(amounts_raw):
        raise ReconciliationRejected(code, 400)
    pairs: dict[int, Decimal] = {}
    for document_raw, amount_raw in zip(docs_raw, amounts_raw, strict=True):
        document_id = _parse_pk(document_raw, code=code)
        amount = _parse_money(amount_raw)
        if document_id in pairs:
            raise ReconciliationRejected("duplicate_document", 400)
        pairs[document_id] = amount
    return sorted(pairs.items(), key=lambda pair: pair[0])


def _receipt_in_current_scope(receipt_id: Any) -> NativePaymentReceipt:
    receipt_pk = _parse_pk(receipt_id, code="receipt_invalid")
    receipt = NativePaymentReceipt.objects.filter(
        pk=receipt_pk, source__in=sorted(configured_sources())
    ).first()
    if receipt is None:
        raise _scope_not_found()
    return cast(NativePaymentReceipt, receipt)


def _require_receipt_source(receipt: NativePaymentReceipt) -> None:
    if receipt.source not in configured_sources():
        raise _scope_not_found()


def _scope_documents(
    document_ids: list[int], receipt: NativePaymentReceipt
) -> dict[int, NativeInvoiceDocument]:
    unique_ids = sorted(set(document_ids))
    documents = list(
        NativeInvoiceDocument.objects.select_related("billing_record")
        .filter(pk__in=unique_ids)
        .order_by("pk")
    )
    if len(documents) != len(unique_ids):
        raise _scope_not_found()
    for document in documents:
        _require_eligible(document, document.billing_record, receipt)
    return {document.pk: document for document in documents}


# ---------------------------------------------------------------------------
# Receipt recording
# ---------------------------------------------------------------------------


def lock_statement_source(source: str) -> None:
    """Serialise statement confirmations and manual writes within a source."""
    if connection.vendor == "postgresql":
        digest = hashlib.sha256(f"statement-receipt-source\0{source}".encode()).digest()
        lock_key = int.from_bytes(digest[:8], byteorder="big", signed=True)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock_key])


def manual_receipt_sources() -> dict[str, str]:
    sources = configured_sources()
    bound_sources = set(
        NativeStatementImport.objects.filter(source__in=sources)
        .exclude(fidavista_binding="")
        .values_list("source", flat=True)
        .distinct()
    )
    return {
        source: label
        for source, label in sources.items()
        if source not in settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS
        and source not in bound_sources
    }


def record_receipt(
    *,
    actor: Any,
    source: Any,
    reference: Any,
    amount: Any,
    currency: Any,
    value_date: Any,
    distinct_from_bank: bool = False,
    request: Any = None,
) -> NativePaymentReceipt:
    _require_boundary()
    _require_permission(actor, RECORD_PERMISSION, "reconciliation_forbidden")
    sources = configured_sources()
    source_text = source.strip() if isinstance(source, str) else ""
    if not source_text or source_text != source or source_text not in sources:
        raise ReconciliationRejected("source_invalid", 422)
    if source_text in settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS:
        raise ReconciliationRejected("source_invalid", 422)
    reference_text = _valid_reference(reference)
    amount_value = _parse_money(amount)
    date_value = _parse_value_date(value_date)
    currency_text = currency.strip() if isinstance(currency, str) else ""

    def _matches(receipt: NativePaymentReceipt) -> bool:
        return bool(
            receipt.amount == amount_value
            and receipt.currency == currency_text
            and receipt.value_date == date_value
        )

    def _lookup() -> NativePaymentReceipt | None:
        return cast(
            "NativePaymentReceipt | None",
            NativePaymentReceipt.objects.filter(
                source=source_text, reference=reference_text
            ).first(),
        )

    try:
        with transaction.atomic():
            lock_statement_source(source_text)
            if NativeStatementImport.objects.filter(source=source_text).exclude(
                fidavista_binding=""
            ).exists():
                raise ReconciliationRejected("source_invalid", 422)
            existing = (
                NativePaymentReceipt.objects.select_for_update(of=("self",))
                .filter(source=source_text, reference=reference_text)
                .first()
            )
            if existing is not None:
                if _matches(existing):
                    return cast(NativePaymentReceipt, existing)
                raise ReconciliationRejected("receipt_identity_conflict", 409)
            if currency_text != "EUR":
                raise ReconciliationRejected("currency_invalid", 422)
            # Statement confirmation also locks this manual source before
            # checking the converse overlap. Equal dates and amounts alone
            # cannot establish identity, so require a staff decision.
            bank_overlap = (
                settings.LOCAL_BILLING_ENABLED
                and NativePaymentReceipt.objects.filter(
                    source__in=settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS.keys(),
                    amount=amount_value, value_date=date_value, currency=currency_text,
                ).exists()
            )
            if bank_overlap and distinct_from_bank is not True:
                raise ReconciliationRejected("bank_overlap", 409)
            _require_operations_open()
            receipt = NativePaymentReceipt.objects.create(
                source=source_text,
                reference=reference_text,
                amount=amount_value,
                currency=currency_text,
                value_date=date_value,
                actor=actor if getattr(actor, "pk", None) else None,
            )
            NativeReceiptSource.objects.get_or_create(source=source_text)
            append_reconciliation_audit(
                action=str(AuditEvent.Action.NATIVE_PAYMENT_RECEIPT_RECORDED),
                actor=actor,
                target_type="native_payment_receipt",
                target_id=str(receipt.pk),
                target_repr=f"receipt {receipt.pk}",
                metadata={
                    "amount": _money_text(amount_value),
                    "currency": currency_text,
                    "value_date": date_value.isoformat(),
                    **({"bank_overlap_reviewed": True} if bank_overlap else {}),
                },
                request=request,
            )
            return cast(NativePaymentReceipt, receipt)
    except IntegrityError:
        existing = _lookup()
        if existing is not None and _matches(existing):
            return existing
        raise ReconciliationRejected("receipt_identity_conflict", 409) from None


# ---------------------------------------------------------------------------
# Allocation preview / confirmation
# ---------------------------------------------------------------------------


def preview_allocation(
    *,
    actor: Any,
    receipt_id: Any,
    documents: Any,
    amounts: Any,
    request: Any = None,
) -> AllocationPreview:
    _require_boundary()
    _require_permission(actor, ALLOCATE_PERMISSION, "reconciliation_forbidden")
    receipt = _receipt_in_current_scope(receipt_id)
    if receipt.classifications.values_list("kind", flat=True).first() == "other":
        raise ReconciliationRejected("stale_preview", 409)
    raw_document_ids = [
        _parse_pk(raw, code="selection_invalid") for raw in list(documents or [])
    ]
    doc_map = _scope_documents(raw_document_ids, receipt)
    _require_receipt_value_date(receipt)
    selections = _parse_selection(documents, amounts)
    docs = [doc_map[document_id] for document_id, _amount in selections]
    records = {
        document.billing_record_id: document.billing_record for document in docs
    }
    remaining = receipt_remaining(receipt)
    total = Decimal("0.00")
    planned: list[PlannedAllocation] = []
    for document_id, amount in selections:
        document = doc_map[document_id]
        record = records[document.billing_record_id]
        _require_eligible(document, record, receipt)
        outstanding_value = _safe_outstanding(document)
        if outstanding_value <= Decimal("0.00") or amount > outstanding_value:
            raise ReconciliationRejected("insufficient_outstanding", 409)
        total = _money(total + amount)
        planned.append(
            PlannedAllocation(
                document=document,
                amount=amount,
                outstanding_before=outstanding_value,
                outstanding_after=_money(outstanding_value - amount),
            )
        )
    if total > remaining:
        raise ReconciliationRejected("insufficient_receipt_funds", 409)
    remainder_after = _money(remaining - total)
    operation_id = _operation_id()
    state = _allocation_state(
        actor=actor,
        operation_id=operation_id,
        receipt=receipt,
        selections=selections,
        documents=doc_map,
        records=records,
    )
    payload = {
        "version": 1,
        "scope": "allocation",
        "actor": actor.pk,
        "operation_id": operation_id,
        "receipt": receipt.pk,
        "selection": [
            [document_id, _money_text(amount)] for document_id, amount in selections
        ],
        "state_hash": _fingerprint(state),
    }
    token = _sign(payload, ALLOCATION_PREVIEW_SALT)
    return AllocationPreview(
        receipt=receipt,
        planned=tuple(planned),
        total=total,
        receipt_remaining_before=remaining,
        receipt_remaining_after=remainder_after,
        token=token,
        operation_id=operation_id,
    )


def _operation_id() -> str:
    from secrets import token_hex

    return token_hex(16)


def _lock_affected_records(record_ids: list[int]) -> dict[int, BillingRecord]:
    rows = list(
        BillingRecord.objects.select_for_update(of=("self",))
        .filter(pk__in=record_ids)
        .order_by("pk")
    )
    if len(rows) != len(record_ids):
        raise _scope_not_found()
    return {row.pk: row for row in rows}


def _lock_affected_documents(
    doc_ids: list[int], records: dict[int, BillingRecord]
) -> dict[int, NativeInvoiceDocument]:
    rows = list(
        NativeInvoiceDocument.objects.select_for_update(of=("self",))
        .filter(pk__in=doc_ids)
        .order_by("pk")
    )
    if len(rows) != len(doc_ids):
        raise _scope_not_found()
    result: dict[int, NativeInvoiceDocument] = {}
    for document in rows:
        if document.billing_record_id not in records:
            raise _scope_not_found()
        # Keep the locked parent instance as the cached relation target; this
        # does not save or mutate the immutable document.
        document.billing_record = records[document.billing_record_id]
        result[document.pk] = document
    return result


def _lock_materialized_invoices(record_ids: list[int]) -> list[BillingInvoice]:
    """Lock materialized installment rows whose provider marks scope checks read.

    Provider sync jobs update these rows directly, so the BillingRecord parent
    lock alone is not sufficient to keep the eligibility read stable. They are
    locked in ascending primary key after the parent records and documents and
    before the receipt row.
    """
    if not record_ids:
        return []
    return list(
        BillingInvoice.objects.select_for_update(of=("self",))
        .filter(billing_record_id__in=record_ids)
        .order_by("pk")
    )


def _lock_receipt(receipt_id: int) -> NativePaymentReceipt:
    receipt = (
        NativePaymentReceipt.objects.select_for_update(of=("self",))
        .filter(pk=receipt_id)
        .first()
    )
    if receipt is None:
        raise _scope_not_found()
    return cast(NativePaymentReceipt, receipt)


def _active_receipt_document_ids(
    allocations: list[NativePaymentAllocation],
    reversals: list[NativePaymentAllocationReversal],
    receipt_id: int,
) -> list[int]:
    reversed_allocation_ids = {row.allocation_id for row in reversals}
    return sorted(
        {
            allocation.document_id
            for allocation in allocations
            if allocation.receipt_id == receipt_id
            and allocation.pk not in reversed_allocation_ids
        }
    )


def _lock_dependent_rows(
    *, receipt_id: int, doc_ids: list[int]
) -> tuple[list[NativePaymentAllocation], list[NativePaymentAllocationReversal]]:
    list(
        NativeInvoiceCorrection.objects.select_for_update(of=("self",))
        .filter(document_id__in=doc_ids)
        .order_by("pk")
    )
    allocations = list(
        NativePaymentAllocation.objects.select_for_update(of=("self",))
        .filter(Q(receipt_id=receipt_id) | Q(document_id__in=doc_ids))
        .order_by("pk")
    )
    allocation_ids = [row.pk for row in allocations]
    reversals: list[NativePaymentAllocationReversal] = []
    if allocation_ids:
        reversals = list(
            NativePaymentAllocationReversal.objects.select_for_update(of=("self",))
            .filter(allocation_id__in=allocation_ids)
            .order_by("pk")
        )
    return allocations, reversals


def confirm_allocation(
    *,
    actor: Any,
    token: Any,
    receipt_id: Any,
    documents: Any,
    amounts: Any,
    operation_id: Any,
    request: Any = None,
    verify_locked: Callable[[NativePaymentReceipt, dict[str, Any]], None] | None = None,
) -> tuple[NativePaymentAllocation, ...]:
    _require_boundary()
    _require_permission(actor, ALLOCATE_PERMISSION, "reconciliation_forbidden")
    payload = _load_token(token, ALLOCATION_PREVIEW_SALT, "allocation")
    if payload.get("actor") != getattr(actor, "pk", None):
        raise ReconciliationRejected("preview_actor_mismatch", 409)
    token_operation = payload.get("operation_id")
    if (
        not isinstance(operation_id, str)
        or not operation_id
        or operation_id != token_operation
    ):
        raise ReconciliationRejected("operation_mismatch", 409)
    posted_receipt = _parse_pk(receipt_id, code="receipt_invalid")
    if payload.get("receipt") != posted_receipt:
        raise ReconciliationRejected("preview_scope_mismatch", 409)
    posted_selection = _parse_selection(documents, amounts)
    token_selection = _token_selection(payload)
    if posted_selection != token_selection:
        raise ReconciliationRejected("payload_mismatch", 409)
    state_hash = payload.get("state_hash")
    if not isinstance(state_hash, str) or not state_hash:
        raise ReconciliationRejected("preview_token", 400)

    _receipt_in_current_scope(posted_receipt)
    doc_ids = [document_id for document_id, _amount in posted_selection]
    # Discover every active receipt-allocation parent plus the requested
    # targets before acquiring any lock, so the ascending record/document
    # order below covers the whole current receipt scope.
    active_links = list(
        NativePaymentAllocation.objects.filter(
            receipt_id=posted_receipt, reversal__isnull=True
        ).values_list("document_id", "document__billing_record_id")
    )
    all_doc_ids = sorted(
        set(doc_ids) | {doc_id for doc_id, _record_id in active_links}
    )
    pointers = list(
        NativeInvoiceDocument.objects.filter(pk__in=all_doc_ids)
        .values_list("pk", "billing_record_id")
        .order_by("pk")
    )
    if len(pointers) != len(all_doc_ids):
        raise _scope_not_found()
    pointer_map = {pk: record_id for pk, record_id in pointers}
    record_ids = sorted(
        {pointer_map[doc_id] for doc_id in all_doc_ids}
        | {record_id for _doc_id, record_id in active_links}
    )

    with transaction.atomic():
        _require_boundary()
        _require_permission(actor, ALLOCATE_PERMISSION, "reconciliation_forbidden")
        records = _lock_affected_records(record_ids)
        doc_map = _lock_affected_documents(all_doc_ids, records)
        _lock_materialized_invoices(record_ids)
        receipt = _lock_receipt(posted_receipt)
        if receipt.classifications.values_list("kind", flat=True).first() == "other":
            raise ReconciliationRejected("stale_preview", 409)
        allocations, reversals = _lock_dependent_rows(
            receipt_id=receipt.pk, doc_ids=all_doc_ids
        )
        _require_receipt_source(receipt)
        active_doc_ids = _active_receipt_document_ids(
            allocations, reversals, receipt.pk
        )
        for active_doc_id in active_doc_ids:
            if active_doc_id not in doc_map:
                raise _stale_receipt_scope()
            if doc_map[active_doc_id].billing_record_id not in records:
                raise _stale_receipt_scope()
        for check_doc_id in sorted(set(active_doc_ids) | set(doc_ids)):
            document = doc_map.get(check_doc_id)
            if document is None:
                raise _scope_not_found()
            record = records.get(document.billing_record_id)
            if record is None:
                raise _scope_not_found()
            _require_eligible(document, record, receipt)
        _require_receipt_value_date(receipt)
        state = _allocation_state(
            actor=actor,
            operation_id=operation_id,
            receipt=receipt,
            selections=posted_selection,
            documents=doc_map,
            records=records,
        )
        if _fingerprint(state) != state_hash:
            raise ReconciliationRejected("stale_preview", 409)
        if verify_locked is not None:
            verify_locked(receipt, state)
        remaining = receipt_remaining(receipt)
        total = Decimal("0.00")
        for document_id, amount in posted_selection:
            document = doc_map[document_id]
            outstanding_value = _safe_outstanding(document)
            if outstanding_value <= Decimal("0.00") or amount > outstanding_value:
                raise ReconciliationRejected("insufficient_outstanding", 409)
            total = _money(total + amount)
        if total > remaining:
            raise ReconciliationRejected("insufficient_receipt_funds", 409)
        _require_operations_open()
        created: list[NativePaymentAllocation] = []
        for document_id, amount in posted_selection:
            created.append(
                NativePaymentAllocation.objects.create(
                    receipt=receipt,
                    document=doc_map[document_id],
                    amount=amount,
                    actor=actor if getattr(actor, "pk", None) else None,
                )
            )
        append_reconciliation_audit(
            action=str(AuditEvent.Action.NATIVE_PAYMENT_ALLOCATED),
            actor=actor,
            target_type="native_payment_receipt",
            target_id=str(receipt.pk),
            target_repr=f"receipt {receipt.pk}",
            metadata={
                "amount": _money_text(total),
                "currency": receipt.currency,
                "allocation_count": len(created),
                "document_ids": [document_id for document_id, _amount in posted_selection],
            },
            request=request,
        )
        return tuple(created)


# ---------------------------------------------------------------------------
# Reversal preview / confirmation
# ---------------------------------------------------------------------------


def preview_reversal(
    *,
    actor: Any,
    receipt_id: Any,
    allocation_id: Any,
    reason: Any,
    request: Any = None,
) -> ReversalPreview:
    _require_boundary()
    _require_permission(actor, REVERSE_PERMISSION, "reconciliation_forbidden")
    rid = _parse_pk(receipt_id, code="receipt_invalid")
    aid = _parse_pk(allocation_id, code="allocation_invalid")
    receipt = _receipt_in_current_scope(rid)
    allocation = (
        NativePaymentAllocation.objects.select_related("document__billing_record")
        .filter(pk=aid)
        .first()
    )
    if allocation is None:
        raise _scope_not_found()
    if allocation.receipt_id != receipt.pk:
        raise _scope_not_found()
    document = allocation.document
    record = document.billing_record
    _require_eligible(document, record, receipt)
    reason_text = _normalize_reason(reason)
    if NativePaymentAllocationReversal.objects.filter(allocation_id=allocation.pk).exists():
        raise ReconciliationRejected("allocation_already_reversed", 409)
    operation_id = _operation_id()
    state = _reversal_state(
        actor=actor,
        operation_id=operation_id,
        receipt=receipt,
        allocation=allocation,
        document=document,
        record=record,
        reason=reason_text,
    )
    payload = {
        "version": 1,
        "scope": "reversal",
        "actor": actor.pk,
        "operation_id": operation_id,
        "receipt": receipt.pk,
        "allocation": allocation.pk,
        "reason": reason_text,
        "state_hash": _fingerprint(state),
    }
    token = _sign(payload, REVERSAL_PREVIEW_SALT)
    return ReversalPreview(
        receipt=receipt,
        allocation=allocation,
        reason=reason_text,
        token=token,
        operation_id=operation_id,
    )


def confirm_reversal(
    *,
    actor: Any,
    token: Any,
    receipt_id: Any,
    allocation_id: Any,
    reason: Any,
    operation_id: Any,
    request: Any = None,
) -> NativePaymentAllocationReversal:
    _require_boundary()
    _require_permission(actor, REVERSE_PERMISSION, "reconciliation_forbidden")
    payload = _load_token(token, REVERSAL_PREVIEW_SALT, "reversal")
    if payload.get("actor") != getattr(actor, "pk", None):
        raise ReconciliationRejected("preview_actor_mismatch", 409)
    token_operation = payload.get("operation_id")
    if (
        not isinstance(operation_id, str)
        or not operation_id
        or operation_id != token_operation
    ):
        raise ReconciliationRejected("operation_mismatch", 409)
    posted_receipt = _parse_pk(receipt_id, code="receipt_invalid")
    posted_allocation = _parse_pk(allocation_id, code="allocation_invalid")
    if (
        payload.get("receipt") != posted_receipt
        or payload.get("allocation") != posted_allocation
    ):
        raise ReconciliationRejected("preview_scope_mismatch", 409)
    _receipt_in_current_scope(posted_receipt)
    reason_text = _normalize_reason(reason)
    token_reason = payload.get("reason")
    if not isinstance(token_reason, str) or token_reason != reason_text:
        raise ReconciliationRejected("payload_mismatch", 409)
    state_hash = payload.get("state_hash")
    if not isinstance(state_hash, str) or not state_hash:
        raise ReconciliationRejected("preview_token", 400)

    pointer = (
        NativePaymentAllocation.objects.filter(pk=posted_allocation)
        .values_list(
            "pk", "receipt_id", "document_id", "document__billing_record_id"
        )
        .first()
    )
    if pointer is None:
        raise _scope_not_found()
    _pk, pointer_receipt_id, document_id, record_id = pointer
    if pointer_receipt_id != posted_receipt:
        raise _scope_not_found()
    active_links = list(
        NativePaymentAllocation.objects.filter(
            receipt_id=posted_receipt, reversal__isnull=True
        ).values_list("document_id", "document__billing_record_id")
    )
    all_doc_ids = sorted(
        {document_id} | {doc_id for doc_id, _record_id in active_links}
    )
    pointers = list(
        NativeInvoiceDocument.objects.filter(pk__in=all_doc_ids)
        .values_list("pk", "billing_record_id")
        .order_by("pk")
    )
    if len(pointers) != len(all_doc_ids) or document_id not in {
        pk for pk, _record_id in pointers
    }:
        raise _scope_not_found()
    pointer_map = {pk: target_record_id for pk, target_record_id in pointers}
    record_ids = sorted(
        {record_id}
        | {pointer_map[doc_id] for doc_id in all_doc_ids}
        | {target_record_id for _doc_id, target_record_id in active_links}
    )

    with transaction.atomic():
        _require_boundary()
        _require_permission(actor, REVERSE_PERMISSION, "reconciliation_forbidden")
        records = _lock_affected_records(record_ids)
        doc_map = _lock_affected_documents(all_doc_ids, records)
        _lock_materialized_invoices(record_ids)
        receipt = _lock_receipt(posted_receipt)
        allocations, reversals = _lock_dependent_rows(
            receipt_id=receipt.pk, doc_ids=all_doc_ids
        )
        _require_receipt_source(receipt)
        allocation = next(
            (row for row in allocations if row.pk == posted_allocation), None
        )
        if allocation is None:
            raise _scope_not_found()
        if (
            allocation.receipt_id != receipt.pk
            or allocation.document_id != document_id
        ):
            raise _scope_not_found()
        active_doc_ids = _active_receipt_document_ids(
            allocations, reversals, receipt.pk
        )
        for active_doc_id in active_doc_ids:
            if active_doc_id not in doc_map:
                raise _stale_receipt_scope()
            if doc_map[active_doc_id].billing_record_id not in records:
                raise _stale_receipt_scope()
        for check_doc_id in sorted(set(active_doc_ids) | {document_id}):
            document = doc_map.get(check_doc_id)
            if document is None:
                raise _scope_not_found()
            record = records.get(document.billing_record_id)
            if record is None:
                raise _scope_not_found()
            _require_eligible(document, record, receipt)
        document = doc_map[document_id]
        record = records[document.billing_record_id]
        state = _reversal_state(
            actor=actor,
            operation_id=operation_id,
            receipt=receipt,
            allocation=allocation,
            document=document,
            record=record,
            reason=reason_text,
        )
        if _fingerprint(state) != state_hash:
            raise ReconciliationRejected("stale_preview", 409)
        if NativePaymentAllocationReversal.objects.filter(
            allocation_id=allocation.pk
        ).exists():
            raise ReconciliationRejected("allocation_already_reversed", 409)
        _require_operations_open()
        reversal = NativePaymentAllocationReversal.objects.create(
            allocation=allocation,
            actor=actor if getattr(actor, "pk", None) else None,
            reason=reason_text,
        )
        append_reconciliation_audit(
            action=str(AuditEvent.Action.NATIVE_PAYMENT_ALLOCATION_REVERSED),
            actor=actor,
            target_type="native_payment_allocation_reversal",
            target_id=str(reversal.pk),
            target_repr=f"reversal {reversal.pk}",
            metadata={
                "amount": _money_text(allocation.amount),
                "allocation_id": allocation.pk,
                "receipt_id": receipt.pk,
                "document_id": document.pk,
            },
            request=request,
        )
        return cast(NativePaymentAllocationReversal, reversal)
