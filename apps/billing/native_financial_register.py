"""Local TEST-only financial register and redacted CSV export (W2 D6).

The register is a *read-only projection* over the durable D4/D5 evidence:
issued :class:`~apps.billing.models.NativeInvoiceDocument` rows, their
:class:`~apps.billing.models.NativeInvoiceCorrection` credits/voids, the
:class:`~apps.billing.models.NativePaymentReceipt` ledger and its
:class:`~apps.billing.models.NativePaymentAllocation` /
:class:`~apps.billing.models.NativePaymentAllocationReversal` allocators.
Nothing here writes financial evidence, calls a provider, parses a bank
statement or exposes a mutation endpoint.

Owner-approved local decisions (D6, synthetic TEST only):

* ``start``/``end`` are inclusive ``Europe/Riga`` calendar dates. ``as_of`` is
  an exact inclusive offset-aware instant.
* A receipt movement is dated by its bank ``value_date`` but is *known* only
  from its durable ``created_at``. Invoices, credits, voids, allocations and
  reversals are both dated and known by their durable ``created_at``
  (interpreted in ``Europe/Riga`` for date selection). A legacy allocation
  or reversal recorded before its receipt value date uses that value date
  for recognition, while preserving its original recorded timestamp.
* Opening is the state immediately before ``start``; closing is the state
  through the earlier of ``end`` and the ``as_of`` local date. Every loaded
  row is already bounded by ``created_at <= as_of``, so the historical
  knowledge bound is never widened by a period edge.
* Movement rows belong to ``start`` through the earlier of ``end`` and the
  ``as_of`` local date, so per-row sums always reconcile with the balance rows.
* The CSV has one redacted row per movement with the fixed columns
  ``type,evidence_id,linked_id,effective_date,recorded_at,currency,amount``;
  signed amounts are positive for receipts/invoices/allocations and negative
  for credits, voids and allocation reversals. ``opening_balance`` and
  ``closing_balance`` rows carry a measure name in ``evidence_id`` so a reader
  can reconstruct the balances without trusting the UI.
* Quarantine rows include configured TEST fixtures and statement exceptions
  still open at the as-of instant. They never contribute
  to any ledger balance and are shown/exported separately.
* The report/export are private and never include names, personal
  identifiers, bank references, account numbers or free text.

The frozen test seams are :func:`append_register_export_audit` (a failing
audit must prevent the download) and :func:`after_register_snapshot` (called
once after a consistent database snapshot is fixed). Neither is reachable
over HTTP.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, cast

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Exists, OuterRef
from django.utils import dateparse, timezone

from apps.billing.models import (
    NativeInvoiceCorrection,
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentAllocationReversal,
    NativePaymentReceipt,
    NativeReceiptSource,
    NativeQuarantineDecision,
    NativeStatementImport,
    NativeStatementQuarantine,
)
from apps.billing.native_balances import RIGA as RIGA
from apps.core.models import AuditEvent

CURRENCY = "EUR"

VIEW_PERMISSION = "billing.view_native_financial_register"
EXPORT_PERMISSION = "billing.export_native_financial_register"

EXPORTED_ACTION = "native_financial_register_exported"
TARGET_TYPE = "native_financial_register"

MOVEMENT_COLUMNS = (
    "type",
    "evidence_id",
    "linked_id",
    "effective_date",
    "recorded_at",
    "currency",
    "amount",
)

#: Ledger measures that receive opening/closing balance rows in the export.
MEASURES = ("receipts", "allocations", "unallocated", "outstanding")

TYPE_ORDER = {
    "receipt": 0,
    "invoice": 1,
    "credit": 2,
    "void": 3,
    "allocation": 4,
    "allocation_reversal": 5,
    "quarantine": 6,
    "opening_balance": 7,
    "closing_balance": 8,
}

_CENTS = Decimal("0.01")
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
#: Quarantine identifiers are opaque process-owned tokens. The conservative
#: charset makes CSV formula injection (leading ``= + - @``, tab or CR), control
#: characters and free text impossible by construction.
_QUARANTINE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,254}$")


class RegisterRejected(Exception):
    """A controlled refusal raised before any report bytes are produced."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def _money(value: Any) -> Decimal:
    amount = value if isinstance(value, Decimal) else Decimal(str(value))
    if not amount.is_finite():
        raise RegisterRejected("invalid_amount", 400)
    return amount.quantize(_CENTS, rounding=ROUND_HALF_UP)


