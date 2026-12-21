"""Admin Hub surface for the local, TEST-only native invoice workflow.

The Hub is a skin, not a second billing implementation. Eligibility, the signed
preview token, the single writer, the immutable evidence row, the synthetic sink
and the redacted audit all stay in :mod:`apps.billing`. This module adds only
what is Hub-specific:

* **Application scope.** A record or document is addressable here only when it
  is the application's own current billing record, derived by the same
  :func:`apps.admin_hub.pipeline.load_pipeline_objects` call the billing page
  uses. A borrowed id from another application — or another season's record —
  is a 404, so Hub URLs cannot widen access.
* **Hub presentation and return routes.** The shared ``*_response`` helpers in
  :mod:`apps.billing.native_views` render the same persisted state into the Hub
  layout, with every link and redirect pointing back into ``/hub/``.

Capabilities are the existing ones: issuance/download needs
``billing.issue_native_invoice`` and synthetic delivery needs the distinct
``billing.deliver_native_invoice``. Nothing here calls a provider, mail, the
queue or a payment service.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

from django.contrib.admin.views.decorators import staff_member_required
from django.core import signing
from django.db.models import Min
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.admin_hub.pipeline import (
    PipelineObjects,
    build_pipeline,
    load_pipeline_objects,
    pipeline_progress,
)
from apps.billing import native_batch
from apps.billing import native_corrections
from apps.billing import native_delivery as delivery_service
from apps.billing import native_issuance, native_views
from apps.billing.controls import staff_message
from apps.billing.models import (
    BillingInvoice,
    BillingRecord,
    NativeInvoiceCorrection,
    NativeInvoiceDocument,
)
from apps.registrations.models import RegistrationApplication


def _scope(application_pk: int) -> tuple[RegistrationApplication, PipelineObjects]:
    application = get_object_or_404(RegistrationApplication, pk=application_pk)
    return application, load_pipeline_objects(application)


def _hub_context(
    application: RegistrationApplication, objects: PipelineObjects
) -> dict:
    """The normal Hub chrome plus the derived step rail."""
    steps = build_pipeline(objects)
    done, total = pipeline_progress(steps)
    return {
        "application": application,
        "member": objects.member,
        "hub_section": "queue",
        "steps": steps,
        "steps_done": done,
        "steps_total": total,
        "billing_url": reverse("admin_hub:billing", args=[application.pk]),
    }


def _scoped_record(
    application: RegistrationApplication, objects: PipelineObjects, record_pk: int
) -> BillingRecord:
    record = objects.billing_record
    if record is None or record.pk != int(record_pk):
        raise Http404("native invoice record")
    return record


def _scoped_document(
    application: RegistrationApplication, objects: PipelineObjects, document_pk: int
) -> NativeInvoiceDocument:
    record = objects.billing_record
    if record is None:
        raise Http404("native invoice")
    document = (
        NativeInvoiceDocument.objects.select_related(
            "billing_record__member__guardian__parent_account",
            "billing_record__plan",
        )
        .filter(pk=document_pk, billing_record=record)
        .first()
    )
    if document is None:
        raise Http404("native invoice")
    return cast(NativeInvoiceDocument, document)


def _require_issue(request) -> None:
    """The issuance capability, checked before any object id is resolved."""
    if not native_issuance.user_can_issue(request.user):
        raise Http404("native invoice issuance")


def _require_original_read(request, document=None) -> None:
    """Issuer access is independent; correction-only needs gate + TEST doc."""
    if native_issuance.user_can_issue(request.user):
        return
    if not native_corrections.user_can_correct(request.user):
        raise Http404("native invoice original")
    if document is None:
        raise Http404("native invoice original")
    if not (
        native_corrections.corrections_enabled()
        and native_corrections.is_test_document(document)
    ):
        raise Http404("native invoice original")


def _require_correction(request) -> None:
    """Correction preview/confirm is gated and needs its own capability."""
    if not native_corrections.corrections_enabled():
        raise Http404("native invoice corrections are disabled")
    if not native_corrections.user_can_correct(request.user):
        raise Http404("native invoice corrections")


def _hub_download_url(
    application_pk: int,
) -> Callable[[NativeInvoiceDocument], str]:
    def resolve(document: NativeInvoiceDocument) -> str:
        return str(
            reverse("admin_hub:native-download", args=[application_pk, document.pk])
        )

    return resolve


@staff_member_required
@require_GET
def native_preview(request, application_pk: int, record_pk: int) -> HttpResponse:
    """One installment preview, rendered inside the Hub by the shared helper."""
    _require_issue(request)
    application, objects = _scope(application_pk)
    record = _scoped_record(application, objects, record_pk)
    return native_views.preview_response(
        request,
        record,
        template_name="admin_hub/native_preview.html",
        confirm_url=reverse(
            "admin_hub:native-confirm", args=[application.pk, record.pk]
        ),
        download_url_for=_hub_download_url(application.pk),
        extra_context=_hub_context(application, objects),
    )


@staff_member_required
@require_POST
def native_confirm(request, application_pk: int, record_pk: int) -> HttpResponse:
    """Confirm the previewed installment once; the writer is the billing service."""
    _require_issue(request)
    application, objects = _scope(application_pk)
    record = _scoped_record(application, objects, record_pk)
    return native_views.confirm_response(
        request,
        record.pk,
        download_url_for=_hub_download_url(application.pk),
    )


@staff_member_required
@require_GET
def native_download(request, application_pk: int, document_pk: int) -> HttpResponse:
    """Audited, no-store staff download scoped to this application."""
    if not (
        native_issuance.user_can_issue(request.user)
        or native_corrections.user_can_correct(request.user)
    ):
        raise Http404("native invoice original")
    application, objects = _scope(application_pk)
    document = _scoped_document(application, objects, document_pk)
    _require_original_read(request, document)
    return native_views.download_response(request, document)


@staff_member_required
def native_delivery(request, application_pk: int, document_pk: int) -> HttpResponse:
    """The synthetic test delivery, scoped to this application and gated."""
    if not delivery_service.delivery_enabled():
        raise Http404("native invoice test delivery is disabled")
    if not delivery_service.user_can_use_delivery_surface(request.user):
        raise Http404("native invoice test delivery")
    if not delivery_service.user_can_deliver(request.user):
        # A recovery-only caller gets the same fixed plain 404 for a missing
        # or out-of-scope document (and for a missing application) as for the
        # other out-of-scope history requests.
        try:
            application, objects = _scope(application_pk)
            document = _scoped_document(application, objects, document_pk)
        except Http404:
            return native_views.recovery_scope_not_found()
    else:
        application, objects = _scope(application_pk)
        document = _scoped_document(application, objects, document_pk)
    return native_views.delivery_response(
        request,
        document,
        template_name="admin_hub/native_delivery.html",
        download_url=reverse(
            "admin_hub:native-download", args=[application.pk, document.pk]
        ),
        record_url=reverse("admin_hub:billing", args=[application.pk]),
        # The post-delivery return is the same Hub route, resolved on the
        # server; the POST body never chooses a destination.
        redirect_url=str(
            reverse(
                "admin_hub:native-delivery", args=[application.pk, document.pk]
            )
        ),
        extra_context=_hub_context(application, objects),
    )


# ---------------------------------------------------------------------------
# W2 D2 — staff-confirmed batch issuance (explicit period and rows)
# ---------------------------------------------------------------------------


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


def _selection_rows() -> list[dict]:
    """Every billing record with whether a batch may select it.

    The month is chosen in the same form, so per-month eligibility (already
    issued, month outside the schedule, month still in the future) belongs to
    the preview, where it is explained row by row. Selectability here is only
    the month-independent capability the single writer requires: a confirmed
    installments record. A draft row stays visible but cannot be selected, and a
    fully issued record simply previews as "already issued" and writes nothing.

    This is only called when the selection form itself is rendered: an explicit
    preview must not load every billing record in the club.
    """
    records = (
        BillingRecord.objects.select_related("member", "member__guardian", "plan")
        .order_by("member__full_name", "pk")
    )
    return [
        {
            "record": record,
            "selectable": (
                record.status == BillingRecord.Status.CONFIRMED
                and record.payment_mode == BillingRecord.PaymentMode.INSTALLMENTS
            ),
        }
        for record in records
    ]


def _batch_context(*, series: str, month: str = "") -> dict:
    return {
        "hub_section": "invoices",
        "series": series,
        "selection_url": reverse("admin_hub:native-batch-preview"),
        "invoices_url": reverse("admin_hub:invoices"),
        # A rejected submission keeps the staff member's month; otherwise the
        # control defaults to the current Riga month.
        "default_month": month or timezone.localdate().strftime("%Y-%m"),
        "batch_error": "",
        "preview": None,
    }


def _batch_months(rows: list[dict]) -> list[tuple[str, str]]:
    """Include older schedules and issued PDFs through the next Riga month."""
    today = timezone.localdate()
    first_year = today.year
    for row in rows:
        record = row["record"]
        start = record.first_billing_month or record.plan.season
        if start[:4].isascii() and start[:4].isdigit() and len(start) >= 4:
            first_year = min(first_year, int(start[:4]) or first_year)
    dates = BillingInvoice.objects.aggregate(
        covered=Min("covered_month"), due=Min("due_date")
    )
    for date in dates.values():
        if date:
            first_year = min(first_year, date.year)
    names = (
        "Janvāris", "Februāris", "Marts", "Aprīlis", "Maijs", "Jūnijs",
        "Jūlijs", "Augusts", "Septembris", "Oktobris", "Novembris", "Decembris",
    )
    months = {
        f"{year:04d}-{month:02d}"
        for year in range(first_year, today.year + 1)
        for month in range(1, 13)
        if (year, month) <= (today.year, today.month)
    }
    months.add(native_issuance._next_month_start(today).strftime("%Y-%m"))
    months.update(NativeInvoiceDocument.objects.order_by().values_list("covered_month", flat=True).distinct())
    return [
        (value, f"{names[int(value[5:]) - 1]} {value[:4]}")
        for value in sorted(months, reverse=True)
        if native_issuance.MONTH_PATTERN.fullmatch(value)
    ]


def _selection_context(*, series: str, month: str = "", error: str = "") -> dict:
    context = _batch_context(series=series, month=month)
    context["selection_rows"] = _selection_rows()
    context["month_options"] = _batch_months(context["selection_rows"])
    # Bound packed submissions by the displayed list, even if a record
    # disappears before preview. Eligibility is checked separately.
    context["selection_limit"] = signing.dumps(
        len(context["selection_rows"]), salt="hub.batch.selection-size"
    )
    context["batch_error"] = error
    return context


def _selection_form(
    request, *, series: str, month: str = "", error: str = "", status: int = 200
) -> HttpResponse:
    return _no_store(
        render(
            request,
            "admin_hub/native_batch_preview.html",
            _selection_context(series=series, month=month, error=error),
            status=status,
        )
    )


@staff_member_required
@require_http_methods(["GET", "POST"])
def native_batch_preview(request) -> HttpResponse:
    """Selection form, or a read-only preview of the selected rows.

    The unparameterized request only presents the form. A parameterized request
    resolves only the selected records, through the single writer's own evidence
    lookup, eligibility and state builder, and signs the selection; it never
    writes a document, an audit event or a billing-record change.
    """
    _require_issue(request)
    series = native_views.required_series()
    data = request.POST if request.method == "POST" else request.GET
    month_raw = (data.get("month") or "").strip()
    try:
        values = data.getlist("records")
        if request.method == "POST" and "selection" in data:
            # Browser submissions pack the checked IDs into one field. Keep
            # plain checkbox submissions working when JavaScript is disabled.
            packed = data["selection"]
            if values or len(data.getlist("selection")) != 1:
                raise native_batch.InvalidSelection("record_id")
            try:
                limit = signing.loads(data.get("selection_limit", ""), salt="hub.batch.selection-size")
            except signing.BadSignature as exc:
                raise native_batch.InvalidSelection("record_id") from exc
            if packed.count(",") >= limit:
                raise native_batch.InvalidSelection("record_id")
            values = packed.split(",")
        record_ids = native_batch.parse_record_ids(values)
    except native_batch.InvalidSelection:
        return _selection_form(
            request,
            series=series,
            month=month_raw,
            error="Nederīga atlase — atzīmējiet ierakstus no saraksta.",
            status=400,
        )

    if not month_raw and not record_ids:
        return _selection_form(request, series=series)
    if not month_raw or not record_ids:
        return _selection_form(
            request,
            series=series,
            month=month_raw,
            error="Izvēlieties pārklāto mēnesi un vismaz vienu rēķina ierakstu.",
        )

    try:
        preview = native_batch.build_preview(
            month=month_raw, record_ids=record_ids, series=series,
            through_month=data.get("through_month", "").strip(),
        )
    except native_issuance.InvalidMonth:
        return _selection_form(
            request,
            series=series,
            month=month_raw,
            error="Nederīgs mēnesis vai periods. Izvēlieties līdz 12 secīgiem mēnešiem, vēlākais līdz nākamajam mēnesim.",
            status=400,
        )

    context = _batch_context(series=series, month=month_raw)
    context.update(
        {
            "preview": preview,
            "preview_token": native_batch.sign_preview(preview),
            "confirm_url": reverse("admin_hub:native-batch-confirm"),
        }
    )
    return _no_store(
        render(request, "admin_hub/native_batch_preview.html", context)
    )


@staff_member_required
@require_POST
def native_batch_confirm(request) -> HttpResponse:
    """Revalidate the signed selection and issue at most one document per row.

    The posted ``records``/``month`` fields are ignored on purpose: only the
    signed token selects rows, so a tampered form cannot widen a batch. Every
    row is revalidated and then delegated to the single writer; the response
    reports one outcome per row and never delivers anything.
    """
    _require_issue(request)
    series = native_views.required_series()
    try:
        selection = native_batch.load_preview(request.POST.get("preview_token", ""))
    except native_batch.InvalidPreviewToken:
        return HttpResponse("preview_token", status=400, content_type="text/plain")
    except native_issuance.InvalidMonth:
        return HttpResponse("month", status=400, content_type="text/plain")

    if selection.series and selection.series != series:
        # A different TEST series means the previewed numbers are obsolete.
        return HttpResponse("series_changed", status=409, content_type="text/plain")

    parts = selection.confirmation_parts()
    part_text = request.POST.get("part", "1")
    if part_text not in {str(number) for number in range(1, len(parts) + 1)}:
        return HttpResponse("part", status=400, content_type="text/plain")
    part = int(part_text)
    outcomes = native_batch.confirm_batch(
        selection=parts[part - 1], series=series, actor=request.user, request=request
    )
    rows = [
        native_batch.with_download_url(
            outcome,
            reverse("billing:native-download", args=[outcome.document_id])
            if outcome.document_id
            else "",
        )
        for outcome in outcomes
    ]
    context = {
        "hub_section": "invoices",
        "series": series,
        "month": selection.month,
        "through_month": selection.rows[-1].month,
        "part": part,
        "part_count": len(parts),
        "preview_token": request.POST["preview_token"],
        "rows": rows,
        "selection_url": reverse("admin_hub:native-batch-preview"),
        "invoices_url": reverse("admin_hub:invoices"),
        "issued_count": sum(
            1 for row in rows if row.status == native_batch.Outcome.ISSUED
        ),
        "already_count": sum(
            1 for row in rows if row.status == native_batch.Outcome.ALREADY_ISSUED
        ),
        "stale_count": sum(
            1 for row in rows if row.status == native_batch.Outcome.STALE
        ),
        "skipped_count": sum(
            1 for row in rows if row.status == native_batch.Outcome.SKIPPED
        ),
        "failed_count": sum(
            1 for row in rows if row.status == native_batch.Outcome.FAILED
        ),
    }
    return _no_store(
        render(request, "admin_hub/native_batch_result.html", context)
    )


# ---------------------------------------------------------------------------
# W2 D4 — local TEST-only corrections and termination workflow
# ---------------------------------------------------------------------------


@require_http_methods(["GET", "POST"])
def native_correction(
    request, application_pk: int, document_pk: int
) -> HttpResponse:
    """Document correction entry/preview/confirm, scoped to its application."""
    _require_correction(request)
    application, objects = _scope(application_pk)
    document = _scoped_document(application, objects, document_pk)
    if not native_corrections.is_test_document(document):
        raise Http404("native invoice corrections require a TEST document")
    record = document.billing_record
    correction_url = reverse(
        "admin_hub:native-correction", args=[application.pk, document.pk]
    )
    context = _hub_context(application, objects)
    context.update(
        {
            "document": document,
            "record": record,
            "correction_url": correction_url,
            "kind": "credit",
            "amount": "",
            "reason": "",
            "preview": None,
            "correction": None,
            "balance": native_corrections.document_balance_context(document),
            "committed_balance": None,
            "currency": document.currency or record.plan.currency or "EUR",
        }
    )
    if request.method == "GET":
        context["existing_corrections"] = list(
            NativeInvoiceCorrection.objects.filter(document=document).order_by("pk")
        )
        return _no_store(
            render(request, "admin_hub/native_correction.html", context)
        )

    intent = (request.POST.get("intent") or "").strip().lower()
    try:
        if intent == "preview":
            preview = native_corrections.preview_document_correction(
                document=document,
                actor=request.user,
                kind=request.POST.get("kind", ""),
                amount=request.POST.get("amount", ""),
                reason=request.POST.get("reason", ""),
                request=request,
            )
            context.update(
                {
                    "preview": preview,
                    "kind": preview.kind,
                    "amount": preview.amount_text,
                    "reason": preview.reason,
                    "currency": preview.currency,
                }
            )
            return _no_store(
                render(request, "admin_hub/native_correction.html", context)
            )
        if intent == "confirm":
            result = native_corrections.confirm_document_correction(
                document_id=document.pk,
                actor=request.user,
                token=request.POST.get("preview_token", ""),
                request=request,
            )
            # Fresh committed state, never the stale pre-confirm context.
            fresh = NativeInvoiceDocument.objects.select_related(
                "billing_record__plan"
            ).get(pk=document.pk)
            context["document"] = fresh
            context["correction"] = result.corrections[0]
            context["existing_corrections"] = list(
                NativeInvoiceCorrection.objects.filter(document=fresh).order_by("pk")
            )
            context["balance"] = native_corrections.document_balance_context(fresh)
            context["committed_balance"] = context["balance"]
            return _no_store(
                render(request, "admin_hub/native_correction.html", context)
            )
    except native_corrections.CorrectionRejected as exc:
        return _no_store(
            HttpResponse(staff_message(exc.code), status=exc.status, content_type="text/plain")
        )
    return HttpResponse("intent", status=400, content_type="text/plain")


@require_http_methods(["GET", "POST"])
def native_termination_correction(
    request, application_pk: int, record_pk: int
) -> HttpResponse:
    """Termination preview/confirm for selected unissued or issued TEST items."""
    _require_correction(request)
    application, objects = _scope(application_pk)
    record = _scoped_record(application, objects, record_pk)
    termination_url = reverse(
        "admin_hub:native-termination-correction", args=[application.pk, record.pk]
    )
    context = _hub_context(application, objects)
    currency = record.plan.currency or "EUR"
    derived_months = []
    try:
        obligations = native_issuance.installment_obligations(record)
    except ValueError:
        obligations = {}
    for month, amount in obligations.items():
        derived_months.append(
            {
                "month": month,
                "amount": amount,
                "amount_display": native_issuance.format_money(amount, currency),
            }
        )
    context.update(
        {
            "record": record,
            "termination_url": termination_url,
            "currency": currency,
            "installments": list(
                BillingInvoice.objects.filter(billing_record=record).order_by("pk")
            ),
            "derived_months": derived_months,
            "preview": None,
            "result": None,
            "committed_items": [],
        }
    )
    if request.method == "GET":
        return _no_store(
            render(request, "admin_hub/native_termination_correction.html", context)
        )

    intent = (request.POST.get("intent") or "").strip().lower()
    try:
        if intent == "preview":
            preview = native_corrections.preview_termination_correction(
                record=record,
                actor=request.user,
                installment_ids=request.POST.getlist("installment"),
                covered_months=request.POST.getlist("covered_month"),
                reason=request.POST.get("reason", ""),
                request=request,
            )
            context["preview"] = preview
            return _no_store(
                render(
                    request,
                    "admin_hub/native_termination_correction.html",
                    context,
                )
            )
        if intent == "confirm":
            result = native_corrections.confirm_termination_correction(
                record_id=record.pk,
                actor=request.user,
                token=request.POST.get("preview_token", ""),
                request=request,
            )
            context["result"] = result
            committed_items = []
            for correction in result.corrections:
                item = {
                    "id": correction.pk,
                    "kind": correction.kind,
                    "kind_label": native_corrections.KIND_LABELS.get(
                        correction.kind, correction.kind
                    ),
                    "covered_month": correction.covered_month,
                    "amount": correction.amount,
                    "currency": currency,
                    "balance_text": "",
                    "balance_display": "",
                }
                if correction.document_id is not None:
                    doc = NativeInvoiceDocument.objects.select_related(
                        "billing_record__plan"
                    ).get(pk=correction.document_id)
                    balance = native_corrections.document_balance_context(doc)
                    item["currency"] = doc.currency or currency
                    if balance["verified"]:
                        item["balance_text"] = balance["outstanding_text"]
                        item["balance_display"] = balance["outstanding_display"]
                committed_items.append(item)
            context["committed_items"] = committed_items
            return _no_store(
                render(
                    request,
                    "admin_hub/native_termination_correction.html",
                    context,
                )
            )
    except native_corrections.CorrectionRejected as exc:
        return _no_store(
            HttpResponse(staff_message(exc.code), status=exc.status, content_type="text/plain")
        )
    return HttpResponse("intent", status=400, content_type="text/plain")
