"""Advisory matching for verified statement evidence.

This module never writes allocations or classifications. Callers must obtain text
from authorised statement evidence and avoid persisting it.
"""

import re
from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from .models import NativeInvoiceDocument

from . import native_corrections, native_reconciliation, native_statement_import
from .receipt_matching import classify

_UNVERIFIED_REFERENCE = "Rēķina atsauci nevar droši apstiprināt"


def _reference_conflict(reason: str) -> dict:
    return {"kind": "unknown", "reason": reason, "members": [], "conflict": True}


def check_remembered_payer(classification, document, payer_members):
    if document and payer_members and document.billing_record.member_id not in payer_members:
        return _reference_conflict("Rēķina bērns atšķiras no atcerētā maksātāja")
    return classification


def match(
    payer: str, purpose: str, refs: tuple[str, ...] = ()
) -> tuple[dict, NativeInvoiceDocument | None]:
    document, unsafe_reference = native_statement_import._referenced_document(purpose, refs)
    if unsafe_reference:
        return _reference_conflict(_UNVERIFIED_REFERENCE), None
    result = classify(payer, purpose)
    if document is None:
        return result, None
    # Prefer the frozen ID. A historical invoice may only have a linked
    # member. Never search for other families by bank text or retain codes.
    description = purpose.removeprefix(document.number_display)
    codes = re.findall(r"(?<![0-9])([0-9]{6})-?([0-9]{5})(?![0-9])", description)
    if codes:
        expected = document.member_personal_id or document.billing_record.member.personal_id
        if expected and any(first + last != expected.replace("-", "") for first, last in codes):
            return _reference_conflict(_UNVERIFIED_REFERENCE), None
    members = result.get("members", [])
    if (
        result.get("conflict")
        or result.get("kind") == "other"
        or (members and document.billing_record.member_id not in members)
    ):
        return _reference_conflict("Rēķina atsauce un maksājuma informācija atšķiras"), document
    return {
        "kind": "invoice",
        "reason": "Augsta pārliecība, precīza rēķina atsauce",
        "document": document.pk,
        "members": [document.billing_record.member_id],
    }, document


