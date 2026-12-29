"""Native invoice issuance — one confirmed charge → one immutable PDF.

This is the local issuance slice (W2). It reuses the existing confirmed
:class:`apps.billing.models.BillingRecord` snapshot (amounts, discount and the
derived installment calendar) and turns a monthly charge or upfront season into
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
  a changed amount, discount, plan, party, month, series, payment account or
  clock-derived date still rejects the stale confirmation.

The PDF layout mirrors the approved revision-3 synthetic sample
(``apps.billing.example_invoice`` + ``templates/billing/example_invoice.html``):
club logo and issuer block, labelled meta block, item table, totals and
a payment section. The layouts share the pinned fonts and crest. TEST invoices
carry the sample warnings. Local billing invoices print the configured payment
account and use the issued number as the payment reference.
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
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import pymupdf
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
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
from apps.billing.test_contract import ANNUAL_SERIES_PATTERN, LOCAL_SERIES_PATTERN
from apps.billing.test_contract import TEST_SERIES_PATTERN as SERIES_PATTERN
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent

if TYPE_CHECKING:
    from apps.billing.models import BillingRecord

_BASE_DIR = Path(__file__).resolve().parents[2]

# The standard plan's installment due day for this slice. The accountant has
# not approved a per-plan or legal due-day policy yet, so the acceptance
# contract fixes the tenth and this slice follows it. July and December are
# ordinary due-date months here: a skipped billing month can still host a due
# date.
DUE_DAY = 10

MONTH_PATTERN = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")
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
}

SERVICE_LABEL = "Futbola treniņu un spēļu nodrošināšana"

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


class InvoiceRenderFailed(NativeIssuanceError):
    """The renderer failed before the invoice could be committed."""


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
    payment_iban: str = ""
    upfront_months: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Configuration and authorization
# ---------------------------------------------------------------------------


def issuance_date() -> date:
    """A staff session's display timezone must never select the annual counter."""
    if settings.NATIVE_INVOICE_ANNUAL_ROLLOVER:
        today: date = timezone.localdate(timezone=ZoneInfo("Europe/Riga"))
    else:
        today = timezone.localdate()
    return today


def local_series_scope() -> tuple[str, ...]:
    """Exact authorised local series from the opening year through today."""
    series = settings.NATIVE_INVOICE_SERIES.strip()
    if (
        not settings.LOCAL_BILLING_ENABLED
        or not LOCAL_SERIES_PATTERN.fullmatch(series)
        or series.split("-", 1)[0] == "TEST"
    ):
        return ()
    if not settings.NATIVE_INVOICE_ANNUAL_ROLLOVER:
        return (series,)
    opening = ANNUAL_SERIES_PATTERN.fullmatch(series)
    if not opening:
        return ()
    return tuple(
        f"{opening['prefix']}-{year}"
        for year in range(int(opening["year"]), issuance_date().year + 1)
    )


def configured_series() -> str:
    """Only the current local series may allocate new numbers."""
    if settings.LOCAL_BILLING_ENABLED:
        scope = local_series_scope()
        return scope[-1] if scope else ""
    series = settings.NATIVE_INVOICE_SERIES.strip()
    return series if SERIES_PATTERN.fullmatch(series) else ""


def series_allowed(series: str) -> bool:
    """Check that saved evidence is in scope for the active billing mode."""
    if settings.LOCAL_BILLING_ENABLED:
        return series in local_series_scope()
    return bool(SERIES_PATTERN.fullmatch(series))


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
    if not MONTH_PATTERN.fullmatch(text) or text.startswith("0000"):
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
    """Read the covered month, using the original due-month fallback for legacy rows."""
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


def _materialized_obligations(rows: list[Any]) -> dict[str, Decimal] | None:
    """Return stored installment amounts, or ``None`` when nothing is stored.

    Materialized rows are the realized obligation: their stored amount and
    covered month win over re-derivation, so a mutable plan cannot change an
    already-scheduled installment. Cancelled rows and rows the provider has
    touched (an external id/status or a send timestamp) are excluded — they are
    no longer pending local obligations, and native issuance must not duplicate
    or guess them. Duplicate or unparseable months are ambiguous and excluded.

    """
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


