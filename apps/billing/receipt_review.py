"""Rebuildable receipt worklist. Only staff decisions are durable.

Cache membership, never bank text or payer identifiers. A detail view re-reads
current evidence. A decision bypasses the index and checks the signed state.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from time import monotonic
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Max, Count
from django.utils import timezone
from django.utils.crypto import salted_hmac, constant_time_compare

from apps.agreements.models import Agreement
from apps.core.models import AuditEvent
from . import (
    models as m,
    native_reconciliation as ledger,
    native_statement_import as bank,
)
from . import receipt_intelligence, statement_details
from .receipt_matching import matching_session


class Rejected(Exception):
    pass


def allowed(actor):
    return ledger.reconciliation_boundary_open() and ledger.user_can_allocate(actor)


@dataclass
class Index:
    open_ids: set[int] = field(default_factory=set)
    invoice_ids: set[int] = field(default_factory=set)
    consecutive: dict[int, int] = field(default_factory=dict)


_cached: tuple[str, float, Index] | None = None


def _version(actor):
    # Append-only evidence plus mutable records and retention boundaries.
    tables = (
        m.NativeInvoiceDocument,
        m.NativePaymentReceipt,
        m.NativePaymentAllocation,
        m.NativePaymentAllocationReversal,
        m.NativeInvoiceCorrection,
        m.NativeInvoicePaymentEvidence,
        m.NativeReceiptClassification,
        m.NativeReceiptReview,
        m.NativeStatementEntry,
        m.NativePayerLink,
    )
    state = [
        table.objects.aggregate(last=Max("pk"), count=Count("pk")) for table in tables
    ]
    state.extend(
        [
            m.NativeStatementOriginal.objects.filter(
                expires_at__gt=timezone.now()
            ).aggregate(count=Count("pk"), last=Max("pk")),
            m.NativePayerLink.objects.aggregate(
                last=Max("revoked_at"), consent=Max("created_at")
            ),
            m.BillingRecord.objects.aggregate(last=Max("updated_at")),
            Agreement.objects.exclude(agreement_number__isnull=True).aggregate(
                count=Count("pk"), last=Max("updated_at")
            ),
            timezone.localdate(timezone=ZoneInfo("Europe/Riga")),
            actor.pk,
            bank.user_can_import(actor),
            bank.user_can_view_bank_details(actor),
            ledger.configured_sources(),
            bank.configured_accounts(),
            settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS,
            bank.statement_boundary_open(),
            settings.NATIVE_INVOICE_SERIES,
            settings.NATIVE_INVOICE_ANNUAL_ROLLOVER,
            settings.W2_PAYER_KEY,
            settings.W2_EXCESS_MIN,
            settings.W2_EXCESS_RATIO,
            settings.W2_REVIEW_DAYS,
        ]
    )
    return ledger._fingerprint({"state": state})


def _evaluate(receipt):
    latest = next(iter(receipt.classifications.all()), None)
    if latest and latest.action == "other":
        return None
    if any(
        not ledger.document_eligible_for_receipt(
            a.document, a.document.billing_record, receipt
        )
        for a in receipt.allocations.filter(reversal__isnull=True).select_related(
            "document__billing_record"
        )
    ):
        return None
    payer, purpose = getattr(receipt, "match_text", ("", ""))
    result = receipt_intelligence.evaluate(
        receipt,
        payer,
        purpose,
        getattr(receipt, "invoice_refs", ()),
    )
    if (
        latest
        and latest.action == "import"
        and (
            latest.document_id != result["classification"].get("document")
            or latest.kind != result["classification"]["kind"]
        )
    ):
        result["changed_from"] = latest.reason
    result["allocated"] = receipt.amount - result["remaining"]
    result["version"] = latest.pk if latest else 0
    return result


def _finish(actor, receipt, result, previous):
    if not result:
        return None
    result.update(token="", decision="")
    if (
        previous
        and getattr(receipt, "payer_digest", None)
        and result["payer_members"]
        and result["remaining"] > 0
    ):
        result["reasons"].append("Divi secīgi maksājumi ar nesadalītu atlikumu")
    if not result["reasons"]:
        return result
    doc = result["document"]
    alternatives = [(d.pk, d.outstanding) for d in result["alternatives"]]
    state = ledger._fingerprint(
        dict(
            receipt=receipt.pk,
            document=doc.pk if doc else None,
            balance=result["outstanding"],
            remaining=result["remaining"],
            reasons=result["reasons"],
            members=result["payer_members"],
            alternatives=alternatives,
            previous=previous,
            version=result["version"],
            allocations=list(
                receipt.allocations.filter(reversal__isnull=True)
                .order_by("pk")
                .values_list("pk", flat=True)
            ),
        )
    )
    result["fingerprint"] = state
    decision = (
        m.NativeReceiptReview.objects.filter(receipt=receipt).order_by("-pk").first()
    )
    if decision and decision.fingerprint == state:
        result.update(decision=decision.action, reasons=[])
    else:
        result["token"] = salted_hmac(
            "w2.receipt.review",
            f"{actor.pk}/{state}/{decision.pk if decision else 0}",
            algorithm="sha256",
        ).hexdigest()
    return result


def _scan(actor, target=None):
    rows = list(
        m.NativePaymentReceipt.objects.filter(
            source__in=ledger.configured_sources(), currency="EUR"
        )
        .prefetch_related("classifications")
        .order_by("value_date", "pk")
    )
    statement_details.attach(actor, rows)
    previous: dict[str, int] = {}
    index = Index()
    selected = None
    with matching_session():
        for receipt in rows:
            result = _evaluate(receipt)
            digest = getattr(receipt, "payer_digest", None)
            if result and result["classification"]["kind"] == "invoice":
                index.invoice_ids.add(receipt.pk)
            if (
                digest
                and result
                and result["payer_members"]
                and receipt.pk in index.invoice_ids
                and result["remaining"] > Decimal("0")
            ):
                if digest in previous:
                    index.consecutive[receipt.pk] = previous[digest]
            result = _finish(actor, receipt, result, index.consecutive.get(receipt.pk))
            if digest:
                previous.pop(digest, None)
                if (
                    result
                    and receipt.pk in index.invoice_ids
                    and result["remaining"] > 0
                    and not result["decision"]
                ):
                    previous[digest] = receipt.pk
            if result and result["reasons"]:
                index.open_ids.add(receipt.pk)
            if receipt.pk == target:
                selected = result
    return index, selected


def worklist(actor, force=False):
    global _cached
    if not allowed(actor):
        return Index()
    version = _version(actor)
    cached = _cached
    if not force and cached and cached[0] == version and monotonic() < cached[1]:
        return cached[2]
    index, _ = _scan(actor)
    if not transaction.get_connection().in_atomic_block:
        _cached = (version, monotonic() + 300, index)
    return index


def refresh(actor):
    if not allowed(actor):
        raise Rejected
    return worklist(actor, force=True)


def inspect_receipt(actor, receipt, index=None):
    if (
        not allowed(actor)
        or receipt.source not in ledger.configured_sources()
        or receipt.currency != "EUR"
    ):
        return None
    if index is None:
        index = worklist(actor)
    return _finish(
        actor, receipt, _evaluate(receipt), index.consecutive.get(receipt.pk)
    )


@transaction.atomic
def decide(actor, receipt_id, token, action, reason):
    if (
        not allowed(actor)
        or action not in ("advance", "dismiss")
        or reason not in ("advance", "split", "verified")
    ):
        raise Rejected
    try:
        pk = ledger.parse_primary_key(receipt_id)
    except ledger.ReconciliationRejected as exc:
        raise Rejected from exc
    # Discover dependencies before taking row locks. A changed evidence
    # generation (including another decision on a preceding receipt) forces
    # a retry. Never hold parent locks during the historical scan.
    scope = m.NativePaymentReceipt.objects.filter(
        source__in=ledger.configured_sources(), currency="EUR"
    )
    if not scope.filter(pk=pk).exists():
        raise Rejected
    version = _version(actor)
    index, preview = _scan(actor, pk)
    if (
        not preview
        or not preview["token"]
        or not constant_time_compare(preview["token"], token)
    ):
        raise Rejected
    ids = {d.pk for d in preview["alternatives"]}
    if preview["document"]:
        ids.add(preview["document"].pk)
    ids.update(
        m.NativePaymentAllocation.objects.filter(
            receipt_id=pk, reversal__isnull=True
        ).values_list("document_id", flat=True)
    )
    parents = m.NativeInvoiceDocument.objects.filter(pk__in=ids).values_list(
        "billing_record_id", flat=True
    )
    records = ledger._lock_affected_records(sorted(set(parents)))
    ledger._lock_affected_documents(sorted(ids), records)
    ledger._lock_materialized_invoices(sorted(records))
    receipt = scope.select_for_update().filter(pk=pk).first()
    if not receipt:
        raise Rejected
    statement_details.attach(actor, [receipt])
    result = inspect_receipt(actor, receipt, index)
    if (
        not result
        or not constant_time_compare(result["token"], token)
        or _version(actor) != version
    ):
        raise Rejected
    if action == "advance":
        if result["remaining"] <= 0:
            raise Rejected
        reason = "advance"
    elif reason == "advance":
        raise Rejected
    ledger._require_operations_open()
    decision = m.NativeReceiptReview.objects.create(
        receipt_id=pk,
        actor=actor,
        fingerprint=result["fingerprint"],
        action=action,
        reason=reason,
    )
    AuditEvent.objects.create(
        action=AuditEvent.Action.NATIVE_RECEIPT_REVIEW,
        actor=actor,
        target_type="native_receipt_review",
        target_id=str(decision.pk),
        target_repr="receipt review",
        metadata={"action": action, "reason": reason},
    )
