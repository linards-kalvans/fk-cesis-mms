"""Admin Hub staff surface for local TEST payment reconciliation (W2 D5).

The page is a thin skin over :mod:`apps.billing.native_reconciliation`; all
financial validation, signed previews, shared locks, ledger writes and redacted
audit stay in the billing service. Active staff may read the page; receipt
entry, allocation and reversal each require their own distinct permission.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.billing import native_corrections
from apps.billing import native_reconciliation as reconciliation
from apps.billing.models import (
    BillingRecord,
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentAllocationReversal,
    NativePaymentReceipt,
)


def _money_text(value: Any) -> str:
    try:
        amount = Decimal(value)
    except Exception:
        amount = Decimal("0.00")
    return f"{amount.quantize(Decimal('0.01')):.2f}"


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


def _receipt_url(receipt: NativePaymentReceipt) -> str:
    return f"{reverse('admin_hub:native-reconciliation')}?receipt={receipt.pk}"


def _gate_open() -> bool:
    return reconciliation.reconciliation_boundary_open()


def _outstanding_text(document: NativeInvoiceDocument) -> str:
    try:
        return _money_text(native_corrections.outstanding(document))
    except Exception:
        return ""


def _visible_documents(
    receipt: NativePaymentReceipt | None,
) -> list[tuple[NativeInvoiceDocument, BillingRecord]]:
    """Documents in the current TEST/config scope, before any balance read."""
    if receipt is None:
        return []
    visible: list[tuple[NativeInvoiceDocument, BillingRecord]] = []
    documents = list(
        NativeInvoiceDocument.objects.select_related(
            "billing_record", "billing_record__plan"
        ).order_by("pk")
    )
    for document in documents:
        record: BillingRecord = document.billing_record
        if reconciliation.document_eligible_for_receipt(document, record, receipt):
            visible.append((document, record))
    return visible


def _invoice_rows(
    receipt: NativePaymentReceipt | None,
    *,
    preview: reconciliation.AllocationPreview | None = None,
) -> tuple[list[dict[str, Any]], set[int]]:
    planned = {}
    if preview is not None:
        planned = {item.document.pk: item for item in preview.planned}
    rows: list[dict[str, Any]] = []
    visible = _visible_documents(receipt)
    visible_ids = {document.pk for document, _record in visible}
    for document, _record in visible:
        item = planned.get(document.pk)
        if item is not None:
            rows.append(
                {
                    "document": document,
                    "eligible": True,
                    "selected": True,
                    "outstanding_text": item.outstanding_after_text,
                    "allocated_text": item.amount_text,
                }
            )
        else:
            rows.append(
                {
                    "document": document,
                    "eligible": True,
                    "selected": False,
                    "outstanding_text": _outstanding_text(document),
                    "allocated_text": "",
                }
            )
    return rows, visible_ids


def _receipt_context(
    request,
    *,
    receipt: NativePaymentReceipt | None,
    preview_allocate: reconciliation.AllocationPreview | None = None,
    preview_reverse: reconciliation.ReversalPreview | None = None,
) -> dict[str, Any]:
    gate_open = _gate_open()
    sources = reconciliation.configured_sources()
    can_record = gate_open and reconciliation.user_can_record(request.user)
    can_allocate = gate_open and reconciliation.user_can_allocate(request.user)
    can_reverse = gate_open and reconciliation.user_can_reverse(request.user)

    raw_rows, visible_ids = _invoice_rows(receipt, preview=preview_allocate)
    allocation_rows = []
    reversals = []
    active_allocations = []
    if receipt is not None and visible_ids:
        allocations = list(
            NativePaymentAllocation.objects.select_related(
                "document", "actor"
            )
            .filter(receipt=receipt, document_id__in=visible_ids)
            .order_by("pk")
        )
        reversals = list(
            NativePaymentAllocationReversal.objects.select_related(
                "allocation__document", "actor"
            )
            .filter(
                allocation__receipt=receipt,
                allocation__document_id__in=visible_ids,
            )
            .order_by("pk")
        )
        reversal_by_allocation = {
            reversal.allocation_id: reversal for reversal in reversals
        }
        for allocation in allocations:
            reversal = reversal_by_allocation.get(allocation.pk)
            allocation_rows.append(
                {"allocation": allocation, "reversal": reversal}
            )
            if reversal is None:
                active_allocations.append(allocation)

    if preview_allocate is not None:
        remainder_text = preview_allocate.receipt_remaining_after_text
    elif receipt is not None:
        remainder_text = _money_text(reconciliation.receipt_remaining(receipt))
    else:
        remainder_text = ""

    rows = raw_rows
    planned_hidden = []
    if preview_allocate is not None:
        planned_hidden = [
            (item.document.pk, item.amount_text) for item in preview_allocate.planned
        ]

    return {
        "hub_section": "invoices",
        "receipts": list(
            NativePaymentReceipt.objects.filter(
                source__in=sorted(sources)
            ).order_by("-pk")
        ),
        "receipt": receipt,
        "remainder_text": remainder_text,
        "sources": sources,
        "gate_open": gate_open,
        "can_record": can_record,
        "can_allocate": can_allocate,
        "can_reverse": can_reverse,
        "invoice_rows": rows,
        "allocation_rows": allocation_rows,
        "reversals": reversals,
        "active_allocations": active_allocations,
        "preview_allocate": preview_allocate,
        "preview_reverse": preview_reverse,
        "planned_hidden": planned_hidden,
        "endpoint": reverse("admin_hub:native-reconciliation"),
    }


@staff_member_required
@require_http_methods(["GET", "POST"])
def native_reconciliation(request) -> HttpResponse:
    if not reconciliation.user_can_read(request.user):
        return _no_store(HttpResponse(status=404))

    if request.method == "GET":
        if not reconciliation.reconciliation_boundary_open():
            return _no_store(HttpResponse(status=404))
        sources = reconciliation.configured_sources()
        receipt = None
        receipt_raw = (request.GET.get("receipt") or "").strip()
        if receipt_raw:
            if not receipt_raw.isdigit():
                return _no_store(HttpResponse(status=404))
            receipt = NativePaymentReceipt.objects.filter(
                pk=int(receipt_raw), source__in=sorted(sources)
            ).first()
            if receipt is None:
                return _no_store(HttpResponse(status=404))
        context = _receipt_context(request, receipt=receipt)
        return _no_store(
            render(request, "admin_hub/native_reconciliation.html", context)
        )

    intent = (request.POST.get("intent") or "").strip().lower()
    try:
        if intent == "record":
            receipt = reconciliation.record_receipt(
                actor=request.user,
                source=request.POST.get("source", ""),
                reference=request.POST.get("reference", ""),
                amount=request.POST.get("amount", ""),
                currency=request.POST.get("currency", ""),
                value_date=request.POST.get("value_date", ""),
                request=request,
            )
            return _no_store(HttpResponseRedirect(_receipt_url(receipt)))
        if intent == "preview_allocate":
            preview = reconciliation.preview_allocation(
                actor=request.user,
                receipt_id=request.POST.get("receipt", ""),
                documents=request.POST.getlist("document"),
                amounts=request.POST.getlist("amount"),
                request=request,
            )
            context = _receipt_context(
                request, receipt=preview.receipt, preview_allocate=preview
            )
            return _no_store(
                render(request, "admin_hub/native_reconciliation.html", context)
            )
        if intent == "confirm_allocate":
            created = reconciliation.confirm_allocation(
                actor=request.user,
                token=request.POST.get("preview_token", ""),
                receipt_id=request.POST.get("receipt", ""),
                documents=request.POST.getlist("document"),
                amounts=request.POST.getlist("amount"),
                operation_id=request.POST.get("operation_id", ""),
                request=request,
            )
            receipt_id = created[0].receipt_id if created else None
            if receipt_id is None:
                receipt_id = int(request.POST.get("receipt", "0") or 0)
            receipt = get_object_or_404(NativePaymentReceipt, pk=receipt_id)
            return _no_store(HttpResponseRedirect(_receipt_url(receipt)))
        if intent == "preview_reverse":
            reverse_preview = reconciliation.preview_reversal(
                actor=request.user,
                receipt_id=request.POST.get("receipt", ""),
                allocation_id=request.POST.get("allocation", ""),
                reason=request.POST.get("reason", ""),
                request=request,
            )
            context = _receipt_context(
                request,
                receipt=reverse_preview.receipt,
                preview_reverse=reverse_preview,
            )
            return _no_store(
                render(request, "admin_hub/native_reconciliation.html", context)
            )
        if intent == "confirm_reverse":
            reversal = reconciliation.confirm_reversal(
                actor=request.user,
                token=request.POST.get("preview_token", ""),
                receipt_id=request.POST.get("receipt", ""),
                allocation_id=request.POST.get("allocation", ""),
                reason=request.POST.get("reason", ""),
                operation_id=request.POST.get("operation_id", ""),
                request=request,
            )
            receipt = get_object_or_404(
                NativePaymentReceipt, pk=reversal.allocation.receipt_id
            )
            return _no_store(HttpResponseRedirect(_receipt_url(receipt)))
    except reconciliation.ReconciliationRejected as exc:
        return _no_store(
            HttpResponse(exc.code, status=exc.status, content_type="text/plain")
        )
    return _no_store(HttpResponse("intent", status=400, content_type="text/plain"))
