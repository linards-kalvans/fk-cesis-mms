"""Staff-selected first delivery of issued documents through the D3 service."""

from dataclasses import dataclass
from time import monotonic

from django.conf import settings
from django.core import signing
from django.db.models import Exists, OuterRef
from django.urls import reverse

from apps.billing import native_delivery as delivery
from apps.billing.controls import SAFETY_LABELS, blocked_reason
from apps.billing.models import (
    NativeInvoiceCorrection,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
)
from apps.billing.native_issuance import SERIES_PATTERN, local_series_scope, format_money

LIMIT = 50
SALT = "w2.delivery.batch.v1"
MAX_AGE = 15 * 60

LABELS = {
    **SAFETY_LABELS,
    "recipient_unavailable": "Nav aktīva vecāka konta",
    "recipient_not_synthetic": "Nav testa adreses",
    "recipient_unverified": "Adrese nav apstiprināta",
    "site_url_invalid": "Portāla adrese nav derīga",
    "invoice_voided": "Rēķins anulēts",
    "invoice_credited": "Rēķinam piemērots kredīts",
    "evidence_integrity": "PDF pārbaude neizdevās",
    "delivery_changed": "Dati mainījušies. Pārbaudiet vēlreiz.",
    "delivery_audit_unavailable": "Piegādes reģistrēšana neizdevās",
}


class InvalidSelection(ValueError):
    pass


@dataclass(frozen=True)
class DeliveryRow:
    pk: int
    number: str
    month: str
    amount: str
    status: str
    label: str
    detail_url: str = ""
    recipient: str = ""
    sent_now: bool = False
    smtp: bool = False


def can_access(user):
    return delivery.delivery_enabled() and delivery.user_can_deliver(user)


def documents(status="all"):
    """Apply overview filters before pagination so exceptions remain discoverable."""
    voids = NativeInvoiceCorrection.objects.filter(
        document_id=OuterRef("pk"), kind=NativeInvoiceCorrection.Kind.VOID
    )
    scope = (
        NativeInvoiceDocument.objects.filter(series__in=local_series_scope())
        if settings.LOCAL_BILLING_ENABLED
        else NativeInvoiceDocument.objects.filter(series__regex=SERIES_PATTERN.pattern)
    )
    docs = (
        scope
        .select_related(
            "billing_record__member__guardian__parent_account", "delivery_attempt"
        )
        .defer("member_personal_id")
        .annotate(voided=Exists(voids))
        .order_by("-issue_date", "-pk")
    )
    if status in ("review", "attempted"):
        docs = docs.defer("pdf_bytes")
    if status == "review":
        states = NativeInvoiceDeliveryAttempt.Status
        return docs.filter(
            delivery_attempt__status__in=[
                states.PENDING,
                states.REJECTED,
                states.FAILED,
                states.UNKNOWN,
            ]
        )
    if status in ("unsent", "attempted"):
        return docs.filter(delivery_attempt__isnull=status == "unsent")
    return docs


def _row(doc, status, label, **kwargs):
    return DeliveryRow(
        pk=doc.pk,
        number=doc.number_display,
        month=doc.period_label,
        amount=format_money(doc.amount, doc.currency),
        status=status,
        label=label,
        detail_url=reverse("billing:native-delivery", args=[doc.pk]),
        **kwargs,
    )


def _history(doc, attempt, created=False):
    accepted = attempt.status == NativeInvoiceDeliveryAttempt.Status.ACCEPTED
    label = attempt.get_status_display()
    if attempt.outcome_code == "smtp_accepted":
        label = "SMTP serveris pieņēma"
    elif accepted:
        label = "Testa pasts pieņēma" if created else "Jau pieņemts testa pastā"
    return _row(doc, attempt.status, label, sent_now=created and accepted)


def _blocked(doc, reason):
    return _row(
        doc,
        "stale" if reason == "delivery_changed" else "blocked",
        LABELS.get(reason, "Piegāde nav pieejama"),
    )


def inspect_rows(docs, *, preview=False):
    """Only ready rows receive a fingerprint. List pages never show addresses."""
    rows = []
    selection = []
    pause = blocked_reason("delivery")
    for doc in docs:
        fingerprint = ""
        attempt = getattr(doc, "delivery_attempt", None)
        if attempt:
            row = _history(doc, attempt)
        elif doc.voided or pause:
            row = _blocked(doc, "invoice_voided" if doc.voided else pause)
        else:
            try:
                prepared = delivery.prepare(doc, allow_smtp=True)
            except delivery.DeliveryRejected as exc:
                row = _blocked(doc, exc.code)
            else:
                row = _row(
                    doc,
                    "ready",
                    "Īsts e-pasts (SMTP)" if prepared.smtp else "Gatavs testa piegādei",
                    smtp=prepared.smtp,
                    recipient=prepared.recipient if preview else "",
                )
                if preview:
                    fingerprint = prepared.fingerprint()
        rows.append(row)
        selection.append((doc.pk, fingerprint))
    return rows, selection


def preview_batch(values, actor):
    if not can_access(actor) or not 1 <= len(values) <= LIMIT:
        raise InvalidSelection
    if any(
        not v.isascii() or not v.isdecimal() or len(v) > 19 or not 0 < int(v) < 2**63
        for v in values
    ):
        raise InvalidSelection
    ids = list(dict.fromkeys(map(int, values)))
    docs = documents().in_bulk(ids)
    if len(docs) != len(ids):
        raise InvalidSelection
    rows, selection = inspect_rows((docs[pk] for pk in ids), preview=True)
    token = ""
    if any(fingerprint for _, fingerprint in selection):
        token = signing.dumps((actor.pk, selection), salt=SALT, compress=True)
    return rows, token


def confirm_batch(token, *, actor, request):
    if not can_access(actor):
        raise InvalidSelection
    try:
        user_id, selection = signing.loads(token, salt=SALT, max_age=MAX_AGE)
    except signing.BadSignature as exc:
        raise InvalidSelection from exc
    if user_id != actor.pk:
        raise InvalidSelection
    docs = documents().defer("pdf_bytes").in_bulk(pk for pk, _ in selection)
    results = []
    # Leave time for the response and for an in-flight SMTP submission.
    deadline = monotonic() + 12
    for pk, fingerprint in selection:
        doc = docs.get(pk)
        if doc is None:
            results.append(
                DeliveryRow(pk, "—", "—", "—", "stale", "Rēķins vairs nav pieejams")
            )
            continue
        attempt = getattr(doc, "delivery_attempt", None)
        if attempt:
            results.append(_history(doc, attempt))
        elif not fingerprint:
            results.append(_row(doc, "blocked", "Izlaists priekšskatījumā"))
        elif delivery.smtp_configured() and monotonic() >= deadline:
            results.append(_row(doc, "deferred", "Nav nosūtīts. Atlasiet vēlreiz."))
        else:
            results.append(_deliver_one(doc, fingerprint, actor, request))
    return results


def _deliver_one(doc, fingerprint, actor, request):
    try:
        attempt, created = delivery.deliver(
            doc, actor=actor, request=request, expected_fingerprint=fingerprint
        )
    except delivery.DeliveryRejected as exc:
        # A pause immediately after durable reservation leaves a pending intent.
        attempt = NativeInvoiceDeliveryAttempt.objects.filter(document=doc).first()
        return _history(doc, attempt) if attempt else _blocked(doc, exc.code)
    except Exception:
        # Settlement may have failed after the sink. Never expose the exception
        # (which could contain mail data) or infer that the message can be retried.
        return _row(doc, "error", "Pārbaudiet piegādes vēsturi")
    return _history(doc, attempt, created)
