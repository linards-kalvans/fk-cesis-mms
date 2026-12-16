"""Local TEST-only Swedbank Latvia camt.053 statement import (W2 D7).

The parser is deliberately bounded and in-memory: raw statement bytes are
never stored, never logged and never copied into audit metadata. Only the
minimum structured synthetic evidence (the existing D5 receipts, durable
quarantine rows with actionable reasons and redacted counts) is persisted.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from secrets import token_hex
from typing import Any, cast

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.billing import native_corrections, native_issuance, native_reconciliation
from apps.billing.models import (
    BillingRecord,
    NativeInvoiceCorrection,
    NativeInvoiceDocument,
    NativePaymentReceipt,
    NativeStatementImport,
    NativeStatementQuarantine,
)
from apps.core.models import AuditEvent

VIEW_PERMISSION = "billing.view_native_statement_import"
IMPORT_PERMISSION = "billing.import_native_statement"
BANK_DETAILS_PERMISSION = "billing.view_native_statement_bank_details"

STATEMENT_NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"
EXPECTED_BIC = "HABALV22"
MAX_UPLOAD_BYTES = 1024 * 1024
PREVIEW_TOKEN_KEY_SALT = "billing.native-statement-import.token-key"
PREVIEW_MAX_AGE_SECONDS = 24 * 60 * 60
MAX_REFERENCE_LENGTH = 255

_CENTS = Decimal("0.01")
_MAX_AMOUNT = Decimal("999999.99")
_AMOUNT_PATTERN = re.compile(r"^[0-9]{1,9}(?:\.[0-9]{1,2})?$")
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_UNSAFE_XML_PATTERN = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_QUARANTINE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,254}$")
_DEDUP_KEY_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_OPAQUE_REFERENCE_PATTERN = re.compile(r"^quarantine-[0-9a-f]{16}$")
_IBAN_LIKE_SEARCH = re.compile(r"[A-Za-z]{2}[0-9]{2}[A-Za-z0-9]{11,34}")
_LONG_ACCOUNT_DIGITS_SEARCH = re.compile(r"[0-9]{11,34}")

REASON_IDENTITY = "Missing or mismatched bank identity"
REASON_AMOUNT = "Malformed amount"
REASON_CONFLICT_DUPLICATE = "Conflicting duplicate identity in statement"
REASON_CONFLICT_KNOWN = "Conflicting known bank identity"
REASON_AMBIGUOUS = "Ambiguous entry with multiple transaction details"
REASON_REVERSAL = "Reversal entry is not an ordinary receipt"
REASON_DATE = "Invalid value date"
REASON_CURRENCY = "Unsupported currency"


class StatementRejected(Exception):
    """A controlled refusal raised before any durable import effect."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class PlannedReceipt:
    action: str
    reference: str
    amount: Decimal
    currency: str
    value_date: date
    suggested_document: NativeInvoiceDocument | None = None

    @property
    def amount_text(self) -> str:
        return _money_text(self.amount)

    @property
    def value_date_text(self) -> str:
        return self.value_date.isoformat()


@dataclass(frozen=True)
class PlannedQuarantine:
    reference: str
    amount: Decimal
    currency: str
    reason: str
    row_index: int = 0
    dedup_key: str = ""

    @property
    def amount_text(self) -> str:
        return _money_text(self.amount)


@dataclass(frozen=True)
class StatementPreview:
    source: str
    receipts: tuple[PlannedReceipt, ...]
    quarantines: tuple[PlannedQuarantine, ...]
    token: str
    operation_id: str


@dataclass(frozen=True)
class StatementConfirmResult:
    import_pk: int | None
    receipts_created: int
    existing_receipts: int
    quarantined: int
    replayed: bool = False


@dataclass(frozen=True)
class _Candidate:
    reference: str
    amount: Decimal
    currency: str
    value_date: date
    structured_refs: tuple[str, ...]
    row_index: int = 0


@dataclass(frozen=True)
class _TokenReceipt:
    action: str
    reference: str
    amount: Decimal
    currency: str
    value_date: date


@dataclass(frozen=True)
class _ParsedStatement:
    candidates: list[_Candidate]
    quarantines: list[PlannedQuarantine]


# ---------------------------------------------------------------------------
# Configuration, permissions and boundary checks
# ---------------------------------------------------------------------------


def statement_import_enabled() -> bool:
    return bool(
        getattr(settings, "NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED", False)
    )