def evaluate(receipt, payer, purpose, refs=()):
    """Evaluate current outstanding funds using supplied verified row details."""
    from . import payer_memory

    classification, document = match(payer, purpose, tuple(refs))
    # The import decision is durable evidence of an exact invoice reference.
    # It remains usable when the encrypted original has expired.
    if not refs and not purpose.strip() and not payer:
        initial = (
            receipt.classifications.filter(action="import")
            .select_related("document__billing_record")
            .first()
        )
        if initial and initial.kind == "invoice" and not initial.document_id:
            classification = dict(
                kind="invoice", reason=initial.reason, members=initial.members
            )
        if initial and initial.document_id and initial.kind == "invoice":
            candidate = initial.document
            if native_statement_import._has_agreement_reference(candidate.number_display):
                classification = _reference_conflict(_UNVERIFIED_REFERENCE)
            elif native_statement_import._document_eligible_for_review(candidate):
                document = candidate
                classification = {
                    "kind": "invoice",
                    "reason": initial.reason,
                    "members": initial.members,
                    "document": candidate.pk,
                }
    remaining = native_reconciliation.receipt_remaining(receipt)
    allocations = list(
        receipt.allocations.filter(reversal__isnull=True).select_related(
            "document__billing_record"
        )
    )
    # A confirmed application is durable evidence of invoice intent even
    # without a usable bank row. Do not invent a target for a split.
    if (
        allocations
        and not document
        and not classification.get("conflict")
        and classification["kind"] != "other"
    ):
        targets = {a.document_id: a.document for a in allocations}
        classification = dict(
            kind="invoice",
            reason="Saistīts ar rēķinu",
            members=sorted({d.billing_record.member_id for d in targets.values()}),
        )
        if len(targets) == 1:
            document = next(iter(targets.values()))
            classification["document"] = document.pk
    support = payer_memory.supported_members(receipt)
    payer_members = sorted(support)
    classification = check_remembered_payer(classification, document, payer_members)
    if not document and classification.get("kind") == "invoice" and payer_members:
        named = set(classification.get("members", []))
        supported = set(payer_members)
        if named and not named.intersection(supported):
            classification = dict(classification, conflict=True, members=[])
        else:
            classification = dict(classification)
            classification["members"] = sorted(
                named & supported if named else supported
            )
            count = min(support[member] for member in classification["members"])
            classification["reason"] += (
                f". Atcerēts maksātājs, vismaz {count} apstiprināti maksājumi katram bērnam"
                if count > 1
                else ". Atcerēts maksātājs, viens vai vairāki apstiprināti maksājumi"
            )

    outstanding = recognized_outstanding = None
    reserved = Decimal("0.00")
    applicable = Decimal("0.00")
    reasons = []
    alternatives = []
    if classification.get("conflict") and (document or classification.get("kind") == "invoice"):
        reasons.append(classification["reason"] if document else "Rēķina atsauce un maksātāja informācija atšķiras")
    significant = False
    if document:
        recognized_outstanding, reserved = native_corrections.presented_balance(document)
        outstanding = recognized_outstanding - reserved
        if reserved:
            reasons.append("Daļa rēķina atlikuma rezervēta līdz maksājuma valutēšanas datumam")
        eligible = native_reconciliation.document_eligible_for_receipt(
            document, document.billing_record, receipt
        )
        if (
            eligible
            and not native_reconciliation.receipt_value_date_pending(receipt)
            and not classification.get("conflict")
            and classification.get("document") == document.pk
        ):
            applicable = min(
                max(outstanding, Decimal("0.00")), max(remaining, Decimal("0.00"))
            )
        own = sum(
            (a.amount for a in allocations if a.document_id == document.pk),
            Decimal("0.00"),
        )
        expected = outstanding + own
        # Other allocations can represent a deliberate split and are excluded.
        amount_for_document = remaining + own
        excess = max(amount_for_document - expected, Decimal("0.00"))
        if expected == 0 and remaining > 0 and not reserved:
            reasons.append("Norādītais rēķins jau ir apmaksāts")
        elif (
            expected > 0
            and excess >= getattr(settings, "W2_EXCESS_MIN", Decimal("10.00"))
            and excess
            >= expected * getattr(settings, "W2_EXCESS_RATIO", Decimal("0.25"))
        ):
            significant = True
            reasons.append("Maksājums būtiski pārsniedz rēķina atlikumu")
        allocated_members = {a.document.billing_record.member_id for a in allocations}
        if (
            allocated_members
            and document.billing_record.member_id not in allocated_members
        ):
            reasons.append("Maksājums sadalīts citam bērnam nekā norādīts rēķinā")
    if (
        classification.get("kind") == "invoice"
        and remaining > 0
        and receipt.value_date
        <= timezone.localdate(timezone=ZoneInfo("Europe/Riga"))
        - timedelta(days=getattr(settings, "W2_REVIEW_DAYS", 14))
    ):
        reasons.append(
            f"Rēķina maksājums nav sadalīts {getattr(settings, 'W2_REVIEW_DAYS', 14)} dienas"
        )
    if (
        payer_members
        and allocations
        and any(
            allocation.document.billing_record.member_id not in payer_members
            for allocation in allocations
        )
        and classification.get("kind") != "other"
    ):
        reasons.append("Sadalījums atšķiras no atcerētā maksātāja")
    member_ids = set(payer_members) | set(classification.get("members", []))
    if document:
        member_ids.add(document.billing_record.member_id)
    if (
        member_ids
        and not classification.get("conflict")
        and (reasons or classification.get("kind") == "invoice")
    ):
        from apps.members.models import Member

        guardians = Member.objects.filter(pk__in=member_ids).values_list(
            "guardian_id", flat=True
        )
        member_ids.update(
            Member.objects.filter(guardian_id__in=guardians).values_list(
                "pk", flat=True
            )
        )
        candidates = (
            NativeInvoiceDocument.objects.select_related("billing_record")
            .filter(billing_record__member_id__in=member_ids)
            .order_by("due_date", "pk")
        )
        for candidate in candidates:
            if document and candidate.pk == document.pk:
                continue
            if native_reconciliation.document_eligible_for_receipt(
                candidate, candidate.billing_record, receipt
            ):
                candidate.outstanding = native_corrections.outstanding(candidate)
                if candidate.outstanding > 0:
                    alternatives.append(candidate)
        if (
            significant
            and document
            and any(
                alt.billing_record.member_id != document.billing_record.member_id
                for alt in alternatives
            )
        ):
            reasons.append("Saistītam bērnam ir neapmaksāts rēķins")
    return {
        "classification": classification,
        "document": document,
        "remaining": remaining,
        "outstanding": outstanding,
        "recognized_outstanding": recognized_outstanding,
        "reserved": reserved,
        "applicable": applicable,
        "excess": max(remaining - outstanding, Decimal("0.00"))
        if outstanding is not None
        else None,
        "significant_excess": significant,
        "reasons": reasons,
        "alternatives": alternatives,
        "payer_members": payer_members,
    }