def discounted_obligations(
    record: Any, obligations: dict[str, Decimal], *, cancelled: set[str] | None = None,
) -> dict[str, Decimal]:
    """Apply the saved local discount to the corresponding confirmed charge."""
    discounts = list(record.local_discounts.filter(revoked_at__isnull=True)) if getattr(record, "pk", None) else []
    if not discounts:
        return obligations
    series = configured_series()
    if not settings.LOCAL_BILLING_ENABLED or not series:
        raise ValueError("discount_series_requires_review")
    result = obligations.copy()
    for discount in discounts:
        if not series_allowed(discount.series) or discount.payment_mode != record.payment_mode:
            raise ValueError("discount_series_requires_review")
        original = obligations.get(discount.month)
        if original is None and cancelled and discount.month in cancelled:
            continue
        if (
            original is None or not original.is_finite()
            or original != discount.original_amount or not discount.amount.is_finite()
            or not Decimal("0.00") <= discount.amount < original
        ):
            raise ValueError("discount_schedule_requires_review")
        result[discount.month] = discount.amount
    return result


def upfront_coverage(record: Any) -> list[str]:
    """Use the same calendar as planning, without splitting the agreed charge."""
    from apps.billing.services import derive_installment_schedule

    schedule = derive_installment_schedule(
        record.plan, record.final_amount,
        first_billing_month=record.first_billing_month,
        installment_count=record.scheduled_installment_count,
    )
    return [due.isoformat()[:7] for due, _ in schedule]


