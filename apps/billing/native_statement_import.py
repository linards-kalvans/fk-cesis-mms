"""Local Swedbank Latvia statement import (W2 D7).

Preview stays in memory. Confirmed originals are encrypted separately
from ledger evidence and expire after six calendar months.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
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
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.agreements.models import Agreement
from apps.billing import native_corrections, native_issuance, native_reconciliation
from apps.billing.models import (
    BillingRecord,
    NativeInvoiceCorrection,
    NativeInvoiceDocument,
    NativePaymentReceipt,
    NativeStatementImport,
    NativeStatementEntry,
    NativeStatementOriginal,
    NativeStatementQuarantine,
)
from apps.billing import statement_retention
from apps.billing.receipt_matching import matching_session
from apps.billing.receipt_classification import save_initial
from apps.core.models import AuditEvent

VIEW_PERMISSION = "billing.view_native_statement_import"
IMPORT_PERMISSION = "billing.import_native_statement"
BANK_DETAILS_PERMISSION = "billing.view_native_statement_bank_details"

STATEMENT_NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"
FIDAVISTA_NAMESPACE = "http://www.bankasoc.lv/fidavista/fidavista0101.xsd"
SWEDBANK_LEGAL_ID = "40003074764"
EXPECTED_BIC = "HABALV22"
MAX_UPLOAD_BYTES = 1024 * 1024
# Pre-upgrade previews did not compare payer accounts on duplicate rows.
STATEMENT_PREVIEW_VERSION = 2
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
_FIDAVISTA_REFERENCE = re.compile(r"fidavista:[0-9a-f]{64}")
_FIDAVISTA_BANK_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,24}")
_WINDOWS_1257_DECLARATION = re.compile(
    rb"""^(<\?xml\s+[^?]*?\bencoding\s*=\s*['"])windows-1257(?=['"])""",
    re.IGNORECASE,
)
_OPAQUE_REFERENCE_PATTERN = re.compile(r"^quarantine-[0-9a-f]{16}$")
_IBAN_LIKE_SEARCH = re.compile(r"[A-Za-z]{2}[0-9]{2}[A-Za-z0-9]{11,34}")
_LONG_ACCOUNT_DIGITS_SEARCH = re.compile(r"[0-9]{11,34}")

_MAX_PURPOSE_FOR_MATCHING = 2048
_MAX_INVOICE_NUMBER = 2_147_483_647  # PositiveIntegerField on PostgreSQL
_INVOICE_REFERENCE = re.compile(r"([A-Z0-9][A-Z0-9-]{0,31})-([0-9]{4,10})")
# Also detect lookalikes so they cannot silently reinforce a different reference.
# A numeric-only token such as a date or personal ID is handled separately.
_REFERENCE_LIKE = re.compile(
    r"(?<![\w-])(\w[\w-]{0,31})[-‐‑‒–—−/－]\d+[\w./‐‑‒–−-]*"
)

REASON_IDENTITY = "Missing or mismatched bank identity"
REASON_AMOUNT = "Malformed amount"
REASON_CONFLICT_DUPLICATE = "Conflicting duplicate identity in statement"
REASON_CONFLICT_KNOWN = "Conflicting known bank identity"
REASON_AMBIGUOUS = "Ambiguous entry with multiple transaction details"
REASON_REVERSAL = "Reversal entry is not an ordinary receipt"
REASON_DATE = "Invalid value date"
REASON_CURRENCY = "Unsupported currency"
REASON_FIDAVISTA_CREDIT_TYPE = "Unsupported FiDAViSta credit type"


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
    referenced_document: NativeInvoiceDocument | None = None

    outstanding_balance: Decimal | None = None
    overpayment: bool = False
    manual_overlap_count: int = 0
    match: dict | None = None
    row_index: int = 0

    @property
    def suggested_document(self) -> NativeInvoiceDocument | None:
        if self.match and self.match["kind"] != "invoice":
            return None
        return self.referenced_document if self.outstanding_balance else None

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
    value_date: date | None = None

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
    payer: str = ""
    purpose: str = ""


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
    entries: list[ET.Element]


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
        if (
            key.casefold().startswith(native_reconciliation.LOCAL_SOURCE_PREFIX)
            != settings.LOCAL_BILLING_ENABLED
        ):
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


def _require_operations_open() -> None:
    from apps.billing.controls import blocked_reason

    if reason := blocked_reason():
        raise StatementRejected(reason, 409)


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
    return _staff_capability(user, IMPORT_PERMISSION) and user.has_perm("billing.retain_native_statement")


def user_can_view_bank_details(user: Any) -> bool:
    return _staff_capability(user, BANK_DETAILS_PERMISSION)


def user_can_open(user: Any) -> bool:
    return bool(
        user_can_view(user) or user_can_import(user) or user_can_view_bank_details(user)
    )


def _require_import_permission(actor: Any) -> None:
    if not user_can_import(actor):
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
    return bool(
        _valid_reference(value)
        or _FIDAVISTA_REFERENCE.fullmatch(value)
        or _OPAQUE_REFERENCE_PATTERN.fullmatch(value)
    )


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
    identity = (
        reference
        if (_valid_reference(reference) or _FIDAVISTA_REFERENCE.fullmatch(reference))
        else ""
    )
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


def _unique_path(node: ET.Element, *path: str) -> str:
    for name in path:
        children = _children(node, name)
        if len(children) != 1:
            return ""
        node = children[0]
    return _node_text(node) if not len(node) else ""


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


def _validate_namespace(root: ET.Element, namespace: str = STATEMENT_NAMESPACE) -> None:
    expected_prefix = "{" + namespace + "}"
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


def _parse_credit_entry(entry: ET.Element, row_index: int) -> list[tuple[str, Any]]:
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
                    amount=_money(amount_value)
                    if amount_value is not None
                    else Decimal("0.00"),
                    currency=safe_currency,
                    value_date=value_date,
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
                payer=_unique_path(entry, "NtryDtls", "TxDtls", "RltdPties", "Dbtr", "Nm"),
                purpose=" ".join(_node_text(n) for n in _children(_child(_child(_child(entry, "NtryDtls"), "TxDtls"), "RmtInf"), "Ustrd")),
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


def _fidavista_key(source: str) -> bytes | None:
    keys = settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS
    if source not in keys:
        if settings.LOCAL_BILLING_ENABLED:
            raise StatementRejected("fidavista_key_invalid", 403)
        return None
    key = keys[source]
    if not isinstance(key, str) or not _DEDUP_KEY_PATTERN.fullmatch(key):
        raise StatementRejected("fidavista_key_invalid", 403)
    return bytes.fromhex(key)


def _fidavista_binding(key: bytes | None, account: str) -> str | None:
    if key is None:
        return None
    return hmac.digest(
        key, b"fidavista-config\0" + account.encode("utf-8"), "sha256"
    ).hex()


def _camt_account_binding(account: str) -> str:
    return hmac.digest(
        settings.SECRET_KEY.encode(), b"billing.camt-account.v1\0" + account.encode(), "sha256"
    ).hex()


def _verify_unbound_camt_history(
    accounts: dict[str, str], confirmed_sources: set[str]
) -> None:
    legacy = native_reconciliation.source_partition(NativeStatementImport.objects).filter(
        fidavista_binding="", camt_account_binding=""
    ).exclude(source__in=confirmed_sources)
    remaining = legacy.count()
    if not remaining:
        return
    originals = NativeStatementOriginal.objects.filter(
        statement__in=legacy, expires_at__gt=timezone.now()
    ).select_related("statement")
    for original in originals.iterator():
        account = accounts.get(original.statement.source)
        if account is None or _fidavista_key(original.statement.source) is not None:
            raise StatementRejected("fidavista_source_conflict", 409)
        try:
            # Use only the secured account-validation path. The historical
            # payload and parsed values never leave this function.
            _parse_document(statement_retention.decrypt(original), account)
        except (InvalidToken, ValueError, StatementRejected):
            raise StatementRejected("fidavista_source_conflict", 409) from None
        remaining -= 1
    if remaining:
        raise StatementRejected("fidavista_source_conflict", 409)


def _check_statement_source_history(
    source: str, accounts: dict[str, str], binding: str | None
) -> None:
    # Account comparison is for configuration only. Keep the existing
    # exact account validation and receipt HMAC inputs for stored identities.
    account_identity = "".join(accounts[source].split()).upper()
    if any(
        other != source and "".join(account.split()).upper() == account_identity
        for other, account in accounts.items()
    ):
        raise StatementRejected("fidavista_source_conflict", 409)

    # A previous binding must still be verifiable under its original source.
    # Without the original config we cannot rule out a renamed account with a
    # changed key. Leave its receipts and import evidence intact for review.
    reconciliation_sources = native_reconciliation.configured_sources()
    imports_in_mode = native_reconciliation.source_partition(NativeStatementImport.objects)
    previous_bindings = (
        imports_in_mode.exclude(fidavista_binding="")
        .order_by()
        .values_list("source", "fidavista_binding")
        .distinct()
    )
    for previous_source, previous_binding in previous_bindings:
        if (
            previous_source not in accounts
            or previous_source not in reconciliation_sources
            or _fidavista_binding(_fidavista_key(previous_source), accounts[previous_source])
            != previous_binding
        ):
            raise StatementRejected("fidavista_source_conflict", 409)

    previous_camt_bindings = (
        imports_in_mode.exclude(camt_account_binding="")
        .order_by()
        .values_list("source", "camt_account_binding")
        .distinct()
    )
    confirmed_camt_sources = set()
    for previous_source, previous_binding in previous_camt_bindings:
        if (
            previous_source not in accounts
            or previous_source not in reconciliation_sources
            or _fidavista_key(previous_source) is not None
            or _camt_account_binding(accounts[previous_source]) != previous_binding
        ):
            raise StatementRejected("fidavista_source_conflict", 409)
        confirmed_camt_sources.add(previous_source)

    # A new camt binding attests all unbound imports already checked for
    # that source. This leaves historical import records untouched.
    _verify_unbound_camt_history(
        {name: account for name, account in accounts.items() if name in reconciliation_sources},
        confirmed_camt_sources,
    )

    imports = NativeStatementImport.objects.filter(source=source)
    if imports.exclude(fidavista_binding=binding or "").exists():
        raise StatementRejected("fidavista_source_conflict", 409)
    if (
        binding is not None
        and not imports.exists()
        and (NativePaymentReceipt.objects.filter(source=source).exists())
    ):
        raise StatementRejected("fidavista_source_conflict", 409)


def _lock_statement_imports() -> None:
    # Different workers may have different source mappings during a config
    # change. Serialize the history check and write before taking source locks.
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [57187, 7])