def money_text(value: Any) -> str:
    """Signed two-decimal EUR text, always dot separated."""
    return f"{_money(value):.2f}"


def _optional_money(value: Any) -> Decimal | None:
    """Two-decimal money for process-owned fixture input, or None if unusable.

    Never raises: a malformed fixture amount must not turn a report into a 500.
    """
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
        if not amount.is_finite() or amount < 0:
            return None
        return _money(amount)
    except (ArithmeticError, TypeError, ValueError):
        return None


def _optional_instant(value: Any) -> datetime | None:
    """An offset-aware instant for process-owned fixture input, or None."""
    if not isinstance(value, str):
        return None
    try:
        parsed = dateparse.parse_datetime(value.strip())
        if parsed is None or parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        parsed.astimezone(RIGA)
    except (ArithmeticError, OSError, TypeError, ValueError):
        return None
    return cast(datetime, parsed)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _riga_date(value: datetime) -> date:
    return value.astimezone(RIGA).date()


# ---------------------------------------------------------------------------
# Configuration, capability and bounds
# ---------------------------------------------------------------------------


def register_enabled() -> bool:
    """The explicit local TEST gate; absent or false means closed."""
    return bool(getattr(settings, "NATIVE_INVOICE_TEST_REGISTER_ENABLED", False))


def _staff_capability(user: Any, permission: str) -> bool:
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "is_staff", False)
        and user.has_perm(permission)
    )


def user_can_view(user: Any) -> bool:
    """Active staff holding the dedicated register view permission."""
    return _staff_capability(user, VIEW_PERMISSION)


def user_can_export(user: Any) -> bool:
    """Active staff holding the dedicated register export permission.

    Export deliberately does not imply view (and vice versa): the two
    capabilities are independent and both are checked per request.
    """
    return _staff_capability(user, EXPORT_PERMISSION)


@dataclass(frozen=True)
class Bounds:
    start: date
    end: date
    as_of: datetime

    @property
    def closing_date(self) -> date:
        """The effective end of the reported state: earlier of end and as_of."""
        return min(self.end, _riga_date(self.as_of))

    @property
    def opening_boundary(self) -> date:
        """State immediately before ``start``."""
        return self.start - timedelta(days=1)


def _parse_date(raw: Any, code: str) -> date:
    if not isinstance(raw, str):
        raise RegisterRejected(code)
    text = raw.strip()
    if not _DATE_PATTERN.match(text):
        raise RegisterRejected(code)
    try:
        value = date.fromisoformat(text)
    except ValueError:
        raise RegisterRejected(code) from None
    # ``date.min`` would underflow the day before ``start`` (the opening bound).
    if value == date.min:
        raise RegisterRejected(code)
    return value


def _parse_instant(raw: Any) -> datetime:
    if not isinstance(raw, str):
        raise RegisterRejected("invalid_as_of")
    try:
        parsed = dateparse.parse_datetime(raw.strip())
    except (TypeError, ValueError):
        raise RegisterRejected("invalid_as_of") from None
    if parsed is None or parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RegisterRejected("invalid_as_of")
    instant = cast(datetime, parsed)
    try:
        instant.astimezone(RIGA)
    except (OverflowError, OSError, ValueError):
        # An extreme offset can push the local conversion outside the datetime
        # range; refuse it instead of leaking a 500.
        raise RegisterRejected("invalid_as_of") from None
    return instant