def configured_accounts() -> dict[str, str]:
    raw = getattr(settings, "NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS", {}) or {}
    if not isinstance(raw, dict):
        return {}
    result: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        if not key or key != key.strip() or len(key) > 255:
            continue
        account = value.strip()
        if not account or len(account) > 64:
            continue
        result[key] = account
    return result


def statement_boundary_open() -> bool:
    return bool(
        statement_import_enabled()
        and configured_accounts()
        and native_reconciliation.reconciliation_boundary_open()
    )


def _require_boundary() -> None:
    if not statement_import_enabled():
        raise StatementRejected("statement_import_disabled", 403)
    if not configured_accounts():
        raise StatementRejected("statement_accounts_not_configured", 403)
    if not native_reconciliation.reconciliation_boundary_open():
        raise StatementRejected("reconciliation_unavailable", 403)


def _staff_capability(user: Any, permission: str) -> bool:
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "is_staff", False)
        and user.has_perm(permission)
    )


def user_can_view(user: Any) -> bool:
    return _staff_capability(user, VIEW_PERMISSION)


def user_can_import(user: Any) -> bool:
    return _staff_capability(user, IMPORT_PERMISSION)


def user_can_view_bank_details(user: Any) -> bool:
    return _staff_capability(user, BANK_DETAILS_PERMISSION)


def user_can_open(user: Any) -> bool:
    return bool(
        user_can_view(user) or user_can_import(user) or user_can_view_bank_details(user)
    )


def _require_import_permission(actor: Any) -> None:
    if not _staff_capability(actor, IMPORT_PERMISSION):
        raise StatementRejected("statement_import_forbidden", 403)


# ---------------------------------------------------------------------------
# Small parsing helpers
# ---------------------------------------------------------------------------


def _money(value: Any) -> Decimal:
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")
    if not amount.is_finite():
        return Decimal("0.00")
    return amount.quantize(_CENTS)


def _money_text(value: Any) -> str:
    return f"{_money(value):.2f}"


def _parse_amount_text(raw: Any) -> Decimal | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or len(text) > 32 or not _AMOUNT_PATTERN.match(text):
        return None
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite():
        return None
    quantized = value.quantize(_CENTS)
    if quantized != value or quantized <= Decimal("0.00") or quantized > _MAX_AMOUNT:
        return None
    return quantized


def _parse_quarantine_amount(raw: Any) -> Decimal | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or len(text) > 32 or not _AMOUNT_PATTERN.match(text):
        return None
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite():
        return None
    quantized = value.quantize(_CENTS)
    if quantized != value or quantized < Decimal("0.00") or quantized > _MAX_AMOUNT:
        return None
    return quantized