def _single_text(parent: ET.Element, name: str) -> str:
    nodes = _children(parent, name)
    if len(nodes) > 1 or (nodes and len(nodes[0])):
        raise StatementRejected("envelope_invalid", 400)
    return _node_text(nodes[0]) if nodes else ""


def _parse_fidavista(
    root: ET.Element, expected_account: str, key: bytes
) -> _ParsedStatement:
    _validate_namespace(root, FIDAVISTA_NAMESPACE)
    statements = _children(root, "Statement")
    if root.tag != f"{{{FIDAVISTA_NAMESPACE}}}FIDAVISTA" or len(statements) != 1:
        raise StatementRejected("envelope_invalid", 400)
    statement = statements[0]
    banks = _children(statement, "BankSet")
    if len(banks) != 1 or _single_text(banks[0], "LegalId") != SWEDBANK_LEGAL_ID:
        raise StatementRejected("account_bic_invalid", 422)
    accounts = _children(statement, "AccountSet")
    if len(accounts) != 1 or _single_text(accounts[0], "AccNo") != expected_account:
        raise StatementRejected("account_mismatch", 422)
    currencies = _children(accounts[0], "CcyStmt")
    if len(currencies) != 1 or _single_text(currencies[0], "Ccy") != "EUR":
        raise StatementRejected("statement_currency_invalid", 422)

    entries = _children(currencies[0], "TrxSet")
    if len(entries) != sum(1 for _ in root.iter(f"{{{FIDAVISTA_NAMESPACE}}}TrxSet")):
        raise StatementRejected("envelope_invalid", 400)
    candidates: list[_Candidate] = []
    quarantines: list[PlannedQuarantine] = []
    for row_index, entry in enumerate(entries):
        direction = _single_text(entry, "CorD")
        if direction == "D":
            continue
        if direction != "C":
            raise StatementRejected("entry_indicator_invalid", 422)
        bank_ref = _single_text(entry, "BankRef")
        reference = ""
        if _FIDAVISTA_BANK_REFERENCE.fullmatch(bank_ref):
            identity = (
                "fidavista-receipt\0" + expected_account + "\0" + bank_ref
            ).encode()
            reference = "fidavista:" + hmac.digest(key, identity, "sha256").hex()
        amount = _parse_amount_text(_single_text(entry, "AccAmt"))
        date_field = "ValueDate" if _children(entry, "ValueDate") else "BookDate"
        value_date = _parse_date_text(_single_text(entry, date_field))
        if _single_text(entry, "TypeCode") != "INP":
            reason = REASON_FIDAVISTA_CREDIT_TYPE
        elif not reference:
            reason = REASON_IDENTITY
        elif amount is None:
            reason = REASON_AMOUNT
        elif value_date is None:
            reason = REASON_DATE
        else:
            # Remittance text is optional evidence. An ambiguous purpose
            # cannot invalidate an otherwise verified bank transaction.
            purposes = _children(entry, "PmtInfo")
            purpose = (
                _node_text(purposes[0])
                if len(purposes) == 1 and not len(purposes[0])
                else ""
            )
            candidates.append(
                _Candidate(
                    reference=reference,
                    amount=amount,
                    currency="EUR",
                    value_date=value_date,
                    structured_refs=(),
                    row_index=row_index,
                    payer=_unique_path(entry, "CPartySet", "AccHolder", "Name"),
                    purpose=purpose,
                )
            )
            continue
        quarantines.append(
            PlannedQuarantine(
                reference, amount or Decimal("0.00"), "EUR", reason, row_index, value_date=value_date
            )
        )
    return _ParsedStatement(candidates, quarantines, entries)


