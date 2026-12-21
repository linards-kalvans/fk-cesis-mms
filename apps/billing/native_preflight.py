"""Read-only aggregate planning for a staff-selected first billing cycle."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from apps.billing import native_issuance as issuance
from apps.billing.models import (
    BillingRecord,
    NativeInvoiceCorrection,
    NativeInvoiceDocument,
)

EXCLUDED_MONTHS = {7, 12}
CURRENCY_PATTERN = re.compile(r"[A-Z]{3}")


class InvalidPreflightInput(ValueError):
    """The selected cohort, date window or upfront due day is invalid."""


def _next_month(month: date) -> date:
    return date(month.year + 1, 1, 1) if month.month == 12 else month.replace(month=month.month + 1)


def _window(from_month: str, issue_date: str, include_next_month: bool) -> tuple[date, tuple[str, ...]]:
    try:
        issued = date.fromisoformat(issue_date)
        if issued.isoformat() != issue_date:
            raise ValueError
        start = date.fromisoformat(issuance.parse_month(from_month) + "-01")
        end = issued.replace(day=1)
        if include_next_month:
            end = _next_month(end)
        if start > end:
            raise ValueError
        # Both monthly catch-up and upfront proposals may use the following
        # month. Refuse an unrepresentable result before reading the ledger.
        _next_month(end)
    except (ValueError, OverflowError) as exc:
        raise InvalidPreflightInput("Invalid preflight window") from exc

    months = []
    cursor = start
    while cursor <= end:
        months.append(cursor.isoformat()[:7])
        cursor = _next_month(cursor)
    return issued, tuple(months)


@dataclass
class Total:
    count: int = 0
    amount: Decimal = Decimal("0.00")

    def add(self, amount: Decimal) -> None:
        self.count += 1
        self.amount += amount

    def summary(self) -> dict[str, int | str]:
        return {"count": self.count, "total": f"{self.amount:.2f}"}


def preflight(
    record_ids: list[int],
    *,
    from_month: str,
    issue_date: str,
    include_next_month: bool = False,
    upfront_due_day: int = 10,
) -> dict:
    """Summarize candidate amounts and exclusions without disclosing records."""
    ids = set(record_ids)
    if not ids or any(type(pk) is not int or not 1 <= pk < 2**63 for pk in ids):
        raise InvalidPreflightInput("Select valid billing record IDs")
    if type(upfront_due_day) is not int or not 1 <= upfront_due_day <= 28:
        raise InvalidPreflightInput("Upfront due day must be between 1 and 28")
    issued, months = _window(from_month, issue_date, include_next_month)
    upfront_due = issued.replace(day=upfront_due_day)
    if upfront_due <= issued:
        upfront_due = _next_month(issued).replace(day=upfront_due_day)

    records = BillingRecord.objects.select_related("plan").in_bulk(ids)
    issued_months: dict[int, set[str]] = defaultdict(set)
    for record_id, month in NativeInvoiceDocument.objects.filter(
        billing_record_id__in=records
    ).values_list("billing_record_id", "covered_month"):
        issued_months[record_id].add(month)
    cancelled_months: dict[int, set[str]] = defaultdict(set)
    for record_id, month in NativeInvoiceCorrection.objects.filter(
        billing_record_id__in=records, kind=NativeInvoiceCorrection.Kind.CANCEL
    ).values_list("billing_record_id", "covered_month"):
        cancelled_months[record_id].add(month)

    exclusions: Counter[str] = Counter()
    if missing := len(ids) - len(records):
        exclusions["record_missing"] = missing
    monthly: dict[tuple[str, date, str], Total] = defaultdict(Total)
    upfront: dict[str, Total] = defaultdict(Total)
    warnings: Counter[str] = Counter()
    for record in records.values():
        if record.status != BillingRecord.Status.CONFIRMED:
            exclusions["record_not_confirmed"] += 1
            continue
        if issuance.has_record_history(record):
            exclusions["record_provider_or_payment_history"] += 1
            continue
        currency = record.plan.currency or "EUR"
        if not CURRENCY_PATTERN.fullmatch(currency) or record.final_amount < 0:
            exclusions["invalid_record_amount_or_currency"] += 1
            continue

        rows = list(record.invoices.all())
        if record.payment_mode == BillingRecord.PaymentMode.UPFRONT:
            exclusions["upfront_issuance_unavailable"] += 1
            if issued_months[record.pk] or cancelled_months[record.pk] or any(
                row.cancelled_at or issuance.has_invoice_history(row) for row in rows
            ):
                exclusions["upfront_history_requires_review"] += 1
            elif len(rows) > 1 or (rows and rows[0].amount != record.final_amount):
                exclusions["upfront_schedule_requires_review"] += 1
            else:
                upfront[currency].add(record.final_amount)
            continue
        if record.payment_mode != BillingRecord.PaymentMode.INSTALLMENTS:
            exclusions["record_payment_mode_invalid"] += 1
            continue

        history_months: set[str] = set()
        row_months: Counter[str] = Counter()
        for row in rows:
            month = issuance._covered_month(row)
            row_months[month] += 1
            if row.covered_month is None:
                warnings["covered_month_inferred_from_due_date"] += 1
            if issuance.has_invoice_history(row):
                history_months.add(month)
            if row.cancelled_at:
                cancelled_months[record.pk].add(month)
        try:
            obligations = issuance.installment_obligations(record)
        except (ValueError, OverflowError):
            exclusions["record_schedule_unavailable"] += 1
            continue

        for month in months:
            if int(month[-2:]) in EXCLUDED_MONTHS:
                exclusions["excluded_calendar_month"] += 1
            elif month in issued_months[record.pk]:
                exclusions["already_issued"] += 1
            elif month in history_months:
                exclusions["provider_or_payment_history"] += 1
            elif month in cancelled_months[record.pk]:
                exclusions["cancelled"] += 1
            elif row_months[month] > 1:
                exclusions["ambiguous_schedule"] += 1
            elif month not in obligations:
                exclusions["month_not_billable"] += 1
            elif obligations[month] < 0:
                exclusions["invalid_installment_amount"] += 1
            else:
                due = issuance.due_date_for(issued, month)
                monthly[(month, due, currency)].add(obligations[month])

    return {
        "advisory_only": True,
        "issue_date": issued.isoformat(),
        "from_month": months[0],
        "through_month": months[-1],
        "selected_records": len(ids),
        "installments": [
            {
                "covered_month": month,
                "due_date": due.isoformat(),
                "currency": currency,
                **total.summary(),
            }
            for (month, due, currency), total in sorted(monthly.items())
        ],
        "upfront_advisory": [
            {"due_date": upfront_due.isoformat(), "currency": currency, **total.summary()}
            for currency, total in sorted(upfront.items())
        ],
        "exclusions": dict(sorted(exclusions.items())),
        "evidence_warnings": dict(sorted(warnings.items())),
        "warning": "Eligibility can change after this report. Recheck before any issuance. Upfront totals are advisory only.",
    }