def _valid_reference(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    if value != value.strip() or len(value) > MAX_REFERENCE_LENGTH:
        return False
    if any(ord(char) < 32 for char in value):
        return False
    if not value.startswith("fixture:") or len(value) <= len("fixture:"):
        return False
    suffix = value[len("fixture:") :]
    normalized = re.sub(r"[\s-]", "", suffix)
    if _IBAN_LIKE_SEARCH.search(normalized):
        return False
    if _LONG_ACCOUNT_DIGITS_SEARCH.search(normalized):
        return False
    return True


def _trusted_reference(value: Any) -> str:
    """Only a validated synthetic fixture reference may be shown or stored."""
    return value if _valid_reference(value) else ""


def _valid_display_reference(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    return bool(_valid_reference(value) or _OPAQUE_REFERENCE_PATTERN.match(value))


def _opaque_quarantine_reference(dedup_key: str) -> str:
    return f"quarantine-{dedup_key[:16]}"


def _derive_dedup_key(
    *,
    source: str,
    reference: str,
    reason: str,
    amount: Decimal,
    currency: str,
    row_index: int,
    file_digest: str,
) -> str:
    identity = reference if _valid_reference(reference) else ""
    material: dict[str, Any] = {
        "source": source,
        "reason": reason,
        "amount": _money_text(amount),
        "currency": currency,
    }
    if identity:
        material["identity"] = identity
    else:
        material["file"] = file_digest
        material["row_index"] = row_index
    encoded = json.dumps(
        material, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _lname(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _children(node: ET.Element | None, name: str) -> list[ET.Element]:
    if node is None:
        return []
    return [child for child in list(node) if _lname(child.tag) == name]


def _child(node: ET.Element | None, name: str) -> ET.Element | None:
    for child in _children(node, name):
        return child
    return None


def _node_text(node: ET.Element | None) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _child_text(node: ET.Element | None, *path: str) -> str:
    current = node
    for name in path:
        current = _child(current, name)
        if current is None:
            return ""
    return _node_text(current)


def _parse_date_text(raw: Any) -> date | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not _DATE_PATTERN.match(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _structured_references(entry: ET.Element) -> tuple[str, ...]:
    refs: list[str] = []
    for ntry_dtls in _children(entry, "NtryDtls"):
        for tx_dtls in _children(ntry_dtls, "TxDtls"):
            for rmt_inf in _children(tx_dtls, "RmtInf"):
                for strd in _children(rmt_inf, "Strd"):
                    for cdtr_ref in _children(strd, "CdtrRefInf"):
                        for ref_node in _children(cdtr_ref, "Ref"):
                            text = _node_text(ref_node)
                            if text:
                                refs.append(text)
    return tuple(refs)


def _currency_text(amount_node: ET.Element | None) -> str:
    if amount_node is None:
        return ""
    return str(amount_node.attrib.get("Ccy") or "").strip()


def _entry_value_date(entry: ET.Element) -> date | None:
    val_dt = _child(entry, "ValDt")
    if val_dt is not None:
        # A present ValDt is authoritative; an invalid date is quarantined
        # instead of silently substituting BookgDt.
        return _parse_date_text(_child_text(val_dt, "Dt"))
    book_dt = _child(entry, "BookgDt")
    if book_dt is not None:
        return _parse_date_text(_child_text(book_dt, "Dt"))
    return None


# ---------------------------------------------------------------------------
# Bounded statement parsing
# ---------------------------------------------------------------------------


def _validate_namespace(root: ET.Element) -> None:
    expected_prefix = "{" + STATEMENT_NAMESPACE + "}"
    if not isinstance(root.tag, str) or not root.tag.startswith(expected_prefix):
        raise StatementRejected("namespace_invalid", 400)
    for node in root.iter():
        if not isinstance(node.tag, str) or not node.tag.startswith(expected_prefix):
            raise StatementRejected("namespace_invalid", 400)


def _validate_statement_account(stmt: ET.Element, expected_account: str) -> None:
    acct = _child(stmt, "Acct")
    if acct is None:
        raise StatementRejected("account_mismatch", 422)
    iban = _child_text(acct, "Id", "IBAN")
    if not iban or iban != expected_account:
        raise StatementRejected("account_mismatch", 422)
    ccy = _child_text(acct, "Ccy")
    if ccy and ccy != "EUR":
        raise StatementRejected("statement_currency_invalid", 422)
    bic = _child_text(acct, "Svcr", "FinInstnId", "BIC")
    if not bic or bic != EXPECTED_BIC:
        raise StatementRejected("account_bic_invalid", 422)


def _parse_credit_entry(
    entry: ET.Element, row_index: int
) -> list[tuple[str, Any]]:
    """Return [] for ignored debits or parsed credit/quarantine records."""
    parts: list[tuple[str, Any]] = []
    status = _child_text(entry, "Sts")
    if status != "BOOK":
        raise StatementRejected("entry_status_invalid", 422)
    indicator = _child_text(entry, "CdtDbtInd")
    if indicator == "DBIT":
        return parts
    if indicator != "CRDT":
        raise StatementRejected("entry_indicator_invalid", 422)

    amount_node = _child(entry, "Amt")
    amount = _parse_amount_text(_node_text(amount_node))
    currency = _currency_text(amount_node)
    value_date = _entry_value_date(entry)
    ntry_ref = _child_text(entry, "NtryRef")
    acct_svcr_ref = _child_text(entry, "AcctSvcrRef")
    structured_refs = _structured_references(entry)

    def quarantine(reason: str, reference: str, amount_value: Decimal | None) -> None:
        safe_currency = (
            currency.upper()
            if currency and len(currency) <= 8 and currency.isalnum()
            else ""
        )
        parts.append(
            (
                "quarantine",
                PlannedQuarantine(
                    reference=_trusted_reference(reference),
                    amount=_money(amount_value) if amount_value is not None else Decimal("0.00"),
                    currency=safe_currency,
                    reason=reason,
                    row_index=row_index,
                ),
            )
        )

    trusted_equal = (
        ntry_ref
        if ntry_ref and ntry_ref == acct_svcr_ref and _valid_reference(ntry_ref)
        else ""
    )

    reversal = _child_text(entry, "RvslInd").lower() in {"true", "1"}
    if reversal:
        quarantine(REASON_REVERSAL, trusted_equal, amount)
        return parts

    tx_details_count = 0
    for ntry_dtls in _children(entry, "NtryDtls"):
        tx_details_count += len(_children(ntry_dtls, "TxDtls"))
    if tx_details_count > 1:
        quarantine(REASON_AMBIGUOUS, trusted_equal, amount)
        return parts

    if (
        not ntry_ref
        or not acct_svcr_ref
        or ntry_ref != acct_svcr_ref
        or not _valid_reference(ntry_ref)
    ):
        # Raw/mismatched identifiers are never trusted for display or storage.
        quarantine(REASON_IDENTITY, "", amount)
        return parts

    if amount is None:
        quarantine(REASON_AMOUNT, ntry_ref, None)
        return parts
    if currency != "EUR":
        quarantine(REASON_CURRENCY, ntry_ref, amount)
        return parts
    if value_date is None:
        quarantine(REASON_DATE, ntry_ref, amount)
        return parts

    parts.append(
        (
            "candidate",
            _Candidate(
                reference=ntry_ref,
                amount=amount,
                currency="EUR",
                value_date=value_date,
                structured_refs=structured_refs,
                row_index=row_index,
            ),
        )
    )
    return parts


def _decode_strict_utf8(data: bytes) -> bytes:
    """Accept only UTF-8 bytes (optional UTF-8 BOM), rejecting other encodings."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")):
        raise StatementRejected("statement_encoding_invalid", 400)
    if b"\x00" in data:
        raise StatementRejected("statement_encoding_invalid", 400)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise StatementRejected("statement_encoding_invalid", 400) from None
    declaration = re.match(
        r"\s*<\?xml\s+[^>]*encoding\s*=\s*['\"]([^'\"]+)['\"]",
        text,
        re.IGNORECASE,
    )
    if declaration is not None and declaration.group(1).strip().lower() not in {
        "utf-8",
        "utf8",
    }:
        raise StatementRejected("statement_encoding_invalid", 400)
    return text.lstrip("\ufeff").encode("utf-8")


def _parse_document(raw: bytes, expected_account: str) -> _ParsedStatement:
    if not isinstance(raw, (bytes, bytearray)):
        raise StatementRejected("statement_invalid", 400)
    data = bytes(raw)
    if not data:
        raise StatementRejected("statement_empty", 400)
    if len(data) > MAX_UPLOAD_BYTES:
        raise StatementRejected("file_too_large", 413)
    data = _decode_strict_utf8(data)
    if _UNSAFE_XML_PATTERN.search(data):
        raise StatementRejected("unsafe_xml", 400)
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise StatementRejected("malformed_xml", 400) from None
    _validate_namespace(root)
    bucket = _child(root, "BkToCstmrStmt")
    if bucket is None or len(_children(root, "BkToCstmrStmt")) != 1:
        raise StatementRejected("envelope_invalid", 400)
    statements = _children(bucket, "Stmt")
    if not statements:
        raise StatementRejected("envelope_invalid", 400)

    candidates: list[_Candidate] = []
    quarantines: list[PlannedQuarantine] = []
    row_index = 0
    for stmt in statements:
        _validate_statement_account(stmt, expected_account)
        for entry in _children(stmt, "Ntry"):
            for kind, payload in _parse_credit_entry(entry, row_index):
                if kind == "quarantine":
                    quarantines.append(cast(PlannedQuarantine, payload))
                else:
                    candidates.append(cast(_Candidate, payload))
            row_index += 1
    return _ParsedStatement(candidates=candidates, quarantines=quarantines)


# ---------------------------------------------------------------------------
# Suggestions (advisory only)
# ---------------------------------------------------------------------------


def _document_eligible_for_suggestion(document: NativeInvoiceDocument) -> bool:
    try:
        series = native_issuance.configured_series()
        if not series or document.series != series:
            return False
        if not native_corrections.is_test_document(document):
            return False
        if str(document.currency).upper() != "EUR":
            return False
        record = document.billing_record
        if str(record.status) != str(BillingRecord.Status.CONFIRMED):
            return False
        if native_corrections._document_provider_conflict(record, document):
            return False
        if NativeInvoiceCorrection.objects.filter(
            document_id=document.pk,
            kind=NativeInvoiceCorrection.Kind.VOID,
        ).exists():
            return False
        return native_corrections.outstanding(document) > Decimal("0.00")
    except Exception:
        return False


def _suggest_document(
    structured_refs: tuple[str, ...],
) -> NativeInvoiceDocument | None:
    unique_refs = {ref for ref in structured_refs if ref}
    if len(unique_refs) != 1:
        return None
    reference = next(iter(unique_refs))
    series = native_issuance.configured_series()
    if not series:
        return None
    matches: list[NativeInvoiceDocument] = [
        document
        for document in NativeInvoiceDocument.objects.select_related(
            "billing_record"
        ).filter(series=series)
        if document.number_display == reference
        and _document_eligible_for_suggestion(document)
    ]
    if len(matches) != 1:
        return None
    return cast(NativeInvoiceDocument, matches[0])


# ---------------------------------------------------------------------------
# State fingerprint and signed previews
# ---------------------------------------------------------------------------


def _receipt_signature(receipt: NativePaymentReceipt) -> list[Any]:
    return [
        receipt.pk,
        _money_text(receipt.amount),
        receipt.currency,
        receipt.value_date.isoformat(),
    ]


def _existing_receipt_state(
    source: str, references: list[str]
) -> dict[str, list[Any] | None]:
    refs = sorted({ref for ref in references if ref})
    if not refs:
        return {}
    existing = {
        row.reference: row
        for row in NativePaymentReceipt.objects.filter(
            source=source, reference__in=refs
        )
    }
    return {
        ref: (_receipt_signature(existing[ref]) if ref in existing else None)
        for ref in refs
    }


def _state_fingerprint(source: str, state: dict[str, list[Any] | None]) -> str:
    canonical = json.dumps(
        {"source": source, "receipts": state},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _receipt_matches(
    receipt: NativePaymentReceipt,
    *,
    amount: Decimal,
    currency: str,
    value_date: date,
) -> bool:
    return bool(
        _money(receipt.amount) == _money(amount)
        and receipt.currency == currency
        and receipt.value_date == value_date
    )


def _involved_references(
    receipts: list[Any],
    quarantines: list[PlannedQuarantine],
) -> list[str]:
    refs: list[str] = []
    for receipt in receipts:
        refs.append(receipt.reference)
    for quarantine in quarantines:
        if quarantine.reference:
            refs.append(quarantine.reference)
    return refs


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


def preview_statement(
    *,
    actor: Any,
    source: Any,
    raw: bytes,
    request: Any = None,
) -> StatementPreview:
    _require_boundary()
    _require_import_permission(actor)
    source_text = source.strip() if isinstance(source, str) else ""
    if not source_text or source_text != source:
        raise StatementRejected("source_invalid", 422)
    accounts = configured_accounts()
    if source_text not in accounts or source_text not in native_reconciliation.configured_sources():
        raise StatementRejected("source_invalid", 422)
    expected_account = accounts[source_text]
    raw_bytes = bytes(raw)
    file_digest = hashlib.sha256(raw_bytes).hexdigest()
    parsed = _parse_document(raw_bytes, expected_account)

    # Duplicate identities within one file: competing payloads quarantine all.
    grouped: dict[str, list[_Candidate]] = {}
    order: list[str] = []
    for candidate in parsed.candidates:
        if candidate.reference not in grouped:
            grouped[candidate.reference] = []
            order.append(candidate.reference)
        grouped[candidate.reference].append(candidate)

    resolved_candidates: list[_Candidate] = []
    quarantines = list(parsed.quarantines)
    for ref in order:
        group = grouped[ref]
        if len(group) > 1:
            payloads = {
                (item.amount, item.currency, item.value_date) for item in group
            }
            if len(payloads) > 1:
                for item in group:
                    quarantines.append(
                        PlannedQuarantine(
                            reference=item.reference,
                            amount=item.amount,
                            currency=item.currency,
                            reason=REASON_CONFLICT_DUPLICATE,
                            row_index=item.row_index,
                        )
                    )
                continue
            resolved_candidates.append(group[0])
        else:
            resolved_candidates.append(group[0])

    existing_map = {
        row.reference: row
        for row in NativePaymentReceipt.objects.filter(
            source=source_text,
            reference__in=[item.reference for item in resolved_candidates],
        )
    }
    planned: list[PlannedReceipt] = []
    for candidate in resolved_candidates:
        existing = existing_map.get(candidate.reference)
        if existing is not None:
            if _receipt_matches(
                existing,
                amount=candidate.amount,
                currency=candidate.currency,
                value_date=candidate.value_date,
            ):
                action = "existing"
            else:
                quarantines.append(
                    PlannedQuarantine(
                        reference=candidate.reference,
                        amount=candidate.amount,
                        currency=candidate.currency,
                        reason=REASON_CONFLICT_KNOWN,
                        row_index=candidate.row_index,
                    )
                )
                continue
        else:
            action = "create"
        planned.append(
            PlannedReceipt(
                action=action,
                reference=candidate.reference,
                amount=candidate.amount,
                currency=candidate.currency,
                value_date=candidate.value_date,
                suggested_document=_suggest_document(candidate.structured_refs),
            )
        )

    finalized_quarantines: list[PlannedQuarantine] = []
    for quarantine_item in quarantines:
        dedup_key = quarantine_item.dedup_key or _derive_dedup_key(
            source=source_text,
            reference=quarantine_item.reference,
            reason=quarantine_item.reason,
            amount=quarantine_item.amount,
            currency=quarantine_item.currency,
            row_index=quarantine_item.row_index,
            file_digest=file_digest,
        )
        display_reference = (
            quarantine_item.reference
            if _valid_reference(quarantine_item.reference)
            else _opaque_quarantine_reference(dedup_key)
        )
        finalized_quarantines.append(
            replace(
                quarantine_item,
                reference=display_reference,
                dedup_key=dedup_key,
            )
        )
    quarantines = finalized_quarantines

    involved = _involved_references(planned, quarantines)
    state = _existing_receipt_state(source_text, involved)
    state_hash = _state_fingerprint(source_text, state)
    operation_id = token_hex(16)
    now = timezone.now()
    expires_at = now + timedelta(seconds=PREVIEW_MAX_AGE_SECONDS)
    payload = {
        "version": 1,
        "scope": "statement-import",
        "actor": getattr(actor, "pk", None),
        "operation_id": operation_id,
        "source": source_text,
        "issued_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "state_hash": state_hash,
        "receipts": [
            {
                "action": item.action,
                "reference": item.reference,
                "amount": _money_text(item.amount),
                "currency": item.currency,
                "value_date": item.value_date.isoformat(),
            }
            for item in planned
        ],
        "quarantine": [
            {
                "reference": item.reference,
                "amount": _money_text(item.amount),
                "currency": item.currency,
                "reason": item.reason,
                "key": item.dedup_key,
            }
            for item in quarantines
        ],
    }
    token = _seal_token(payload)
    return StatementPreview(
        source=source_text,
        receipts=tuple(planned),
        quarantines=tuple(quarantines),
        token=token,
        operation_id=operation_id,
    )


# ---------------------------------------------------------------------------
# Confirm
# ---------------------------------------------------------------------------


def _token_fernet() -> Fernet:
    secret = str(getattr(settings, "SECRET_KEY", "") or "")
    key = base64.urlsafe_b64encode(
        hashlib.sha256(
            (PREVIEW_TOKEN_KEY_SALT + ":" + secret).encode("utf-8")
        ).digest()
    )
    return Fernet(key)


def _seal_token(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return _token_fernet().encrypt(encoded).decode("ascii")


def _load_token(token: Any) -> dict[str, Any]:
    if not isinstance(token, str) or not token:
        raise StatementRejected("preview_token", 400)
    try:
        raw = _token_fernet().decrypt(token.encode("ascii"))
        payload = json.loads(raw.decode("utf-8"))
    except (InvalidToken, UnicodeError, ValueError, TypeError):
        raise StatementRejected("preview_token", 400) from None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != 1
        or payload.get("scope") != "statement-import"
    ):
        raise StatementRejected("preview_token", 400)
    return payload


def _validate_expiry(payload: dict[str, Any]) -> None:
    raw = payload.get("expires_at")
    if not isinstance(raw, str):
        raise StatementRejected("preview_token", 400)
    try:
        expires_at = datetime.fromisoformat(raw)
    except ValueError:
        raise StatementRejected("preview_token", 400) from None
    if expires_at.tzinfo is None or expires_at.utcoffset() is None:
        raise StatementRejected("preview_token", 400)
    if timezone.now() >= expires_at:
        raise StatementRejected("preview_expired", 409)


def _token_receipts(payload: dict[str, Any]) -> list[_TokenReceipt]:
    raw = payload.get("receipts")
    if not isinstance(raw, list):
        raise StatementRejected("preview_token", 400)
    items: list[_TokenReceipt] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise StatementRejected("preview_token", 400)
        action = entry.get("action")
        if not isinstance(action, str) or action not in ("create", "existing"):
            raise StatementRejected("preview_token", 400)
        reference = entry.get("reference")
        if not isinstance(reference, str) or not _valid_reference(reference) or reference in seen:
            raise StatementRejected("preview_token", 400)
        seen.add(reference)
        amount = _parse_amount_text(entry.get("amount"))
        if amount is None:
            raise StatementRejected("preview_token", 400)
        currency = entry.get("currency")
        if not isinstance(currency, str) or currency != "EUR":
            raise StatementRejected("preview_token", 400)
        value_date = _parse_date_text(entry.get("value_date"))
        if value_date is None:
            raise StatementRejected("preview_token", 400)
        items.append(
            _TokenReceipt(
                action=action,
                reference=reference,
                amount=amount,
                currency=currency,
                value_date=value_date,
            )
        )
    return items


def _token_quarantine(payload: dict[str, Any]) -> list[PlannedQuarantine]:
    raw = payload.get("quarantine")
    if not isinstance(raw, list):
        raise StatementRejected("preview_token", 400)
    items: list[PlannedQuarantine] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise StatementRejected("preview_token", 400)
        reference = entry.get("reference")
        if not isinstance(reference, str) or not _valid_display_reference(reference):
            raise StatementRejected("preview_token", 400)
        dedup_key = entry.get("key")
        if not isinstance(dedup_key, str) or not _DEDUP_KEY_PATTERN.match(dedup_key):
            raise StatementRejected("preview_token", 400)
        amount = _parse_quarantine_amount(entry.get("amount"))
        if amount is None:
            raise StatementRejected("preview_token", 400)
        currency = entry.get("currency")
        if not isinstance(currency, str) or len(currency) > 8:
            raise StatementRejected("preview_token", 400)
        reason = entry.get("reason")
        if not isinstance(reason, str) or not reason or len(reason) > 500:
            raise StatementRejected("preview_token", 400)
        items.append(
            PlannedQuarantine(
                reference=reference,
                amount=amount,
                currency=currency,
                reason=reason,
                dedup_key=dedup_key,
            )
        )
    return items


def _new_quarantine_identifier() -> str:
    return f"statement-quarantine-{token_hex(16)}"


def append_statement_import_audit(
    *,
    actor: Any,
    request: Any,
    import_record: NativeStatementImport,
    receipts_created: int,
    existing_receipts: int,
    quarantined: int,
) -> AuditEvent:
    """Append the one redacted durable audit row for a confirmed import.

    Deliberately not fail-safe: an audit failure propagates and rolls back the
    whole confirmation transaction (receipts, quarantine and import record).
    No bank account identifier, raw statement, reference or personal data is
    stored; ``request`` is never read.
    """
    return cast(
        AuditEvent,
        AuditEvent.objects.create(
            action=str(AuditEvent.Action.NATIVE_STATEMENT_IMPORTED),
            actor=actor if getattr(actor, "pk", None) else None,
            actor_label="",
            target_type="native_statement_import",
            target_id=str(import_record.pk),
            target_repr="native bank statement import",
            metadata={
                "receipts_created": int(receipts_created),
                "existing_receipts": int(existing_receipts),
                "quarantined": int(quarantined),
            },
            ip_address=None,
            user_agent="",
        ),
    )


def confirm_statement(
    *,
    actor: Any,
    token: Any,
    request: Any = None,
) -> StatementConfirmResult:
    _require_boundary()
    _require_import_permission(actor)
    payload = _load_token(token)
    if payload.get("actor") != getattr(actor, "pk", None):
        raise StatementRejected("preview_actor_mismatch", 409)
    _validate_expiry(payload)
    source_text = payload.get("source")
    if not isinstance(source_text, str) or not source_text:
        raise StatementRejected("preview_token", 400)
    accounts = configured_accounts()
    if source_text not in accounts or source_text not in native_reconciliation.configured_sources():
        raise StatementRejected("source_invalid", 422)
    operation_id = payload.get("operation_id")
    if not isinstance(operation_id, str) or not operation_id or len(operation_id) > 64:
        raise StatementRejected("preview_token", 400)
    state_hash = payload.get("state_hash")
    if not isinstance(state_hash, str) or not state_hash:
        raise StatementRejected("preview_token", 400)
    receipts = _token_receipts(payload)
    quarantines = _token_quarantine(payload)

    with transaction.atomic():
        _require_boundary()
        _require_import_permission(actor)

        if NativeStatementImport.objects.filter(operation_id=operation_id).exists():
            return StatementConfirmResult(
                import_pk=None,
                receipts_created=0,
                existing_receipts=len(receipts),
                quarantined=0,
                replayed=True,
            )

        involved = _involved_references(receipts, quarantines)
        current_state = _existing_receipt_state(source_text, involved)
        if _state_fingerprint(source_text, current_state) != state_hash:
            raise StatementRejected("stale_preview", 409)

        actor_or_none = actor if getattr(actor, "pk", None) else None
        try:
            with transaction.atomic():
                import_record = NativeStatementImport.objects.create(
                    operation_id=operation_id,
                    source=source_text,
                    actor=actor_or_none,
                )
        except IntegrityError:
            # A concurrent confirmation of the same signed preview already
            # committed its transaction-wide idempotency row.
            return StatementConfirmResult(
                import_pk=None,
                receipts_created=0,
                existing_receipts=len(receipts),
                quarantined=0,
                replayed=True,
            )

        created_count = 0
        existing_count = 0
        for receipt_item in receipts:
            existing = NativePaymentReceipt.objects.filter(
                source=source_text, reference=receipt_item.reference
            ).first()
            if receipt_item.action == "existing":
                if existing is None or not _receipt_matches(
                    existing,
                    amount=receipt_item.amount,
                    currency=receipt_item.currency,
                    value_date=receipt_item.value_date,
                ):
                    raise StatementRejected("stale_preview", 409)
                existing_count += 1
                continue
            try:
                with transaction.atomic():
                    NativePaymentReceipt.objects.create(
                        source=source_text,
                        reference=receipt_item.reference,
                        amount=receipt_item.amount,
                        currency=receipt_item.currency,
                        value_date=receipt_item.value_date,
                        actor=actor_or_none,
                    )
                    created_count += 1
            except IntegrityError:
                existing = NativePaymentReceipt.objects.filter(
                    source=source_text, reference=receipt_item.reference
                ).first()
                if existing is not None and _receipt_matches(
                    existing,
                    amount=receipt_item.amount,
                    currency=receipt_item.currency,
                    value_date=receipt_item.value_date,
                ):
                    existing_count += 1
                    continue
                raise StatementRejected("receipt_identity_conflict", 409) from None

        quarantined_count = 0
        for quarantine_item in quarantines:
            try:
                with transaction.atomic():
                    NativeStatementQuarantine.objects.create(
                        source=source_text,
                        reference=quarantine_item.reference,
                        identifier=_new_quarantine_identifier(),
                        dedup_key=quarantine_item.dedup_key,
                        amount=quarantine_item.amount,
                        currency=quarantine_item.currency,
                        reason=quarantine_item.reason,
                        actor=actor_or_none,
                    )
                    quarantined_count += 1
            except IntegrityError:
                existing = NativeStatementQuarantine.objects.filter(
                    dedup_key=quarantine_item.dedup_key
                ).first()
                if existing is None:
                    raise
                # A fresh preview/race of the same evidence reuses the exact
                # existing row; distinct bad rows keep distinct dedup keys.

        import_record.receipts_created = created_count
        import_record.existing_receipts = existing_count
        import_record.quarantined = quarantined_count
        import_record.save(
            update_fields=[
                "receipts_created",
                "existing_receipts",
                "quarantined",
                "updated_at",
            ]
        )
        append_statement_import_audit(
            actor=actor,
            request=request,
            import_record=import_record,
            receipts_created=created_count,
            existing_receipts=existing_count,
            quarantined=quarantined_count,
        )
        return StatementConfirmResult(
            import_pk=import_record.pk,
            receipts_created=created_count,
            existing_receipts=existing_count,
            quarantined=quarantined_count,
            replayed=False,
        )


# ---------------------------------------------------------------------------
# Display and upload helpers
# ---------------------------------------------------------------------------


def durable_quarantine_rows() -> list[dict[str, Any]]:
    sources = sorted(configured_accounts())
    if not sources:
        return []
    rows = NativeStatementQuarantine.objects.filter(source__in=sources).order_by(
        "-pk"
    )
    return [
        {
            "identifier": row.identifier,
            "reference": row.reference,
            "amount_text": _money_text(row.amount),
            "currency": row.currency,
            "reason": row.reason,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def read_upload_bytes(upload: Any) -> bytes:
    """Read at most MAX_UPLOAD_BYTES and close (deleting!) any temp file."""
    try:
        size = getattr(upload, "size", None)
        if isinstance(size, int) and size > MAX_UPLOAD_BYTES:
            raise StatementRejected("file_too_large", 413)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = upload.read(64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                raise StatementRejected("file_too_large", 413)
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        try:
            upload.close()
        except Exception:
            pass