def _parse_document(
    raw: bytes, expected_account: str, fidavista_key: bytes | None = None
) -> _ParsedStatement:
    if not isinstance(raw, (bytes, bytearray)):
        raise StatementRejected("statement_invalid", 400)
    data = bytes(raw)
    if not data:
        raise StatementRejected("statement_empty", 400)
    if len(data) > MAX_UPLOAD_BYTES:
        raise StatementRejected("file_too_large", 413)
    if fidavista_key is not None and _WINDOWS_1257_DECLARATION.match(data):
        if b"\x00" in data:
            raise StatementRejected("statement_encoding_invalid", 400)
        try:
            data = _WINDOWS_1257_DECLARATION.sub(rb"\g<1>UTF-8", data, count=1)
            data = data.decode("cp1257").encode("utf-8")
        except UnicodeDecodeError:
            raise StatementRejected("statement_encoding_invalid", 400) from None
    else:
        data = _decode_strict_utf8(data)
    if _UNSAFE_XML_PATTERN.search(data):
        raise StatementRejected("unsafe_xml", 400)
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise StatementRejected("malformed_xml", 400) from None
    if fidavista_key is not None:
        return _parse_fidavista(root, expected_account, fidavista_key)
    _validate_namespace(root)
    bucket = _child(root, "BkToCstmrStmt")
    if bucket is None or len(_children(root, "BkToCstmrStmt")) != 1:
        raise StatementRejected("envelope_invalid", 400)
    statements = _children(bucket, "Stmt")
    if not statements:
        raise StatementRejected("envelope_invalid", 400)

    candidates: list[_Candidate] = []
    quarantines: list[PlannedQuarantine] = []
    entries = []
    row_index = 0
    for stmt in statements:
        _validate_statement_account(stmt, expected_account)
        for entry in _children(stmt, "Ntry"):
            entries.append(entry)
            for kind, payload in _parse_credit_entry(entry, row_index):
                if kind == "quarantine":
                    quarantines.append(cast(PlannedQuarantine, payload))
                else:
                    candidates.append(cast(_Candidate, payload))
            row_index += 1
    return _ParsedStatement(candidates, quarantines, entries)


