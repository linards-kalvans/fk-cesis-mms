"""Admin Hub staff surface for the D6 local TEST financial register.

The two views are deliberately thin: parsing, snapshot consistency,
projection, CSV rendering and the durable export audit all live in
:mod:`apps.billing.native_financial_register`. The page is a read-only view of
derived state; the export is a private attachment. Nothing here mutates
financial evidence, and neither route accepts a write.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlencode

from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import formats, translation
from django.utils.crypto import constant_time_compare
from django.views.decorators.http import require_GET

from apps.billing.staff_responses import staff_error
from apps.billing import native_financial_register as register


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


def _not_found() -> HttpResponse:
    """One uniform 404 for a closed gate or a missing capability."""
    return _no_store(HttpResponse(status=404))


def _rejected(request: HttpRequest, exc: register.RegisterRejected) -> HttpResponse:
    from apps.billing.controls import staff_message

    message = staff_message(exc.code)
    if exc.code == "invoice_series_missing":
        message = "Trūkst vēsturiskas rēķinu sērijas. Pārbaudiet sērijas iestatījumus."
    if exc.code == "receipt_source_missing":
        message = "Trūkst vēsturiska maksājuma avota. Lūdziet operatoram atjaunot avota iestatījumus."
    return staff_error(request, message, exc.status, "register")


def _bounds(request: HttpRequest) -> register.Bounds:
    return register.parse_bounds(
        request.GET.get("start"),
        request.GET.get("end"),
        request.GET.get("as_of"),
    )


def _period_links(bounds: register.Bounds) -> dict[str, list[dict[str, str]]]:
    """Change periods while keeping the same Riga as-of timestamp."""
    cutoff = bounds.as_of.astimezone(register.RIGA).date()
    first = cutoff.replace(day=1)
    year = first.replace(month=1)

    def link(label: str, start: date, end: date) -> dict[str, str]:
        query = urlencode({"start": start, "end": end, "as_of": bounds.as_of.isoformat()})
        return {"label": label, "url": f"?{query}"}

    # The register needs one day before the period for its opening balance.
    months = []
    cursor = first
    with translation.override("lv"):
        for _ in range(12):
            if cursor == date.min:
                break
            end = cursor - timedelta(days=1)
            cursor = end.replace(day=1)
            if cursor == date.min:
                break
            label = formats.date_format(cursor, "F Y").capitalize()
            months.append(link(label, cursor, end))

    periods = []
    if first > date.min:
        periods.append(link("Šomēnes", first, cutoff))
    if months:
        periods.append({**months[0], "label": "Iepriekšējais mēnesis"})
    if year > date.min:
        periods.append(link("Šogad", year, cutoff))
    if year.year > 2:
        previous = year - timedelta(days=1)
        periods.append(link("Pagājušajā gadā", previous.replace(month=1, day=1), previous))
    return {"periods": periods, "recent_months": months}


@staff_member_required
@require_GET
def native_register(request: HttpRequest) -> HttpResponse:
    """Read-only register page (totals only; no party or bank data)."""
    if not register.register_enabled() or not register.user_can_view(request.user):
        return _not_found()
    try:
        bounds = _bounds(request)
    except register.RegisterRejected as exc:
        return _rejected(request, exc)

    try:
        snapshot = register.build_snapshot(bounds)
    except register.RegisterRejected as exc:
        return _rejected(request, exc)
    totals = {
        measure: register.money_text(snapshot.totals[measure])
        for measure in register.MEASURES
    }
    export_url = ""
    if register.user_can_export(request.user):
        # Compare actual contents across separate database snapshots. An
        # earlier-timestamped write can commit after this page returns.
        query = urlencode(
            {
                "start": bounds.start.isoformat(),
                "end": bounds.end.isoformat(),
                "as_of": bounds.as_of.isoformat(),
                "snapshot": hashlib.sha256(register.csv_bytes(snapshot)).hexdigest(),
            }
        )
        export_url = f"{reverse('admin_hub:native-register-export')}?{query}"
    context: dict[str, Any] = {
        "hub_section": "register",
        **_period_links(bounds),
        "bounds": bounds,
        "start": bounds.start.isoformat(),
        "end": bounds.end.isoformat(),
        "as_of": bounds.as_of.isoformat(),
        "closing_date": bounds.closing_date.isoformat(),
        "opening": {
            name: register.money_text(snapshot.balances[name][0])
            for name in register.MEASURES
        },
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
        return _rejected(request, exc)

    expected = request.GET.get("snapshot")
    if expected is not None and not re.fullmatch(r"[a-f0-9]{64}", expected):
        return _rejected(request, register.RegisterRejected("invalid_snapshot"))
    try:
        snapshot = register.build_snapshot(bounds)
    except register.RegisterRejected as exc:
        return _rejected(request, exc)
    payload = register.csv_bytes(snapshot)
    if expected is not None and not constant_time_compare(
        expected, hashlib.sha256(payload).hexdigest(),
    ):
        return staff_error(
            request,
            "Reģistra dati ir mainījušies. Atsvaidziniet reģistra lapu un lejupielādējiet CSV vēlreiz.",
            409, "register",
        )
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