def parse_bounds(start: Any = None, end: Any = None, as_of: Any = None) -> Bounds:
    """Parse and validate the inclusive period and exact as-of instant.

    Omitted bounds are anchored to the *as-of* Riga date, never the wall clock:
    a historical as-of defaults to the preceding completed Riga month.
    """
    start_date = _parse_date(start, "invalid_start") if start else None
    end_date = _parse_date(end, "invalid_end") if end else None
    instant = _parse_instant(as_of) if as_of else timezone.now()
    as_of_date = _riga_date(instant)

    if start_date is None or end_date is None:
        try:
            previous_month_end = as_of_date.replace(day=1) - timedelta(days=1)
        except OverflowError:
            raise RegisterRejected("invalid_start") from None
        if start_date is None:
            start_date = previous_month_end.replace(day=1)
        if end_date is None:
            end_date = previous_month_end
    if start_date == date.min:
        # ``Bounds.opening_boundary`` subtracts one day; a start on
        # ``date.min`` (explicit or derived from a January year-1 as-of) would
        # raise OverflowError. Fail closed before any report bytes or audit.
        raise RegisterRejected("invalid_start")
    if start_date > end_date:
        raise RegisterRejected("invalid_range")
    if start_date > as_of_date:
        # An explicit start after the as-of Riga date could never produce a
        # coherent snapshot; refuse it before any report bytes or audit exist.
        raise RegisterRejected("start_after_as_of")
    return Bounds(start=start_date, end=end_date, as_of=instant)


# ---------------------------------------------------------------------------
# Quarantine (process-owned synthetic evidence only)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class QuarantineRow:
    id: str
    amount: Decimal
    currency: str
    recorded_at: datetime


def quarantine_rows() -> list[QuarantineRow]:
    """Parse the process-owned quarantine setting, dropping malformed rows.

    There is no HTTP writer and no statement parser: the setting is the only
    source, and an unreadable entry is ignored rather than guessed.
    """
    raw = getattr(settings, "NATIVE_INVOICE_TEST_REGISTER_QUARANTINE", [])
    if not isinstance(raw, (list, tuple)):
        return []
    rows: list[QuarantineRow] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        identifier = item.get("id")
        if not isinstance(identifier, str):
            continue
        if identifier != identifier.strip():
            continue
        if not _QUARANTINE_ID_PATTERN.match(identifier):
            continue
        amount = _optional_money(item.get("amount"))
        if amount is None:
            continue
        currency = item.get("currency")
        if not isinstance(currency, str) or currency.strip().upper() != CURRENCY:
            continue
        raw_recorded = item.get("recorded_at")
        if not isinstance(raw_recorded, str):
            continue
        recorded_at = _optional_instant(raw_recorded)
        if recorded_at is None:
            continue
        rows.append(
            QuarantineRow(
                id=identifier,
                amount=amount,
                currency=CURRENCY,
                recorded_at=recorded_at,
            )
        )
    rows.sort(key=lambda row: (row.recorded_at, row.id))
    return rows


# ---------------------------------------------------------------------------
# Pure evidence rows and snapshot computation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReceiptRow:
    pk: int
    amount: Decimal
    currency: str
    value_date: date
    recorded_at: datetime


@dataclass(frozen=True)
class InvoiceRow:
    pk: int
    amount: Decimal
    currency: str
    recorded_at: datetime


@dataclass(frozen=True)
class CorrectionRow:
    pk: int
    kind: str
    amount: Decimal
    document_id: int | None
    recorded_at: datetime


@dataclass(frozen=True)
class AllocationRow:
    pk: int
    amount: Decimal
    receipt_id: int
    document_id: int
    recorded_at: datetime


@dataclass(frozen=True)
class ReversalRow:
    pk: int
    allocation_id: int
    amount: Decimal
    receipt_id: int
    document_id: int
    recorded_at: datetime