# ---------------------------------------------------------------------------
# Suggestions (advisory only)
# ---------------------------------------------------------------------------


def _document_eligible_for_review(document: NativeInvoiceDocument) -> bool:
    try:
        series = native_issuance.configured_series()
        if not series or not native_issuance.series_allowed(document.series):
            return False
        if not settings.LOCAL_BILLING_ENABLED and document.series != series:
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
        return True
    except Exception:
        return False


def _has_agreement_reference(reference: str) -> bool:
    # Agreement numbers are padded to at least three digits, so their format
    # overlaps with invoice numbers from sequence 1000 onward.
    return bool(Agreement.objects.filter(agreement_number__iexact=reference).exists())


def _referenced_document(
    purpose: str,
    structured_refs: tuple[str, ...],
) -> tuple[NativeInvoiceDocument | None, bool]:
    """Return eligible exact evidence and whether the reference was unsafe."""
    text = purpose.strip()
    if len(text) > _MAX_PURPOSE_FOR_MATCHING:
        return None, True

    current_series = native_issuance.configured_series()
    if not current_series:
        return None, False
    apparent_refs = {
        token.group()
        for token in _REFERENCE_LIKE.finditer(text)
        # Numeric prefixes are valid too. Ignore only common non-reference
        # shapes in the description, unless they identify an authorised series.
        if native_issuance.series_allowed(token.group(1))
        or not re.fullmatch(
            r"[0-9]{6}-[0-9]{5}|[0-9]{4}-[0-9]{2}(?:-[0-9]{2})?|[0-9]{4}/[0-9]{4}\.?",
            token.group(),
        )
    }
    refs = {ref for ref in structured_refs if ref}
    if not refs and not apparent_refs:
        return None, False

    # Only a complete whitespace-delimited token at the start of the purpose
    # may introduce an invoice reference. Elsewhere we only check for conflict.
    leading_token = text.split(maxsplit=1)[0] if text else ""
    if len(refs) > 1:
        return None, True
    reference = next(iter(refs), leading_token)
    if apparent_refs - {reference}:
        return None, True

    parsed = _INVOICE_REFERENCE.fullmatch(reference)
    if parsed is None:
        return None, True
    series, digits = parsed.groups()
    number = int(digits)
    if (
        not 0 < number <= _MAX_INVOICE_NUMBER
        or digits != f"{number:04d}"
        or not native_issuance.series_allowed(series)
        or (not settings.LOCAL_BILLING_ENABLED and series != current_series)
    ):
        return None, True
    if _has_agreement_reference(reference):
        return None, True
    document = (
        NativeInvoiceDocument.objects.select_related("billing_record")
        .filter(series=series, number=number)
        .first()
    )
    if document is None or not _document_eligible_for_review(document):
        return None, True
    return document, False


