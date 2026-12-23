"""Admin Hub staff surface for local TEST payment reconciliation (W2 D5).

The page is a thin skin over :mod:`apps.billing.native_reconciliation`; all
financial validation, signed previews, shared locks, ledger writes and redacted
audit stay in the billing service. Active staff may read the page; receipt
entry, allocation and reversal each require their own distinct permission.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Q, Value
from django.db.models.functions import Concat
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.admin_hub.receipt_list import SORTS, list_context
from apps.billing import direct_allocation, payer_memory
from apps.billing import receipt_review
from apps.billing import statement_details
from apps.billing import receipt_classification
from apps.billing import native_statement_import as bank
from apps.billing import native_corrections
from apps.billing import native_reconciliation as reconciliation
from apps.billing.controls import SAFETY_LABELS, allocation_scope_conflict, staff_message
from apps.billing.staff_responses import hub_page, staff_error
from apps.billing.models import (
    BillingRecord,
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentAllocationReversal,
    NativePaymentReceipt,
    NativePayerLink,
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


def _receipt_has_hidden_active_allocation(receipt: NativePaymentReceipt) -> bool:
    """True when an active allocation points at an out-of-read-scope invoice.

    Reversed allocations never count: their funds were released, so a receipt
    with only reversed hidden allocations still renders useful visible detail.
    """
    active = (
        NativePaymentAllocation.objects.filter(receipt=receipt, reversal__isnull=True)
        .select_related("document__billing_record")
        .order_by("pk")
    )
    for allocation in active:
        document = allocation.document
        record: BillingRecord = document.billing_record
        if not reconciliation.document_eligible_for_receipt(document, record, receipt):
            return True
    return False


def _scope_not_found_response() -> HttpResponse:
    return _no_store(
        HttpResponse(
            reconciliation.GENERIC_NOT_FOUND_CODE,
            status=404,
            content_type="text/plain",
        )
    )


_ALLOCATION_INTENTS = {
    "preview_allocate",
    "confirm_allocate",
    "allocate",
    "quick_allocate",
}
_REVERSAL_INTENTS = {"preview_reverse", "confirm_reverse"}


def _post_scope_refused(request, intent: str) -> HttpResponse | None:
    """One generic refusal for missing/hidden POST targets.

    Permission and the open gate keep their existing detailed responses: this
    helper only runs after both when the actor may perform the intent. It
    resolves the receipt, every allocation document target and the reversal
    allocation before the service reaches any amount, token, prior-reversal or
    other record-specific error.
    """
    if not reconciliation.reconciliation_boundary_open():
        return None
    if intent in _ALLOCATION_INTENTS:
        if not reconciliation.user_can_allocate(request.user):
            return None
    elif intent in _REVERSAL_INTENTS:
        if not reconciliation.user_can_reverse(request.user):
            return None
    else:
        return None

    try:
        receipt_pk = reconciliation.parse_primary_key(
            request.POST.get("receipt", ""), code="receipt_invalid"
        )
    except reconciliation.ReconciliationRejected:
        # Malformed ids keep their controlled detailed 400 from the service.
        return None
    sources = reconciliation.configured_sources()
    receipt = NativePaymentReceipt.objects.filter(
        pk=receipt_pk, source__in=sorted(sources)
    ).first()
    if receipt is None:
        return _scope_not_found_response()

    if intent in _ALLOCATION_INTENTS:
        raw_documents = request.POST.getlist("document")
        document_ids: list[int] = []
        for raw_document in raw_documents:
            try:
                document_ids.append(
                    reconciliation.parse_primary_key(
                        raw_document, code="selection_invalid"
                    )
                )
            except reconciliation.ReconciliationRejected:
                return None
        if document_ids:
            unique_ids = sorted(set(document_ids))
            documents = list(
                NativeInvoiceDocument.objects.select_related("billing_record")
                .filter(pk__in=unique_ids)
                .order_by("pk")
            )
            if len(documents) != len(unique_ids):
                return _scope_not_found_response()
            for document in documents:
                record: BillingRecord = document.billing_record
                if not reconciliation.document_eligible_for_receipt(
                    document, record, receipt
                ):
                    return _scope_not_found_response()
    else:
        try:
            allocation_pk = reconciliation.parse_primary_key(
                request.POST.get("allocation", ""), code="allocation_invalid"
            )
        except reconciliation.ReconciliationRejected:
            return None
        allocation = (
            NativePaymentAllocation.objects.select_related("document__billing_record")
            .filter(pk=allocation_pk)
            .first()
        )
        if allocation is None or allocation.receipt_id != receipt.pk:
            return _scope_not_found_response()
        document = allocation.document
        record = document.billing_record
        if not reconciliation.document_eligible_for_receipt(document, record, receipt):
            return _scope_not_found_response()

    if _receipt_has_hidden_active_allocation(receipt):
        return _scope_not_found_response()
    return None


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
        outstanding: Decimal | None
        reserved: Decimal
        try:
            outstanding, reserved = native_corrections.presented_balance(document)
        except Exception:
            outstanding, reserved = None, Decimal("0.00")
        reserved_text = _money_text(reserved) if reserved else ""
        item = planned.get(document.pk)
        if item is not None:
            rows.append(
                {
                    "document": document,
                    "eligible": True,
                    "selected": True,
                    "outstanding_text": _money_text(item.outstanding_after + reserved),
                    "reserved_text": reserved_text,
                    "allocated_text": item.amount_text,
                }
            )
        else:
            capacity = outstanding - reserved if outstanding is not None else None
            rows.append(
                {
                    "document": document,
                    "eligible": capacity is not None and capacity > 0,
                    "selected": False,
                    "outstanding_text": _money_text(outstanding) if outstanding is not None else "",
                    "capacity_text": _money_text(capacity) if capacity is not None else "",
                    "reserved_text": reserved_text,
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
    manual_sources = (
        reconciliation.manual_receipt_sources()
        if gate_open and reconciliation.user_can_record(request.user)
        else {}
    )
    value_date_pending = receipt is not None and reconciliation.receipt_value_date_pending(receipt)
    can_allocate = (
        gate_open and reconciliation.user_can_allocate(request.user) and not value_date_pending
    )
    can_reverse = gate_open and reconciliation.user_can_reverse(request.user)

    raw_rows, visible_ids = _invoice_rows(receipt, preview=preview_allocate)
    allocation_rows = []
    reversals = []
    active_allocations = []
    if receipt is not None and visible_ids:
        allocations = list(
            NativePaymentAllocation.objects.select_related("document", "actor")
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
            allocation_rows.append({"allocation": allocation, "reversal": reversal})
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
        can_allocate = False
        rows = [row for row in rows if row["selected"]]
        planned_hidden = [
            (item.document.pk, item.amount_text) for item in preview_allocate.planned
        ]

    if receipt is not None:
        statement_details.attach(request.user, [receipt])
    insight = receipt_review.inspect_receipt(request.user, receipt) if receipt else None
    classification = receipt_classification.describe(receipt) if receipt else None
    if classification and insight and classification.get("kind") != "other":
        suggested = insight.get("classification", {})
        if (
            suggested["kind"] == "invoice"
            or suggested.get("conflict")
            or insight.get("changed_from")
        ):
            classification = {**classification, "document": None, **suggested}
    if classification and classification["kind"] == "other":
        can_allocate = False
        rows = []
    if classification and can_allocate and preview_allocate is None:
        suggested = set(classification.get("members", []))
        for row in rows:
            row["suggested"] = row["eligible"] and (
                row["document"].pk == classification["document"]
                if classification["document"]
                else row["document"].billing_record.member_id in suggested
            )
        rows.sort(key=lambda row: not row.get("suggested", False))
        classification["has_candidates"] = any(row["suggested"] for row in rows)
    listing = list_context(request, sources) if receipt is None else {}
    receipts = listing.get("receipts", [])
    allocation_token = ""
    if can_allocate and receipt and not preview_reverse:
        allocation_token = direct_allocation.manual_token(
            request.user, receipt, rows, remainder_text
        )
    if can_allocate:
        for item in receipts:
            direct_allocation.prepare_quick(request.user, item)
    can_remember = (
        can_allocate
        and bank.statement_boundary_open()
        and bank.user_can_import(request.user)
        and (receipt is None or bool(getattr(receipt, "payer_digest", None)))
    )
    payer_links = (
        NativePayerLink.objects.filter(
            source__in=set(sources) & set(bank.configured_accounts()),
            revoked_at__isnull=True,
        )
        .select_related("member", "receipt")
        .order_by("-created_at")
        if can_remember and receipt is None
        else []
    )
    for link in payer_links:
        link.revoke_token = payer_memory.revoke_token(request.user, link)
    return {
        **listing,
        "allocation_token": allocation_token,
        "value_date_pending": value_date_pending,
        "insight": insight,
        "payer_links": payer_links,
        "can_remember": can_remember,
        "can_review": receipt_review.allowed(request.user),
        "classification": classification,
        "imported": receipt is not None
        and (
            receipt.classifications.filter(action="import").exists()
            or hasattr(receipt, "nativestatemententry")
        ),
        "hub_section": "reconciliation",
        "receipts": receipts,
        "receipt": receipt,
        "remainder_text": remainder_text,
        "sources": manual_sources,
        "gate_open": gate_open,
        "can_record": bool(manual_sources),
        "can_classify": gate_open and reconciliation.user_can_record(request.user),
        "has_other": any(r.classification["kind"] == "other" for r in receipts),
        "has_editable": any(
            r.classification["can_change"] and r.classification["kind"] != "other"
            for r in receipts
        ),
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

    if allocation_scope_conflict():
        return staff_error(request, "allocation_scope_conflict", 409, "reconciliation")
    if request.method == "GET":
        if not reconciliation.reconciliation_boundary_open():
            return _no_store(HttpResponse(status=404))
        sources = reconciliation.configured_sources()
        receipt = None
        receipt_raw = (request.GET.get("receipt") or "").strip()
        if receipt_raw:
            try:
                receipt_pk = reconciliation.parse_primary_key(
                    receipt_raw, code="receipt_invalid"
                )
            except reconciliation.ReconciliationRejected as exc:
                return staff_error(request, exc.code, exc.status, "reconciliation")
            receipt = NativePaymentReceipt.objects.filter(
                pk=receipt_pk, source__in=sorted(sources)
            ).first()
            if receipt is None:
                return _no_store(HttpResponse(status=404))
            if _receipt_has_hidden_active_allocation(receipt):
                return _scope_not_found_response()
        context = _receipt_context(request, receipt=receipt)
        return _no_store(
            render(request, "admin_hub/native_reconciliation.html", context)
        )

    intent = (request.POST.get("intent") or "").strip().lower()
    if intent in {"allocate", "quick_allocate"}:
        if not _gate_open() or not reconciliation.user_can_allocate(request.user):
            return _scope_not_found_response()
        refused = _post_scope_refused(request, intent)
        if refused is not None:
            return refused
        try:
            if request.POST.getlist("remember") not in ([], ["1"]):
                return _no_store(HttpResponse(status=400))
            receipt = direct_allocation.allocate(
                actor=request.user,
                receipt_id=request.POST.get("receipt"),
                documents=request.POST.getlist("document"),
                amounts=request.POST.getlist("amount"),
                token=request.POST.get("allocation_token"),
                quick=intent == "quick_allocate",
                remember="remember" in request.POST,
                request=request,
            )
        except (reconciliation.ReconciliationRejected, payer_memory.Rejected) as exc:
            if isinstance(exc, reconciliation.ReconciliationRejected) and exc.code in SAFETY_LABELS:
                return staff_error(request, exc.code, exc.status, "reconciliation")
            return staff_error(request, "Sadalījums nav saglabāts. Atjaunojiet lapu un pārbaudiet atlikumus un maksātāju.", 409, "reconciliation")
        except Exception:
            return staff_error(request, "Sadalījumu neizdevās saglabāt.", 503, "reconciliation")
        return _no_store(HttpResponseRedirect(_receipt_url(receipt)))
    if intent == "payer_revoke":
        try:
            payer_memory.revoke(
                request.user,
                reconciliation.parse_primary_key(request.POST.get("link")),
                token=request.POST.get("token", ""),
            )
        except (reconciliation.ReconciliationRejected, payer_memory.Rejected) as exc:
            if isinstance(exc, reconciliation.ReconciliationRejected) and exc.code in SAFETY_LABELS:
                return staff_error(request, exc.code, exc.status, "reconciliation")
            return staff_error(request, "Darbību neizdevās saglabāt.", 409, "reconciliation")
        except Exception:
            # Do not expose private evidence or ORM parameters in DEBUG.
            return staff_error(request, "Darbību neizdevās saglabāt.", 503, "reconciliation")
        return _no_store(
            HttpResponseRedirect(reverse("admin_hub:native-reconciliation"))
        )
    if intent in {"review_refresh", "review_decide"}:
        try:
            if intent == "review_refresh":
                receipt_review.refresh(request.user)
            else:
                receipt_review.decide(
                    request.user,
                    request.POST.get("receipt", ""),
                    request.POST.get("token", ""),
                    request.POST.get("action", ""),
                    request.POST.get("reason", ""),
                )
        except reconciliation.ReconciliationRejected as exc:
            return staff_error(request, exc.code, exc.status, "reconciliation")
        except receipt_review.Rejected:
            return staff_error(request, "Lēmumu neizdevās saglabāt. Atjaunojiet lapu.", 409, "reconciliation")
        except Exception:
            return staff_error(request, "Izvērtējums nav pieejams.", 503, "reconciliation")
        return _no_store(
            HttpResponseRedirect(
                reverse("admin_hub:native-reconciliation") + "?tab=review"
            )
        )
    if intent == "filter_receipts":
        if not _gate_open():
            return _scope_not_found_response()
        context = _receipt_context(request, receipt=None)
        return _no_store(render(request, "admin_hub/_receipt_results.html", context))
    if intent == "classify":
        if not _gate_open() or not reconciliation.user_can_record(request.user):
            return _scope_not_found_response()
        try:
            selections = {}
            for value in request.POST.getlist("selection"):
                receipt_id, version = value.split(":", 1)
                key = int(receipt_id)
                if not 0 < key < 2**63 or key in selections:
                    raise ValueError
                selections[key] = int(version)
            if not selections or len(selections) > 100:
                raise ValueError("invalid selection")
            receipt_classification.change(
                request.user, selections, request.POST.get("action", "")
            )
        except reconciliation.ReconciliationRejected as exc:
            return staff_error(request, exc.code, exc.status, "reconciliation")
        except (ValueError, receipt_classification.Rejected):
            return staff_error(request, "Lēmumu neizdevās saglabāt. Atjaunojiet lapu.", 409, "reconciliation")
        tab = request.POST.get("tab", "all")
        if tab not in ("open", "other", "invoice", "unknown", "all"):
            tab = "all"
        return_filters = {"tab": tab}
        for field in ("start", "end", "page"):
            value = request.POST.get("return_" + field, "")
            if value and len(value) <= 10 and all(c in "0123456789-" for c in value):
                return_filters[field] = value
        if request.POST.get("return_sort") in SORTS:
            return_filters["sort"] = request.POST["return_sort"]
        return _no_store(
            HttpResponseRedirect(
                reverse("admin_hub:native-reconciliation")
                + "?"
                + urlencode(return_filters)
            )
        )
    if intent == "search_invoices":
        if not _gate_open() or not reconciliation.user_can_allocate(request.user):
            return _scope_not_found_response()
        try:
            receipt_pk = reconciliation.parse_primary_key(
                request.POST.get("receipt", ""), code="receipt_invalid"
            )
        except reconciliation.ReconciliationRejected:
            return _scope_not_found_response()
        receipt = NativePaymentReceipt.objects.filter(
            pk=receipt_pk, source__in=sorted(reconciliation.configured_sources())
        ).first()
        if receipt is None or _receipt_has_hidden_active_allocation(receipt):
            return _scope_not_found_response()
        query = (request.POST.get("query") or "").strip()
        if len(query) < 2 or len(query) > 100:
            return _no_store(JsonResponse({"matches": {}}))
        name_match = Q(billing_record__member__full_name__icontains=query) | Q(
            guardian_full_name__icontains=query
        )
        series, separator, number = query.rpartition("-")
        if separator and number.isascii() and number.isdigit() and len(number) <= 10:
            name_match |= Q(series__iexact=series, number=int(number))
        candidates = (
            NativeInvoiceDocument.objects.select_related(
                "billing_record__member", "billing_record__plan"
            )
            .annotate(
                guardian_full_name=Concat(
                    "billing_record__member__guardian__first_name",
                    Value(" "),
                    "billing_record__member__guardian__family_name",
                )
            )
            .filter(name_match)
            .order_by("pk")
        )
        matches = {}
        for document in candidates.iterator(chunk_size=200):
            if (
                reconciliation.document_eligible_for_receipt(
                    document, document.billing_record, receipt
                )
                and native_corrections.outstanding(document) > 0
            ):
                matches[document.pk] = document.billing_record.member.full_name
                if len(matches) == 25:
                    break
        return _no_store(JsonResponse({"matches": matches}))
    if intent in {
        "preview_allocate",
        "confirm_allocate",
        "preview_reverse",
        "confirm_reverse",
    }:
        refused = _post_scope_refused(request, intent)
        if refused is not None:
            return refused
    try:
        if intent == "record":
            receipt = reconciliation.record_receipt(
                actor=request.user,
                source=request.POST.get("source", ""),
                distinct_from_bank=request.POST.get("distinct_from_bank") == "yes",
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
            if _receipt_has_hidden_active_allocation(preview.receipt):
                return _scope_not_found_response()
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
                try:
                    receipt_pk = reconciliation.parse_primary_key(
                        request.POST.get("receipt", ""), code="receipt_invalid"
                    )
                except reconciliation.ReconciliationRejected as exc:
                    return staff_error(request, exc.code, exc.status, "reconciliation")
                receipt = NativePaymentReceipt.objects.filter(pk=receipt_pk).first()
                if receipt is None:
                    return _no_store(HttpResponse(status=404))
            else:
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
            if _receipt_has_hidden_active_allocation(reverse_preview.receipt):
                return _scope_not_found_response()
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
        if intent == "record" and exc.code == "bank_overlap" and hub_page(request):
            # The service has validated these fields. Never replay the override
            # checkbox, raw POST data, or any other confirmation inputs.
            context = _receipt_context(request, receipt=None)
            context["record_error"] = staff_message(exc.code)
            context["record_values"] = {
                name: request.POST[name] for name in ("source", "reference", "amount", "value_date")
            }
            return _no_store(render(
                request, "admin_hub/native_reconciliation.html", context, status=exc.status
            ))
        return staff_error(request, exc.code, exc.status, "reconciliation")
    return _no_store(HttpResponse("intent", status=400, content_type="text/plain"))
