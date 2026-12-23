"""Paginate the D5 queue. Bank text is searchable only through audited originals."""

from datetime import date, timedelta
from decimal import Decimal
from unicodedata import category, normalize
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from django.core.paginator import Paginator
from django.db.models import F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.billing import (
    native_reconciliation,
    native_statement_import as bank,
    receipt_classification,
    receipt_review,
    statement_details,
)
from apps.billing.receipt_matching import matching_session
from apps.billing.models import NativePaymentReceipt, NativeReceiptClassification

PAGE_SIZE = 50
SORTS = {
    "newest": ("-value_date", "-pk"),
    "oldest": ("value_date", "pk"),
    "amount_desc": ("-amount", "-value_date", "-pk"),
    "amount_asc": ("amount", "-value_date", "-pk"),
}
TABS = ("open", "invoice", "unknown", "other", "all", "review")


def _fold(text):
    return "".join(
        c for c in normalize("NFD", text.lower()) if not category(c).startswith("M")
    )


def _matches(item, terms):
    details = getattr(item, "bank_details", None)
    if not details:
        return False
    text = _fold(details["payer"] + " " + details["purpose"])
    return all(term in text for term in terms)


def list_context(request, sources):
    params = request.POST if request.method == "POST" else request.GET
    tab = params.get("tab", "open")
    if tab not in TABS:
        tab = "open"
    sort = params.get("sort", "newest")
    if sort not in SORTS:
        sort = "newest"
    today = timezone.localdate(timezone=ZoneInfo("Europe/Riga"))
    first = today.replace(day=1)
    last = first - timedelta(days=1)
    periods = {
        "month": (first, today),
        "previous": (last.replace(day=1), last),
        "year": (first.replace(month=1), today),
        "all": (None, None),
    }
    error = ""
    try:
        start, end = (
            periods[params["period"]]
            if params.get("period") in periods
            else (
                date.fromisoformat(params["start"]) if params.get("start") else None,
                date.fromisoformat(params["end"]) if params.get("end") else None,
            )
        )
        if start and end and start > end:
            error = "Sākuma datums nevar būt vēlāks par beigu datumu."
    except ValueError:
        start = end = None
        error = "Pārbaudiet maksājumu datumus."

    latest = NativeReceiptClassification.objects.filter(
        receipt_id=OuterRef("pk")
    ).order_by("-pk")
    items = NativePaymentReceipt.objects.filter(source__in=sorted(sources)).annotate(
        unallocated=F("amount")
        - Sum(
            "allocations__amount",
            filter=Q(allocations__reversal__isnull=True),
            default=Decimal("0.00"),
        ),
        routing=Coalesce(Subquery(latest.values("kind")[:1]), Value("unknown")),
    )
    if error:
        items = items.none()
    if start:
        items = items.filter(value_date__gte=start)
    if end:
        items = items.filter(value_date__lte=end)
    index = receipt_review.worklist(request.user)
    if tab == "review":
        items = items.filter(pk__in=index.open_ids)
    elif tab == "open":
        items = items.filter(unallocated__gt=0).exclude(routing="other")
    elif tab == "invoice":
        items = items.filter(
            Q(unallocated__lt=F("amount"))
            | Q(routing="invoice")
            | Q(pk__in=index.invoice_ids)
        )
    elif tab == "unknown":
        items = items.filter(unallocated=F("amount"), routing=tab).exclude(
            pk__in=index.invoice_ids
        )
    elif tab != "all":
        items = items.filter(unallocated=F("amount"), routing=tab)
    items = items.order_by(*SORTS[sort])
    can_search = bank.statement_boundary_open() and bank.user_can_import(request.user)
    terms = _fold(request.POST.get("q", "")[:200]).split()
    if terms:
        # Keep names out of SQL, URLs and logs. Read each eligible original once.
        candidates = list(items) if can_search else []
        statement_details.attach(request.user, candidates)
        matches = {r.pk: r for r in candidates if _matches(r, terms)}
        items = items.filter(pk__in=matches)
    page = Paginator(items.prefetch_related("classifications"), PAGE_SIZE).get_page(
        params.get("page", "1")
    )
    receipts = list(page.object_list)
    if not terms:
        statement_details.attach(request.user, receipts)
    with matching_session():
        for item in receipts:
            if terms:
                candidate = matches[item.pk]
                item.bank_details = candidate.bank_details
                item.payer_digest = getattr(candidate, "payer_digest", None)
                item.match_text = getattr(candidate, "match_text", ("", ""))
                item.invoice_refs = getattr(candidate, "invoice_refs", ())
            item.value_date_pending = native_reconciliation.receipt_value_date_pending(item)
            item.classification = receipt_classification.describe(item)
            item.insight = receipt_review.inspect_receipt(request.user, item, index)
            if item.insight and item.insight["classification"]["kind"] == "invoice":
                item.classification.update(item.insight["classification"])
    filters = dict(tab=tab, sort=sort, start=start or "", end=end or "")
    return dict(
        receipts=receipts,
        review_count=len(index.open_ids),
        page=page,
        tab=tab,
        filters=filters,
        list_query=urlencode(filters),
        filter_error=error,
        can_search=can_search,
    )