def _match_candidates(
    candidates: list[_Candidate],
    entries: list[ET.Element],
    source: str,
    *,
    fidavista: bool,
) -> dict[str, tuple[dict, NativeInvoiceDocument | None]]:
    from . import payer_memory, receipt_intelligence, statement_details

    results: dict[str, tuple[dict, NativeInvoiceDocument | None]] = {}
    payer_key = settings.W2_PAYER_KEY
    with matching_session():
        for candidate in candidates:
            classification, document = receipt_intelligence.match(
                candidate.payer, candidate.purpose, candidate.structured_refs
            )
            if payer_key and document is not None:
                account = statement_details.payer_account(
                    entries[candidate.row_index], fidavista=fidavista
                )
                digest = payer_memory.payer_identifier(account, source, payer_key)
                support = payer_memory.supported_members_for_source(source, digest)
                classification = receipt_intelligence.check_remembered_payer(
                    classification, document, support
                )
            match = classification, document
            previous = results.get(candidate.reference)
            if previous is not None and previous != match:
                match = (
                    receipt_intelligence._reference_conflict(
                        "Maksājuma dati ir pretrunīgi."
                    ),
                    None,
                )
            results[candidate.reference] = match
    return results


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


def _manual_overlap_count(source: str, item: Any) -> int:
    if item.action != "create":
        return 0
    return int(
        NativePaymentReceipt.objects.filter(
            source__in=native_reconciliation.manual_receipt_sources(),
            amount=item.amount,
            currency=item.currency,
            value_date=item.value_date,
        )
        .exclude(source=source)
        .count()
    )


