"""Staff views for the native invoice issuance workflow.

The workflow is deliberately small: select one covered installment, preview it
(no mutation, a signed stale-input token in a POST form), confirm once (POST,
permissioned, CSRF-protected), then download the private immutable PDF
(no-store, audited). Providers, mail, the queue and payment state are never
touched here.
"""

from __future__ import annotations

import hashlib

from django.contrib.auth.views import redirect_to_login
from django.core import signing
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.billing import native_issuance
from apps.billing.models import BillingRecord, NativeInvoiceDocument
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent


def _gate(request) -> HttpResponse | None:
    """Return a login redirect / 404 for unauthorized callers, else None."""
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path(), reverse("admin:login"))
    if not native_issuance.user_can_issue(request.user):
        raise Http404("native invoice issuance")
    return None


def _requires_series() -> str:
    series = native_issuance.configured_series()
    if not series:
        raise Http404("native invoice issuance is disabled")
    return series


def _record(record_id: int) -> BillingRecord:
    record: BillingRecord = get_object_or_404(
        BillingRecord.objects.select_related(
            "plan", "member", "member__guardian"
        ),
        pk=record_id,
    )
    return record


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


@require_GET
def native_invoice_preview(request, record_id: int) -> HttpResponse:
    """Render the read-only preview + confirmation form for one installment."""
    gate = _gate(request)
    if gate is not None:
        return gate
    series = _requires_series()
    record = _record(record_id)
    try:
        month = native_issuance.parse_month(request.GET.get("month", ""))
    except native_issuance.InvalidMonth:
        return HttpResponse("month", status=400, content_type="text/plain")

    try:
        selection = native_issuance.select_installment(record, month)
        state = native_issuance.build_state(record, month=month, series=series)
    except native_issuance.IneligibleInstallment as exc:
        return HttpResponse(str(exc), status=409, content_type="text/plain")

    existing = native_issuance.issued_document(record.pk, month)
    # Only a hash of the complete state is signed, so the token carries no
    # names or personal IDs while a changed input still invalidates it.
    token = signing.dumps(
        {
            "record": record.pk,
            "month": month,
            "state_hash": native_issuance.state_fingerprint(state),
        },
        salt=native_issuance.PREVIEW_SALT,
        compress=True,
    )
    context = {
        "record": record,
        "member": record.member,
        "guardian": record.member.guardian,
        "plan": record.plan,
        "month": month,
        "period": native_issuance.format_period(month),
        "series": series,
        "amount": native_issuance.format_money(
            selection.amount, record.plan.currency or "EUR"
        ),
        "issue_date": native_issuance.format_date(selection.issue_date),
        "due_date": native_issuance.format_date(selection.due_date),
        "preview_token": token,
        "confirm_url": reverse("billing:native-confirm", args=[record.pk]),
        "existing": existing,
        "download_url": (
            reverse("billing:native-download", args=[existing.pk])
            if existing is not None
            else ""
        ),
    }
    return _no_store(render(request, "billing/native_preview.html", context))


@require_POST
def native_invoice_confirm(request, record_id: int) -> HttpResponse:
    """Issue the previewed installment once (idempotent replay included)."""
    gate = _gate(request)
    if gate is not None:
        return gate
    series = _requires_series()

    token = request.POST.get("preview_token", "")
    if not token:
        return HttpResponse("preview_token", status=400, content_type="text/plain")
    try:
        payload = signing.loads(
            token,
            salt=native_issuance.PREVIEW_SALT,
            max_age=native_issuance.PREVIEW_MAX_AGE_SECONDS,
        )
    except signing.BadSignature:
        return HttpResponse("preview_token", status=400, content_type="text/plain")

    if not isinstance(payload, dict) or payload.get("record") != record_id:
        return HttpResponse("preview_token", status=409, content_type="text/plain")
    state_hash = payload.get("state_hash")
    if not isinstance(state_hash, str):
        return HttpResponse("preview_token", status=400, content_type="text/plain")
    try:
        month = native_issuance.parse_month(payload.get("month"))
    except native_issuance.InvalidMonth:
        return HttpResponse("month", status=400, content_type="text/plain")

    try:
        document, _created = native_issuance.issue_native_invoice(
            record_id=record_id,
            month=month,
            expected_state_hash=state_hash,
            series=series,
            actor=request.user,
            request=request,
        )
    except BillingRecord.DoesNotExist:
        raise Http404("billing record")
    except native_issuance.IssuanceDisabled:
        raise Http404("native invoice issuance is disabled")
    except native_issuance.StalePreview:
        return HttpResponse("stale", status=409, content_type="text/plain")
    except native_issuance.IneligibleInstallment as exc:
        return HttpResponse(str(exc), status=409, content_type="text/plain")

    return redirect("billing:native-download", document.pk)


@require_GET
def native_invoice_download(request, document_id: int) -> HttpResponse:
    """Stream the private immutable PDF with no-store and an audit record."""
    gate = _gate(request)
    if gate is not None:
        return gate
    try:
        document = NativeInvoiceDocument.objects.get(pk=document_id)
    except NativeInvoiceDocument.DoesNotExist:
        raise Http404("native invoice")

    pdf = bytes(document.pdf_bytes)
    if not pdf or (
        document.sha256
        and hashlib.sha256(pdf).hexdigest() != document.sha256
    ):
        # Evidence integrity is a hard failure: never serve bytes that do not
        # match the recorded hash.
        raise RuntimeError("native invoice evidence corrupted")

    event = record_audit_event(
        action=str(AuditEvent.Action.NATIVE_INVOICE_DOWNLOADED),
        actor=request.user,
        request=request,
        target=document,
        metadata={
            "series": document.series,
            "number": document.number,
            "covered_month": document.covered_month,
        },
    )
    if event is None:
        # No un-audited access to issued evidence.
        raise RuntimeError("native invoice access audit unavailable")

    response = HttpResponse(
        pdf, content_type=document.content_type or "application/pdf"
    )
    response["Content-Disposition"] = (
        f'attachment; filename="{document.number_display}.pdf"'
    )
    response["X-Content-Type-Options"] = "nosniff"
    return _no_store(response)
