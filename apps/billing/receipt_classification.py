"""TEST receipt routing. Classification never changes ledger amounts."""

from django.db import transaction

from apps.core.models import AuditEvent
from . import native_reconciliation as ledger
from .models import NativePaymentReceipt, NativeReceiptClassification as Decision


class Rejected(Exception):
    pass


def save_initial(receipt, actor, match):
    Decision.objects.create(
        receipt=receipt,
        actor=actor,
        action="import",
        kind=match["kind"],
        reason=match["reason"],
        members=match["members"],
        document_id=match.get("document"),
    )


def describe(receipt):
    latest = next(iter(receipt.classifications.all()), None)
    remaining = (
        receipt.unallocated
        if hasattr(receipt, "unallocated")
        else ledger.receipt_remaining(receipt)
    )
    available = remaining == receipt.amount
    kind = latest.kind if latest else "unknown"
    reason = latest.reason if latest else "Nav klasificēts"
    if not available:
        kind, reason = "invoice", "Saistīts ar rēķinu"
    return dict(
        kind=kind,
        reason=reason,
        members=latest.members if latest else [],
        document=latest.document_id if latest else None,
        version=latest.pk if latest else 0,
        can_change=available,
    )


def audit_change(decision):
    AuditEvent.objects.create(
        action=AuditEvent.Action.NATIVE_RECEIPT_CLASSIFIED,
        actor=decision.actor,
        actor_label="",
        target_type="native_receipt_classification",
        target_id=str(decision.pk),
        target_repr="Native receipt classification",
        metadata={"action": decision.action},
        ip_address=None,
        user_agent="",
    )


@transaction.atomic
def change(actor, selections, action):
    if (
        not ledger.reconciliation_boundary_open()
        or not ledger.user_can_record(actor)
        or action not in ("other", "undo")
        or not 1 <= len(selections) <= 100
    ):
        raise Rejected
    receipts = list(
        NativePaymentReceipt.objects.select_for_update()
        .filter(
            pk__in=selections, source__in=ledger.configured_sources(), currency="EUR"
        )
        .order_by("pk")
    )
    if len(receipts) != len(selections):
        raise Rejected
    ledger._require_operations_open()
    for receipt in receipts:
        state = describe(receipt)
        if (
            state["version"] != selections[receipt.pk]
            or not state["can_change"]
            or (state["kind"] == "other") != (action == "undo")
        ):
            raise Rejected
        kind, reason = "other", "Darbinieka izvēle"
        if action == "undo":
            initial = receipt.classifications.filter(action="import").first()
            if initial and initial.kind == "invoice":
                kind, reason = initial.kind, initial.reason
            else:
                kind, reason = "unknown", "Atgriezts pārskatīšanai"
        decision = Decision.objects.create(
            actor=actor,
            receipt=receipt,
            action=action,
            kind=kind,
            reason=reason,
            members=state["members"],
            document_id=state["document"],
        )
        audit_change(decision)