def preview_statement(
    *,
    actor: Any,
    source: Any,
    raw: bytes,
    request: Any = None,
) -> StatementPreview:
    _require_boundary()
    from apps.billing.controls import allocation_scope_conflict

    _require_import_permission(actor)
    if allocation_scope_conflict():
        raise StatementRejected("allocation_scope_conflict", 409)
    source_text = source.strip() if isinstance(source, str) else ""
    if not source_text or source_text != source:
        raise StatementRejected("source_invalid", 422)
    accounts = configured_accounts()
    if (
        source_text not in accounts
        or source_text not in native_reconciliation.configured_sources()
    ):
        raise StatementRejected("source_invalid", 422)
    expected_account = accounts[source_text]
    raw_bytes = bytes(raw)
    file_digest = hashlib.sha256(raw_bytes).hexdigest()
    fidavista_key = _fidavista_key(source_text)
    fidavista_binding = _fidavista_binding(fidavista_key, expected_account)
    camt_account_binding = _camt_account_binding(expected_account) if fidavista_key is None else ""
    _check_statement_source_history(source_text, accounts, fidavista_binding)
    parsed = _parse_document(raw_bytes, expected_account, fidavista_key)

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
            from .statement_details import payer_account

            payloads = {
                (
                    item.amount, item.currency, item.value_date, item.payer,
                    item.purpose, item.structured_refs,
                    payer_account(parsed.entries[item.row_index], fidavista=fidavista_key is not None),
                )
                for item in group
            }
            if len(payloads) > 1:
                for item in group:
                    quarantines.append(
                        PlannedQuarantine(
                            reference=item.reference,
                            amount=item.amount,
                            currency=item.currency,
                            reason=REASON_CONFLICT_DUPLICATE,
                            value_date=item.value_date,
                            row_index=item.row_index,
                        )
                    )
                continue
        resolved_candidates.append(group[0])

    existing_map = {
        row.reference: row
        for row in NativePaymentReceipt.objects.filter(
            source=source_text,
            reference__in=[item.reference for item in resolved_candidates],
        )
    }
    candidate_matches = _match_candidates(
        parsed.candidates, parsed.entries, source_text, fidavista=fidavista_key is not None
    )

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
                        value_date=candidate.value_date,
                        row_index=candidate.row_index,
                    )
                )
                continue
        else:
            action = "create"
        match, document = candidate_matches[candidate.reference]
        planned.append(
            PlannedReceipt(
                action=action,
                reference=candidate.reference,
                amount=candidate.amount,
                currency=candidate.currency,
                value_date=candidate.value_date,
                referenced_document=document,
                match=match,
                row_index=candidate.row_index,
            )
        )

    proposed: dict[int, Decimal] = {}
    for plan_row in planned:
        if plan_row.action == "create" and plan_row.referenced_document:
            pk = plan_row.referenced_document.pk
            proposed[pk] = proposed.get(pk, Decimal("0")) + plan_row.amount

    reviewed_plans = []
    for plan_row in planned:
        balance = (
            native_corrections.outstanding(plan_row.referenced_document)
            if plan_row.referenced_document
            else None
        )
        reviewed_plans.append(
            replace(
                plan_row,
                outstanding_balance=balance,
                overpayment=bool(
                    plan_row.action == "create"
                    and balance is not None
                    and plan_row.referenced_document is not None
                    and proposed[plan_row.referenced_document.pk] > balance
                ),
                manual_overlap_count=_manual_overlap_count(source_text, plan_row),
            )
        )
    planned = reviewed_plans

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
        "version": STATEMENT_PREVIEW_VERSION,
        "scope": "statement-import",
        "actor": getattr(actor, "pk", None),
        "operation_id": operation_id,
        "file_digest": file_digest,
        "source": source_text,
        "fidavista_binding": fidavista_binding,
        "camt_account_binding": camt_account_binding,
        "issued_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "state_hash": state_hash,
        "review_state": [
            {
                "document_id": item.referenced_document.pk
                if item.referenced_document
                else None,
                "balance": _money_text(item.outstanding_balance)
                if item.outstanding_balance is not None
                else None,
                "manual_overlap_count": item.manual_overlap_count,
                "overpayment": item.overpayment,
                "match": item.match,
            }
            for item in planned
        ],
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
                "row_index": item.row_index,
                "value_date": item.value_date.isoformat() if item.value_date else None,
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
        hashlib.sha256((PREVIEW_TOKEN_KEY_SALT + ":" + secret).encode("utf-8")).digest()
    )
    return Fernet(key)


