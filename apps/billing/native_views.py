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
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from apps.accounts.models import ParentAccount
from apps.accounts.session import PARENT_ACCOUNT_SESSION_KEY
from apps.billing import native_delivery, native_issuance
from apps.billing.models import (
    BillingRecord,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
)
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


# ---------------------------------------------------------------------------
# W2 D3 — synthetic test delivery and the private parent download
# ---------------------------------------------------------------------------


@require_http_methods(["GET", "POST"])
def native_invoice_delivery(request, document_id: int) -> HttpResponse:
    """Confirm and perform one synthetic test delivery of an issued document.

    GET renders the read-only confirmation (CSRF-protected POST). POST performs
    the single delivery: the recipient and the only link are resolved on the
    server, the intent commits before the synthetic sink is touched, and a
    repeated/concurrent confirmation can never send twice.
    """
    if not native_delivery.delivery_enabled():
        raise Http404("native invoice test delivery is disabled")
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path(), reverse("admin:login"))
    if not native_delivery.user_can_deliver(request.user):
        raise Http404("native invoice test delivery")

    document = get_object_or_404(
        NativeInvoiceDocument.objects.select_related(
            "billing_record__member__guardian__parent_account",
            "billing_record__plan",
        ),
        pk=document_id,
    )

    if request.method == "POST":
        try:
            attempt, _created = native_delivery.deliver(
                document, actor=request.user, request=request
            )
        except native_delivery.DeliveryRejected as exc:
            return HttpResponse(exc.code, status=exc.status, content_type="text/plain")
        return redirect("billing:native-delivery", document.pk)

    attempt = NativeInvoiceDeliveryAttempt.objects.filter(document=document).first()
    try:
        recipient = native_delivery.recipient_for(document)
    except native_delivery.DeliveryRejected:
        recipient = ""
    context = {
        "document": document,
        "attempt": attempt,
        "recipient": recipient,
        "amount": native_issuance.format_money(
            document.amount, document.currency or "EUR"
        ),
        "download_url": reverse("billing:native-download", args=[document.pk]),
        "record_url": reverse(
            "admin:billing_billingrecord_change", args=[document.billing_record_id]
        ),
    }
    return _no_store(render(request, "billing/native_delivery.html", context))


@require_GET
def native_parent_download(request, document_id: int) -> HttpResponse:
    """Stream the delivered canonical PDF to the owning verified parent.

    The same rule as the portal listing is applied here *live, on every
    request*: the local test-delivery gate must be on, the document must stay
    inside the TEST series, the account must still be active, it must currently
    own the document through the canonical ParentAccount → Guardian → Member →
    BillingRecord relation, and the one delivery attempt must be accepted.
    Anonymous callers — and inactive accounts holding an existing session —
    follow the existing parent sign-in flow. A foreign family, an undelivered
    document and an unverifiable PDF (absent or mismatched SHA-256) are 404, so
    cross-family evidence is never revealed. Bytes are verified with the shared
    ``canonical_pdf`` helper before serving.
    """
    account_id = request.session.get(PARENT_ACCOUNT_SESSION_KEY)
    if not account_id:
        return redirect("registrations:start-registration")
    account = (
        ParentAccount.objects.filter(pk=account_id, is_active=True).first()
        if str(account_id).isdigit()
        else None
    )
    if account is None:
        return redirect("registrations:start-registration")

    document = (
        NativeInvoiceDocument.objects.select_related(
            "billing_record__member__guardian__parent_account"
        )
        .filter(pk=document_id)
        .first()
    )
    if document is None or not native_delivery.parent_can_read(document, account):
        raise Http404("native invoice")

    try:
        pdf = native_delivery.canonical_pdf(document)
    except native_delivery.DeliveryRejected:
        raise Http404("native invoice evidence corrupted") from None

    event = record_audit_event(
        action=str(AuditEvent.Action.NATIVE_INVOICE_ACCESS),
        actor_label=f"parent-account:{account.pk}",
        request=request,
        target=document,
        metadata={
            "series": document.series,
            "number": document.number,
            "covered_month": document.covered_month,
        },
    )
    if event is None:
        # No un-audited access to delivered evidence.
        raise RuntimeError("native invoice access audit unavailable")

    response = HttpResponse(
        pdf, content_type=document.content_type or "application/pdf"
    )
    response["Content-Disposition"] = (
        f'attachment; filename="{document.number_display}.pdf"'
    )
    response["X-Content-Type-Options"] = "nosniff"
    return _no_store(response)
