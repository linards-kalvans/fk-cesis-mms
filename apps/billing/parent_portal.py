"""Parent-facing invoice presentation helpers for /portal/ (P12).

Build read-only invoice groups for the verified parent's portal. Invoice
visibility is ownership-scoped (ParentAccount -> Guardian -> Member ->
BillingRecord -> BillingInvoice); only issued invoices appear, and only
those with a stored parent-safe URL expose a proxy link.
"""

from __future__ import annotations

from collections import OrderedDict
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db.models import Q
from django.urls import reverse

from apps.accounts.models import ParentAccount
from apps.billing import native_delivery, native_reconciliation
from apps.billing.controls import safety_blocked_reason
from apps.billing.native_balances import with_balances
from apps.billing.messages import PAYMENT_STATUS_LABELS
from apps.integrations.invoice_platform import native_only
from apps.billing.models import (
    BillingInvoice,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
)


def parent_invoice_groups(account: ParentAccount) -> list[dict[str, Any]]:
    """Return invoice groups for the parent's family, grouped by (member, season).

    Each group is ``{"member_name": str, "season": str, "final_amount": Decimal,
    "currency": str, "rows": [...]}``. A row exposes the invoice plus display
    fields the template needs (sequence, due_date, amount, sent status,
    payment status, sync time, and a proxy URL when the invoice has a stored
    safe external URL).
    """
    invoices = (
        BillingInvoice.objects.filter(
            Q(sent_at__isnull=False) | Q(external_status="sent"),
            billing_record__member__guardian__parent_account=account,
            cancelled_at__isnull=True,
        )
        .select_related("billing_record__member", "billing_record__plan")
        .order_by(
            "billing_record__member__full_name",
            "billing_record__season",
            "due_date",
            "sequence",
        )
    )
    groups: OrderedDict[tuple[int, str], dict[str, Any]] = OrderedDict()
    legacy_links_available = not native_only()
    for invoice in invoices:
        record = invoice.billing_record
        member = record.member
        key = (record.member_id, record.season)
        if key not in groups:
            groups[key] = {
                "member_name": member.full_name,
                "season": record.season,
                "final_amount": record.final_amount,
                "currency": record.plan.currency,
                "rows": [],
            }
        groups[key]["rows"].append(
            {
                "invoice": invoice,
                "sequence": invoice.sequence,
                "due_date": invoice.due_date,
                "amount": invoice.amount,
                "sent_status": "Izsūtīts",
                "payment_status": PAYMENT_STATUS_LABELS.get(
                    invoice.payment_status, "—"
                ),
                "last_synced_at": invoice.last_synced_at,
                "open_url": (
                    reverse("registrations:parent-invoice-open", args=[invoice.pk])
                    if legacy_links_available and invoice.external_url
                    else ""
                ),
            }
        )
    return list(groups.values())


def parent_native_deliveries(account: ParentAccount) -> list[dict[str, Any]]:
    """Accepted synthetic test deliveries for the parent's family.

    The listing applies the same rule as the private download
    (``native_delivery.parent_can_read``): the local test-delivery gate must be
    on, the document must stay inside the TEST series, the account must be
    active and must currently own the document through ParentAccount → Guardian
    → Member → BillingRecord, and the single attempt must be accepted. A
    pending/failed/unknown attempt is never listed as delivered, and the portal
    never infers a payment or overdue state from a test delivery.
    """
    if not native_delivery.delivery_enabled() or not getattr(
        account, "is_active", False
    ):
        return []
    documents = (
        NativeInvoiceDocument.objects.filter(
            billing_record__member__guardian__parent_account=account,
            delivery_attempt__status=NativeInvoiceDeliveryAttempt.Status.ACCEPTED,
        )
        .select_related(
            "billing_record__member__guardian__parent_account", "billing_record__plan"
        )
        .order_by("-issue_date", "-pk")
    )
    enabled = (
        settings.NATIVE_INVOICE_TEST_PARENT_BALANCES_ENABLED
        and native_reconciliation.reconciliation_enabled()
        and not safety_blocked_reason()
    )
    if enabled:
        documents = with_balances(documents)
    return [
        {
            "finance": _finance(document) if enabled else None,
            "document": document,
            "member_name": document.member_name,
            "number_display": document.number_display,
            "covered_month": document.covered_month,
            "issue_date": document.issue_date,
            "due_date": document.due_date,
            "amount": document.amount,
            "currency": document.currency,
            "download_url": reverse(
                "billing:native-parent-download", args=[document.pk]
            ),
        }
        for document in documents
        if native_delivery.parent_can_read(document, account)
    ]


def _finance(document: Any) -> dict[str, Any] | None:
    """Expose reconciled amounts only, without staff notes or payer evidence."""
    if document.currency.upper() != "EUR":
        return None
    paid = document.paid_to_date
    credit = document.credits
    balance = document.balance
    if min(document.amount, paid, credit, balance) < 0 or (
        document.voided and (paid or credit)
    ):
        return None
    if document.voided:
        label = "Anulēts"
    elif not document.amount:
        label = "Nav jāmaksā"
    elif not balance:
        label = "Segts ar korekciju" if credit else "Apmaksāts"
    elif paid:
        label = "Daļēji apmaksāts"
    elif credit:
        label = "Summa samazināta"
    else:
        label = "Maksājums vēl nav reģistrēts"
    return {
        "paid": paid,
        "credits": credit,
        "balance": balance,
        "label": label,
        "voided": document.voided,
    }


def family_summary(rows: list[dict[str, Any]]) -> dict[str, Decimal] | None:
    """Never total a subset when one delivered EUR balance is unavailable."""
    entries = [row["finance"] for row in rows if row["currency"].upper() == "EUR"]
    if not entries or not all(entries):
        return None
    return {
        key: sum((entry[key] for entry in entries), Decimal("0.00"))
        for key in ("paid", "credits", "balance")
    }
