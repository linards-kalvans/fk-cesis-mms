"""Staff review of bank exceptions. Never modify the original evidence."""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.billing import native_reconciliation as ledger
from apps.billing import native_statement_import as bank
from apps.billing.models import (
    NativePaymentReceipt,
    NativeQuarantineDecision as Decision,
    NativeStatementQuarantine,
)
from apps.core.models import AuditEvent

Action = Decision.Action
Rejected = bank.StatementRejected
SCOPE = "quarantine-review"


def visible_rows(actor):
    if not bank.statement_boundary_open() or not (
        bank.user_can_import(actor) or bank.user_can_view(actor)
    ):
        return NativeStatementQuarantine.objects.none()
    sources = bank.configured_accounts().keys() & ledger.configured_sources().keys()
    return NativeStatementQuarantine.objects.filter(source__in=sources)


def queue(actor, *, history=False):
    final = Decision.objects.exclude(action=Action.DEFER).values("quarantine_id")
    rows = visible_rows(actor)
    return rows.filter(pk__in=final) if history else rows.exclude(pk__in=final)


def review_row(actor, pk, *, lock=False):
    if not bank.user_can_import(actor):
        raise Rejected("forbidden", 404)
    rows = visible_rows(actor)
    if lock:
        rows = rows.select_for_update()
    row = rows.filter(pk=pk).first()
    if row is None:
        raise Rejected("unavailable", 404)
    return row


def manual_sources():
    # Keep manual verification separate from every configured XML account.
    return {
        key: label
        for key, label in ledger.manual_receipt_sources().items()
        if key not in bank.configured_accounts()
    }


def can_record(row):
    # A missing identity can be independently verified against the books.
    # Never turn a reversal, conflicting duplicate or malformed credit into money.
    return (
        row.reason == bank.REASON_IDENTITY
        and row.currency == "EUR"
        and 0 < row.amount <= bank._MAX_AMOUNT
        and bool(manual_sources())
    )


def candidates(row):
    if (
        row.amount <= 0
        or row.currency != "EUR"
        or row.reason in (bank.REASON_REVERSAL, bank.REASON_FIDAVISTA_CREDIT_TYPE)
    ):
        return NativePaymentReceipt.objects.none()
    receipts = NativePaymentReceipt.objects.all()
    if row.value_date:
        receipts = receipts.filter(value_date=row.value_date)
    return receipts.filter(
        source__in=[row.source, *manual_sources()], amount=row.amount, currency="EUR"
    ).order_by("-value_date", "-pk")


def _plan(actor, row, fields):
    latest = row.decisions.first()
    if latest and latest.action != Action.DEFER:
        raise Rejected("closed", 409)
    action = fields.get("action")
    reason = fields.get("reason", "").strip()
    if action not in Action.values or not reason or len(reason) > 300:
        raise Rejected("invalid_decision", 422)
    plan = dict(
        action=action,
        reason=reason,
        previous=latest.pk if latest else None,
        evidence=row.dedup_key,
        amount=bank._money_text(row.amount),
        currency=row.currency,
        bank_source=row.source,
    )
    if action in (Action.LINK, Action.RECORD) and not ledger.user_can_record(actor):
        raise Rejected("forbidden", 403)
    if action == Action.LINK:
        pk = ledger.parse_primary_key(fields.get("receipt"), code="receipt_invalid")
        target = candidates(row).filter(pk=pk).first()
        if target is None:
            raise Rejected("receipt_invalid", 404)
        plan.update(
            receipt=str(pk),
            source=target.source,
            value_date=target.value_date.isoformat(),
            reference=target.reference,
        )
    if action == Action.RECORD:
        source = fields.get("source")
        try:
            reference = ledger._valid_reference(fields.get("reference"))
        except ledger.ReconciliationRejected:
            raise Rejected("invalid_receipt", 422) from None
        if (
            not can_record(row)
            or source not in manual_sources()
            or (not settings.LOCAL_BILLING_ENABLED and not bank._valid_reference(reference))
        ):
            raise Rejected("invalid_receipt", 422)
        date = ledger._parse_value_date(fields.get("value_date"))
        if row.value_date and date != row.value_date:
            raise Rejected("value_date_invalid", 422)
        if NativePaymentReceipt.objects.filter(
            source__in=ledger.configured_sources(), reference=reference
        ).exists():
            raise Rejected("duplicate", 409)
        # Re-evaluate possible overlaps, including newly imported payments, under
        # the same sorted source locks used by statement confirmation.
        matches = candidates(row).filter(value_date=date)
        plan.update(
            source=source,
            reference=reference,
            value_date=date.isoformat(),
            matches=list(matches.values_list("pk", flat=True)),
        )
    return plan


def preview(actor, pk, fields):
    row = review_row(actor, pk)
    plan = _plan(actor, row, fields)
    token = bank._seal_token(
        dict(
            version=1,
            scope=SCOPE,
            actor=actor.pk,
            pk=pk,
            plan=plan,
            expires_at=(timezone.now() + timedelta(minutes=15)).isoformat(),
        )
    )
    return plan, token


def append_audit(decision):
    AuditEvent.objects.create(
        action=AuditEvent.Action.NATIVE_QUARANTINE_DECISION,
        actor=decision.actor,
        actor_label="",
        target_type="native_quarantine_decision",
        target_id=str(decision.pk),
        target_repr="quarantine review",
        metadata={"action": decision.action},
        ip_address=None,
        user_agent="",
    )


@transaction.atomic
def confirm(actor, pk, token, *, verified=False):
    payload = bank._load_token(token, scope=SCOPE)
    if payload["actor"] != actor.pk or payload["pk"] != pk:
        raise Rejected("stale", 409)
    plan = payload["plan"]
    if plan["action"] in (Action.RECORD, Action.LINK):
        if not verified:
            raise Rejected("verification_required", 422)
        for source in sorted(ledger.configured_sources()):
            ledger.lock_statement_source(source)
    row = review_row(actor, pk, lock=True)
    bank._validate_expiry(payload)
    if _plan(actor, row, plan) != plan:
        raise Rejected("stale", 409)
    bank._require_operations_open()
    receipt_id = plan.get("receipt")
    if plan["action"] == Action.RECORD:
        receipt = ledger.record_receipt(
            actor=actor,
            source=plan["source"],
            reference=plan["reference"],
            value_date=plan["value_date"],
            currency="EUR",
            amount=plan["amount"],
            distinct_from_bank=bool(plan["matches"]),
        )
        receipt_id = receipt.pk
    decision = Decision.objects.create(
        quarantine=row,
        action=plan["action"],
        actor=actor,
        reason=plan["reason"],
        receipt_id=receipt_id,
    )
    append_audit(decision)
    return decision