@dataclass(frozen=True)
class Movement:
    type: str
    evidence_id: str
    linked_id: str
    effective_date: date
    recorded_at: str
    currency: str
    amount: Decimal

    @property
    def recorded_instant(self) -> datetime:
        """The actual instant, so mixed UTC offsets still sort chronologically."""
        return datetime.fromisoformat(self.recorded_at)

    def csv_row(self) -> list[str]:
        return [
            self.type,
            self.evidence_id,
            self.linked_id,
            self.effective_date.isoformat(),
            self.recorded_at,
            self.currency,
            money_text(self.amount),
        ]


@dataclass(frozen=True)
class BalanceRow:
    type: str
    measure: str
    effective_date: date
    recorded_at: str
    currency: str
    amount: Decimal

    def csv_row(self) -> list[str]:
        return [
            self.type,
            self.measure,
            "",
            self.effective_date.isoformat(),
            self.recorded_at,
            self.currency,
            money_text(self.amount),
        ]


@dataclass(frozen=True)
class RegisterSnapshot:
    bounds: Bounds
    movements: tuple[Movement, ...]
    quarantine: tuple[Movement, ...]
    balances: dict[str, tuple[Decimal, Decimal]] = field(default_factory=dict)
    totals: dict[str, Decimal] = field(default_factory=dict)


def _in_period(bounds: Bounds, effective: date) -> bool:
    """Movement membership: the reported window, never past the as-of state.

    The window ends at the earlier of ``end`` and the ``as_of`` local date so a
    post-dated receipt can never appear as a movement while being absent from
    the closing balance — the export must always reconcile row sums against
    its ``opening_balance``/``closing_balance`` rows.
    """
    return bounds.start <= effective <= bounds.closing_date


