"""Synthetic, local-only test delivery of one issued native invoice (W2 D3).

The slice is deliberately small and explicit. One existing TEST-series native
invoice document is delivered to its *current* verified synthetic guardian —
never to a live recipient — through a hardwired in-memory mail sink. Nothing
here calls a provider, the queue, the payment state or SMTP.

Boundaries the acceptance contract depends on:

* :func:`delivery_enabled` is off by default and fails closed.
* :func:`recipient_for` and :func:`site_origin` derive the recipient and the
  only link from the database and ``settings.SITE_URL``. A caller can never
  supply a recipient, a link or an origin — the POST body is not read.
* :func:`send_test_message` is the single sink seam: it returns ``1`` for
  accepted, ``0`` for an uncertain result and raises on failure. It always uses
  Django's in-memory backend, whatever ``EMAIL_BACKEND`` is configured.
* :func:`reserve_intent` commits the delivery intent *and* its redacted audit in
  one outermost durable transaction, after re-reading the canonical recipient
  from the database, and before the sink is touched. An ambient (enclosing)
  transaction is refused rather than silently deferring that commit; the sink is
  never called inside a transaction or under a row lock. A repeated or
  concurrent confirmation reuses the one attempt and never sends twice, and a
  ``failed``/``unknown`` outcome is never retried automatically.
* :func:`parent_can_read` is the one access rule shared by the portal listing
  and the private parent download.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import cast
from urllib.parse import urlparse

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.core.validators import URLValidator
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import EmailVerificationCode, MagicLinkToken
from apps.billing.models import NativeInvoiceDeliveryAttempt, NativeInvoiceDocument
from apps.billing.native_issuance import SERIES_PATTERN
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent

logger = logging.getLogger(__name__)

# A distinct capability: ordinary view/change permission is not enough.
DELIVERY_PERMISSION = "billing.deliver_native_invoice"

# Only synthetic, never-deliverable addresses are accepted.
SYNTHETIC_DOMAIN = ".invalid"

SUBJECT_PREFIX = "FK Cēsis — vietējais testa rēķins"

MESSAGE_BODY = (
    "Sveiki!\n"
    "\n"
    "Šis ir vietējais sintētiskais testa rēķins {number} par {covered_month}.\n"
    "Pielikumā ir rēķina PDF. Maksājuma statuss nav pārbaudīts.\n"
    "\n"
    "Rēķinu var atvērt vecāku portālā: {link}\n"
    "\n"
    "Šis sūtījums ir paredzēts tikai vietējai testēšanai — tas nav nodots "
    "īstam adresātam.\n"
)


# Rejects illegal hostname characters (e.g. "bad|host") before the narrower
# origin/path/credential/port checks run below.
_HTTPS_URL_VALIDATOR = URLValidator(schemes=["https"])


class DeliveryRejected(Exception):
    """A controlled refusal raised before any side effect or send."""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class PreparedDelivery:
    """Freshly validated, server-derived delivery inputs (no open transaction)."""

    document: NativeInvoiceDocument
    recipient: str
    link: str
    pdf: bytes


# ---------------------------------------------------------------------------
# Configuration and authorization
# ---------------------------------------------------------------------------


def delivery_enabled() -> bool:
    """True only when the local test-delivery gate is explicitly enabled."""
    return bool(getattr(settings, "NATIVE_INVOICE_TEST_DELIVERY_ENABLED", False))


def user_can_deliver(user) -> bool:
    """True only for an authenticated, active staff user with the permission."""
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "is_staff", False)
        and user.has_perm(DELIVERY_PERMISSION)
    )


def is_test_document(document) -> bool:
    """True only inside the existing non-legal TEST-series boundary."""
    series = str(getattr(document, "series", "") or "").strip()
    return bool(SERIES_PATTERN.match(series)) and series.startswith("TEST-")


def delivery_allowed_for(document) -> bool:
    """The gate + TEST-series boundary shared by the listing and the download."""
    return delivery_enabled() and is_test_document(document)


def parent_can_read(document, account) -> bool:
    """One access rule for a delivered document, checked live per request.

    The gate must be on, the document must stay inside the TEST series, the
    account must be active, it must currently own the document through
    ParentAccount → Guardian → Member → BillingRecord, and the single delivery
    attempt must have been accepted by the synthetic sink. Anything else —
    including an inactive account holding an existing session — fails closed.
    """
    if not delivery_allowed_for(document):
        return False
    if account is None or not getattr(account, "is_active", False):
        return False
    owner = document.billing_record.member.guardian.parent_account
    if owner is None or not owner.is_active or owner.pk != account.pk:
        return False
    try:
        # An absent/invalid digest is not readable evidence: the listing must not
        # promise a link the download would refuse.
        canonical_pdf(document)
    except DeliveryRejected:
        return False
    return bool(
        NativeInvoiceDeliveryAttempt.objects.filter(
            document=document,
            status=NativeInvoiceDeliveryAttempt.Status.ACCEPTED,
        ).exists()
    )


# ---------------------------------------------------------------------------
# Server-derived recipient and link
# ---------------------------------------------------------------------------


def recipient_verified(account, email: str) -> bool:
    """True only with durable evidence that *this* address was verified.

    The address itself is the proof binding, so a different current address
    needs its own evidence. Accepted evidence (no new schema, no backfill):

    * a consumed ``EmailVerificationCode`` whose stored address matches the
      current normalized address, or
    * a consumed, account-bound claimed-email ``MagicLinkToken`` whose claimed
      address matches the same current address.

    An unconsumed record, a token issued for the account without a claimed
    address, or evidence for a previous address never counts.
    """
    if not email:
        return False
    if EmailVerificationCode.objects.filter(
        email__iexact=email, used_at__isnull=False
    ).exists():
        return True
    return bool(
        MagicLinkToken.objects.filter(
            account=account,
            claimed_email__iexact=email,
            used_at__isnull=False,
        ).exists()
    )


def recipient_for(document) -> str:
    """Resolve the current synthetic recipient from the canonical relations.

    Ownership is ParentAccount → Guardian → Member → BillingRecord → document.
    The account must be active, its address must sit under ``.invalid`` and it
    must carry durable verification evidence for that exact current address;
    anything else is refused before side effects.
    """
    account = document.billing_record.member.guardian.parent_account
    if account is None or not account.is_active:
        raise DeliveryRejected("recipient_unavailable", 409)
    email = str(account.email or "").strip().lower()
    local, separator, domain = email.partition("@")
    if (
        not separator
        or not local
        or not domain
        or "@" in domain
        or any(char.isspace() for char in email)
        or not domain.endswith(SYNTHETIC_DOMAIN)
        or len(domain) <= len(SYNTHETIC_DOMAIN)
    ):
        raise DeliveryRejected("recipient_not_synthetic", 422)
    if not recipient_verified(account, email):
        raise DeliveryRejected("recipient_unverified", 422)
    return email


def site_origin() -> str:
    """Return the normalized HTTPS ``SITE_URL`` origin, or fail closed.

    The scheme, host and *port* are all validated before any side effect: a
    nonnumeric, blank or out-of-range port and any parse error are refused
    exactly like a missing host or a non-HTTPS scheme. The origin is rebuilt
    from the validated host and port, so a malformed ``netloc`` can never leak
    into the message link.
    """
    raw = str(getattr(settings, "SITE_URL", "") or "").strip()
    try:
        # A full URL check first: it rejects illegal hostname characters
        # (``https://bad|host``), credentials-in-host forms and blank ports,
        # while keeping ``localhost`` and valid IPv6 literals valid.
        _HTTPS_URL_VALIDATOR(raw)
    except (ValidationError, ValueError):
        raise DeliveryRejected("site_url_invalid", 409) from None
    try:
        parsed = urlparse(raw)
        port = parsed.port
    except ValueError:
        # Nonnumeric / out-of-range port (or an unparseable URL).
        raise DeliveryRejected("site_url_invalid", 409) from None
    host = parsed.hostname
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        # A blank port ("https://host:") parses to ``None`` but is malformed.
        or parsed.netloc.endswith(":")
        or any(char.isspace() for char in host)
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise DeliveryRejected("site_url_invalid", 409)
    origin_host = f"[{host}]" if ":" in host else host
    return f"https://{origin_host}" + (f":{port}" if port is not None else "")


def portal_link(document) -> str:
    """The only link in the message: SITE_URL + the private parent download."""
    return site_origin() + str(
        reverse("billing:native-parent-download", args=[document.pk])
    )


def canonical_pdf(document) -> bytes:
    """Return the canonical PDF bytes, or fail closed on an integrity mismatch.

    An absent digest is treated exactly like a mismatch: without a recorded
    SHA-256 the bytes cannot be verified, so they are never served or attached.
    """
    pdf = bytes(document.pdf_bytes or b"")
    digest = hashlib.sha256(pdf).hexdigest()
    if not pdf or not document.sha256 or digest != document.sha256:
        raise DeliveryRejected("evidence_integrity", 409)
    return pdf


# ---------------------------------------------------------------------------
# Message and synthetic sink
# ---------------------------------------------------------------------------


def build_message(document, *, recipient=None, link=None, pdf=None) -> EmailMessage:
    """Build the one synthetic message: canonical PDF plus the single link."""
    recipient = recipient_for(document) if recipient is None else recipient
    link = portal_link(document) if link is None else link
    pdf = canonical_pdf(document) if pdf is None else pdf
    message = EmailMessage(
        subject=f"{SUBJECT_PREFIX} {document.number_display}",
        body=MESSAGE_BODY.format(
            number=document.number_display,
            covered_month=document.covered_month,
            link=link,
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[recipient],
    )
    message.attach(f"{document.number_display}.pdf", pdf, "application/pdf")
    return message


def send_test_message(message: EmailMessage) -> int:
    """Deliver one message to the hardwired synthetic sink.

    Returns ``1`` when the sink accepted the message and ``0`` for an
    uncertain result; raises when the sink fails. Django's in-memory backend is
    instantiated directly, so a configured SMTP (or any other) backend is never
    reached, and no network call is possible.
    """
    from django.core.mail.backends.locmem import EmailBackend

    if not isinstance(message, EmailMessage):
        raise TypeError("send_test_message expects an EmailMessage")
    backend = EmailBackend()
    return int(backend.send_messages([message]))


# ---------------------------------------------------------------------------
# Durable intent and outcome
# ---------------------------------------------------------------------------


def _fresh_document(document_pk: int) -> NativeInvoiceDocument:
    return cast(
        NativeInvoiceDocument,
        NativeInvoiceDocument.objects.select_related(
            "billing_record__member__guardian__parent_account",
            "billing_record__plan",
        ).get(pk=document_pk),
    )


def _audit_delivery(document, actor, request, outcome: str) -> bool:
    """Write one redacted delivery audit; True when it was recorded."""
    return (
        record_audit_event(
            action=str(AuditEvent.Action.NATIVE_INVOICE_DELIVERY),
            actor=actor,
            request=request,
            target=document,
            metadata={
                "series": document.series,
                "number": document.number,
                "covered_month": document.covered_month,
                "outcome": outcome,
            },
        )
        is not None
    )


def prepare(document, *, recipient=None, link=None, pdf=None) -> PreparedDelivery:
    """Validate every server-derived input from the given (fresh) document."""
    return PreparedDelivery(
        document=document,
        recipient=recipient_for(document) if recipient is None else recipient,
        link=portal_link(document) if link is None else link,
        pdf=canonical_pdf(document) if pdf is None else pdf,
    )


def reserve_intent(
    document_pk: int, *, actor=None, request=None
) -> tuple[NativeInvoiceDeliveryAttempt, bool, PreparedDelivery | None]:
    """Commit the intent (+its audit) durably, returning the reservation.

    The block is an *outermost durable* transaction: an enclosing transaction is
    refused instead of silently deferring the commit, so a durable intent and
    its redacted audit exist before the caller may touch the sink. Recipient,
    link and PDF bytes are re-derived from the freshly re-read canonical rows
    inside this transaction. The audit is part of the reservation — if it cannot
    be written the transaction rolls back and nothing is sent.

    A concurrent or repeated confirmation hits the one-to-one constraint and
    reuses the existing attempt, so the sink is touched at most once.
    """
    if transaction.get_connection().in_atomic_block:
        raise DeliveryRejected("ambient_transaction", 409)
    try:
        with transaction.atomic(durable=True):
            document = _fresh_document(document_pk)
            existing = NativeInvoiceDeliveryAttempt.objects.filter(
                document=document
            ).first()
            if existing is not None:
                return existing, False, None
            prepared = prepare(document)
            attempt = NativeInvoiceDeliveryAttempt.objects.create(
                document=document,
                status=NativeInvoiceDeliveryAttempt.Status.PENDING,
                requested_by=actor if getattr(actor, "pk", None) else None,
            )
            if not _audit_delivery(document, actor, request, "reserved"):
                # The reservation audit is part of reserving delivery: abort
                # (rolling the intent back) rather than send un-audited.
                raise DeliveryRejected("delivery_audit_unavailable", 409)
    except IntegrityError:
        return (
            NativeInvoiceDeliveryAttempt.objects.get(document_id=document_pk),
            False,
            None,
        )
    return attempt, True, prepared


def _settle(attempt, outcome: str, outcome_code: str) -> None:
    """Record the external fact, independently of any secondary audit."""
    NativeInvoiceDeliveryAttempt.objects.filter(pk=attempt.pk).update(
        status=outcome,
        outcome_code=outcome_code,
        finished_at=timezone.now(),
        updated_at=timezone.now(),
    )


def deliver(document, *, actor=None, request=None):
    """Perform the single synthetic delivery, returning ``(attempt, created)``.

    Capability, gate and TEST-series boundaries are re-checked here, not trusted
    from the view. Every refusal is raised before the intent row exists (and
    therefore before the sink is reached). The sink runs outside any transaction
    and any row lock. A sink exception or an uncertain result is recorded as
    ``failed``/``unknown`` and is never retried automatically; the attempt status
    is written even when its secondary audit cannot be.
    """
    if not delivery_enabled():
        raise DeliveryRejected("delivery_disabled", 404)
    if not user_can_deliver(actor):
        raise DeliveryRejected("delivery_forbidden", 403)
    if not is_test_document(document):
        raise DeliveryRejected("not_test_series", 409)

    attempt, created, prepared = reserve_intent(
        document.pk, actor=actor, request=request
    )
    if not created or prepared is None:
        return attempt, False

    try:
        outcome = send_test_message(
            build_message(
                prepared.document,
                recipient=prepared.recipient,
                link=prepared.link,
                pdf=prepared.pdf,
            )
        )
    except Exception:  # noqa: BLE001 — the sink boundary must never crash a request
        # Deliberately no recipient, no exception text and no stack trace: the
        # durable outcome code is the reviewable, redacted record.
        logger.warning("native invoice test delivery sink failed")
        _settle(attempt, NativeInvoiceDeliveryAttempt.Status.FAILED, "sink_exception")
        _audit_delivery(
            prepared.document, actor, request, NativeInvoiceDeliveryAttempt.Status.FAILED
        )
    else:
        if outcome == 1:
            _settle(
                attempt, NativeInvoiceDeliveryAttempt.Status.ACCEPTED, ""
            )
            status = NativeInvoiceDeliveryAttempt.Status.ACCEPTED
        else:
            _settle(
                attempt,
                NativeInvoiceDeliveryAttempt.Status.UNKNOWN,
                "sink_uncertain",
            )
            status = NativeInvoiceDeliveryAttempt.Status.UNKNOWN
        _audit_delivery(prepared.document, actor, request, status)

    attempt.refresh_from_db()
    return attempt, True
