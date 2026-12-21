"""One-submit Hub allocations with the same locked D5 confirmation as previews."""

from decimal import Decimal

from django.db import transaction
from django.utils.crypto import constant_time_compare

from . import (
    native_reconciliation as ledger,
    payer_memory,
    receipt_review,
    statement_details,
)
from .models import NativePayerLink

SALT = "w2.direct-allocation.v1"


def _reject():
    raise ledger.ReconciliationRejected("stale_preview", 409)


def _token(actor, receipt, documents, *, quick, remaining):
    state = ledger._receipt_state(receipt)
    if state["remaining"] != ledger._money_text(remaining):
        return ""
    hashes = {}
    for document, shown in documents:
        facts = ledger._document_state(document, document.billing_record)
        if facts["outstanding"] != ledger._money_text(shown):
            return ""
        hashes[str(document.pk)] = ledger._fingerprint(facts)
    return ledger._sign(
        dict(
            version=1,
            scope="direct",
            actor=actor.pk,
            quick=quick,
            receipt=ledger._fingerprint(state),
            documents=hashes,
            consent=payer_memory.consent_token(actor, receipt)
            if getattr(receipt, "payer_digest", None)
            else "",
        ),
        SALT,
    )


def manual_token(actor, receipt, rows, remaining):
    for row in rows:
        if row["eligible"] and getattr(receipt, "payer_digest", None):
            row["corrected"] = row["document"].corrections.exists()
    documents = [
        (row["document"], row["outstanding_text"]) for row in rows if row["eligible"]
    ]
    return (
        _token(actor, receipt, documents, quick=False, remaining=remaining)
        if documents and Decimal(remaining) > 0
        else ""
    )


def _exact(receipt, insight):
    return bool(
        insight
        and getattr(receipt, "bank_details", None)
        and hasattr(receipt, "match_text")
        # The excess warning is safe to confirm only in isolation. Other
        # flags (including consecutive payments added by review) need staff review.
        and (
            not insight["reasons"]
            or (insight["significant_excess"] and len(insight["reasons"]) == 1)
        )
        and not insight.get("decision")
        and insight["document"]
        and insight["classification"].get("document") == insight["document"].pk
        and insight["remaining"] == receipt.amount
        and insight["applicable"] > 0
    )


def prepare_quick(actor, receipt):
    insight = receipt.insight
    if not _exact(receipt, insight):
        return
    document = insight["document"]
    receipt.quick_token = _token(
        actor,
        receipt,
        [(document, insight["outstanding"])],
        quick=True,
        remaining=receipt.amount,
    )
    receipt.quick_balance = insight["outstanding"] - insight["applicable"]
    receipt.quick_amount = ledger._money_text(insight["applicable"])
    receipt.quick_remember = (
        not insight["excess"]
        and bool(getattr(receipt, "payer_digest", None))
        and not document.corrections.exists()
    )


@transaction.atomic
def allocate(
    *, actor, receipt_id, documents, amounts, token, quick, remember, request=None
):
    """Check what staff saw and apply their selection in a single transaction."""
    signed = ledger._load_token(token, SALT, "direct")
    if signed["actor"] != actor.pk or signed["quick"] != quick:
        _reject()
    selection = dict(
        actor=actor,
        receipt_id=receipt_id,
        documents=documents,
        amounts=amounts,
        request=request,
    )
    preview = ledger.preview_allocation(**selection)

    if quick:
        # Keep the historical review scan outside the ledger locks.
        version = receipt_review._version(actor)
        index = receipt_review.worklist(actor)

    def verify_locked(receipt, state):
        if ledger._fingerprint(state["receipt"]) != signed["receipt"]:
            _reject()
        for facts in state["documents"]:
            if ledger._fingerprint(facts) != signed["documents"].get(str(facts["id"])):
                _reject()
        if quick or remember:
            statement_details.attach(actor, [receipt])
        if quick:
            if receipt_review._version(actor) != version:
                _reject()
            insight = receipt_review.inspect_receipt(actor, receipt, index)
            if not _exact(receipt, insight) or (remember and insight["excess"]):
                _reject()
            if state["selection"] != [
                [insight["document"].pk, ledger._money_text(insight["applicable"])]
            ]:
                _reject()
        if remember:
            if not signed["consent"] or not getattr(receipt, "payer_digest", None):
                _reject()
            list(
                NativePayerLink.objects.select_for_update()
                .filter(receipt=receipt)
                .order_by("pk")
            )
            if not constant_time_compare(
                signed["consent"], payer_memory.consent_token(actor, receipt)
            ):
                _reject()
            if any(d["corrections"] for d in state["documents"]):
                _reject()

    created = ledger.confirm_allocation(
        **selection,
        token=preview.token,
        operation_id=preview.operation_id,
        verify_locked=verify_locked,
    )
    receipt = created[0].receipt
    if remember:
        members = {a.document.billing_record.member_id for a in created}
        links = payer_memory.remember(actor, receipt.pk, members, renew=True)
        if any(link.digest != receipt.payer_digest for link in links):
            _reject()
    return receipt