def _seal_token(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return _token_fernet().encrypt(encoded).decode("ascii")


def _load_token(token: Any, *, scope: str = "statement-import") -> dict[str, Any]:
    if not isinstance(token, str) or not token:
        raise StatementRejected("preview_token", 400)
    try:
        raw = _token_fernet().decrypt(token.encode("ascii"))
        payload = json.loads(raw.decode("utf-8"))
    except (InvalidToken, UnicodeError, ValueError, TypeError):
        raise StatementRejected("preview_token", 400) from None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != (STATEMENT_PREVIEW_VERSION if scope == "statement-import" else 1)
        or payload.get("scope") != scope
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
        if (
            not isinstance(reference, str)
            or not (
                _valid_reference(reference) or _FIDAVISTA_REFERENCE.fullmatch(reference)
            )
            or reference in seen
        ):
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
        if not isinstance(entry.get("row_index"), int):
            raise StatementRejected("stale_preview", 409)
        items.append(
            PlannedQuarantine(
                row_index=entry["row_index"],
                reference=reference,
                amount=amount,
                currency=currency,
                reason=reason,
                value_date=_parse_date_text(entry.get("value_date")),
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
    data: bytes,
    request: Any = None,
    reviewed: bool = False,
) -> StatementConfirmResult:
    _require_boundary()
    _require_import_permission(actor)
    payload = _load_token(token)
    if payload.get("actor") != getattr(actor, "pk", None):
        raise StatementRejected("preview_actor_mismatch", 409)
    _validate_expiry(payload)
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise StatementRejected("statement_required", 400)
    digest = hashlib.sha256(data).hexdigest()
    if digest != payload.get("file_digest"):
        raise StatementRejected("statement_mismatch", 409)
    source_text = payload.get("source")
    if not isinstance(source_text, str) or not source_text:
        raise StatementRejected("preview_token", 400)
    accounts = configured_accounts()
    if (
        source_text not in accounts
        or source_text not in native_reconciliation.configured_sources()
    ):
        raise StatementRejected("source_invalid", 422)
    fidavista_binding = _fidavista_binding(
        _fidavista_key(source_text), accounts[source_text]
    )
    camt_account_binding = _camt_account_binding(accounts[source_text]) if fidavista_binding is None else ""
    if (
        payload.get("fidavista_binding") != fidavista_binding
        or payload.get("camt_account_binding") != camt_account_binding
    ):
        raise StatementRejected("stale_preview", 409)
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
        _lock_statement_imports()
        for lock_source in sorted(native_reconciliation.configured_sources()):
            native_reconciliation.lock_statement_source(lock_source)
        _check_statement_source_history(source_text, accounts, fidavista_binding)

        if NativeStatementImport.objects.filter(source=source_text, original_digest=digest).exists():
            return StatementConfirmResult(
                import_pk=None,
                receipts_created=0,
                existing_receipts=len(receipts),
                quarantined=0,
                replayed=True,
            )

        review_state = payload.get("review_state")
        if (
            not isinstance(review_state, list)
            or len(review_state) != len(receipts)
            or any(not isinstance(state, dict) for state in review_state)
        ):
            raise StatementRejected("preview_token", 400)
        document_ids = {
            state["document_id"]
            for state in review_state
            if state.get("document_id") is not None
        }
        pointers = NativeInvoiceDocument.objects.filter(pk__in=document_ids).order_by(
            "billing_record_id", "pk"
        )
        locked_documents = {}
        for pointer in pointers:
            _, locked_document = native_corrections._lock_record_and_document(pointer.pk)
            locked_documents[locked_document.pk] = locked_document
        if len(locked_documents) != len(document_ids):
            raise StatementRejected("stale_preview", 409)
        key = _fidavista_key(source_text)
        reparsed = _parse_document(data, accounts[source_text], key)
        matches = _match_candidates(
            reparsed.candidates, reparsed.entries, source_text, fidavista=key is not None
        )
        for item, state in zip(receipts, review_state, strict=True):
            current_match = matches.get(item.reference)
            if current_match is None:
                raise StatementRejected("stale_preview", 409)
            classification, referenced = current_match
            if (
                classification != state.get("match")
                or (referenced.pk if referenced else None) != state.get("document_id")
            ):
                raise StatementRejected("stale_preview", 409)
            document_id = state.get("document_id")
            document = locked_documents.get(document_id)
            if document_id is not None and (
                document is None
                or not _document_eligible_for_review(document)
                or _money_text(native_corrections.outstanding(document))
                != state.get("balance")
            ):
                raise StatementRejected("stale_preview", 409)
            if _manual_overlap_count(source_text, item) != state.get(
                "manual_overlap_count"
            ):
                raise StatementRejected("stale_preview", 409)
            if (
                state.get("overpayment") or state.get("manual_overlap_count")
            ) and not reviewed:
                raise StatementRejected("review_required", 422)

        involved = _involved_references(receipts, quarantines)
        current_state = _existing_receipt_state(source_text, involved)
        if _state_fingerprint(source_text, current_state) != state_hash:
            raise StatementRejected("stale_preview", 409)

        _require_operations_open()
        actor_or_none = actor if getattr(actor, "pk", None) else None
        try:
            with transaction.atomic():
                import_record = NativeStatementImport.objects.create(
                    operation_id=operation_id,
                    original_digest=digest,
                    source=source_text,
                    fidavista_binding=fidavista_binding or "",
                    camt_account_binding=camt_account_binding,
                    actor=actor_or_none,
                )
        except IntegrityError:
            if not NativeStatementImport.objects.filter(
                operation_id=operation_id, source=source_text, original_digest=digest
            ).exists():
                raise
            return StatementConfirmResult(
                import_pk=None,
                receipts_created=0,
                existing_receipts=len(receipts),
                quarantined=0,
                replayed=True,
            )

        pointers_by_row = []
        source_rows: dict[str, int] = {}
        for candidate in reparsed.candidates:
            source_rows.setdefault(candidate.reference, candidate.row_index)
        created_count = 0
        existing_count = 0
        for receipt_item, receipt_review in zip(receipts, review_state, strict=True):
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
                    receipt = NativePaymentReceipt.objects.create(
                        source=source_text,
                        reference=receipt_item.reference,
                        amount=receipt_item.amount,
                        currency=receipt_item.currency,
                        value_date=receipt_item.value_date,
                        actor=actor_or_none,
                    )
                    save_initial(receipt, actor, receipt_review["match"])
                    pointers_by_row.append(NativeStatementEntry(receipt=receipt, row_index=source_rows[receipt.reference]))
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
                    evidence = NativeStatementQuarantine.objects.create(
                        source=source_text,
                        reference=quarantine_item.reference,
                        identifier=_new_quarantine_identifier(),
                        dedup_key=quarantine_item.dedup_key,
                        amount=quarantine_item.amount,
                        currency=quarantine_item.currency,
                        reason=quarantine_item.reason,
                        value_date=quarantine_item.value_date,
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
                evidence = existing
            evidence.statements.add(import_record)
            pointers_by_row.append(NativeStatementEntry(quarantine=evidence, row_index=quarantine_item.row_index))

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
        original = statement_retention.retain(import_record, data)
        for pointer in pointers_by_row:
            pointer.original = original
        NativeStatementEntry.objects.bulk_create(pointers_by_row)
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
