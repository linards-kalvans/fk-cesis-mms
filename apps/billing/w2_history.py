"""Read-only checks of persistent W2 data shared by web and worker preflight."""

import os
from collections import defaultdict
from contextlib import closing
from email import policy
from email.parser import BytesHeaderParser
from pathlib import Path
from stat import S_IMODE, S_ISREG

from cryptography.fernet import InvalidToken
from django.conf import settings
from django.db.models import F
from django.utils import timezone

from apps.agreements.models import Agreement

from . import (
    native_delivery,
    native_issuance,
    native_statement_import,
    statement_retention,
)
from .payer_memory import payer_identifier
from .statement_details import payer_account
from .models import (
    BillingRecord,
    NativeInvoiceDocument,
    NativeInvoicePaymentEvidence,
    NativeInvoiceSequence,
    NativeInvoiceTerminationEvidence,
    NativePayerLink,
    NativePaymentReceipt,
    NativeReceiptSource,
    NativeStatementEntry,
    NativeStatementImport,
    NativeStatementOriginal,
    NativeStatementQuarantine,
)


class W2HistoryError(RuntimeError):
    """Fixed diagnostic. Never include a path, data identifier or input value."""


def synthetic_fixture_record(record: BillingRecord) -> bool:
    """Check fixtures against canonical, currently verified TEST ownership."""
    agreement = record.agreement
    if (
        record.status != BillingRecord.Status.CONFIRMED
        or agreement is None
        or agreement.member_id != record.member_id
        or agreement.state not in (Agreement.State.SIGNED, Agreement.State.DISCONTINUED)
        or agreement.signed_at is None
    ):
        return False

    from .native_corrections import _record_provider_conflict

    if _record_provider_conflict(record):
        return False
    try:
        native_delivery.recipient_for_record(record)
    except native_delivery.DeliveryRejected:
        return False
    return True


def synthetic_fixture_document(document: NativeInvoiceDocument) -> bool:
    series = native_issuance.configured_series()
    return bool(
        series
        and document.series == series
        and synthetic_fixture_record(document.billing_record)
    )


def _verify_fixtures() -> None:
    document_ids = settings.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES
    documents = NativeInvoiceDocument.objects.select_related(
        "billing_record__agreement", "billing_record__member__guardian__parent_account"
    ).in_bulk(document_ids)
    if len(documents) != len(document_ids) or any(
        not synthetic_fixture_document(document) for document in documents.values()
    ):
        raise W2HistoryError("Payment evidence fixture ownership was not verified")

    for document_id, source, state in NativeInvoicePaymentEvidence.objects.filter(
        document_id__in=documents
    ).values_list("document_id", "source_id", "state"):
        if document_ids[str(document_id)].get(source) != state:
            raise W2HistoryError("Payment fixture conflicts with stored evidence")

    termination = settings.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES
    records = BillingRecord.objects.select_related(
        "agreement", "member__guardian__parent_account"
    ).in_bulk(termination)
    if len(records) != len(termination) or any(
        not synthetic_fixture_record(record) for record in records.values()
    ):
        raise W2HistoryError("Termination fixture ownership was not verified")
    for record_id, source_id in NativeInvoiceTerminationEvidence.objects.filter(
        record_id__in=records
    ).values_list("record_id", "source_id"):
        if source_id != termination[str(record_id)]:
            raise W2HistoryError("Termination fixture conflicts with stored evidence")


