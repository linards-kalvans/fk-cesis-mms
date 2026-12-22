"""Derived presentation for the Hub's local TEST-only native invoicing block.

The block shows eligible months from the shared issuance decision, issued
documents from the evidence table, and delivery status from the attempt row.


Visibility is capability-gated: without the issuance capability, or without an
explicit TEST series, the block does not render at all, mirroring the direct
staff endpoints which 404 in the same situations.
"""

from __future__ import annotations

from apps.billing import native_batch, native_corrections, native_delivery, native_issuance
from apps.billing.models import BillingRecord


def _pending_month_details(
    record: BillingRecord,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    selections, exclusions = native_issuance.pending_installments(record)
    months = [
        (selection.month, native_issuance.format_money(selection.amount, record.plan.currency))
        for selection in selections
    ]
    return months, [(month, native_batch.reason_label(reason)) for month, reason in exclusions]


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
        if not native_issuance.series_allowed(document.series):
            continue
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
    months, ineligibility_reasons = _pending_month_details(record)
    return {
        "native_panel": True,
        "native_series_enabled": True,
        "native_series": series,
        "native_can_deliver": can_deliver,
        "native_can_recover": can_recover,
        "native_preview_url": reverse(
            "admin_hub:native-preview", args=[application.pk, record.pk]
        ),
        "native_months": months,
        "native_ineligibility_reasons": ineligibility_reasons,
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
