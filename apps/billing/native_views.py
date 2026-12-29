"""Staff views for the native invoice issuance workflow.

The workflow is deliberately small: select one covered installment, preview it
(no mutation, a signed stale-input token in a POST form), confirm once (POST,
permissioned, CSRF-protected), then download the private immutable PDF
(no-store, audited). Providers, mail, the queue and payment state are never
touched here.

The ``*_response`` helpers are the single presentation of that workflow. They
take an already-resolved record/document plus the template and the return
routes to use, so a second surface (the Admin Hub) renders the same persisted
state through the same code while resolving its own object scope. Business
rules stay in :mod:`apps.billing.native_issuance` and
:mod:`apps.billing.native_delivery`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core import signing
from django.http import Http404, HttpResponse, HttpResponseNotFound
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from apps.accounts.models import ParentAccount
from apps.accounts.session import PARENT_ACCOUNT_SESSION_KEY
from apps.billing.staff_responses import staff_error
from apps.billing import native_batch, native_corrections, native_delivery, native_issuance
from apps.billing.controls import SAFETY_LABELS
from apps.billing.models import (
    BillingRecord,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
)
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent

#: The only POST actions the delivery surface accepts. Absent means "deliver".
DELIVERY_ACTIONS = ("deliver", "retry", "close")

#: The one fixed body a recovery-only caller receives for any out-of-scope
#: history request — missing document, out-of-scope document, non-TEST document
#: or a TEST document without an attempt — on every route and method. It is a
#: plain response (never a raised ``Http404``), so the body cannot vary with
#: ``DEBUG`` or reveal which lookup refused.
RECOVERY_SCOPE_NOT_FOUND_BODY = "native invoice history not found"


def recovery_scope_not_found() -> HttpResponse:
    """The identical fixed 404 response for every recovery-only scope refusal."""
    return HttpResponseNotFound(
        RECOVERY_SCOPE_NOT_FOUND_BODY, content_type="text/plain"
    )


def _gate(request) -> HttpResponse | None:
    """Return a login redirect / 404 for unauthorized callers, else None."""
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path(), reverse("admin:login"))
    if not native_issuance.user_can_issue(request.user):
        raise Http404("native invoice issuance")
    return None


def required_series() -> str:
    """Return the configured TEST series, or 404 when issuance is disabled."""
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


def billing_download_url(document: NativeInvoiceDocument) -> str:
    """Default download route: the direct staff endpoint."""
    return str(reverse("billing:native-download", args=[document.pk]))


def preview_response(
    request,
    record: BillingRecord,
    *,
    template_name: str = "billing/native_preview.html",
    confirm_url: str = "",
    download_url_for: Callable[[NativeInvoiceDocument], str] | None = None,
    extra_context: dict | None = None,
) -> HttpResponse:
    """Render the read-only preview + confirmation form for one installment.

    The caller resolves the record it is willing to show; this helper reads the
    persisted eligibility, signs the stale-input token and renders one shared
    context, so every surface previews the same facts. ``confirm_url`` and
    ``download_url_for`` let a surface keep its own return routes without
    re-implementing the workflow.
    """
    series = required_series()
    try:
        month = native_issuance.parse_month(request.GET.get("month", ""))
    except native_issuance.InvalidMonth:
        return staff_error(request, "month", 400)

    existing = native_issuance.issued_document(record.pk, month)
    if existing is None:
        try:
            state = native_issuance.build_state(record, month=month, series=series)
        except native_issuance.IneligibleInstallment as exc:
            return staff_error(request, native_batch.reason_label(str(exc)), 409)
        upfront_months = state.get("upfront_months", [])
        state_hash = native_issuance.state_fingerprint(state)
        member = record.member
        guardian = record.member.guardian
        plan = record.plan
        amount = Decimal(state["amount"])
        currency = state["plan_currency"]
        issue_date = date.fromisoformat(state["issue_date"])
        due_date = date.fromisoformat(state["due_date"])
    else:
        upfront_months = existing.upfront_months
        state_hash = ""
        member = {"full_name": existing.member_name}
        guardian = {"display_name": existing.guardian_name}
        plan = {"name": existing.plan_name, "season": existing.season}
        series = existing.series
        amount, currency = existing.amount, existing.currency
        issue_date, due_date = existing.issue_date, existing.due_date
    # Only the state hash is signed. An existing-only token cannot authorize
    # a write if its evidence disappears.
    token = signing.dumps(
        {"record": record.pk, "month": month, "state_hash": state_hash},
        salt=native_issuance.PREVIEW_SALT,
        compress=True,
    )
    resolver = download_url_for or billing_download_url
    context = {
        **(extra_context or {}),
        "record": record,
        "member": member,
        "guardian": guardian,
        "plan": plan,
        "month": month,
        "upfront": bool(upfront_months),
        "period": (
            "Vienā maksājumā · " + ", ".join(upfront_months)
            if upfront_months else native_issuance.format_period(month)
        ),
        "series": series,
        "amount": native_issuance.format_money(amount, currency),
        "issue_date": native_issuance.format_date(issue_date),
        "due_date": native_issuance.format_date(due_date),
        "preview_token": token,
        "confirm_url": confirm_url or reverse("billing:native-confirm", args=[record.pk]),
        "existing": existing,
        "download_url": resolver(existing) if existing is not None else "",
    }
    return _no_store(render(request, template_name, context))


@require_GET
def native_invoice_preview(request, record_id: int) -> HttpResponse:
    """Staff preview of one installment, rendered by the shared helper."""
    gate = _gate(request)
    if gate is not None:
        return gate
    return preview_response(request, _record(record_id))


def confirm_response(
    request,
    record_id: int,
    *,
    download_url_for: Callable[[NativeInvoiceDocument], str] | None = None,
) -> HttpResponse:
    """Issue the previewed installment once (idempotent replay included).

    The signed token, the TEST-series gate and the single writer are shared with
    every surface; only the redirect target differs (``download_url_for``).
    """
    series = required_series()

    token = request.POST.get("preview_token", "")
    if not token:
        return staff_error(request, "preview_token", 400)
    try:
        payload = signing.loads(
            token,
            salt=native_issuance.PREVIEW_SALT,
            max_age=native_issuance.PREVIEW_MAX_AGE_SECONDS,
        )
    except signing.BadSignature:
        return staff_error(request, "preview_token", 400)

    if not isinstance(payload, dict) or payload.get("record") != record_id:
        return staff_error(request, "preview_token", 409)
    state_hash = payload.get("state_hash")
    if not isinstance(state_hash, str):
        return staff_error(request, "preview_token", 400)
    try:
        month = native_issuance.parse_month(payload.get("month"))
    except native_issuance.InvalidMonth:
        return staff_error(request, "month", 400)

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
    except native_issuance.IssuanceDisabled as exc:
        if str(exc) in SAFETY_LABELS:
            return staff_error(request, str(exc), 409)
        raise Http404("native invoice issuance is disabled")
    except native_issuance.StalePreview:
        return staff_error(request, "stale", 409)
    except native_issuance.InvoiceRenderFailed:
        return staff_error(request, native_batch.reason_label("issuance_failed"), 503)
    except native_issuance.IneligibleInstallment as exc:
        return staff_error(request, native_batch.reason_label(str(exc)), 409)

    resolver = download_url_for or billing_download_url
    return redirect(resolver(document))


@require_POST
def native_invoice_confirm(request, record_id: int) -> HttpResponse:
    """Staff confirmation, delegating the write to the shared helper."""
    gate = _gate(request)
    if gate is not None:
        return gate
    return confirm_response(request, record_id)


def download_response(request, document: NativeInvoiceDocument) -> HttpResponse:
    """Stream the private immutable PDF with no-store and an audit record."""
    if not native_issuance.series_allowed(document.series):
        raise Http404("native invoice")
    try:
        pdf = native_delivery.canonical_pdf(document)
    except native_delivery.DeliveryRejected:
        return staff_error(request, "Neizdevās pārbaudīt rēķina PDF integritāti.", 409)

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


def _can_read_original_document(user, document) -> bool:
    if native_issuance.user_can_issue(user):
        return True
    return bool(
        native_corrections.user_can_correct(user)
        and native_corrections.corrections_enabled()
        and native_corrections.is_correction_document(document)
    )


@require_GET
def native_invoice_download(request, document_id: int) -> HttpResponse:
    """Staff download of one issued document, resolved by its own id.

    The dedicated correction capability grants narrow read-only access to a
    validated in-scope original while corrections are enabled. Issuer-authorized
    original PDF access is preserved independently.
    """
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path(), reverse("admin:login"))
    if not (
        native_issuance.user_can_issue(request.user)
        or native_corrections.user_can_correct(request.user)
    ):
        raise Http404("native invoice original")
    try:
        document = NativeInvoiceDocument.objects.get(pk=document_id)
    except NativeInvoiceDocument.DoesNotExist:
        raise Http404("native invoice")
    if not _can_read_original_document(request.user, document):
        raise Http404("native invoice original")
    return download_response(request, document)


# ---------------------------------------------------------------------------
# W2 D3 — synthetic test delivery and the private parent download
# ---------------------------------------------------------------------------


def delivery_response(
    request,
    document: NativeInvoiceDocument,
    *,
    template_name: str = "billing/native_delivery.html",
    download_url: str = "",
    record_url: str = "",
    redirect_url: str = "",
    extra_context: dict | None = None,
) -> HttpResponse:
    """Confirm and perform one synthetic test delivery of an issued document.

    GET renders the read-only confirmation (CSRF-protected POST). POST performs
    the single delivery: the recipient and the only link are resolved on the
    server, the intent commits before the synthetic sink is touched, and a
    repeated/concurrent confirmation can never send twice.

    The caller has already resolved and scoped the document; the persisted
    attempt, the server-derived recipient and the sink are shared with every
    surface. ``download_url``/``record_url``/``redirect_url`` keep a surface's
    own routes without a second implementation.
    """
    # A delivery-capable sender keeps its existing GET and POST contract (a
    # frozen wrong-series POST flow fetches this page first; the POST itself
    # re-validates the series and fails closed). A recovery-only caller (can
    # recover but lacks the delivery capability) may only ever view or act on
    # the durable history of an issued TEST document that already has an
    # attempt: the identical fixed plain 404 applies uniformly before GET and
    # POST dispatch (never a raised technical 404 body) — the service guards
    # still run after it.
    if settings.LOCAL_BILLING_ENABLED and not native_delivery.delivery_allowed_for(document):
        return recovery_scope_not_found()
    can_deliver = native_delivery.user_can_deliver(request.user)
    if not can_deliver:
        has_attempt = NativeInvoiceDeliveryAttempt.objects.filter(
            document=document
        ).exists()
        if not has_attempt or not native_delivery.delivery_allowed_for(document):
            return recovery_scope_not_found()

    if request.method == "POST":
        # Only the action and signed preview may
        # select one of the three server-side operations below. The recipient,
        # the link, the PDF and the attempt identity are all re-derived.
        action = (request.POST.get("action") or "deliver").strip().lower()
        if action not in DELIVERY_ACTIONS:
            return staff_error(request, "action", 400)
        try:
            if action == "deliver":
                fingerprint = None
                if token := request.POST.get("smtp_preview"):
                    try:
                        actor_id, fingerprint = signing.loads(
                            token, salt="w2.delivery.single", max_age=900
                        )
                    except signing.BadSignature:
                        return _no_store(HttpResponse(status=409))
                    if actor_id != request.user.pk:
                        return _no_store(HttpResponse(status=409))
                native_delivery.deliver(
                    document, actor=request.user, request=request,
                    expected_fingerprint=fingerprint,
                )
            elif action == "retry":
                native_delivery.retry_attempt(
                    document.pk,
                    attempt_id=request.POST.get("attempt_id", ""),
                    actor=request.user,
                    request=request,
                )
            else:
                native_delivery.close_attempt(
                    document.pk,
                    attempt_id=request.POST.get("attempt_id", ""),
                    actor=request.user,
                    request=request,
                )
        except native_delivery.DeliveryRejected as exc:
            return staff_error(request, exc.code, exc.status)
        return redirect(
            redirect_url or reverse("billing:native-delivery", args=[document.pk])
        )

    attempt = (
        NativeInvoiceDeliveryAttempt.objects.filter(document=document)
        .prefetch_related("events")
        .first()
    )
    # The recipient is only shown to a viewer who may actually send
    # (deliver). A recovery-only viewer (close/audit) sees it redacted.
    recipient = ""
    smtp_preview = ""
    corrected = False
    if can_deliver:
        try:
            if not attempt and native_delivery.delivery_allowed_for(document):
                prepared = native_delivery.prepare(document, allow_smtp=True)
                recipient = prepared.recipient
                if prepared.smtp:
                    smtp_preview = signing.dumps(
                        (request.user.pk, prepared.fingerprint()), salt="w2.delivery.single"
                    )
            else:
                recipient = native_delivery.recipient_for(document)
        except native_delivery.DeliveryRejected as exc:
            corrected = exc.code in {"invoice_credited", "invoice_voided"}
            recipient = ""
    events = list(attempt.events.all()) if attempt else []
    context = {
        "document": document,
        "attempt": attempt,
        "attempt_events": events,
        "smtp_preview": smtp_preview,
        "corrected": corrected,
        "year_changed": any(event.outcome_code == "year_changed_before_send" for event in events),
        "smtp_attempt": any(event.outcome_code.startswith("smtp_") for event in events),
        "recipient": recipient,
        "recipient_redacted": not can_deliver,
        "amount": native_issuance.format_money(
            document.amount, document.currency or "EUR"
        ),
        "download_url": download_url
        or reverse("billing:native-download", args=[document.pk]),
        # The PDF link is only offered with the existing issuance/download
        # capability; the download endpoints already enforce it themselves.
        "can_download_pdf": native_issuance.user_can_issue(request.user),
        "record_url": record_url
        or reverse(
            "admin:billing_billingrecord_change", args=[document.billing_record_id]
        ),
    }
    context.update(native_delivery.recovery_actions(attempt, request.user))
    if extra_context:
        context.update(extra_context)
    return _no_store(render(request, template_name, context))


@require_http_methods(["GET", "POST"])
def native_invoice_delivery(request, document_id: int) -> HttpResponse:
    """Staff-confirmed delivery of one issued document."""
    if not native_delivery.delivery_enabled():
        raise Http404("native invoice delivery is disabled")
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path(), reverse("admin:login"))
    if not native_delivery.user_can_use_delivery_surface(request.user):
        raise Http404("native invoice delivery")

    documents = NativeInvoiceDocument.objects.select_related(
        "billing_record__member__guardian__parent_account",
        "billing_record__plan",
    )
    if not native_delivery.user_can_deliver(request.user):
        # A recovery-only caller gets the same fixed plain 404 for a missing
        # document as for every other out-of-scope history request.
        document = documents.filter(pk=document_id).first()
        if document is None:
            return recovery_scope_not_found()
    else:
        document = get_object_or_404(documents, pk=document_id)
    return delivery_response(request, document)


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