def _verify_statement_entries(
    original: NativeStatementOriginal, parsed: native_statement_import._ParsedStatement
) -> None:
    bank = native_statement_import
    statement = original.statement
    candidates = {row.row_index: row for row in parsed.candidates}
    quarantines = {row.row_index: row for row in parsed.quarantines}
    candidate_payloads: dict[str, set[tuple]] = defaultdict(set)
    for row in parsed.candidates:
        candidate_payloads[row.reference].add(
            (
                row.amount,
                row.currency,
                row.value_date,
                row.payer,
                row.purpose,
                row.structured_refs,
            )
        )
    associated_cases = set(statement.exceptions.values_list("pk", flat=True))
    checked_dates: set[int] = set()
    entries = (
        NativeStatementEntry.objects.filter(original=original)
        .select_related("receipt", "quarantine")
        .order_by("row_index")
    )
    active_links: dict[int, set[str]] = defaultdict(set)
    for receipt_id, digest in NativePayerLink.objects.filter(
        receipt__nativestatemententry__original=original, revoked_at__isnull=True
    ).values_list("receipt_id", "digest"):
        active_links[receipt_id].add(digest)
    for entry in entries:
        candidate = candidates.get(entry.row_index)
        if (receipt := entry.receipt) is not None:
            if (
                candidate is None
                or receipt.source != statement.source
                or receipt.reference != candidate.reference
                or receipt.amount != candidate.amount
                or receipt.currency != candidate.currency
                or receipt.value_date != candidate.value_date
            ):
                raise W2HistoryError("Stored statement receipt row did not verify")
            if receipt.pk in active_links:
                account = payer_account(
                    parsed.entries[entry.row_index],
                    fidavista=bool(statement.fidavista_binding),
                )
                digest = payer_identifier(
                    account, statement.source, settings.W2_PAYER_KEY
                )
                if not digest or active_links[receipt.pk] != {digest}:
                    raise W2HistoryError("Active payer binding did not verify")
            continue

        case = entry.quarantine
        if (
            case is None
            or case.pk not in associated_cases
            or case.source != statement.source
        ):
            raise W2HistoryError(
                "Stored statement quarantine association did not verify"
            )
        planned = quarantines.get(entry.row_index)
        if planned is None and candidate is not None:
            # Valid parsed credits can become exceptions during import after
            # comparing duplicate payloads or an existing receipt.
            if (
                case.reason == bank.REASON_CONFLICT_DUPLICATE
                and len(candidate_payloads[candidate.reference]) > 1
            ) or (
                case.reason == bank.REASON_CONFLICT_KNOWN
                and NativePaymentReceipt.objects.filter(
                    source=statement.source, reference=candidate.reference
                )
                .exclude(
                    amount=candidate.amount,
                    currency=candidate.currency,
                    value_date=candidate.value_date,
                )
                .exists()
            ):
                planned = bank.PlannedQuarantine(
                    reference=candidate.reference,
                    amount=candidate.amount,
                    currency=candidate.currency,
                    reason=case.reason,
                    row_index=candidate.row_index,
                    value_date=candidate.value_date,
                )
        if planned is None:
            raise W2HistoryError("Stored statement quarantine row did not verify")
        dedup_key = planned.dedup_key or bank._derive_dedup_key(
            source=statement.source,
            reference=planned.reference,
            amount=planned.amount,
            currency=planned.currency,
            reason=planned.reason,
            row_index=entry.row_index,
            file_digest=statement.original_digest,
        )
        display_reference = (
            planned.reference
            if bank._valid_reference(planned.reference)
            else bank._opaque_quarantine_reference(dedup_key)
        )
        if (
            case.dedup_key != dedup_key
            or case.reference != display_reference
            or case.amount != planned.amount
            or case.currency != planned.currency
            or case.reason != planned.reason
        ):
            raise W2HistoryError("Stored statement quarantine row did not verify")
        # A deduplicated case retains the value date of its first appearance.
        # Later imports can link to the same case while carrying another date.
        if case.pk not in checked_dates:
            checked_dates.add(case.pk)
            if (
                case.statements.order_by("pk").values_list("pk", flat=True).first()
                == statement.pk
                and case.value_date != planned.value_date
            ):
                raise W2HistoryError(
                    "Stored statement quarantine value date did not verify"
                )


