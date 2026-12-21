"""Admin Hub staff surface for the local TEST statement import (W2 D7).

The outer dispatch is narrowly CSRF-exempt only so gate authority and the
total Content-Length bound can be checked before Django parses multipart data.
Every authorized POST installs a bounded memory-only upload handler and then
runs through a CSRF-protected inner dispatcher. Preview is read-only and never
exposes bank details; confirmation delegates every financial write and lock to
the service.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import RequestDataTooBig
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.core.files.uploadhandler import (
    FileUploadHandler,
    StopFutureHandlers,
)
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_http_methods

from apps.billing import statement_details
from apps.billing import native_statement_import as statement_import
from apps.billing import native_reconciliation as ledger, quarantine_review as review
from apps.billing.controls import SAFETY_LABELS, staff_message
from apps.billing.models import NativeStatementOriginal
from apps.billing.statement_retention import decrypt
from apps.core.models import AuditEvent


@staff_member_required
@require_http_methods(["GET"])
def original_download(request, pk: int) -> HttpResponse:
    if (
        not statement_import.statement_boundary_open()
        or not statement_import.user_can_import(request.user)
    ):
        return _not_found()
    try:
        original = _originals().select_related("statement").filter(pk=pk).first()
        if original is None:
            return _not_found()
        data = decrypt(original)
        if original.expires_at <= timezone.now():
            return _not_found()
        AuditEvent.objects.create(
            action=AuditEvent.Action.NATIVE_STATEMENT_DOWNLOAD,
            actor=request.user,
            actor_label="",
            target_type="native_statement_import",
            target_id=str(original.statement_id),
            target_repr="native bank statement import",
            metadata={},
            ip_address=None,
            user_agent="",
        )
        response = HttpResponse(data, content_type="application/octet-stream")
        response["Content-Disposition"] = 'attachment; filename="statement.xml"'
        response["X-Content-Type-Options"] = "nosniff"
        return _no_store(response)
    except Exception:
        return _generic_failure()


def _originals():
    return NativeStatementOriginal.objects.filter(
        expires_at__gt=timezone.now(),
        statement__source__in=statement_import.configured_accounts(),
    )


#: Total multipart request cap including envelope overhead (1 MiB).
MAX_REQUEST_BYTES = 1024 * 1024


class BoundedMemoryUploadHandler(FileUploadHandler):
    """Memory-only upload handler bounded by the request cap; never spools."""

    def __init__(self, request=None):
        super().__init__(request)
        self.file: BytesIO | None = None
        self.received = 0

    def new_file(self, *args, **kwargs):
        super().new_file(*args, **kwargs)
        self.file = BytesIO()
        self.received = 0
        raise StopFutureHandlers()

    def receive_data_chunk(self, raw_data, start):
        self.received += len(raw_data)
        if self.received > MAX_REQUEST_BYTES:
            raise RequestDataTooBig("statement upload exceeds bound")
        if self.file is None:
            return raw_data
        self.file.write(raw_data)
        return None

    def file_complete(self, file_size):
        if self.file is None:
            return None
        self.file.seek(0)
        return InMemoryUploadedFile(
            file=self.file,
            field_name=self.field_name,
            name=self.file_name,
            content_type=self.content_type,
            size=file_size,
            charset=self.charset,
            content_type_extra=self.content_type_extra,
        )


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


def _not_found() -> HttpResponse:
    return _no_store(HttpResponse(status=404))


def _forbidden() -> HttpResponse:
    return _no_store(HttpResponse(status=403))


def _generic_failure() -> HttpResponse:
    return _no_store(
        HttpResponse("statement_import_failed", status=500, content_type="text/plain")
    )


def _rejected(exc: statement_import.StatementRejected) -> HttpResponse:
    return _no_store(
        HttpResponse(staff_message(exc.code), status=exc.status, content_type="text/plain")
    )


def _base_context(request) -> dict[str, Any]:
    accounts = statement_import.configured_accounts()
    can_import = statement_import.user_can_import(request.user)
    history = request.GET.get("status") == "history"
    can_view_quarantine = can_import or statement_import.user_can_view(request.user)
    return {
        "hub_section": "statement_import",
        "sources": sorted(accounts),
        "can_import": can_import,
        "bank_accounts": [],
        "preview": None,
        "can_view_quarantine": can_view_quarantine,
        "history": history,
        "quarantine_rows": review.queue(request.user, history=history)
        .prefetch_related("decisions")
        .order_by("-pk")
        if can_view_quarantine
        else [],
    }


@csrf_exempt
@staff_member_required
@require_http_methods(["GET", "POST"])
def native_statement_import(request) -> HttpResponse:
    if not statement_import.statement_boundary_open():
        return _not_found()
    if request.method == "GET":
        if not statement_import.user_can_open(request.user):
            return _not_found()
        context = _base_context(request)
        if context["can_import"]:
            statement_details.attach(request.user, quarantines=context["quarantine_rows"])
            context["originals"] = (
                _originals()
                .select_related("statement")
                .defer("ciphertext")
                .order_by("-pk")
            )
        if statement_import.user_can_view_bank_details(request.user):
            accounts = statement_import.configured_accounts()
            context["bank_accounts"] = sorted(accounts.values())
        return _no_store(
            render(request, "admin_hub/native_statement_import.html", context)
        )

    # Authority and the total request bound are enforced before Django parses
    # multipart POST/FILES data.
    if not statement_import.user_can_import(request.user):
        return _forbidden()
    raw_length = request.META.get("CONTENT_LENGTH")
    if raw_length in (None, ""):
        return _rejected(
            statement_import.StatementRejected("content_length_required", 400)
        )
    try:
        content_length = int(raw_length)
    except (TypeError, ValueError):
        return _rejected(
            statement_import.StatementRejected("content_length_invalid", 400)
        )
    if content_length < 0 or content_length > MAX_REQUEST_BYTES:
        return _rejected(statement_import.StatementRejected("request_too_large", 413))

    # Install the memory-only handler before any POST/FILES access so even
    # Django's CSRF middleware/parser never reaches the temporary-file handler.
    request.upload_handlers = [BoundedMemoryUploadHandler(request)]
    try:
        return csrf_protect(_post_dispatcher)(request)
    except RequestDataTooBig:
        return _rejected(statement_import.StatementRejected("request_too_large", 413))
    except Exception:
        return _generic_failure()


def _post_dispatcher(request) -> HttpResponse:
    intent = (request.POST.get("intent") or "").strip().lower()
    if intent == "confirm":
        return _confirm_post(request)
    if intent != "preview":
        return _no_store(HttpResponse("intent", status=400, content_type="text/plain"))
    return _preview_post(request)


def _preview_post(request) -> HttpResponse:
    try:
        upload = request.FILES.get("statement")
        if upload is None:
            raise statement_import.StatementRejected("statement_required", 400)
        raw = statement_import.read_upload_bytes(upload)
        preview = statement_import.preview_statement(
            actor=request.user,
            source=request.POST.get("source", ""),
            raw=raw,
            request=request,
        )
        context = _base_context(request)
        # A signed preview never contains bank account details, even for users
        # who may view them on the GET page.
        context["bank_accounts"] = []
        context["preview"] = preview
        context["payment_rows"], context["exception_rows"] = statement_details.preview_rows(request.user,preview,raw)
        context["requires_review"] = any(
            row.overpayment or row.manual_overlap_count for row in preview.receipts
        )
        response = _no_store(
            render(request, "admin_hub/native_statement_import.html", context)
        )
    except statement_import.StatementRejected as exc:
        return _rejected(exc)
    except Exception:
        return _generic_failure()
    return response


def _confirm_post(request) -> HttpResponse:
    try:
        upload = request.FILES.get("statement")
        if upload is None:
            raise statement_import.StatementRejected("statement_required", 400)
        statement_import.confirm_statement(
            data=statement_import.read_upload_bytes(upload),
            reviewed=request.POST.get("reviewed") == "yes",
            actor=request.user,
            token=request.POST.get("preview_token", ""),
            request=request,
        )
        response = _no_store(
            HttpResponseRedirect(reverse("admin_hub:native-statement-import"))
        )
    except statement_import.StatementRejected as exc:
        return _rejected(exc)
    except Exception:
        # Transaction errors have already rolled back inside the service.
        # Never expose raw exception text, statement data or bank details.
        return _generic_failure()
    return response


@staff_member_required
@require_http_methods(["GET", "POST"])
def quarantine_review(request, pk):
    if pk > 2**63 - 1:
        return _not_found()
    actor = request.user
    status = 200
    context = {"hub_section": "statement_import"}
    try:
        row = review.review_row(actor, pk)
        if request.method == "POST":
            intent = request.POST.get("intent")
            if intent == "confirm":
                decision = review.confirm(
                    actor,
                    pk,
                    request.POST.get("token"),
                    verified=request.POST.get("verified") == "yes",
                )
                messages.success(request, "Lēmums saglabāts.")
                if decision.receipt_id:
                    url = reverse("admin_hub:native-reconciliation")
                    return _no_store(
                        HttpResponseRedirect(f"{url}?receipt={decision.receipt_id}")
                    )
                return _no_store(HttpResponseRedirect(request.path))
            if intent != "preview":
                return _not_found()
            plan, token = review.preview(actor, pk, request.POST)
            context.update(
                plan=plan, token=token, label=review.Action(plan["action"]).label
            )
    except (review.Rejected, ledger.ReconciliationRejected) as exc:
        if exc.status == 404:
            return _not_found()
        if exc.status == 403:
            return _forbidden()
        status = exc.status
        context["error"] = {
            **SAFETY_LABELS,
            "verification_required": "Apstipriniet, ka maksājums ir pārbaudīts.",
            "duplicate": "Šāda atsauce jau ir reģistrēta. Pārbaudiet esošos ieņēmumus.",
            "invalid_receipt": "Pārbaudiet manuālo avotu un testa atsauci (fixture:…).",
            "invalid_decision": "Izvēlieties darbību un norādiet pamatojumu.",
            "value_date_invalid": "Norādiet derīgu vērtības datumu.",
        }.get(
            exc.code,
            "Dati ir mainījušies vai priekšskatījums vairs nav derīgs. Pārbaudiet ierakstu vēlreiz.",
        )
    except Exception:
        return _generic_failure()

    statement_details.attach(actor, quarantines=[row])
    events = list(row.decisions.select_related("actor"))
    money = ledger.user_can_record(actor)
    context.update(
        row=row,
        events=events,
        closed=bool(events and events[0].action != review.Action.DEFER),
        originals=_originals()
        .filter(statement__exceptions=row, statement__source=row.source)
        .defer("ciphertext"),
        sources=review.manual_sources() if money and review.can_record(row) else {},
        candidates=review.candidates(row) if money else [],
        can_read=ledger.user_can_read(actor),
        money=money,
    )
    return _no_store(
        render(request, "admin_hub/quarantine_review.html", context, status=status)
    )
