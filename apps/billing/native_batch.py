"""Staff-confirmed batch issuance for the local TEST-only native workflow.

A batch is a covered period plus an explicit list of billing records chosen by
staff. It is deliberately *not* a second issuance path: every row that is still
issuable goes through :func:`apps.billing.native_issuance.issue_native_invoice`,
so the explicit TEST series fence, the preview-state fingerprint, the row lock,
the monotonic number counter, the immutable evidence row and the issuance audit
stay exactly where they are.

What this module adds, and nothing else:

* :func:`build_preview` — a read-only view of the selected rows: amount, issue
  and due dates, the per-row reason a record cannot be issued, and per-currency
  totals of the rows that would actually be issued.
* :func:`sign_preview` / :func:`load_preview` — a signed token that binds the
  selection and the previewed facts. It carries record ids and state hashes
  only: never names or personal IDs.
* :func:`confirm_batch` — a per-row revalidation plus issuance that reports
  issued, already issued, stale, skipped or failed for every row, so staff can
  recognise the outcome and retry safely.

Issued evidence wins over live rows. A month that already has a
:class:`~apps.billing.models.NativeInvoiceDocument` is described from the
immutable document snapshot (amount, dates, currency, names, number) before any
live eligibility is re-derived, and the writer's own duplicate path is reported
the same way. A changed live record therefore never rewrites, hides or
re-explains evidence that staff already issued; only rows that have *not* been
issued can be reported stale.

"Stale" also covers a row that the signed preview listed as issuable but that is
ineligible, or has disappeared, by the time confirmation runs: staff saw it as
issuable, so silently skipping it would hide the change. A row that was already
excluded at preview and is still excluded stays skipped.

Nothing here delivers, emails, queues, calls a provider or changes a payment
state: confirming a batch issues evidence only, and the synthetic test delivery
requires separate staff confirmation for one invoice or a delivery batch.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from itertools import product
from typing import Any, cast

from django.core import signing
from django.utils import timezone

from apps.billing import native_issuance
from apps.billing.controls import SAFETY_LABELS

logger = logging.getLogger(__name__)

BATCH_PREVIEW_SALT = "billing.native-invoice.batch-preview"
STATE_VERSION = 1
BATCH_PDF_LIMIT = 20

_CENTS = Decimal("0.01")
_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
# ASCII digits only: ``str.isdigit`` also accepts non-ASCII numerals that
# ``int`` happily parses, and an unbounded integer would overflow the database
# column. Anything else is an explicit selection error, never a 500.
_ID_PATTERN = re.compile(r"^[0-9]{1,19}$")
MAX_RECORD_ID = 2**63 - 1


class InvalidPreviewToken(native_issuance.NativeIssuanceError):
    """The signed batch selection is missing, malformed or expired."""


class InvalidSelection(native_issuance.NativeIssuanceError):
    """A selected record id is malformed or outside the integer range."""


class Outcome:
    """Per-row confirmation dispositions (never stored, only reported)."""

    ISSUED = "issued"
    ALREADY_ISSUED = "already_issued"
    STALE = "stale"
    SKIPPED = "skipped"
    FAILED = "failed"


# Latvian copy. The classification codes are stable identifiers; the labels are
# the only text a staff member sees, so an unknown code degrades to a generic
# explanation instead of leaking an internal identifier or an exception string.
REASON_LABELS: dict[str, str] = {
    **SAFETY_LABELS,
    "issuance_disabled": "Rēķinu izrakstīšana nav konfigurēta. Sazinieties ar sistēmas operatoru.",
    "record_missing": "Ieraksts nav atrasts",
    "record_not_confirmed": "Ieraksts nav apstiprināts (sagatavots)",
    "record_not_installments": "Ieraksts nav maksājumu pa daļām",
    "month_not_billable": "Mēnesis nav šī ieraksta maksājumu grafikā",
    "month_in_future": "Mēnesis vēl nav sasniegts",
    "record_schedule_unavailable": "Maksājumu grafiks nav pieejams",
    "member_personal_id_missing": "Biedram nav norādīts personas kods. Papildiniet biedra datus un sagatavojiet jaunu priekšskatījumu.",
    "member_not_active": "Biedra dalība ir pārtraukta. Pārbaudiet iepriekšējās saistības atsevišķi.",
    "agreement_link_missing": "Nav sasaistes ar līgumu. Pārbaudiet saistības pirms izrakstīšanas.",
    "agreement_requires_review": "Saistītais līgums nav aktuāls un parakstīts. Pārbaudiet saistības.",
    "record_plan_mismatch": "Ieraksta sezona neatbilst norēķinu plānam.",
    "invalid_record_amount_or_currency": "Ieraksta summa vai valūta nav derīga.",
    "record_provider_or_payment_history": "Ierakstā ir pakalpojuma sniedzēja vai maksājumu vēsture.",
    "provider_or_payment_history": "Maksājuma daļai ir pakalpojuma sniedzēja vai maksājumu vēsture.",
    "excluded_calendar_month": "Šis mēnesis ir izslēgts no maksājumu grafika.",
    "invalid_installment_amount": "Maksājuma daļas summa nav derīga.",
    "ambiguous_schedule": "Šim mēnesim ir vairākas maksājumu daļas. Pārbaudiet grafiku.",
    "member_month_requires_review": "Biedram šajā mēnesī ir saistības citā ierakstā. Pārbaudiet abus ierakstus.",
    "test_cancellation": "Ierakstā ir testa maksas atcelšana. Pārbaudiet rēķinu vēsturi.",
    "foreign_invoice_series": "Ierakstā ir citas sērijas rēķins. Pārbaudiet rēķinu vēsturi.",
    "already_issued": "Rēķins jau ir izrakstīts.",
    "cancelled": "Maksājuma daļa ir atcelta.",
    "month_before_billing_start": "Mēnesis ir pirms norēķinu sākuma ierakstā vai līgumā.",
    "schedule_calendar_requires_review": "Maksājumu grafikā ir izslēgts mēnesis. Pārbaudiet visu grafiku.",
    "issued_schedule_requires_review": "Grafiks neatbilst jau izrakstītajiem rēķiniem. Pārbaudiet saistības.",
    "obligation_total_requires_review": "Rēķinu un grafika kopsumma pārsniedz apstiprināto summu. Pārbaudiet saistības.",
    "record_billing_start_mismatch": "Ierakstā un līgumā atšķiras norēķinu sākuma mēnesis.",
    "preview_state_changed": "Mainījies kopš priekšskatījuma",
    "preview_not_eligible": "Mainījies kopš priekšskatījuma",
    "issuance_audit_unavailable": "Izrakstīšanas auditācija nav pieejama",
    "issuance_failed": "Neizdevās izrakstīt (tehniskā kļūda)",
}

OUTCOME_LABELS: dict[str, str] = {
    Outcome.ISSUED: "Izsniegts",
    Outcome.ALREADY_ISSUED: "Jau izsniegts",
    Outcome.STALE: "Mainījies",
    Outcome.SKIPPED: "Izlaists",
    Outcome.FAILED: "Neizdevās",
}


def reason_label(code: str) -> str:
    """Staff-facing explanation for a classification code."""
    return REASON_LABELS.get(code, "Nav izsniedzams")


@dataclass(frozen=True)
class BatchRow:
    """One selected record as previewed. Read-only; nothing persisted."""

    record_id: int
    member_name: str
    month: str = ""
    guardian_name: str = ""
    season: str = ""
    upfront: bool = False
    upfront_months: tuple[str, ...] = ()
    status_label: str = ""
    eligible: bool = False
    reason: str = ""
    amount: Decimal | None = None
    currency: str = "EUR"
    amount_display: str = ""
    issue_date_display: str = ""
    due_date_display: str = ""
    state_hash: str = ""
    existing_number: str = ""
    existing_document_id: int | None = None

    @property
    def reason_label(self) -> str:
        return reason_label(self.reason)


@dataclass(frozen=True)
class CurrencyTotal:
    """Amounts due in one currency. Currencies are never added together."""

    currency: str
    amount: Decimal
    display: str


@dataclass(frozen=True)
class BatchPreview:
    """The complete read-only preview of one selection."""

    month: str
    series: str
    rows: tuple[BatchRow, ...]
    totals: tuple[CurrencyTotal, ...]
    issuable_count: int

    @property
    def through_month(self) -> str:
        return self.rows[-1].month if self.rows else self.month

    @property
    def first_issue_count(self) -> int:
        return min(self.issuable_count, BATCH_PDF_LIMIT)

    @property
    def selected_count(self) -> int:
        return len(self.rows)

    @property
    def total_display(self) -> str:
        return " + ".join(total.display for total in self.totals)


@dataclass(frozen=True)
class SelectedRow:
    """One row of the signed selection: an id and its previewed state hash."""

    record_id: int
    state_hash: str
    month: str = ""


@dataclass(frozen=True)
class PreviewSelection:
    """The verified batch selection carried by a signed preview token."""

    month: str
    series: str
    rows: tuple[SelectedRow, ...]

    def confirmation_parts(self) -> list[PreviewSelection]:
        """Bound synchronous PDF rendering using only the signed preview.

        Splitting on live eligibility would shift the boundary on replay.
        Excluded rows and existing documents have no hash and cannot issue.
        """
        parts = []
        start = count = 0
        for index, row in enumerate(self.rows):
            if not row.state_hash:
                continue
            if count == BATCH_PDF_LIMIT:
                parts.append(replace(self, rows=self.rows[start:index]))
                start, count = index, 0
            count += 1
        parts.append(replace(self, rows=self.rows[start:]))
        return parts


@dataclass(frozen=True)
class BatchOutcome:
    """One row's confirmation result, independent of any surface's routes."""

    record_id: int
    member_name: str
    status: str
    month: str = ""
    guardian_name: str = ""
    season: str = ""
    upfront: bool = False
    upfront_months: tuple[str, ...] = ()
    amount: Decimal | None = None
    currency: str = "EUR"
    amount_display: str = ""
    issue_date_display: str = ""
    due_date_display: str = ""
    reason: str = ""
    document_id: int | None = None
    number_display: str = ""
    download_url: str = ""

    @property
    def status_label(self) -> str:
        return OUTCOME_LABELS.get(self.status, self.status)

    @property
    def reason_label(self) -> str:
        return reason_label(self.reason)


# ---------------------------------------------------------------------------
# Selection, evidence snapshot and preview
# ---------------------------------------------------------------------------


def parse_record_ids(values: Iterable[object]) -> list[int]:
    """Positive integer ids from a query string, de-duplicated in order.

    Only ASCII digits are accepted (``str.isdigit`` would also accept numerals
    such as ``٢٠٢٧``) and the value must fit the database's positive integer
    range. Anything else raises :class:`InvalidSelection` so the caller reports
    a rejected selection instead of failing on a query or an overflow.
    """
    ids: dict[int, None] = {}
    for value in values:
        text = str(value).strip()
        if not _ID_PATTERN.match(text):
            raise InvalidSelection("record_id")
        record_id = int(text)
        if record_id <= 0 or record_id > MAX_RECORD_ID:
            raise InvalidSelection("record_id")
        ids[record_id] = None
    return list(ids)


def _record_map(record_ids: Iterable[int]) -> dict[int, Any]:
    from apps.billing.models import BillingRecord

    return cast(
        dict[int, Any],
        BillingRecord.objects.select_related(
            "plan", "member", "member__guardian"
        ).in_bulk(list(record_ids)),
    )


def _money(value: Any) -> Decimal:
    return Decimal(value).quantize(_CENTS)


def _display_date(raw: Any) -> str:
    return native_issuance.format_date(date.fromisoformat(str(raw)))


def document_facts(document: Any) -> dict[str, Any]:
    """Every printed fact, read from the immutable evidence row.

    Never from the live member, guardian or plan: an issued document is the
    evidence, so a later rename, plan edit or ineligibility cannot change what
    the batch shows for it.
    """
    currency = document.currency or "EUR"
    return {
        "record_id": document.billing_record_id,
        "member_name": document.member_name,
        "guardian_name": document.guardian_name,
        "season": document.season,
        "upfront": bool(document.upfront_months),
        "upfront_months": tuple(document.upfront_months),
        "amount": _money(document.amount),
        "currency": currency,
        "amount_display": native_issuance.format_money(document.amount, currency),
        "issue_date_display": native_issuance.format_date(document.issue_date),
        "due_date_display": native_issuance.format_date(document.due_date),
    }


def _covered_months(start: str, through_month: str) -> list[str]:
    """Preserve the single-month preview, including its exclusion reasons."""
    if not through_month:
        return [start]
    end = native_issuance.parse_month(through_month)
    latest = native_issuance._next_month_start(timezone.localdate()).isoformat()[:7]
    if end < start or end > latest:
        raise native_issuance.InvalidMonth("through_month")
    months = [start]
    while months[-1] < end:
        if len(months) >= 12:
            raise native_issuance.InvalidMonth("through_month")
        current = date.fromisoformat(f"{months[-1]}-01")
        months.append(native_issuance._next_month_start(current).isoformat()[:7])
    return months


def build_preview(
    *, month: object, record_ids: Iterable[int], series: str, through_month: str = ""
) -> BatchPreview:
    """Describe every selected record for ``month`` without writing anything.

    An existing document is reported first, from its stored snapshot. Only rows
    without evidence are resolved through the same
    :func:`native_issuance.build_state` call the writer validates against, so the
    preview can only offer rows the single writer would accept. Totals are kept
    per currency; amounts in different currencies are never added together.
    """
    start = native_issuance.parse_month(month)
    months = _covered_months(start, through_month)
    ids = list(dict.fromkeys(int(record_id) for record_id in record_ids))
    records = _record_map(ids)

    rows: list[BatchRow] = []
    totals: dict[str, Decimal] = {}
    issuable = 0
    for month_text, record_id in product(months, ids):
        existing = native_issuance.issued_document(record_id, month_text)
        if existing is not None:
            rows.append(
                BatchRow(
                    month=month_text,
                    eligible=True,
                    existing_number=existing.number_display,
                    existing_document_id=existing.pk,
                    state_hash="",
                    **document_facts(existing),
                )
            )
            continue

        record = records.get(record_id)
        if record is None:
            rows.append(
                BatchRow(
                    month=month_text,
                    record_id=record_id,
                    member_name=f"#{record_id}",
                    reason="record_missing",
                )
            )
            continue
        row_currency = record.plan.currency or "EUR"
        base: dict[str, Any] = {
            "month": month_text,
            "record_id": record.pk,
            "member_name": record.member.full_name,
            "guardian_name": record.member.guardian.display_name,
            "season": record.season,
            "status_label": record.get_status_display(),
            "upfront": record.payment_mode == "upfront",
            "currency": row_currency,
        }
        try:
            state = native_issuance.build_state(
                record, month=month_text, series=series
            )
        except native_issuance.IneligibleInstallment as exc:
            rows.append(BatchRow(eligible=False, reason=str(exc), **base))
            continue
        except ValueError:
            rows.append(
                BatchRow(
                    eligible=False, reason="record_schedule_unavailable", **base
                )
            )
            continue

        amount = _money(state["amount"])
        totals[row_currency] = totals.get(row_currency, Decimal("0.00")) + amount
        issuable += 1
        rows.append(
            BatchRow(
                eligible=True,
                reason="",
                amount=amount,
                amount_display=native_issuance.format_money(amount, row_currency),
                issue_date_display=_display_date(state["issue_date"]),
                due_date_display=_display_date(state["due_date"]),
                upfront_months=tuple(state.get("upfront_months", ())),
                state_hash=native_issuance.state_fingerprint(state),
                **base,
            )
        )

    currency_totals = tuple(
        CurrencyTotal(
            currency=currency,
            amount=_money(amount),
            display=native_issuance.format_money(_money(amount), currency),
        )
        for currency, amount in sorted(totals.items())
    )
    return BatchPreview(
        month=start,
        series=series,
        rows=tuple(rows),
        totals=currency_totals,
        issuable_count=issuable,
    )


# ---------------------------------------------------------------------------
# Signed selection token
# ---------------------------------------------------------------------------


def sign_preview(preview: BatchPreview) -> str:
    """Sign the selection and the previewed facts.

    Only record ids and state hashes (and the month/series) are signed, so the
    token never exposes a name, address or personal ID while a changed amount,
    party, month, series or issue date still invalidates the confirmation.
    """
    return str(
        signing.dumps(
            {
                "version": STATE_VERSION,
                "month": preview.month,
                "series": preview.series,
                "records": [
                    {"id": row.record_id, "hash": row.state_hash, "month": row.month}
                    for row in preview.rows
                ],
            },
            salt=BATCH_PREVIEW_SALT,
            compress=True,
        )
    )


def load_preview(token: str) -> PreviewSelection:
    """Verify and unpack a signed selection token.

    Raises :class:`InvalidPreviewToken` for a missing, tampered, expired or
    structurally unexpected token, and :class:`native_issuance.InvalidMonth`
    for a signed month that is not ``YYYY-MM``.
    """
    if not token:
        raise InvalidPreviewToken("preview_token")
    try:
        payload = signing.loads(
            token,
            salt=BATCH_PREVIEW_SALT,
            max_age=native_issuance.PREVIEW_MAX_AGE_SECONDS,
        )
    except signing.BadSignature as exc:
        raise InvalidPreviewToken("preview_token") from exc
    if not isinstance(payload, dict) or payload.get("version") != STATE_VERSION:
        raise InvalidPreviewToken("preview_token")

    raw_rows = payload.get("records")
    if not isinstance(raw_rows, list) or not raw_rows:
        raise InvalidPreviewToken("preview_token")

    rows: list[SelectedRow] = []
    seen: set[tuple[int, str]] = set()
    for entry in raw_rows:
        if not isinstance(entry, dict):
            raise InvalidPreviewToken("preview_token")
        record_id = entry.get("id")
        state_hash = entry.get("hash", "")
        if (
            not isinstance(record_id, int)
            or isinstance(record_id, bool)
            or record_id <= 0
            or record_id > MAX_RECORD_ID
        ):
            raise InvalidPreviewToken("preview_token")
        if not isinstance(state_hash, str) or (
            state_hash and not _HASH_PATTERN.match(state_hash)
        ):
            raise InvalidPreviewToken("preview_token")
        covered = native_issuance.parse_month(entry.get("month", payload.get("month")))
        if (record_id, covered) in seen:
            continue
        seen.add((record_id, covered))
        rows.append(SelectedRow(record_id=record_id, state_hash=state_hash, month=covered))

    month = native_issuance.parse_month(payload.get("month"))
    return PreviewSelection(
        month=month,
        series=str(payload.get("series") or ""),
        rows=tuple(rows),
    )


# ---------------------------------------------------------------------------
# Confirmation (per-row revalidation + the existing single writer)
# ---------------------------------------------------------------------------


def _outcome(
    *,
    status: str,
    reason: str = "",
    document: Any = None,
    **base: Any,
) -> BatchOutcome:
    return BatchOutcome(
        status=status,
        reason=reason,
        document_id=getattr(document, "pk", None),
        number_display=getattr(document, "number_display", ""),
        **base,
    )


def _base(record: Any) -> dict[str, Any]:
    return {
        "record_id": record.pk,
        "member_name": record.member.full_name,
        "guardian_name": record.member.guardian.display_name,
        "season": record.season,
        "currency": record.plan.currency or "EUR",
    }


def _amount_facts(state: dict[str, Any], currency: str) -> dict[str, Any]:
    amount = _money(state["amount"])
    return {
        "amount": amount,
        "amount_display": native_issuance.format_money(amount, currency),
        "due_date_display": _display_date(state["due_date"]),
    }


def _already_issued(document: Any) -> BatchOutcome:
    return _outcome(
        status=Outcome.ALREADY_ISSUED,
        document=document,
        **document_facts(document),
    )


def _not_issuable(
    selected: SelectedRow, *, reason: str, facts: dict[str, Any]
) -> BatchOutcome:
    """A row that cannot be issued right now.

    A non-empty signed state hash means the preview listed the row as issuable;
    if it is now ineligible or has disappeared, that is a change staff must see,
    so the row is reported stale rather than silently skipped. A row the preview
    already excluded (empty hash) and that is still excluded stays skipped.
    """
    status = Outcome.STALE if selected.state_hash else Outcome.SKIPPED
    return _outcome(status=status, reason=reason, **facts)


def _confirm_row(
    selected: SelectedRow,
    *,
    month: str,
    series: str,
    record: Any,
    actor: Any,
    request: Any,
) -> BatchOutcome:
    from apps.billing.models import BillingRecord

    # Evidence first: an existing document is reported from its immutable
    # snapshot even when the live record has since changed or become
    # ineligible. Only rows without evidence can be stale or skipped.
    existing = native_issuance.issued_document(selected.record_id, month)
    if existing is not None:
        return _already_issued(existing)

    if record is None:
        return _not_issuable(
            selected,
            reason="record_missing",
            facts={
                "record_id": selected.record_id,
                "member_name": f"#{selected.record_id}",
            },
        )

    base = _base(record)
    try:
        state = native_issuance.build_state(record, month=month, series=series)
    except native_issuance.IneligibleInstallment as exc:
        # Another issuer can commit between the evidence read and build_state.
        if str(exc) == "already_issued":
            existing = native_issuance.issued_document(selected.record_id, month)
            if existing is not None:
                return _already_issued(existing)
        # A row that is no longer issuable is reported (with its reason), not
        # attempted: the writer would reject it anyway.
        return _not_issuable(selected, reason=str(exc), facts=base)
    except ValueError:
        return _not_issuable(
            selected, reason="record_schedule_unavailable", facts=base
        )

    facts = {**base, **_amount_facts(state, base["currency"])}
    if not selected.state_hash:
        # Excluded at preview time. Issuable now -> the previewed facts were
        # never confirmed, so never issue silently.
        return _outcome(status=Outcome.STALE, reason="preview_not_eligible", **facts)
    if native_issuance.state_fingerprint(state) != selected.state_hash:
        return _outcome(
            status=Outcome.STALE, reason="preview_state_changed", **facts
        )

    try:
        document, created = native_issuance.issue_native_invoice(
            record_id=record.pk,
            month=month,
            expected_state_hash=selected.state_hash,
            series=series,
            actor=actor,
            request=request,
        )
    except BillingRecord.DoesNotExist:
        return _not_issuable(selected, reason="record_missing", facts=facts)
    except native_issuance.StalePreview:
        return _outcome(
            status=Outcome.STALE, reason="preview_state_changed", **facts
        )
    except native_issuance.IneligibleInstallment as exc:
        return _not_issuable(selected, reason=str(exc), facts=facts)
    except native_issuance.IssuanceDisabled as exc:
        # Keep earlier committed rows visible if issuance closes mid-batch.
        return _outcome(status=Outcome.FAILED, reason=str(exc), **facts)
    except native_issuance.NativeIssuanceError as exc:
        return _outcome(status=Outcome.FAILED, reason=str(exc), **facts)
    except Exception:
        # One bad row never aborts the batch. Only a classification code is
        # kept: the renderer's input carries names and identity document data,
        # so neither the exception message nor a traceback may reach a log.
        logger.warning(
            "native batch issuance row failed (record_id=%s)", record.pk
        )
        return _outcome(status=Outcome.FAILED, reason="issuance_failed", **facts)

    if not created:
        # The writer is the race authority: its duplicate path returns the
        # canonical evidence, which is what this row must describe.
        return _already_issued(document)
    return _outcome(status=Outcome.ISSUED, document=document, **document_facts(document))


def confirm_batch(
    *,
    selection: PreviewSelection,
    series: str,
    actor: Any = None,
    request: Any = None,
) -> tuple[BatchOutcome, ...]:
    """Revalidate and issue every selected row, independently.

    Each row re-runs the preview state check and then delegates to the single
    writer, which repeats the check under the billing-record lock. Rows are
    isolated: a failure never rolls back or aborts another row, and the writer's
    own transaction rolls back a failed row's number allocation.
    """
    native_issuance.require_issuance_actor(actor)
    records = _record_map(row.record_id for row in selection.rows)
    return tuple(
        replace(
            _confirm_row(
                row,
                month=row.month or selection.month,
                series=series,
                record=records.get(row.record_id),
                actor=actor,
                request=request,
            ),
            month=row.month or selection.month,
        )
        for row in selection.rows
    )


def with_download_url(outcome: BatchOutcome, url: str) -> BatchOutcome:
    """Return a copy carrying a surface-resolved download route."""
    return replace(outcome, download_url=url)


__all__ = [
    "BatchOutcome",
    "BatchPreview",
    "BatchRow",
    "CurrencyTotal",
    "InvalidPreviewToken",
    "InvalidSelection",
    "OUTCOME_LABELS",
    "Outcome",
    "PreviewSelection",
    "REASON_LABELS",
    "SelectedRow",
    "build_preview",
    "confirm_batch",
    "document_facts",
    "load_preview",
    "parse_record_ids",
    "reason_label",
    "sign_preview",
    "with_download_url",
]