def compute_snapshot(
    bounds: Bounds,
    *,
    receipts: list[ReceiptRow],
    invoices: list[InvoiceRow],
    corrections: list[CorrectionRow],
    allocations: list[AllocationRow],
    reversals: list[ReversalRow],
    quarantine: list[QuarantineRow],
) -> RegisterSnapshot:
    """Project already-loaded evidence into movements, balances and totals.

    Only evidence whose durable recording timestamp is at or before
    ``bounds.as_of`` is known to the report; the bound is re-applied here so a
    caller can never widen a historical report by passing a later row.
    """
    def known(recorded_at: datetime) -> bool:
        return recorded_at <= bounds.as_of

    receipts = [row for row in receipts if known(row.recorded_at)]
    invoices = [row for row in invoices if known(row.recorded_at)]
    corrections = [row for row in corrections if known(row.recorded_at)]
    allocations = [row for row in allocations if known(row.recorded_at)]
    reversals = [row for row in reversals if known(row.recorded_at)]
    quarantine = [row for row in quarantine if known(row.recorded_at)]

    # Earlier candidates could write allocations against post-dated receipts.
    # Preserve the ledger rows and recording instants while deferring their
    # effect on the balances until the underlying receipt can be recognized.
    value_dates = {receipt.pk: receipt.value_date for receipt in receipts}
    allocation_dates = {
        row.pk: max(_riga_date(row.recorded_at), value_dates.get(row.receipt_id, date.min))
        for row in allocations
    }
    reversal_dates = {
        row.pk: max(_riga_date(row.recorded_at), value_dates.get(row.receipt_id, date.min))
        for row in reversals
    }

    movements: list[Movement] = []

    for receipt in receipts:
        if not _in_period(bounds, receipt.value_date):
            continue
        movements.append(
            Movement(
                type="receipt",
                evidence_id=str(receipt.pk),
                linked_id="",
                effective_date=receipt.value_date,
                recorded_at=_iso(receipt.recorded_at),
                currency=receipt.currency or CURRENCY,
                amount=_money(receipt.amount),
            )
        )

    for invoice in invoices:
        effective = _riga_date(invoice.recorded_at)
        if not _in_period(bounds, effective):
            continue
        movements.append(
            Movement(
                type="invoice",
                evidence_id=str(invoice.pk),
                linked_id="",
                effective_date=effective,
                recorded_at=_iso(invoice.recorded_at),
                currency=invoice.currency or CURRENCY,
                amount=_money(invoice.amount),
            )
        )

    for correction in corrections:
        if correction.kind not in {
            NativeInvoiceCorrection.Kind.CREDIT,
            NativeInvoiceCorrection.Kind.VOID,
        }:
            continue
        effective = _riga_date(correction.recorded_at)
        if not _in_period(bounds, effective):
            continue
        movements.append(
            Movement(
                type=correction.kind,
                evidence_id=str(correction.pk),
                linked_id=str(correction.document_id or ""),
                effective_date=effective,
                recorded_at=_iso(correction.recorded_at),
                currency=CURRENCY,
                amount=-_money(correction.amount),
            )
        )

    for allocation in allocations:
        effective = allocation_dates[allocation.pk]
        if not _in_period(bounds, effective):
            continue
        movements.append(
            Movement(
                type="allocation",
                evidence_id=str(allocation.pk),
                linked_id=str(allocation.receipt_id),
                effective_date=effective,
                recorded_at=_iso(allocation.recorded_at),
                currency=CURRENCY,
                amount=_money(allocation.amount),
            )
        )

    for reversal in reversals:
        effective = reversal_dates[reversal.pk]
        if not _in_period(bounds, effective):
            continue
        movements.append(
            Movement(
                type="allocation_reversal",
                evidence_id=str(reversal.pk),
                linked_id=str(reversal.allocation_id),
                effective_date=effective,
                recorded_at=_iso(reversal.recorded_at),
                currency=CURRENCY,
                amount=-_money(reversal.amount),
            )
        )

    quarantine_movements: list[Movement] = []
    for row in quarantine:
        effective = _riga_date(row.recorded_at)
        if not _in_period(bounds, effective):
            continue
        quarantine_movements.append(
            Movement(
                type="quarantine",
                evidence_id=row.id,
                linked_id="",
                effective_date=effective,
                recorded_at=_iso(row.recorded_at),
                currency=row.currency or CURRENCY,
                amount=_money(row.amount),
            )
        )

    balances: dict[str, tuple[Decimal, Decimal]] = {}
    for measure in MEASURES:
        balances[measure] = (
            _measure_at(
                bounds.opening_boundary,
                measure,
                invoices=invoices,
                corrections=corrections,
                allocations=allocations,
                reversals=reversals,
                receipts=receipts,
                allocation_dates=allocation_dates,
                reversal_dates=reversal_dates,
            ),
            _measure_at(
                bounds.closing_date,
                measure,
                invoices=invoices,
                corrections=corrections,
                allocations=allocations,
                reversals=reversals,
                receipts=receipts,
                allocation_dates=allocation_dates,
                reversal_dates=reversal_dates,
            ),
        )

    quarantine_total = _money(
        sum((row.amount for row in quarantine_movements), Decimal("0"))
    )
    totals = {measure: balances[measure][1] for measure in MEASURES}
    totals["quarantine"] = quarantine_total
    totals["quarantine_count"] = Decimal(len(quarantine_movements))

    movements.sort(
        key=lambda row: (
            row.effective_date,
            row.recorded_instant,
            TYPE_ORDER.get(row.type, 99),
            row.evidence_id,
        )
    )
    quarantine_movements.sort(
        key=lambda row: (
            row.effective_date,
            row.recorded_instant,
            row.evidence_id,
        )
    )
    return RegisterSnapshot(
        bounds=bounds,
        movements=tuple(movements),
        quarantine=tuple(quarantine_movements),
        balances=balances,
        totals=totals,
    )


