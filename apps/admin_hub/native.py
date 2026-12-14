"""Derived presentation for the Hub's local TEST-only native invoicing block.

The block is a *view* of persisted state: which months are still pending comes
from :func:`apps.billing.native_issuance.installment_obligations` (the same
function the writer validates against), an issued document comes from the
evidence table, and the delivery status comes from the single attempt row. The
Hub never re-derives eligibility and never stores anything here.

Visibility is capability-gated: without the issuance capability, or without an
explicit TEST series, the block does not render at all, mirroring the direct
staff endpoints which 404 in the same situations.
"""

from __future__ import annotations

from apps.billing import native_corrections, native_delivery, native_issuance
from apps.billing.models import BillingRecord


def pending_months(
    record: BillingRecord, *, issued_months: set[str] | None = None
) -> list[tuple[str, str]]:
    """Pending, still-issuable covered months with their display amounts.

    ``installment_obligations`` is the authority on the schedule (materialized
    rows first, otherwise the confirmed snapshot). ``select_installment`` then
    applies its own eligibility rule to each month, so this list can only ever
    contain months the confirmation endpoint would accept. Already issued
    months are excluded — their document is listed instead, keeping the
    selector from offering a duplicate. Pass ``issued_months`` when the caller
    already read the evidence rows, so the page stays one query cheaper.
    """
    if (
        record.status != BillingRecord.Status.CONFIRMED
        or record.payment_mode != BillingRecord.PaymentMode.INSTALLMENTS
    ):
        return []
    if issued_months is None:
        from apps.billing.models import NativeInvoiceDocument

        issued_months = set(
            NativeInvoiceDocument.objects.filter(billing_record=record).values_list(
                "covered_month", flat=True
            )
        )
    try:
        obligations = native_issuance.installment_obligations(record)
    except ValueError:
        return []
    currency = record.plan.currency or "EUR"
    months: list[tuple[str, str]] = []
    for month, amount in obligations.items():
        if month in issued_months:
            continue
        try:
            native_issuance.select_installment(record, month)
        except native_issuance.IneligibleInstallment:
            continue
        months.append((month, native_issuance.format_money(amount, currency)))
    return months


def _recovery_history(request, application, record: BillingRecord | None) -> dict:
    """Narrow delivery-history discovery for recovery-only staff.

    A recovery-only viewer cannot issue, send or download anything; they may
    only reach the durable delivery history of an issued **TEST** document that
    already has a delivery attempt, and only while the local test-delivery gate
    is enabled. Non-TEST documents and documents without an attempt are never
    listed here, and no issuance/preview/PDF link is produced.
    """
    from django.urls import reverse

    from apps.billing.models import NativeInvoiceDocument

    if (
        record is None
        or not native_delivery.delivery_enabled()
        or not native_delivery.user_can_recover(request.user)
    ):
        return {"native_recovery_panel": False, "native_recovery_documents": []}
    documents = (
        NativeInvoiceDocument.objects.filter(
            billing_record=record, delivery_attempt__isnull=False
        )
        .select_related("delivery_attempt")
        .order_by("-covered_month")
    )
    rows = [
        {
            "document": document,
            "delivery_url": reverse(
                "admin_hub:native-delivery", args=[application.pk, document.pk]
            ),
            "attempt": getattr(document, "delivery_attempt", None),
        }
        for document in documents
        if native_delivery.is_test_document(document)
    ]
    return {"native_recovery_panel": bool(rows), "native_recovery_documents": rows}


def _correction_panel(request, application, record: BillingRecord | None) -> dict:
    """Discoverable correction/termination links for correction-only staff."""
    from django.urls import reverse

    from apps.billing.models import NativeInvoiceDocument

    if record is None or not (
        native_corrections.corrections_enabled()
        and native_corrections.user_can_correct(request.user)
    ):
        return {
            "native_correction_panel": False,
            "native_correction_documents": [],
            "native_termination_url": "",
        }
    documents = list(
        NativeInvoiceDocument.objects.filter(billing_record=record).order_by(
            "-covered_month"
        )
    )
    rows = [
        {
            "document": document,
            "correction_url": reverse(
                "admin_hub:native-correction", args=[application.pk, document.pk]
            ),
        }
        for document in documents
        if native_corrections.is_test_document(document)
    ]
    return {
        "native_correction_panel": True,
        "native_correction_documents": rows,
        "native_termination_url": reverse(
            "admin_hub:native-termination-correction",
            args=[application.pk, record.pk],
        ),
    }


def native_panel(request, application, record: BillingRecord | None) -> dict:
    """Context for the billing page's native block (empty when not available)."""
    from django.urls import reverse

    from apps.billing.models import NativeInvoiceDocument

    series = native_issuance.configured_series()
    if not series:
        return {
            "native_panel": False,
            "native_series_enabled": False,
            **_recovery_history(request, application, record),
            **_correction_panel(request, application, record),
        }
    if record is None or not native_issuance.user_can_issue(request.user):
        return {
            "native_panel": False,
            "native_series_enabled": True,
            **_recovery_history(request, application, record),
            **_correction_panel(request, application, record),
        }

    can_deliver = native_delivery.delivery_enabled() and (
        native_delivery.user_can_deliver(request.user)
    )
    can_recover = native_delivery.delivery_enabled() and (
        native_delivery.user_can_recover(request.user)
    )
    can_correct = (
        native_corrections.corrections_enabled()
        and native_corrections.user_can_correct(request.user)
    )
    documents = list(
        NativeInvoiceDocument.objects.filter(billing_record=record)
        .select_related("delivery_attempt")
        .order_by("-covered_month")
    )
    rows = []
    for document in documents:
        rows.append(
            {
                "document": document,
                "download_url": reverse(
                    "admin_hub:native-download", args=[application.pk, document.pk]
                ),
                "delivery_url": reverse(
                    "admin_hub:native-delivery", args=[application.pk, document.pk]
                ),
                "attempt": getattr(document, "delivery_attempt", None),
                "correction_url": (
                    reverse(
                        "admin_hub:native-correction",
                        args=[application.pk, document.pk],
                    )
                    if can_correct
                    and native_corrections.is_test_document(document)
                    else ""
                ),
            }
        )
    return {
        "native_panel": True,
        "native_series_enabled": True,
        "native_series": series,
        "native_can_deliver": can_deliver,
        "native_can_recover": can_recover,
        "native_preview_url": reverse(
            "admin_hub:native-preview", args=[application.pk, record.pk]
        ),
        "native_months": pending_months(
            record, issued_months={row["document"].covered_month for row in rows}
        ),
        "native_documents": rows,
        # The full panel already lists every issued document, so the narrow
        # recovery card is not rendered a second time.
        "native_recovery_panel": False,
        "native_recovery_documents": [],
        "native_termination_url": (
            reverse(
                "admin_hub:native-termination-correction",
                args=[application.pk, record.pk],
            )
            if can_correct
            else ""
        ),
        **_correction_panel(request, application, record),
    }
