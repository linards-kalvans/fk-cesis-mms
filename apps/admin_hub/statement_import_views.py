"""Admin Hub staff surface for the local TEST statement import (W2 D7).

Thin presentation layer over :mod:`apps.billing.native_statement_import`.
Every POST is Django-CSRF protected; preview is read-only and never exposes
bank details; confirmation delegates every financial write and lock to the
service.
"""

from __future__ import annotations

from typing import Any

from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.billing import native_statement_import as statement_import


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


def _not_found() -> HttpResponse:
    return _no_store(HttpResponse(status=404))


def _forbidden() -> HttpResponse:
    return _no_store(HttpResponse(status=403))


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
    # Capability is checked before touching POST/FILES data.
    if not statement_import.user_can_import(request.user):
        return _forbidden()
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
    except statement_import.StatementRejected as exc:
        return _rejected(exc)
    context = _base_context(request)
    # A signed preview never contains bank account details, even for users
    # who may view them on the GET page.
    context["bank_accounts"] = []
    context["preview"] = preview
    return _no_store(
        render(request, "admin_hub/native_statement_import.html", context)
    )


def _confirm_post(request) -> HttpResponse:
    try:
        statement_import.confirm_statement(
            actor=request.user,
            token=request.POST.get("preview_token", ""),
            request=request,
        )
    except statement_import.StatementRejected as exc:
        return _rejected(exc)
    return _no_store(
        HttpResponseRedirect(reverse("admin_hub:native-statement-import"))
    )