def _measure_at(
    boundary: date,
    measure: str,
    *,
    receipts: list[ReceiptRow],
    invoices: list[InvoiceRow],
    corrections: list[CorrectionRow],
    allocations: list[AllocationRow],
    reversals: list[ReversalRow],
    allocation_dates: dict[int, date],
    reversal_dates: dict[int, date],
) -> Decimal:
    """The cumulative ledger state through ``boundary`` (inclusive)."""
    received = _money(
        sum(
            (receipt.amount for receipt in receipts if receipt.value_date <= boundary),
            Decimal("0"),
        )
    )
    if measure == "receipts":
        return received

    net_allocations = Decimal("0")
    for allocation in allocations:
        if allocation_dates[allocation.pk] <= boundary:
            net_allocations += allocation.amount
    for reversal in reversals:
        if reversal_dates[reversal.pk] <= boundary:
            net_allocations -= reversal.amount
    net_allocations = _money(net_allocations)

    if measure == "allocations":
        return net_allocations
    if measure == "unallocated":
        return _money(received - net_allocations)

    # outstanding: issued amount less credits and net allocations; a voided
    # receivable contributes zero without rewriting the issued document.
    voided_documents = {
        correction.document_id
        for correction in corrections
        if correction.kind == NativeInvoiceCorrection.Kind.VOID
        and correction.document_id is not None
        and _riga_date(correction.recorded_at) <= boundary
    }
    credits: dict[int, Decimal] = {}
    for correction in corrections:
        if correction.kind != NativeInvoiceCorrection.Kind.CREDIT:
            continue
        if correction.document_id is None:
            continue
        if _riga_date(correction.recorded_at) > boundary:
            continue
        credits[correction.document_id] = credits.get(
            correction.document_id, Decimal("0")
        ) + correction.amount
    allocations_by_document: dict[int, Decimal] = {}
    for allocation in allocations:
        if allocation_dates[allocation.pk] > boundary:
            continue
        allocations_by_document[allocation.document_id] = allocations_by_document.get(
            allocation.document_id, Decimal("0")
        ) + allocation.amount
    for reversal in reversals:
        if reversal_dates[reversal.pk] > boundary:
            continue
        allocations_by_document[reversal.document_id] = allocations_by_document.get(
            reversal.document_id, Decimal("0")
        ) - reversal.amount

    total = Decimal("0")
    for invoice in invoices:
        if _riga_date(invoice.recorded_at) > boundary:
            continue
        if invoice.pk in voided_documents:
            continue
        total += (
            _money(invoice.amount)
            - _money(credits.get(invoice.pk, Decimal("0")))
            - _money(allocations_by_document.get(invoice.pk, Decimal("0")))
        )
    return _money(total)


# ---------------------------------------------------------------------------
# Consistent snapshot boundary and fault-injection hooks
# ---------------------------------------------------------------------------


def after_register_snapshot() -> None:
    """Test-only seam, called once after the snapshot is fixed; a no-op here."""
    return None


