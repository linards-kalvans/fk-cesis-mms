"""Derived presentation for Hub invoice issuance, documents and delivery."""

from __future__ import annotations

from django.conf import settings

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

    Show only in-scope invoices with an existing delivery attempt.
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
        if native_delivery.delivery_allowed_for(document)
    ]
    return {"native_recovery_panel": bool(rows), "native_recovery_documents": rows}


def _correction_panel(request, application, record: BillingRecord | None) -> dict:
    """Discoverable correction/termination links for correction-only staff."""
    from django.urls import reverse

    from apps.billing.models import NativeInvoiceDocument

    if not (
        native_corrections.corrections_enabled()
        and native_corrections.user_can_correct(request.user)
    ):
        return {"native_correction_panel": False, "native_termination_url": ""}

    # The agreement's plan can still point at an earlier season after renewal.
    # Expose correction links for the same member without widening issuance.
    other_seasons = []
    if settings.LOCAL_BILLING_ENABLED and application.approved_member_id:
        others = BillingRecord.objects.filter(
            member_id=application.approved_member_id, status=BillingRecord.Status.CONFIRMED,
        ).exclude(pk=record.pk if record else None).select_related("plan").order_by("-season")
        for other in others:
            documents = list(other.native_invoices.filter(
                series__in=native_issuance.local_series_scope()
            ).only("pk", "series", "number", "covered_month", "upfront_months").order_by("-covered_month"))
            can_terminate = native_corrections.is_correction_record(other)
            if documents or can_terminate:
                other_seasons.append({
                    "record": other, "documents": documents, "can_terminate": can_terminate,
                })
    if record is None:
        return {"native_correction_panel": False, "correction_seasons": other_seasons}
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
        if native_corrections.is_correction_document(document)
    ]
    return {
        "native_correction_panel": True,
        "correction_seasons": other_seasons,
        "native_correction_documents": rows,
        "native_termination_url": (
            reverse(
                "admin_hub:native-termination-correction",
                args=[application.pk, record.pk],
            )
            if not settings.LOCAL_BILLING_ENABLED
            or native_corrections.is_correction_record(record)
            else ""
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
        attempt = getattr(document, "delivery_attempt", None)
        rows.append(
            {
                "document": document,
                "download_url": reverse(
                    "admin_hub:native-download", args=[application.pk, document.pk]
                ),
                "delivery_url": (
                    reverse("admin_hub:native-delivery", args=[application.pk, document.pk])
                    if native_delivery.delivery_allowed_for(document)
                    and (
                        can_deliver
                        or (can_recover and (attempt or not settings.LOCAL_BILLING_ENABLED))
                    )
                    else ""
                ),
                "attempt": attempt,
                "correction_url": (
                    reverse(
                        "admin_hub:native-correction",
                        args=[application.pk, document.pk],
                    )
                    if can_correct
                    and native_corrections.is_correction_document(document)
                    else ""
                ),
            }
        )
    months, ineligibility_reasons = _pending_month_details(record)
    return {
        "native_panel": True,
        "native_series_enabled": True,
        "native_series": series,
        "native_delivery_enabled": native_delivery.delivery_enabled(),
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
        **_correction_panel(request, application, record),
    }