def _verify_statements() -> None:
    bank = native_statement_import
    accounts = bank.configured_accounts()
    statement_sources = tuple(accounts)
    sources = tuple(settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES)
    if (
        NativeReceiptSource.objects.exclude(source__in=sources).exists()
        or NativePaymentReceipt.objects.exclude(source__in=sources).exists()
        or NativeStatementImport.objects.exclude(source__in=statement_sources).exists()
        or NativeStatementQuarantine.objects.exclude(
            source__in=statement_sources
        ).exists()
        or NativePayerLink.objects.exclude(source=F("receipt__source")).exists()
    ):
        raise W2HistoryError("Configured TEST sources do not match financial history")

    # Imports predating retention have no digest. Later originals can be
    # purged only after their six-calendar-month retention window.
    now = timezone.now()
    missing = NativeStatementImport.objects.filter(
        nativestatementoriginal__isnull=True
    ).exclude(original_digest="")
    with closing(missing.values_list("created_at", flat=True).iterator()) as dates:
        if any(statement_retention.expiry(created) > now for created in dates):
            raise W2HistoryError("An unexpired statement original is missing")

    try:
        for source, account in accounts.items():
            binding = bank._fidavista_binding(bank._fidavista_key(source), account)
            bank._check_statement_source_history(source, accounts, binding)

        with closing(
            NativeStatementOriginal.objects.select_related("statement").iterator(
                chunk_size=4
            )
        ) as originals:
            for original in originals:
                source = original.statement.source
                parsed = bank._parse_document(
                    statement_retention.decrypt(original),
                    accounts[source],
                    bank._fidavista_key(source),
                )
                _verify_statement_entries(original, parsed)
    except InvalidToken, KeyError, ValueError, bank.StatementRejected:
        raise W2HistoryError(
            "Stored statement or source binding did not verify"
        ) from None


def _verify_invoices() -> None:
    sequences = dict(NativeInvoiceSequence.objects.values_list("series", "last_number"))
    with closing(NativeInvoiceDocument.objects.iterator(chunk_size=4)) as documents:
        for document in documents:
            try:
                pdf = native_delivery.canonical_pdf(document)
            except native_delivery.DeliveryRejected:
                raise W2HistoryError("Stored invoice PDF did not verify") from None
            if (
                not pdf.startswith(b"%PDF-")
                or document.content_type != "application/pdf"
                or len(pdf) != document.file_size
                or not 1 <= document.number <= sequences.get(document.series, 0)
            ):
                raise W2HistoryError("Stored invoice PDF or sequence did not verify")


def _private_mail_file(metadata: os.stat_result) -> bool:
    return (
        S_ISREG(metadata.st_mode)
        and metadata.st_uid == os.geteuid()
        and S_IMODE(metadata.st_mode) == 0o600
        and metadata.st_nlink == 1
    )


def _verify_message(path: Path, expected: os.stat_result) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (
            expected.st_dev,
            expected.st_ino,
        ) or not _private_mail_file(opened):
            raise W2HistoryError(
                "Stored synthetic mail entry changed during verification"
            )
        # The writer emits a bounded header block. Read only the header, never
        # materialize the private message body or attachment during preflight.
        header = bytearray()
        while len(header) < 64 * 1024:
            line = stream.readline(4096)
            if line in (b"\n", b"\r\n"):
                break
            if not line.endswith(b"\n"):
                raise W2HistoryError("Stored synthetic message header is invalid")
            header.extend(line)
        else:
            raise W2HistoryError("Stored synthetic message header is invalid")
    try:
        parsed = BytesHeaderParser(policy=policy.default).parsebytes(bytes(header))
        recipients = parsed.get_all("To", [])
        if (
            parsed.defects
            or len(recipients) != 1
            or recipients[0].defects
            or len(recipients[0].addresses) != 1
            or not native_delivery.is_synthetic_recipient(
                recipients[0].addresses[0].addr_spec.lower()
            )
            or any(
                parsed.get_all(name)
                for name in ("Cc", "Bcc", "Resent-To", "Resent-Cc", "Resent-Bcc")
            )
        ):
            raise W2HistoryError("Stored synthetic message recipient did not verify")
    except AttributeError, IndexError, TypeError, UnicodeError, ValueError:
        raise W2HistoryError("Stored synthetic message header is invalid") from None


def _verify_mail() -> None:
    try:
        directory = native_delivery._synthetic_mail_directory()
        if directory is None:
            return
        for path in directory.iterdir():
            try:
                metadata = path.lstat()
            except FileNotFoundError:
                if path.suffix == ".tmp":
                    continue  # The writer may have atomically published it.
                raise
            if not _private_mail_file(metadata) or path.suffix not in (".eml", ".tmp"):
                raise W2HistoryError("Stored synthetic mail entry is unsafe")
            if path.suffix == ".eml":
                _verify_message(path, metadata)
    except OSError, native_delivery.DeliveryRejected:
        raise W2HistoryError("Synthetic mail storage did not verify") from None


def verify_history() -> None:
    """Reject inconsistent TEST history without modifying data or releasing holds."""
    _verify_fixtures()
    _verify_statements()
    _verify_invoices()
    _verify_mail()
