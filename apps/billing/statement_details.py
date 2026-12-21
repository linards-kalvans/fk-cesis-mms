"""Ephemeral payment context for staff with access to encrypted originals."""

from collections import defaultdict
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from apps.core.models import AuditEvent
from . import native_statement_import as bank
from .models import (
    NativeStatementEntry,
    NativeStatementOriginal,
    NativeQuarantineDecision,
)
from .statement_retention import decrypt
from .payer_memory import payer_identifier


def audit(actor, original):
    AuditEvent.objects.create(
        action=AuditEvent.Action.NATIVE_STATEMENT_DETAILS,
        actor=actor,
        actor_label="",
        target_type="native_statement_import",
        target_id=str(original.statement_id),
        target_repr="TEST payment details",
        metadata={},
        ip_address=None,
        user_agent="",
    )


def payer_account(node, *, fidavista: bool) -> str:
    if fidavista:
        return bank._unique_path(node, "CPartySet", "AccNo")
    return bank._unique_path(node, "NtryDtls", "TxDtls", "RltdPties", "DbtrAcct", "Id", "IBAN")


def _read(actor, source, data, original=None, include_digest=False):
    account = bank.configured_accounts()[source]
    key = bank._fidavista_key(source)
    if (
        original
        and (bank._fidavista_binding(key, account) or "")
        != original.statement.fidavista_binding
    ):
        raise ValueError("Source changed")
    parsed = bank._parse_document(data, account, key)
    show_account = bank.user_can_view_bank_details(actor)
    rows = []
    references = defaultdict(int)
    for candidate in parsed.candidates:
        references[candidate.reference] += 1
    candidates = {
        candidate.row_index: candidate
        for candidate in parsed.candidates
        if references[candidate.reference] == 1
    }
    for index, node in enumerate(parsed.entries):
        path = bank._unique_path
        digest_number = payer_account(node, fidavista=key is not None)
        if key:
            name = path(node, "CPartySet", "AccHolder", "Name")
            purpose = path(node, "PmtInfo")
            number = digest_number
        else:
            tx = ("NtryDtls", "TxDtls")
            name = path(node, *tx, "RltdPties", "Dbtr", "Nm")
            number = digest_number or path(
                node, *tx, "RltdPties", "DbtrAcct", "Id", "Othr", "Id"
            )
            purpose = " ".join(bank._structured_references(node))
            for group in bank._children(node, "NtryDtls"):
                for entry in bank._children(group, "TxDtls"):
                    for info in bank._children(entry, "RmtInf"):
                        purpose = " ".join(
                            filter(
                                None,
                                [
                                    purpose,
                                    *[
                                        bank._node_text(n)
                                        for n in bank._children(info, "Ustrd")
                                    ],
                                ],
                            )
                        )

        digest = (
            payer_identifier(
                digest_number, source, getattr(settings, "W2_PAYER_KEY", "")
            )
            if include_digest
            else None
        )
        if number and not show_account:
            name = name.replace(number, "••••")
            purpose = purpose.replace(number, "••••")
            number = "•••• " + number[-4:] if len(number) > 4 else "••••"
        row = dict(payer=name, purpose=purpose, account=number)
        if include_digest:
            row["_payer_digest"] = digest
            row["_candidate"] = candidates.get(index)
        rows.append(row)
    return rows


def preview_rows(actor, preview, raw):
    rows = _read(actor, preview.source, raw)
    return (
        [(item, rows[item.row_index]) for item in preview.receipts],
        [(item, rows[item.row_index]) for item in preview.quarantines],
    )


def attach(actor, receipts=(), quarantines=()):
    """Read each referenced file once. Never expose a row after audit failure."""
    by_receipt = {item.pk: item for item in receipts}
    by_case = {item.pk: item for item in quarantines}
    # Reusing a model instance must not reuse a previous user's authority,
    # an expired original or evidence from a failed audit.
    for target in (*by_receipt.values(), *by_case.values()):
        for attr in ("bank_details", "match_text", "invoice_refs", "payer_digest"):
            target.__dict__.pop(attr, None)
    if not bank.statement_boundary_open() or not bank.user_can_import(actor):
        return
    if not by_receipt and not by_case:
        return
    # Receipts created manually to resolve a quarantined payment inherit its evidence.
    recovered = dict(
        NativeQuarantineDecision.objects.filter(
            receipt_id__in=by_receipt, action="record"
        ).values_list("quarantine_id", "receipt_id")
    )
    pointers = NativeStatementEntry.objects.filter(
        Q(receipt_id__in=by_receipt)
        | Q(quarantine_id__in=set(by_case) | set(recovered))
    ).values_list("original_id", "row_index", "receipt_id", "quarantine_id")
    grouped = defaultdict(list)
    for original_id, index, receipt_id, case_id in pointers:
        grouped[original_id].append((index, receipt_id, case_id))
    originals = (
        NativeStatementOriginal.objects.filter(
            pk__in=grouped,
            expires_at__gt=timezone.now(),
            statement__source__in=bank.configured_accounts(),
        )
        .select_related("statement")
        .order_by("pk")
    )
    for original in originals.iterator(chunk_size=4):
        try:
            rows = _read(
                actor,
                original.statement.source,
                decrypt(original),
                original,
                include_digest=True,
            )
            audit(actor, original)
            if original.expires_at <= timezone.now():
                continue
        except Exception:
            continue
        for index, receipt_id, case_id in grouped[original.pk]:
            if index >= len(rows):
                continue
            targets = [by_receipt.get(receipt_id), by_case.get(case_id)]
            if case_id in recovered:
                targets.append(by_receipt[recovered[case_id]])
            for target in targets:
                if target is None or (
                    target.source != original.statement.source
                    and case_id not in recovered
                ):
                    continue
                row = dict(rows[index])
                digest = row.pop("_payer_digest", None)
                candidate = row.pop("_candidate", None)
                verified = (
                    (
                        candidate is not None
                        and receipt_id == target.pk
                        and target.source == original.statement.source
                        and candidate.reference == target.reference
                        and candidate.amount == target.amount
                        and candidate.currency == target.currency
                        and candidate.value_date == target.value_date
                    )
                    if receipt_id
                    else False
                )
                if not verified:
                    digest = None
                    if receipt_id:
                        target.payer_digest = None
                        target.invoice_refs = ()
                        continue
                else:
                    # Only the parser's verified candidate is advisory evidence.
                    # Display text may combine structured and unstructured fields.
                    target.match_text = (candidate.payer, candidate.purpose)
                target.invoice_refs = candidate.structured_refs if verified else ()
                if target.source != original.statement.source:
                    digest = None
                if hasattr(target, "payer_digest") and target.payer_digest != digest:
                    target.payer_digest = None
                else:
                    target.payer_digest = digest
                if hasattr(target, "bank_details") and target.bank_details != row:
                    target.bank_details = None
                    target.match_text = ("", "")
                    target.invoice_refs = ()
                    target.payer_digest = None
                else:
                    target.bank_details = row
