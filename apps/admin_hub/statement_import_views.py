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
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_http_methods

from apps.billing import native_statement_import as statement_import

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
        HttpResponse(exc.code, status=exc.status, content_type="text/plain")
    )


def _base_context(request) -> dict[str, Any]:
    accounts = statement_import.configured_accounts()
    return {
        "hub_section": "invoices",
        "sources": sorted(accounts),
        "can_import": statement_import.user_can_import(request.user),
        "bank_accounts": [],
        "preview": None,
        "quarantine_rows": statement_import.durable_quarantine_rows(),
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
        return _rejected(
            statement_import.StatementRejected("request_too_large", 413)
        )
    except Exception:
        return _generic_failure()


def _post_dispatcher(request) -> HttpResponse:
    intent = (request.POST.get("intent") or "").strip().lower()
    if intent == "confirm":
        return _confirm_post(request)
    if intent != "preview":
        return _no_store(
            HttpResponse("intent", status=400, content_type="text/plain")
        )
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
        statement_import.confirm_statement(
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
