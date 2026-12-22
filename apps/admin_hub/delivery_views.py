"""Admin Hub selection, preview and explicit synthetic invoice delivery."""

from django.contrib.admin.views.decorators import staff_member_required
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from apps.billing import native_delivery_batch as batch


def _page(request, phase, rows, *, status=200, **extra):
    return render(
        request,
        "admin_hub/native_delivery_batch.html",
        {
            "hub_section": "invoices",
            "phase": phase,
            "rows": rows,
            "smtp": any(row.smtp for row in rows),
            "ready_count": sum(row.status == "ready" for row in rows),
            "sent_count": sum(row.sent_now for row in rows),
            **extra,
        },
        status=status,
    )


@staff_member_required
@never_cache
@require_http_methods(["GET", "POST"])
def delivery_batch(request):
    if not batch.can_access(request.user):
        raise Http404
    error = ""
    if request.method == "POST":
        try:
            rows, token = batch.preview_batch(
                request.POST.getlist("documents"), request.user
            )
        except batch.InvalidSelection:
            error = "Izvēlieties vismaz vienu testa rēķinu no saraksta (līdz 50)."
        else:
            return _page(request, "preview", rows, preview_token=token)

    status_filter = request.GET.get("status", "all")
    if status_filter not in ("all", "unsent", "attempted", "review"):
        status_filter = "all"
    page = Paginator(batch.documents(status_filter), batch.LIMIT).get_page(
        request.GET.get("page")
    )
    rows, _ = batch.inspect_rows(page)
    return _page(
        request,
        "select",
        rows,
        page_obj=page,
        status_filter=status_filter,
        error=error,
        status=400 if error else 200,
    )


@staff_member_required
@never_cache
@require_POST
def confirm_delivery_batch(request):
    if not batch.can_access(request.user):
        raise Http404
    try:
        rows = batch.confirm_batch(
            request.POST.get("preview_token", ""), actor=request.user, request=request
        )
    except batch.InvalidSelection:
        return _page(
            request,
            "preview",
            [],
            status=400,
            error="Priekšskatījums nav derīgs. Atlasiet rēķinus vēlreiz.",
        )
    return _page(request, "result", rows)