def _load_snapshot(bounds: Bounds) -> RegisterSnapshot:
    """Load only declared-synthetic, EUR, TEST-scoped evidence.

    The D6 register must never project anything that is not provably local
    synthetic TEST evidence:

    * receipts must belong to a currently configured synthetic source
      (``NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES``) and be EUR;
    * issued documents must carry a canonical ``TEST-*`` series and be EUR;
    * corrections, allocations and reversals are included only when their
      linked receipt/document is itself in scope, so a linked row can never
      leak or tilt a balance for excluded evidence.

    This is a read-scope filter only: nothing is mutated, and historical rows
    for a source removed from configuration stay stored but are not reported.
    """
    from apps.billing import native_corrections, native_reconciliation

    as_of = bounds.as_of
    sources = sorted(native_reconciliation.configured_sources())
    # Keep unconfigured evidence private. A previously authorized import
    # or manual entry must not silently disappear from the reported totals.
    removed_imports = NativeStatementImport.objects.filter(created_at__lte=as_of).exclude(
        source__in=sources
    )
    removed_manual = NativePaymentReceipt.objects.filter(
        created_at__lte=as_of, currency__iexact=CURRENCY,
        source__in=NativeReceiptSource.objects.exclude(source__in=sources).values("source"),
    )
    if removed_imports.exists() or removed_manual.exists():
        raise RegisterRejected("receipt_source_missing", 409)
    receipt_rows = (
        list(
            NativePaymentReceipt.objects.filter(
                created_at__lte=as_of,
                currency__iexact=CURRENCY,
                source__in=sources,
            ).order_by("pk")
        )
        if sources
        else []
    )
    document_rows = [
        row
        for row in NativeInvoiceDocument.objects.filter(
            created_at__lte=as_of, currency__iexact=CURRENCY
        ).order_by("pk")
        if native_corrections.is_test_document(row)
    ]
    receipt_ids = [row.pk for row in receipt_rows]
    document_ids = [row.pk for row in document_rows]
    correction_rows = (
        list(
            NativeInvoiceCorrection.objects.filter(
                created_at__lte=as_of, document_id__in=document_ids
            ).order_by("pk")
        )
        if document_ids
        else []
    )
    allocation_rows = (
        list(
            NativePaymentAllocation.objects.filter(
                created_at__lte=as_of,
                receipt_id__in=receipt_ids,
                document_id__in=document_ids,
            ).order_by("pk")
        )
        if receipt_ids and document_ids
        else []
    )
    allocation_ids = [row.pk for row in allocation_rows]
    reversal_rows = (
        list(
            NativePaymentAllocationReversal.objects.select_related("allocation")
            .filter(created_at__lte=as_of, allocation_id__in=allocation_ids)
            .order_by("pk")
        )
        if allocation_ids
        else []
    )
    durable_quarantine = _durable_quarantine_rows(as_of=as_of, sources=sources)
    return compute_snapshot(
        bounds,
        receipts=[
            ReceiptRow(
                pk=row.pk,
                amount=row.amount,
                currency=CURRENCY,
                value_date=row.value_date,
                recorded_at=row.created_at,
            )
            for row in receipt_rows
        ],
        invoices=[
            InvoiceRow(
                pk=row.pk,
                amount=row.amount,
                currency=CURRENCY,
                recorded_at=row.created_at,
            )
            for row in document_rows
        ],
        corrections=[
            CorrectionRow(
                pk=row.pk,
                kind=row.kind,
                amount=row.amount,
                document_id=row.document_id,
                recorded_at=row.created_at,
            )
            for row in correction_rows
        ],
        allocations=[
            AllocationRow(
                pk=row.pk,
                amount=row.amount,
                receipt_id=row.receipt_id,
                document_id=row.document_id,
                recorded_at=row.created_at,
            )
            for row in allocation_rows
        ],
        reversals=[
            ReversalRow(
                pk=row.pk,
                allocation_id=row.allocation_id,
                amount=row.allocation.amount,
                receipt_id=row.allocation.receipt_id,
                document_id=row.allocation.document_id,
                recorded_at=row.created_at,
            )
            for row in reversal_rows
        ],
        quarantine=quarantine_rows() + durable_quarantine,
    )


def _durable_quarantine_rows(
    *, as_of: datetime, sources: list[str]
) -> list[QuarantineRow]:
    """Durable D7 statement quarantine rows, redacted and as-of bounded."""
    if not sources:
        return []
    terminal = NativeQuarantineDecision.objects.filter(
        quarantine_id=OuterRef("pk"),
        action__in=("link", "record", "ignore"),
        created_at__lte=as_of,
    )
    rows = (
        NativeStatementQuarantine.objects.filter(
            source__in=sources, created_at__lte=as_of
        )
        .annotate(resolved=Exists(terminal))
        .filter(resolved=False)
        .order_by("pk")
    )
    result: list[QuarantineRow] = []
    for row in rows:
        identifier = row.identifier
        if not isinstance(identifier, str) or not _QUARANTINE_ID_PATTERN.match(
            identifier
        ):
            continue
        amount = _optional_money(row.amount)
        if amount is None:
            continue
        currency = (row.currency or "").strip().upper()
        if currency != CURRENCY:
            continue
        result.append(
            QuarantineRow(
                id=identifier,
                amount=amount,
                currency=CURRENCY,
                recorded_at=row.created_at,
            )
        )
    return result