def installment_obligations(
    record: Any, *, rows: list[Any] | None = None, cancelled: set[str] | None = None,
) -> dict[str, Decimal]:
    """Map each pending covered month to the amount due after local discounts.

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
    if cancelled is None:
        cancelled = _cancelled_covered_months(record)
    if rows is None:
        rows = list(record.invoices.all().order_by("sequence"))
    if settings.LOCAL_BILLING_ENABLED and record.payment_mode == "upfront":
        first = upfront_coverage(record)[0]
        if cancelled or (rows and (
            len(rows) != 1 or rows[0].cancelled_at or has_invoice_history(rows[0])
            or _covered_month(rows[0]) != first or rows[0].amount != record.final_amount
        )):
            raise ValueError("upfront_schedule_requires_review")
        return discounted_obligations(record, {first: record.final_amount})
    materialized = _materialized_obligations(rows)
    if materialized is not None:
        materialized_cancelled = {
            _covered_month(row) for row in rows if row.cancelled_at is not None
        }
        return {
            month: amount
            for month, amount in discounted_obligations(
                record, materialized, cancelled=cancelled | materialized_cancelled,
            ).items()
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
    derived = {f"{due.year:04d}-{due.month:02d}": amount for due, amount in schedule}
    return {
        month: amount
        for month, amount in sorted(discounted_obligations(record, derived).items())
        if month not in cancelled
    }


EXCLUDED_MONTHS = frozenset({7, 12})
_CALENDAR_MONTHS = frozenset(str(month) for month in range(1, 13))


def valid_skip_months(value: str) -> bool:
    return not value.strip() or all(part.strip() in _CALENDAR_MONTHS for part in value.split(","))


def validate_record(record: Any) -> Any:
    """Check record and lifecycle prerequisites for a new ordinary charge."""
    return _validate_record(record)[0]


def _validate_record(record: Any) -> tuple[Any, int | None]:
    from apps.agreements.models import Agreement
    from apps.billing.models import BillingRecord
    from apps.billing.services import _plan_season_start_year
    from apps.billing.unsigned import active_approval_id
    from apps.members.models import ExternalMembership, Member

    approval_id = None
    if record.status != BillingRecord.Status.CONFIRMED:
        raise IneligibleInstallment("record_not_confirmed")
    if record.season != record.plan.season:
        raise IneligibleInstallment("record_plan_mismatch")
    try:
        record_year = _plan_season_start_year(record.plan)
    except ValueError as exc:
        raise IneligibleInstallment("record_plan_mismatch") from exc
    if (
        record.member.status != Member.Status.ACTIVE
        or record.member.discontinued_at is not None
        or record.member.discontinued_effective_date is not None
    ):
        raise IneligibleInstallment("member_not_active")
    agreements = Agreement.objects.filter(member_id=record.member_id)
    external = None
    if record.external_membership_id is not None:
        external = ExternalMembership.objects.select_related(
            "billing_record__agreement__billing_plan",
        ).filter(pk=record.external_membership_id, member_id=record.member_id).first()
        if not settings.LOCAL_BILLING_ENABLED or external is None or not external.owns(record.member):
            raise IneligibleInstallment("agreement_requires_review")
        record.external_membership = external
    if record.agreement_id is None:
        if external is not None:
            latest = external.billing_record
            if external.replaced_at is None:
                if agreements.filter(
                    Q(state=Agreement.State.SIGNED) | Q(signed_at__isnull=False)
                ).exists():
                    raise IneligibleInstallment("agreement_requires_review")
            else:
                replacement = latest.agreement if latest is not None else None
                if (
                    replacement is None
                    or replacement.member_id != record.member_id
                    or replacement.state != Agreement.State.SIGNED
                    or not replacement.is_current
                    or replacement.signed_at != external.replaced_at
                    or replacement.billing_plan_id is None
                ):
                    raise IneligibleInstallment("agreement_requires_review")
                try:
                    replacement_year = _plan_season_start_year(replacement.billing_plan)
                except ValueError as exc:
                    raise IneligibleInstallment("record_plan_mismatch") from exc
                if replacement_year <= record_year:
                    raise IneligibleInstallment("agreement_requires_review")
        # Legacy billing-only records may still have no agreement history.
        elif agreements.exists():
            raise IneligibleInstallment("agreement_link_missing")
        agreement = None
    else:
        agreement = (
            agreements.select_related("billing_plan")
            .filter(pk=record.agreement_id, is_current=True)
            .first()
        )
        signed = (
            agreement is not None and agreement.state == Agreement.State.SIGNED
            and agreement.signed_at is not None and agreement.billing_plan_id is not None
            and (external is None or agreement.signed_at == external.replaced_at)
        )
        if not signed:
            approval_id = active_approval_id(record, agreement)
            if approval_id is None:
                raise IneligibleInstallment("agreement_requires_review")
        try:
            agreement_year = _plan_season_start_year(agreement.billing_plan)
        except ValueError as exc:
            raise IneligibleInstallment("record_plan_mismatch") from exc
        # A renewal carries a signed agreement forward to a later season.
        # A different plan in the agreement's own season is contradictory
        # evidence. The confirmed record snapshots its own schedule anchor.
        if agreement_year > record_year or (
            agreement_year == record_year and agreement.billing_plan_id != record.plan_id
        ):
            raise IneligibleInstallment("record_plan_mismatch")

    amount = Decimal(record.final_amount)
    if not amount.is_finite() or amount < 0 or record.plan.currency != "EUR":
        raise IneligibleInstallment("invalid_record_amount_or_currency")
    if has_record_history(record):
        raise IneligibleInstallment("record_provider_or_payment_history")
    return agreement, approval_id


def _competing_records(record: Any):
    from apps.billing.models import BillingRecord

    return BillingRecord.objects.filter(member_id=record.member_id).exclude(pk=record.pk)


def _potential_months(other: Any) -> set[str] | None:
    """Return possible competing coverage, or unknown coverage for review."""
    from apps.billing.models import BillingRecord, NativeInvoiceDocument
    from apps.billing.services import derive_installment_schedule

    months: set[str] = set()
    for anchor, coverage in NativeInvoiceDocument.objects.filter(
        billing_record=other
    ).values_list("covered_month", "upfront_months"):
        months.update(coverage or [anchor])
        if coverage:
            # One issued annual snapshot covers the entire record.
            return months
    rows = list(other.invoices.all())
    months.update(
        _covered_month(row)
        for row in rows
        if row.cancelled_at is None or has_invoice_history(row)
    )
    is_upfront = other.payment_mode == BillingRecord.PaymentMode.UPFRONT
    if rows and not is_upfront:
        return months
    # An upfront row's one due month does not establish the months it covers.
    # Retain ordinary schedule inference for overlap review after materialization.
    historical = has_record_history(other) or any(has_invoice_history(row) for row in rows)
    if is_upfront and (rows or historical or months) and not other.scheduled_installment_count:
        # The current plan count cannot establish the coverage of an older
        # upfront obligation whose schedule was never snapshotted.
        return None
    if other.status != BillingRecord.Status.CONFIRMED and not historical and not months:
        return months
    try:
        schedule = derive_installment_schedule(
            other.plan,
            other.final_amount,
            first_billing_month=other.first_billing_month,
            installment_count=other.scheduled_installment_count,
        )
    except (ValueError, ArithmeticError):
        return None
    covered = {due.isoformat()[:7] for due, _ in schedule}
    return months | (covered if historical else covered - _cancelled_covered_months(other))


class InstallmentEligibility:
    """A read-only eligibility evaluation for one record and issue date."""

    def __init__(self, record: Any, issue_date: date):
        from apps.billing.models import BillingRecord, NativeInvoiceDocument

        self.agreement, self.unsigned_approval_id = _validate_record(record)
        self.member_personal_id = record.member.personal_id or ""
        self.upfront = (
            settings.LOCAL_BILLING_ENABLED and record.payment_mode == BillingRecord.PaymentMode.UPFRONT
        )
        if not self.upfront and record.payment_mode != BillingRecord.PaymentMode.INSTALLMENTS:
            raise IneligibleInstallment("record_not_installments")
        if record.scheduled_installment_count == 0 or (
            record.scheduled_installment_count is None and record.plan.installment_count < 1
        ):
            raise IneligibleInstallment("record_schedule_unavailable")
        if record.external_membership_id is None and not valid_skip_months(record.plan.skip_months):
            raise IneligibleInstallment("record_schedule_unavailable")
        try:
            record_start = parse_month(record.first_billing_month) if record.first_billing_month else ""
            agreement_start = (
                parse_month(self.agreement.first_billing_month)
                if self.agreement is not None and self.agreement.first_billing_month
                else ""
            )
        except InvalidMonth as exc:
            raise IneligibleInstallment("record_schedule_unavailable") from exc
        if record_start and agreement_start:
            if record_start < agreement_start:
                raise IneligibleInstallment("month_before_billing_start")
            if (
                self.agreement.billing_plan_id == record.plan_id
                and record_start != agreement_start
            ):
                raise IneligibleInstallment("record_billing_start_mismatch")
        self.earliest_month = max(record_start, agreement_start)
        self.issue_date = issue_date
        self.excluded_months = EXCLUDED_MONTHS.union(record.plan.skip_months_list)
        self.rows = list(record.invoices.all())
        if record.external_membership_id is not None:
            if not self.rows:
                # Imported charges are snapshotted. A zero total never has installment rows.
                raise IneligibleInstallment(
                    "record_schedule_unavailable" if record.final_amount else "month_not_billable"
                )
            self.excluded_months = EXCLUDED_MONTHS
        evidence = []
        for series, month, amount, currency, coverage in NativeInvoiceDocument.objects.filter(
            billing_record=record
        ).values_list("series", "covered_month", "amount", "currency", "upfront_months"):
            if not series_allowed(series):
                raise IneligibleInstallment("foreign_invoice_series")
            if self.upfront or coverage:
                raise IneligibleInstallment("already_issued")
            evidence.append((month, amount, currency))
        self.issued = {month for month, _, _ in evidence}
        self.cancelled = _cancelled_covered_months(record)
        if settings.LOCAL_BILLING_ENABLED and self.cancelled and record.native_corrections.filter(
            kind="cancel"
        ).exclude(local_series__in=local_series_scope()).exists():
            raise IneligibleInstallment("test_cancellation")
        try:
            self.coverage = upfront_coverage(record) if self.upfront else []
            if self.upfront and (
                self.cancelled or any(int(m[-2:]) in self.excluded_months for m in self.coverage)
            ):
                raise ValueError("upfront_schedule_requires_review")
            all_obligations = installment_obligations(
                record, rows=self.rows, cancelled=set(),
            )
        except (ValueError, ArithmeticError) as exc:
            raise IneligibleInstallment("record_schedule_unavailable") from exc
        if self.rows:
            materialized: dict[str, list[Any]] = {}
            for row in self.rows:
                materialized.setdefault(_covered_month(row), []).append(row)
            for month, amount, currency in evidence:
                matching = materialized.get(month, [])
                if (
                    len(matching) != 1
                    or not amount.is_finite()
                    or amount < 0
                    or all_obligations.get(month, matching[0].amount) != amount
                    or currency != record.plan.currency
                ):
                    raise IneligibleInstallment("issued_schedule_requires_review")
            # Compare the underlying schedule against its confirmed total.
            # Discounts must not conceal excess charges in the stored rows.
            issued_amount = sum(
                (materialized[month][0].amount for month, _, _ in evidence),
                Decimal("0.00"),
            )
            unsettled_amount = sum(
                row.amount
                for month, rows in materialized.items()
                if month not in self.issued and month not in self.cancelled
                for row in rows
                if row.cancelled_at is None and row.amount.is_finite() and row.amount >= 0
            )
            if issued_amount + unsettled_amount > record.final_amount:
                raise IneligibleInstallment("obligation_total_requires_review")
        else:
            if all_obligations and min(all_obligations) < self.earliest_month:
                raise IneligibleInstallment("month_before_billing_start")
            if any(int(month[-2:]) in self.excluded_months for month in all_obligations):
                raise IneligibleInstallment("schedule_calendar_requires_review")
            if any(
                all_obligations.get(month) != amount or currency != record.plan.currency
                for month, amount, currency in evidence
            ):
                raise IneligibleInstallment("issued_schedule_requires_review")
        self.obligations = {
            month: amount for month, amount in all_obligations.items()
            if month not in self.cancelled
        }
        self.competing_months = [
            _potential_months(other)
            for other in _competing_records(record).select_related("plan")
        ]

    def eligible_amount(self, month_text: str, *, issuing: bool = False) -> Decimal:
        """Validate one covered month for issuance or a future discount."""
        month_start = _month_start(month_text)
        if month_text in self.issued:
            raise IneligibleInstallment("already_issued")
        if month_start.month in self.excluded_months:
            raise IneligibleInstallment("excluded_calendar_month")
        if issuing and month_start > _next_month_start(self.issue_date):
            raise IneligibleInstallment("month_in_future")
        rows = [row for row in self.rows if _covered_month(row) == month_text]
        if any(has_invoice_history(row) for row in rows):
            raise IneligibleInstallment("provider_or_payment_history")
        if len(rows) > 1:
            raise IneligibleInstallment("ambiguous_schedule")
        if month_text in self.cancelled or any(row.cancelled_at for row in rows):
            raise IneligibleInstallment("cancelled")
        if month_text not in self.obligations:
            raise IneligibleInstallment("month_not_billable")
        if month_text < self.earliest_month:
            raise IneligibleInstallment("month_before_billing_start")
        amount = self.obligations[month_text]
        if not amount.is_finite() or amount < 0:
            raise IneligibleInstallment("invalid_installment_amount")
        if any(
            months is None or not months.isdisjoint(self.coverage or [month_text])
            for months in self.competing_months
        ):
            raise IneligibleInstallment("member_month_requires_review")
        if issuing and settings.LOCAL_BILLING_ENABLED and not self.member_personal_id.strip():
            raise IneligibleInstallment("member_personal_id_missing")
        return amount

    def select(self, month: object) -> InstallmentSelection:
        month_text = parse_month(month)
        amount = self.eligible_amount(month_text, issuing=True)
        return InstallmentSelection(
            month=month_text,
            amount=amount,
            issue_date=self.issue_date,
            due_date=due_date_for(
                self.issue_date, self.issue_date.isoformat()[:7] if self.upfront else month_text
            ),
        )


def eligible_discount_months(record: Any) -> dict[str, Decimal]:
    """Return undiscounted pending charges eligible for a local discount."""
    if not settings.LOCAL_BILLING_ENABLED or not configured_series():
        raise IneligibleInstallment("issuance_disabled")
    eligibility = InstallmentEligibility(record, issuance_date())
    discounted_months = set(record.local_discounts.filter(revoked_at__isnull=True).values_list("month", flat=True))
    eligible = {}
    for month in sorted(eligibility.obligations.keys() - discounted_months):
        try:
            amount = eligibility.eligible_amount(parse_month(month))
        except (IneligibleInstallment, InvalidMonth):
            continue
        if amount > 0:
            eligible[month] = amount
    return eligible


def select_installment(
    record: Any, month: object, *, issue_date: date | None = None
) -> InstallmentSelection:
    """Select an ordinary installment or report the authoritative refusal."""
    return InstallmentEligibility(record, issue_date or issuance_date()).select(month)


def pending_installments(
    record: Any,
) -> tuple[list[InstallmentSelection], list[tuple[str, str]]]:
    """List current staff choices and reasons to review each excluded charge."""
    try:
        eligibility = InstallmentEligibility(record, issuance_date())
    except IneligibleInstallment as exc:
        return [], [("", str(exc))]
    selections = []
    exclusions = []
    months = sorted(eligibility.obligations.keys() | {_covered_month(row) for row in eligibility.rows})
    for month in months:
        try:
            selections.append(eligibility.select(month))
        except IneligibleInstallment as exc:
            if str(exc) not in {"already_issued", "month_in_future"}:
                exclusions.append((month, str(exc)))
    return selections, exclusions


def _money_text(value: Any) -> str:
    """Canonical cents text, so in-memory and re-read decimals compare equal."""
    return f"{Decimal(value).quantize(Decimal('0.01')):.2f}"


def build_state(record: Any, *, month: object, series: str) -> dict[str, Any]:
    """Return the complete preview state: every input the PDF depends on.

    The child's personal ID is an immutable PDF fact. The signed token carries
    only the state hash. The guardian's personal ID is outside the snapshot.
    """
    eligibility = InstallmentEligibility(record, issuance_date())
    selection = eligibility.select(month)
    agreement = eligibility.agreement
    plan = record.plan
    member = record.member
    guardian = member.guardian
    local_billing = getattr(settings, "LOCAL_BILLING_ENABLED", False)
    state: dict[str, Any] = {
        "version": 2,
        "record": record.pk,
        "agreement": (
            {
                "id": agreement.pk,
                "state": agreement.state,
                "signed_at": agreement.signed_at.isoformat() if agreement.signed_at else None,
                "plan": agreement.billing_plan_id,
                "first_billing_month": agreement.first_billing_month,
            }
            if agreement is not None
            else None
        ),
        "member_status": member.status,
        "discontinued_at": member.discontinued_at.isoformat() if member.discontinued_at else None,
        "discontinued_effective_date": (
            member.discontinued_effective_date.isoformat()
            if member.discontinued_effective_date else None
        ),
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
        "member_personal_id": eligibility.member_personal_id,
        "guardian": guardian.pk,
        "guardian_name": guardian.display_name,
        "amount": _money_text(selection.amount),
        "issue_date": selection.issue_date.isoformat(),
        "due_date": selection.due_date.isoformat(),
    }
    if local_billing:
        if eligibility.unsigned_approval_id is not None:
            state["unsigned_approval"] = eligibility.unsigned_approval_id
        # A grant followed by revocation can restore the same price while
        # invalidating the approval staff reviewed. Bind the latest revision.
        revision = record.local_discounts.filter(month=selection.month).order_by(
            "-pk"
        ).values_list("pk", "revoked_at").first()
        if revision:
            state["discount_revision"] = (revision[0], revision[1] is not None)
        if eligibility.upfront:
            state["upfront_months"] = eligibility.coverage
        if agreement is None and record.external_membership_id is not None:
            evidence = record.external_membership
            state["external_agreement"] = {
                "id": evidence.pk,
                "replaced_at": evidence.replaced_at.isoformat() if evidence.replaced_at else None,
            }
        iban = getattr(settings, "LOCAL_BILLING_IBAN", "")
        if not iban:
            raise IneligibleInstallment("payment_account_missing")
        state["payment_iban"] = iban
    return state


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
        "periods": ", ".join(invoice.upfront_months) or format_period(invoice.covered_month),
        "upfront": "yes" if invoice.upfront_months else "",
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
        "payment_iban": invoice.payment_iban,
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

    document = NativeInvoiceDocument.objects.filter(
        billing_record_id=record_id, covered_month=month
    ).first()
    # Foreign evidence cannot satisfy a replay. Eligibility still sees it
    # and refuses to create another document for the same obligation.
    return document if document and series_allowed(document.series) else None


def _next_number(series: str) -> int:
    """Allocate the next series number under a row lock (call inside atomic)."""
    from apps.billing.models import NativeInvoiceDocument, NativeInvoiceSequence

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
    if settings.NATIVE_INVOICE_ANNUAL_ROLLOVER and NativeInvoiceDocument.objects.filter(
        series=series, number__gt=sequence.last_number
    ).exists():
        # Never backfill gaps when a counter is missing or behind its history.
        raise IssuanceDisabled("invoice_sequence_conflict")
    sequence.last_number += 1
    sequence.save(update_fields=["last_number", "updated_at"])
    return int(sequence.last_number)


def require_issuance_actor(actor: Any) -> None:
    if (
        getattr(settings, "LOCAL_BILLING_ENABLED", False)
        or getattr(settings, "W2_NATIVE_ONLY", False) is not False
    ) and not user_can_issue(actor):
        raise IssuanceForbidden("issuance_forbidden")


def _require_issuance_open() -> None:
    from apps.billing.controls import blocked_reason

    if reason := blocked_reason("issuance"):
        raise IssuanceDisabled(reason)


def lock_issuance_records(
    record_ids: list[int], *, renewal_members: tuple[int, ...] = (), renewal_plan_id: int | None = None,
) -> dict[int, BillingRecord]:
    """Lock the schedule inputs for all selected records in issuance order."""
    from apps.agreements.models import Agreement
    from apps.billing.models import BillingInvoice, BillingRecord, MembershipPlan
    from apps.members.models import Guardian, Member

    selected = dict(
        BillingRecord.objects.filter(pk__in=record_ids).values_list("pk", "member_id")
    )
    if selected.keys() != set(record_ids):
        raise StalePreview("preview_state_changed")
    member_ids = set(selected.values()).union(renewal_members)
    # Corrections and reconciliation lock by ascending financial parent.
    records = {
        row.pk: row
        for row in BillingRecord.objects.select_for_update(of=("self",))
        .filter(member_id__in=member_ids)
        .order_by("pk")
    }
    if any(pk not in records or records[pk].member_id != mid for pk, mid in selected.items()):
        raise StalePreview("preview_state_changed")

    # Lifecycle writers acquire Agreement before Member. FOR NO KEY UPDATE
    # permits renewal's agreement foreign-key checks.
    agreements = {
        row.id: row
        for row in Agreement.objects.select_for_update(of=("self",), no_key=True)
        .filter(member_id__in=member_ids)
        .order_by("pk")
    }
    lock_guardians = bool(renewal_members) or len(member_ids) > 1 or any(
        records[pk].external_membership_id is not None for pk in selected
    )
    members = {
        member.pk: member
        for member in Member.objects.select_for_update(of=("self",), no_key=lock_guardians)
        .filter(pk__in=member_ids)
        .order_by("pk")
    }
    if members.keys() != member_ids:
        raise StalePreview("preview_state_changed")
    # Renewal locks the guardian before adding a billing record. The
    # member's no-key lock permits its foreign-key check while we wait,
    # including renewal of a sibling in the same multi-member selection.
    if lock_guardians:
        guardians = {
            guardian.pk: guardian
            for guardian in Guardian.objects.select_for_update(no_key=True)
            .filter(pk__in={member.guardian_id for member in members.values()})
            .order_by("pk")
        }
        for member in members.values():
            member.guardian = guardians[member.guardian_id]
    # Agreement creation and record inserts use the Member foreign key.
    # Detect a newly committed row without acquiring an out-of-order lock.
    if (
        set(Agreement.objects.filter(member_id__in=member_ids).values_list("pk", flat=True))
        != agreements.keys()
        or set(BillingRecord.objects.filter(member_id__in=member_ids).values_list("pk", flat=True))
        != records.keys()
    ):
        raise StalePreview("preview_state_changed")

    # Lock mutable schedule inputs after the same-member financial parents.
    plan_ids = {row.plan_id for row in records.values()}
    if renewal_plan_id is not None:
        plan_ids.add(renewal_plan_id)
    plan_ids.update(
        row.billing_plan_id for row in agreements.values() if row.billing_plan_id is not None
    )
    plans = {
        plan.pk: plan
        for plan in MembershipPlan.objects.select_for_update(of=("self",), no_key=True)
        .filter(pk__in=plan_ids)
        .order_by("pk")
    }
    # Legacy provider bookkeeping can update a materialized installment
    # directly. Re-read it after row locks, while the parent lock serializes
    # new installment evidence.
    list(
        BillingInvoice.objects.select_for_update(of=("self",))
        .filter(billing_record_id__in=records)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    for pk in selected:
        record = records[pk]
        record.member = members[record.member_id]
        record.plan = plans[record.plan_id]
    return {pk: records[pk] for pk in selected}


def _lock_issuance_record(record_id: int) -> BillingRecord:
    return lock_issuance_records([record_id])[record_id]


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
    transaction while holding the relevant financial and lifecycle locks:

    * an existing ``(record, covered month)`` document is returned unchanged
      (idempotent replay, concurrent duplicate confirmations);
    * a state hash that no longer matches the preview is rejected before any
      write;
    * a rendering failure, an outer rollback, a commit failure or a failed
      audit write leaves no document, bytes or consumed number behind.
    """
    from apps.billing.models import NativeInvoiceDocument

    # Only the configured series can allocate a number.
    require_issuance_actor(actor)
    configured = configured_series()
    if not configured or series != configured:
        raise IssuanceDisabled("issuance_disabled")

    _require_issuance_open()
    month_text = parse_month(month)
    with transaction.atomic():
        existing = issued_document(record_id, month_text)
        if existing is not None:
            return existing, False
        record = _lock_issuance_record(record_id)
        # Another confirmation could have committed while this one waited.
        existing = issued_document(record_id, month_text)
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
            member_personal_id=state["member_personal_id"],
            payment_iban=state.get("payment_iban", ""),
            upfront_months=tuple(state.get("upfront_months", ())),
        )
        try:
            pdf_bytes = render_pdf(invoice)
        except Exception:
            # The renderer's input contains a personal ID. Keep provider and
            # renderer details out of request errors and logs.
            raise InvoiceRenderFailed("issuance_failed") from None
        _require_issuance_open()

        document = NativeInvoiceDocument(
            billing_record=record,
            series=series,
            number=number,
            covered_month=month_text,
            upfront_months=list(invoice.upfront_months),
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
                **({"unsigned_approval": state["unsigned_approval"]} if "unsigned_approval" in state else {}),
            },
        )
        if event is None:
            # The audit is part of issuing evidence: never commit a document
            # that has no access record.
            raise NativeIssuanceError("issuance_audit_unavailable")
        # A lock wait, PDF render or audit may straddle Riga midnight. Roll back the
        # counter with the rest of the transaction and require a new preview.
        if settings.NATIVE_INVOICE_ANNUAL_ROLLOVER and (
            invoice.issue_date != issuance_date() or series != configured_series()
        ):
            raise StalePreview("preview_state_changed")

    return document, True
