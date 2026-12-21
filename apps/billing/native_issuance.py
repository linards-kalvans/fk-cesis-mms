"""Native invoice issuance — one confirmed installment → one immutable PDF.

This is the local issuance slice (W2). It reuses the existing confirmed
:class:`apps.billing.models.BillingRecord` snapshot (amounts, discount and the
derived installment calendar) and turns exactly one selected covered month into
one numbered, immutable PDF. It never calls a provider, mail, the queue or the
payment state: the issued evidence is local-only and provider code stays
outside this workflow.

Boundaries that the acceptance contract depends on:

* :func:`render_pdf` is the single rendering boundary; tests inject failures
  there. It returns PDF bytes and writes nothing by itself.
* :func:`issue_native_invoice` is the only writer. It runs under a row lock on
  the billing record and commits the number counter, the evidence row (which
  carries the canonical PDF bytes) and the issuance audit in one atomic
  database transaction. A render failure, a rollback or a failed audit write
  therefore leaves no document, no bytes and no consumed number behind.
* The preview token carries only a hash of the complete preview state
  (:func:`state_fingerprint`), so it never exposes names or personal IDs, while
  a changed amount, discount, plan, party, month, series or clock-derived date
  still rejects the stale confirmation.

The PDF layout mirrors the approved revision-3 synthetic sample
(``apps.billing.example_invoice`` + ``templates/billing/example_invoice.html``):
club logo and issuer block, labelled meta block, item table, totals, bank box
and payment reference. Only the asset stack (pinned fonts and crest) is reused
from the sample module; the sample's fixed example contract is untouched. All
printed facts come from the selected record snapshot, and every page makes the
test-series / non-issued status explicit. Legal series and VAT wording remain
open for live activation.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pymupdf
from django.conf import settings
from django.db import IntegrityError, transaction
from django.template import Context, Engine
from django.utils import timezone
from weasyprint import HTML
from weasyprint.text.fonts import FontConfiguration
from weasyprint.urls import FatalURLFetchingError

# The approved asset stack (pinned DejaVu faces and club crest) is owned by the
# sample module. Reusing it keeps one set of digests and one bounded reader
# instead of a second copy of security-relevant asset handling. The sample's
# public contract (``approved_snapshot`` / ``approved examples``) is unchanged.
from apps.billing.example_invoice import (
    _BOLD_FONT_URL,
    _LOGO_URL,
    _REGULAR_FONT_URL,
    _ExampleAssetFetcher,
    _font_bytes,
    _pin_font_timestamps,
    _read_logo,
)
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent

_BASE_DIR = Path(__file__).resolve().parents[2]

# The standard plan's installment due day for this slice. The accountant has
# not approved a per-plan or legal due-day policy yet, so the acceptance
# contract fixes the tenth and this slice follows it. July and December are
# ordinary due-date months here: a skipped billing month can still host a due
# date.
DUE_DAY = 10

MONTH_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
# Enabling this local slice requires an explicitly non-legal TEST series. A
# normal legal-looking series (for example MMS-2026 or FKC) is rejected so the
# workflow cannot be switched on as if it were production invoicing.
SERIES_PATTERN = re.compile(r"^TEST-[A-Z0-9][A-Z0-9-]{0,26}$")

ISSUE_PERMISSION = "billing.issue_native_invoice"

PREVIEW_SALT = "billing.native-invoice.preview"
PREVIEW_MAX_AGE_SECONDS = 24 * 60 * 60

_MAX_PDF_BYTES = 20 * 1024 * 1024
_MAX_PDF_PAGES = 20

# Club requisites printed on the native invoice. These are the same approved
# public requisites the sample renders (verified against
# ``templates/agreements/pdf/v1_2026_11.html``); every other value is a
# selected-record fact.
CLUB = {
    "legal_form": "Biedrība",
    "name": "Futbola Klubs CĒSIS",
    "registration_id": "40008324940",
    "street": "Jāņa Poruka iela 8",
    "city": "Cēsis",
    "municipality": "Cēsu novads",
    "postcode": "LV-4101",
    "email": "fkcesis@gmail.com",
    "phone": "+371 26100933",
    "web": "www.fkcesis.lv",
    "bank_name": "AS Swedbank",
    "bank_swift": "HABALV22",
    "bank_iban": "LV79HABA0551054670511",
}

SERVICE_LABEL = "Biedra maksa"

_TEMPLATE_ENGINE: Engine | None = None


class NativeIssuanceError(Exception):
    """Base class for controlled native issuance rejections."""


class InvalidMonth(ValueError):
    """The requested month is not a ``YYYY-MM`` value."""


class IneligibleInstallment(NativeIssuanceError):
    """The record or month is not an issuable monthly installment."""


class StalePreview(NativeIssuanceError):
    """The previewed inputs hash no longer matches the record."""


class IssuanceDisabled(NativeIssuanceError):
    """Configuration prohibits creating an issued document."""


class IssuanceForbidden(NativeIssuanceError):
    """The native-only writer requires an authorized staff actor."""


@dataclass(frozen=True)
class InstallmentSelection:
    """One selected covered month with its snapshot amount and dates."""

    month: str
    amount: Decimal
    issue_date: date
    due_date: date


@dataclass(frozen=True)
class NativeInvoiceData:
    """Every fact printed on the issued PDF. Snapshot only — never live rows."""

    series: str
    number: int
    covered_month: str
    issue_date: date
    due_date: date
    amount: Decimal
    currency: str
    member_name: str
    guardian_name: str
    plan_name: str
    season: str
    member_personal_id: str = ""


# ---------------------------------------------------------------------------
# Configuration and authorization
# ---------------------------------------------------------------------------


def configured_series() -> str:
    """Return the configured TEST series, or ``""`` when issuance is disabled.

    Issuance is disabled by default. A blank, malformed or non-``TEST-`` value
    fails closed: no preview, confirmation or number can exist without an
    explicit local test series.
    """
    raw = getattr(settings, "NATIVE_INVOICE_SERIES", "") or ""
    series = str(raw).strip()
    if not series or not SERIES_PATTERN.match(series):
        return ""
    return series


def user_can_issue(user: Any) -> bool:
    """True only for an authenticated, active staff user with the permission.

    The direct endpoints and the admin shortcuts share this check, so a
    non-staff account that happens to hold the model permission cannot use the
    workflow.
    """
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "is_staff", False)
        and user.has_perm(ISSUE_PERMISSION)
    )


# ---------------------------------------------------------------------------
# Selection, dates and preview state
# ---------------------------------------------------------------------------


def parse_month(value: object) -> str:
    """Validate a ``YYYY-MM`` month, raising :class:`InvalidMonth` otherwise."""
    text = value if isinstance(value, str) else ""
    if not MONTH_PATTERN.match(text):
        raise InvalidMonth("month")
    return text


def format_date(value: date) -> str:
    return f"{value.day:02d}.{value.month:02d}.{value.year:04d}"


def format_period(month: str) -> str:
    """``2026-05`` → ``2026-05 (01.05.2026–31.05.2026)`` with U+2013."""
    year, month_number = (int(part) for part in month.split("-"))
    start = date(year, month_number, 1)
    end = date(year, month_number, calendar.monthrange(year, month_number)[1])
    return f"{month} ({format_date(start)}\u2013{format_date(end)})"


def format_money(amount: Decimal, currency: str = "EUR") -> str:
    quantized = Decimal(amount).quantize(Decimal("0.01"))
    text = f"{quantized:.2f}".replace(".", ",")
    if currency == "EUR":
        return f"{text} \u20ac"
    return f"{text} {currency}"


def due_date_for(issue_date: date, month: str) -> date:
    """Return the installment due date for the covered *month*.

    The covered month's tenth is used while it is still strictly in the future
    at issue time. Once that date is reached or past, the first calendar tenth
    strictly after the issue date is used — including July and December, and
    rolling into the next year when needed.
    """
    year, month_number = (int(part) for part in parse_month(month).split("-"))
    covered_tenth = date(year, month_number, DUE_DAY)
    if covered_tenth > issue_date:
        return covered_tenth
    if issue_date.day < DUE_DAY:
        return date(issue_date.year, issue_date.month, DUE_DAY)
    if issue_date.month == 12:
        return date(issue_date.year + 1, 1, DUE_DAY)
    return date(issue_date.year, issue_date.month + 1, DUE_DAY)


def _next_month_start(day: date) -> date:
    if day.month == 12:
        return date(day.year + 1, 1, 1)
    return date(day.year, day.month + 1, 1)


def _month_start(month: str) -> date:
    year, month_number = (int(part) for part in parse_month(month).split("-"))
    return date(year, month_number, 1)


def _covered_month(invoice: Any) -> str:
    """Normalize a stored covered month to ``YYYY-MM``.

    The covered-month WIP stores this value as a ``DateField``, so the raw
    value is a ``date`` (``str()`` would produce ``2026-05-01`` and fail the
    ``YYYY-MM`` check). A date is formatted as its year-month. An absent or
    NULL value falls back to the invoice's due month, which is how the prior
    schema identified the installment.
    """
    raw = getattr(invoice, "covered_month", "")
    if isinstance(raw, date):
        return f"{raw.year:04d}-{raw.month:02d}"
    text = str(raw or "").strip()
    if text:
        return text
    return f"{invoice.due_date.year:04d}-{invoice.due_date.month:02d}"


def _cancelled_covered_months(record: Any) -> set[str]:
    """Derived schedule cancellations recorded as durable correction events."""
    record_pk = getattr(record, "pk", None)
    if not record_pk:
        return set()
    from apps.billing.models import NativeInvoiceCorrection

    return set(
        NativeInvoiceCorrection.objects.filter(
            billing_record_id=record_pk,
            kind=NativeInvoiceCorrection.Kind.CANCEL,
        )
        .exclude(covered_month="")
        .values_list("covered_month", flat=True)
    )


def has_record_history(record: Any) -> bool:
    """Hold records with provider or payment projections for explicit review."""
    return any(getattr(record, field, None) for field in (
        "external_status", "external_error_code", "payment_status",
        "payment_synced_at", "payment_error_code",
    ))


def has_invoice_history(invoice: Any) -> bool:
    # Even a zero balance is a projection from an earlier payment sync.
    return getattr(invoice, "balance", None) is not None or any(
        getattr(invoice, field, None) for field in (
            "external_invoice_id", "external_status", "external_error_code",
            "external_url", "external_cancellation_action",
            "external_cancellation_status", "external_cancellation_error_code",
            "sent_at", "payment_status", "paid_to_date", "last_payment_date",
            "last_synced_at",
        )
    )


def _materialized_obligations(record: Any) -> dict[str, Decimal] | None:
    """Return stored installment amounts, or ``None`` when nothing is stored.

    Materialized rows are the realized obligation: their stored amount and
    covered month win over re-derivation, so a mutable plan cannot change an
    already-scheduled installment. Cancelled rows and rows the provider has
    touched (an external id/status or a send timestamp) are excluded — they are
    no longer pending local obligations, and native issuance must not duplicate
    or guess them. Duplicate or unparseable months are ambiguous and excluded.

    A schema without ``BillingInvoice.covered_month`` (this standalone
    worktree) falls back to the invoice's due month, which is how the prior
    schema stored the covered month.
    """
    rows = list(record.invoices.all().order_by("sequence"))
    if not rows:
        return None
    obligations: dict[str, Decimal] = {}
    ambiguous: set[str] = set()
    for invoice in rows:
        month = _covered_month(invoice)
        # Excluded rows still consume their covered month. A second local
        # row cannot override evidence of cancellation or a provider attempt.
        if (
            getattr(invoice, "cancelled_at", None) is not None
            or has_invoice_history(invoice)
            or not MONTH_PATTERN.match(month)
            or month in obligations
        ):
            ambiguous.add(month)
            continue
        obligations[month] = invoice.amount
    for month in ambiguous:
        obligations.pop(month, None)
    return dict(sorted(obligations.items()))


def installment_obligations(record: Any) -> dict[str, Decimal]:
    """Map each pending covered month to its confirmed snapshot amount.

    Materialized rows win (stored amounts/months). Without them the existing
    billing schedule logic derives the calendar from the record's confirmed
    snapshot (``final_amount`` and the saved first month / installment count),
    so issued amounts match what the club already agreed to bill. A genuine
    zero-value installment stays eligible in both paths.
    """
    # A missing row is not evidence that an interrupted push failed before
    # reaching the provider. Keep uncertain records out of native derivation.
    if has_record_history(record):
        return {}
    cancelled = _cancelled_covered_months(record)
    materialized = _materialized_obligations(record)
    if materialized is not None:
        return {
            month: amount
            for month, amount in materialized.items()
            if month not in cancelled
        }

    from apps.billing.services import derive_installment_schedule

    plan = record.plan
    schedule = derive_installment_schedule(
        plan,
        record.final_amount,
        first_billing_month=record.first_billing_month,
        installment_count=record.scheduled_installment_count,
    )
    derived: dict[str, Decimal] = {}
    for due, amount in schedule:
        month = f"{due.year:04d}-{due.month:02d}"
        if month in cancelled:
            continue
        derived[month] = amount
    return dict(sorted(derived.items()))


def select_installment(
    record: Any, month: object, *, issue_date: date | None = None
) -> InstallmentSelection:
    """Return the eligible installment, or raise :class:`IneligibleInstallment`.

    Eligibility is a confirmed monthly-installments record and a pending
    covered month present in the record's own schedule. Excluded (skipped)
    months never produce invoices; a genuinely billable zero amount stays
    eligible. Pending issuance is limited to at most the next Riga calendar
    month, so a selected month can be current, previous (a delayed covered
    month) or next — never a far-future month. The due date is independent of
    any stored due date.
    """
    from apps.billing.models import BillingRecord

    month_text = parse_month(month)
    if record.status != BillingRecord.Status.CONFIRMED:
        raise IneligibleInstallment("record_not_confirmed")
    if record.payment_mode != BillingRecord.PaymentMode.INSTALLMENTS:
        raise IneligibleInstallment("record_not_installments")
    try:
        obligations = installment_obligations(record)
    except ValueError as exc:
        raise IneligibleInstallment("record_schedule_unavailable") from exc
    if month_text not in obligations:
        raise IneligibleInstallment("month_not_billable")
    issued_on = issue_date or timezone.localdate()
    if _month_start(month_text) > _next_month_start(issued_on):
        raise IneligibleInstallment("month_in_future")
    return InstallmentSelection(
        month=month_text,
        amount=obligations[month_text],
        issue_date=issued_on,
        due_date=due_date_for(issued_on, month_text),
    )


def _money_text(value: Any) -> str:
    """Canonical cents text, so in-memory and re-read decimals compare equal."""
    return f"{Decimal(value).quantize(Decimal('0.01')):.2f}"


def build_state(record: Any, *, month: object, series: str) -> dict[str, Any]:
    """Return the complete preview state: every input the PDF depends on.

    The guardian personal ID is deliberately absent. The member personal ID is
    part of the printed snapshot (when the synthetic member has one) but never
    leaves this mapping: the signed token carries only its hash and audit
    metadata/logs carry none of it.
    """
    selection = select_installment(record, month)
    plan = record.plan
    member = record.member
    guardian = member.guardian
    return {
        "version": 1,
        "record": record.pk,
        "month": selection.month,
        "series": series,
        "status": record.status,
        "payment_mode": record.payment_mode,
        "base_amount": _money_text(record.base_amount),
        "discount_amount": _money_text(record.discount_amount),
        "final_amount": _money_text(record.final_amount),
        "first_billing_month": record.first_billing_month,
        "scheduled_installment_count": record.scheduled_installment_count,
        "plan": plan.pk,
        "plan_name": plan.name,
        "plan_season": plan.season,
        "plan_currency": plan.currency,
        "plan_annual_amount": _money_text(plan.annual_amount),
        "plan_installment_count": plan.installment_count,
        "plan_payment_due_day": plan.payment_due_day,
        "plan_skip_months": plan.skip_months,
        "member": member.pk,
        "member_name": member.full_name,
        "member_personal_id": member.personal_id or "",
        "guardian": guardian.pk,
        "guardian_name": guardian.display_name,
        "amount": _money_text(selection.amount),
        "issue_date": selection.issue_date.isoformat(),
        "due_date": selection.due_date.isoformat(),
    }


def state_fingerprint(state: dict[str, Any]) -> str:
    """SHA-256 of the canonical preview state; safe to put in a signed token."""
    canonical = json.dumps(
        state, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Rendering boundary
# ---------------------------------------------------------------------------


def _template_engine() -> Engine:
    """Standalone engine rooted at the repository templates (no requests)."""
    global _TEMPLATE_ENGINE
    if _TEMPLATE_ENGINE is None:
        _TEMPLATE_ENGINE = Engine(
            dirs=[str(_BASE_DIR / "templates")],
            libraries={},
            autoescape=True,
        )
    return _TEMPLATE_ENGINE


def _display(invoice: NativeInvoiceData) -> dict[str, str]:
    return {
        "number": f"{invoice.series}-{invoice.number:04d}",
        "covered_month": invoice.covered_month,
        "periods": format_period(invoice.covered_month),
        "issue_date": format_date(invoice.issue_date),
        "due_date": format_date(invoice.due_date),
        "amount": format_money(invoice.amount, invoice.currency),
        "zero": format_money(Decimal("0.00"), invoice.currency),
        "series": invoice.series,
        "member_name": invoice.member_name,
        "member_personal_id": invoice.member_personal_id,
        "guardian_name": invoice.guardian_name,
        "plan_name": invoice.plan_name,
        "season": invoice.season,
        "service": SERVICE_LABEL,
    }


def render_pdf(invoice: NativeInvoiceData) -> bytes:
    """Render one native invoice PDF and return its bytes.

    This is the only rendering boundary: it writes no file, reads no database,
    calls no provider and logs nothing. Failures (asset pinning, resource
    rejection, malformed output) raise and the caller persists nothing.
    """
    if not isinstance(invoice, NativeInvoiceData):
        raise TypeError("render_pdf expects NativeInvoiceData")

    regular, bold = _font_bytes()
    logo_bytes = _read_logo()
    fetcher = _ExampleAssetFetcher(
        {
            _REGULAR_FONT_URL: (regular, "font/ttf"),
            _BOLD_FONT_URL: (bold, "font/ttf"),
            _LOGO_URL: (logo_bytes, "image/png"),
        }
    )
    html = _template_engine().get_template("billing/native_invoice.html").render(
        Context(
            {
                "invoice": _display(invoice),
                "club": CLUB,
                "regular_font": _REGULAR_FONT_URL,
                "bold_font": _BOLD_FONT_URL,
                "logo": _LOGO_URL,
            }
        )
    )
    fonts = FontConfiguration()
    try:
        pdf = HTML(string=html, url_fetcher=fetcher).write_pdf(
            font_config=fonts, finisher=_pin_font_timestamps
        )
    except FatalURLFetchingError:
        # WeasyPrint 70's fatal resource error derives from BaseException; keep
        # it inside the renderer boundary instead of leaking it to callers.
        raise RuntimeError("resource_rejected") from None

    if len(pdf) > _MAX_PDF_BYTES:
        raise ValueError("output_limits")
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        if not 1 <= len(document) <= _MAX_PDF_PAGES:
            raise ValueError("output_limits")
    return bytes(pdf)


# ---------------------------------------------------------------------------
# Issuance (the only writer)
# ---------------------------------------------------------------------------


def issued_document(record_id: int, month: str):
    """Return the evidence for ``(record, covered month)`` or ``None``."""
    from apps.billing.models import NativeInvoiceDocument

    return NativeInvoiceDocument.objects.filter(
        billing_record_id=record_id, covered_month=month
    ).first()


def _next_number(series: str) -> int:
    """Allocate the next series number under a row lock (call inside atomic)."""
    from apps.billing.models import NativeInvoiceSequence

    try:
        sequence = NativeInvoiceSequence.objects.select_for_update().get(
            series=series
        )
    except NativeInvoiceSequence.DoesNotExist:
        try:
            with transaction.atomic():
                NativeInvoiceSequence.objects.create(series=series, last_number=0)
        except IntegrityError:
            pass
        sequence = NativeInvoiceSequence.objects.select_for_update().get(
            series=series
        )
    sequence.last_number += 1
    sequence.save(update_fields=["last_number", "updated_at"])
    return int(sequence.last_number)


def require_issuance_actor(actor: Any) -> None:
    if getattr(settings, "W2_NATIVE_ONLY", False) is not False and not user_can_issue(actor):
        raise IssuanceForbidden("issuance_forbidden")


def _require_issuance_open() -> None:
    from apps.billing.controls import blocked_reason

    if reason := blocked_reason("issuance"):
        raise IssuanceDisabled(reason)


def issue_native_invoice(
    *,
    record_id: int,
    month: str,
    expected_state_hash: str,
    series: str,
    actor=None,
    request=None,
) -> tuple[Any, bool]:
    """Persist one issued document, or return the existing evidence.

    Returns ``(document, created)``. The whole operation — number, evidence row
    with the canonical PDF bytes, and the issuance audit — runs in one atomic
    transaction while holding a lock on the billing record:

    * an existing ``(record, covered month)`` document is returned unchanged
      (idempotent replay, concurrent duplicate confirmations);
    * a state hash that no longer matches the preview is rejected before any
      write;
    * a rendering failure, an outer rollback, a commit failure or a failed
      audit write leaves no document, bytes or consumed number behind.
    """
    from apps.billing.models import BillingRecord, NativeInvoiceDocument

    # The service is the authority: a caller cannot bypass configuration by
    # passing a legal-looking series (or any value other than the configured
    # TEST series) straight to the writer.
    require_issuance_actor(actor)
    configured = configured_series()
    if not configured or str(series or "").strip() != configured:
        raise IssuanceDisabled("issuance_disabled")

    _require_issuance_open()
    month_text = parse_month(month)
    with transaction.atomic():
        record = (
            BillingRecord.objects.select_for_update(of=("self",))
            .select_related("plan", "member__guardian")
            .get(pk=record_id)
        )
        existing = (
            NativeInvoiceDocument.objects.filter(
                billing_record=record, covered_month=month_text
            )
            .select_related("billing_record__member")
            .first()
        )
        if existing is not None:
            return existing, False

        state = build_state(record, month=month_text, series=series)
        if state_fingerprint(state) != expected_state_hash:
            raise StalePreview("preview_state_changed")

        _require_issuance_open()
        number = _next_number(series)
        invoice = NativeInvoiceData(
            series=series,
            number=number,
            covered_month=month_text,
            issue_date=date.fromisoformat(state["issue_date"]),
            due_date=date.fromisoformat(state["due_date"]),
            amount=Decimal(state["amount"]),
            currency=record.plan.currency or "EUR",
            member_name=record.member.full_name,
            guardian_name=record.member.guardian.display_name,
            plan_name=record.plan.name,
            season=record.plan.season,
            member_personal_id=record.member.personal_id or "",
        )
        pdf_bytes = render_pdf(invoice)
        _require_issuance_open()

        document = NativeInvoiceDocument(
            billing_record=record,
            series=series,
            number=number,
            covered_month=month_text,
            issue_date=invoice.issue_date,
            due_date=invoice.due_date,
            amount=invoice.amount,
            currency=invoice.currency,
            member_name=invoice.member_name,
            member_personal_id=invoice.member_personal_id,
            guardian_name=invoice.guardian_name,
            plan_name=invoice.plan_name,
            season=invoice.season,
            pdf_bytes=pdf_bytes,
            content_type="application/pdf",
            file_size=len(pdf_bytes),
            sha256=hashlib.sha256(pdf_bytes).hexdigest(),
            issued_by=actor if getattr(actor, "pk", None) else None,
        )
        document.save()

        event = record_audit_event(
            action=str(AuditEvent.Action.NATIVE_INVOICE_ISSUED),
            actor=actor,
            request=request,
            target=document,
            metadata={
                "series": document.series,
                "number": document.number,
                "covered_month": document.covered_month,
            },
        )
        if event is None:
            # The audit is part of issuing evidence: never commit a document
            # that has no access record.
            raise NativeIssuanceError("issuance_audit_unavailable")
    return document, True