def build_snapshot(bounds: Bounds) -> RegisterSnapshot:
    """Read every measure and movement from one consistent database snapshot.

    On PostgreSQL the read transaction is ``REPEATABLE READ`` and the snapshot
    is established (``SELECT 1``) *before* :func:`after_register_snapshot`, so
    a receipt committed by another connection afterwards cannot appear in only
    one part of the report or export.
    """
    already_atomic = connection.in_atomic_block
    with transaction.atomic():
        with connection.cursor() as cursor:
            if connection.vendor == "postgresql" and not already_atomic:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cursor.execute("SELECT 1")
        after_register_snapshot()
        return _load_snapshot(bounds)


# ---------------------------------------------------------------------------
# CSV rendering and the durable export audit
# ---------------------------------------------------------------------------


def csv_bytes(snapshot: RegisterSnapshot) -> bytes:
    """Render the redacted movement, quarantine and balance rows as CSV."""
    buffer = io.StringIO()
    writer = csv.writer(
        buffer, delimiter=",", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n"
    )
    writer.writerow(MOVEMENT_COLUMNS)
    for movement in snapshot.movements:
        writer.writerow(movement.csv_row())
    for movement in snapshot.quarantine:
        writer.writerow(movement.csv_row())
    recorded_at = _iso(snapshot.bounds.as_of)
    for measure in MEASURES:
        opening, _closing = snapshot.balances[measure]
        writer.writerow(
            BalanceRow(
                type="opening_balance",
                measure=measure,
                effective_date=snapshot.bounds.start,
                recorded_at=recorded_at,
                currency=CURRENCY,
                amount=opening,
            ).csv_row()
        )
    for measure in MEASURES:
        _opening, closing = snapshot.balances[measure]
        writer.writerow(
            BalanceRow(
                type="closing_balance",
                measure=measure,
                effective_date=snapshot.bounds.closing_date,
                recorded_at=recorded_at,
                currency=CURRENCY,
                amount=closing,
            ).csv_row()
        )
    return buffer.getvalue().encode("utf-8")


def export_filename(bounds: Bounds) -> str:
    return f"native-register-{bounds.start.isoformat()}-{bounds.end.isoformat()}.csv"


def append_register_export_audit(
    *,
    actor: Any,
    request: Any,
    bounds: Bounds,
    movement_count: int,
) -> AuditEvent:
    """Append the one durable, redacted audit row for a served export.

    Deliberately not routed through the fail-safe ``record_audit_event``
    helper: D6 requires that a failed audit write prevents the download, so
    the caller lets any exception here abort the response.

    The audit keeps the actor foreign key for accountability but persists no
    identifying or request-derived text at all: no email, username,
    ``actor_label``, IP address, User-Agent or arbitrary request text. Only the
    validated period and the row count are stored. ``request`` remains in the
    signature as the frozen seam's calling contract; it is intentionally never
    read.
    """
    return cast(
        AuditEvent,
        AuditEvent.objects.create(
            action=EXPORTED_ACTION,
            actor=actor if getattr(actor, "pk", None) else None,
            actor_label="",
            target_type=TARGET_TYPE,
            target_id=f"{bounds.start.isoformat()}/{bounds.end.isoformat()}",
            target_repr="native financial register export",
            metadata={
                "start": bounds.start.isoformat(),
                "end": bounds.end.isoformat(),
                "as_of": bounds.as_of.isoformat(),
                "rows": int(movement_count),
            },
            ip_address=None,
            user_agent="",
        ),
    )
