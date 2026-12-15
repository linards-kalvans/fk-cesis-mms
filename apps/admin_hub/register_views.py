"""Admin Hub staff surface for the D6 local TEST financial register.

The two views are deliberately thin: parsing, snapshot consistency,
projection, CSV rendering and the durable export audit all live in
:mod:`apps.billing.native_financial_register`. The page is a read-only view of
derived state; the export is a private attachment. Nothing here mutates
financial evidence, and neither route accepts a write.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from apps.billing import native_financial_register as register


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


def _not_found() -> HttpResponse:
    """One uniform 404 for a closed gate or a missing capability."""
    return _no_store(HttpResponse(status=404))


def _rejected(exc: register.RegisterRejected) -> HttpResponse:
    return _no_store(
        HttpResponse(exc.code, status=exc.status, content_type="text/plain")
    )


def _bounds(request: HttpRequest) -> register.Bounds:
    return register.parse_bounds(
        request.GET.get("start"),
        request.GET.get("end"),
        request.GET.get("as_of"),
    )


@staff_member_required
@require_GET
def native_register(request: HttpRequest) -> HttpResponse:
    """Read-only register page (totals only; no party or bank data)."""
    if not register.register_enabled() or not register.user_can_view(request.user):
        return _not_found()
    try:
        bounds = _bounds(request)
    except register.RegisterRejected as exc:
        return _rejected(exc)

    snapshot = register.build_snapshot(bounds)
    totals = {
        measure: register.money_text(snapshot.totals[measure])
        for measure in register.MEASURES
    }
    export_url = ""
    if register.user_can_export(request.user):
        # Always hand the export the *resolved* bounds, including a defaulted
        # as-of: a re-resolved "now" on a later click could otherwise report a
        # different state than the page the user is looking at.
        query = urlencode(
            {
                "start": bounds.start.isoformat(),
                "end": bounds.end.isoformat(),
                "as_of": bounds.as_of.isoformat(),
            }
        )
        export_url = f"{reverse('admin_hub:native-register-export')}?{query}"
    context: dict[str, Any] = {
        "hub_section": "invoices",
        "bounds": bounds,
        "start": bounds.start.isoformat(),
        "end": bounds.end.isoformat(),
        "as_of": bounds.as_of.isoformat(),
        "closing_date": bounds.closing_date.isoformat(),
        "totals": totals,
        "quarantine": register.money_text(snapshot.totals["quarantine"]),
        "quarantine_count": int(snapshot.totals["quarantine_count"]),
        "movement_count": len(snapshot.movements),
        "export_url": export_url,
    }
    return _no_store(render(request, "admin_hub/native_register.html", context))


@staff_member_required
@require_GET
def native_register_export(request: HttpRequest) -> HttpResponse:
    """Private CSV attachment with exactly one durable redacted audit row.

    The CSV bytes are rendered from the closed read-only snapshot first, then
    the audit is written, and only a successful audit produces a response. An
    audit failure therefore raises before anything is released.
    """
    if not register.register_enabled() or not register.user_can_export(
        request.user
    ):
        return _not_found()
    try:
        bounds = _bounds(request)
    except register.RegisterRejected as exc:
        return _rejected(exc)

    snapshot = register.build_snapshot(bounds)
    payload = register.csv_bytes(snapshot)
    register.append_register_export_audit(
        actor=request.user,
        request=request,
        bounds=bounds,
        movement_count=len(snapshot.movements),
    )
    response = HttpResponse(payload, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="{register.export_filename(bounds)}"'
    )
    response["X-Content-Type-Options"] = "nosniff"
    return _no_store(response)
