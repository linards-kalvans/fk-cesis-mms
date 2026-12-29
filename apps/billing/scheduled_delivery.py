"""Daily first delivery for issued local invoices. Never issue or retry here."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from django_q.tasks import async_task

from apps.billing import native_delivery as delivery
from apps.billing.controls import blocked_reason
from apps.billing.models import NativeInvoiceCorrection
from apps.billing.native_delivery_batch import documents
from apps.billing.native_issuance import configured_series


def operator():
    if not (
        settings.LOCAL_BILLING_ENABLED
        and settings.LOCAL_INVOICE_AUTO_ENABLED
        and settings.LOCAL_INVOICE_AUTO_USER_ID
        and delivery.smtp_configured()
    ) or blocked_reason("delivery"):
        return None
    actor = get_user_model().objects.filter(pk=settings.LOCAL_INVOICE_AUTO_USER_ID).first()
    return actor if delivery.user_can_deliver(actor) else None


def candidates():
    return documents("unsent").filter(
        # Prior years remain available for explicit staff delivery only.
        series=configured_series(), created_at__lte=timezone.now(), voided=False,
    ).exclude(corrections__kind=NativeInvoiceCorrection.Kind.CREDIT)


def dispatch() -> int:
    """Queue opaque IDs and keyed fingerprints only. Missed rows remain unsent."""
    actor = operator()
    if actor is None:
        return 0
    count = 0
    for doc in candidates().iterator(chunk_size=25):
        try:
            fingerprint = delivery.prepare(doc, allow_smtp=True).fingerprint()
        except delivery.DeliveryRejected:
            continue
        async_task("apps.billing.scheduled_delivery.send_one", doc.pk, actor.pk, fingerprint)
        count += 1
    return count


def send_one(document_id: int, operator_id: int, fingerprint: str) -> str:
    """Revalidate the schedule and reserved inputs before using the shared writer."""
    actor = operator()
    if actor is None or actor.pk != operator_id:
        return "held"
    doc = candidates().filter(pk=document_id).first()
    if doc is None:
        return "held"
    try:
        attempt, _ = delivery.deliver(doc, actor=actor, expected_fingerprint=fingerprint, scheduled=True)
    except delivery.DeliveryRejected:
        return "held"
    return str(attempt.status)
