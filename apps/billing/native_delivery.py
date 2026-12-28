"""Native invoice delivery. Manual retries stay synthetic.

Local and TEST-DEV profiles can deliver to verified owners via SMTP. Local
invoices can also go to staff-confirmed imported addresses. Synthetic
recipients always remain in the local sinks.

Boundaries the acceptance contract depends on:

* :func:`delivery_enabled` is off by default and fails closed.
* :func:`recipient_for` and :func:`site_origin` derive the recipient and the
  only link from the database and ``settings.SITE_URL``. A caller can never
  supply a recipient, a link or an origin — the POST body is not read.
* :func:`send_test_message` is the single sink seam: it returns ``1`` for
  accepted, ``0`` for an uncertain result and raises on failure. Both local sinks
  operate independently of ``EMAIL_BACKEND``.
* :func:`reserve_intent` commits the delivery intent *and* its redacted audit in
  one outermost durable transaction, after re-reading the canonical recipient
  from the database, and before the sink is touched. An ambient (enclosing)
  transaction is refused rather than silently deferring that commit; the sink is
  never called inside a transaction or under a row lock. A repeated or
  concurrent confirmation reuses the one attempt and never sends twice, and a
  ``failed``/``unknown`` outcome is never retried automatically.
* :func:`parent_can_read` is the one access rule shared by the portal listing
  and the private parent download.

Recovery (W2 D3 follow-up) is explicit, permissioned and never automatic:

* :class:`VerifiedSinkRejection` is the deterministic test seam for a *proven*
  pre-acceptance refusal. Only that outcome — never an exception, a missing
  acknowledgement or a crash — makes an attempt retryable.
* :func:`retry_attempt` re-reserves the one durable intent, its history row and
  its redacted audit in a committed outermost transaction (row-locked, so two
  concurrent requests cannot both reach the sink), revalidates the TEST series,
  the server-derived ``.invalid`` recipient, the approved ``SITE_URL`` link and
  the hash-verified canonical PDF, and only then calls the sink once. It stamps
  ``retried_at`` in that same transaction, so the original rejection may be
  retried **at most once** — a retry that is itself refused also consumes it,
  and the original ``requested_by`` is never overwritten. It re-stamps
  ``reserved_at``, so the stranded-pending threshold always ages the *current*
  reservation.
* :func:`close_attempt` closes an ambiguous attempt (or a stranded ``pending``
  one older than :data:`STRANDED_PENDING_DAYS`) without any send. A closure is
  a staff acknowledgement, never an acceptance: it grants no parent access. A
  legacy row without history first records its prior classification.
* :func:`_settle` commits the outcome and its history row atomically under the
  same row lock as closure and retry. A late ambiguous or rejected outcome
  never reopens a closed attempt and never downgrades an acceptance; a genuine
  late acceptance is preserved (and keeps the earlier closure in the history).
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from stat import S_IMODE
from typing import cast
from urllib.parse import urlparse
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.core.validators import URLValidator, validate_email
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils import timezone

from apps.accounts.models import EmailVerificationCode, MagicLinkToken
from apps.billing.controls import blocked_reason, under_public_root
from apps.billing.models import (
    BillingRecord,
    NativeInvoiceCorrection,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDeliveryEvent,
    NativeInvoiceDocument,
)
from apps.billing import native_issuance
from apps.billing.native_issuance import SERIES_PATTERN, configured_series, series_allowed
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent

logger = logging.getLogger(__name__)

# A distinct capability: ordinary view/change permission is not enough.
DELIVERY_PERMISSION = "billing.deliver_native_invoice"
# A separate capability for manual recovery. Closing an ambiguous attempt needs
# only this one; a retry can send, so it additionally needs DELIVERY_PERMISSION.
RECOVERY_PERMISSION = "billing.recover_native_invoice_delivery"

# Local-only recipient suffix.
SYNTHETIC_DOMAIN = ".invalid"

# The conservative stranded-pending threshold: a ``pending`` attempt younger
# than this may still be in flight (or its sink call may still be running), so
# it can neither be retried nor closed. After it, staff may explicitly close it
# without a send. Nothing here retries or closes automatically.
STRANDED_PENDING_DAYS = 30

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


class VerifiedSinkRejection(Exception):
    """A verified, pre-acceptance refusal raised by the deterministic sink seam.

    Only this typed outcome proves that nothing was accepted. Any other
    exception — and a missing or uncertain acknowledgement — is ambiguous and
    stays unresolvable by retry.
    """

    outcome_code = "sink_verified_rejection"


@dataclass(frozen=True)
class PreparedDelivery:
    """Freshly validated, server-derived delivery inputs (no open transaction)."""

    document: NativeInvoiceDocument
    recipient: str
    link: str
    pdf: bytes
    smtp: bool = False
    import_confirmation_id: int | None = None

    def fingerprint(self) -> str:
        """Bind a staff preview to this attachment, destination and ownership chain."""
        doc = self.document
        member = doc.billing_record.member
        state: tuple[object, ...] = (
            doc.pk, doc.billing_record_id, member.pk, member.guardian_id,
            member.guardian.parent_account_id, doc.number_display, doc.covered_month,
            str(doc.amount), doc.currency, doc.sha256, self.recipient, self.link, self.smtp,
        )
        if self.import_confirmation_id is not None:
            state += (self.import_confirmation_id,)
        return str(salted_hmac("w2.delivery.inputs", repr(state), algorithm="sha256").hexdigest())


# ---------------------------------------------------------------------------
# Configuration and authorization
# ---------------------------------------------------------------------------


def delivery_enabled() -> bool:
    if settings.LOCAL_BILLING_ENABLED:
        return smtp_configured()
    return bool(getattr(settings, "NATIVE_INVOICE_TEST_DELIVERY_ENABLED", False))


def _require_delivery_operation(*, send: bool = True) -> None:
    if not delivery_enabled():
        raise DeliveryRejected("delivery_disabled", 404)
    if reason := blocked_reason("delivery" if send else "operations"):
        raise DeliveryRejected(reason, 409)


def _staff_capability(user, permission: str) -> bool:
    """An authenticated, active staff account holding *permission*."""
    return bool(
        getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", False)
        and getattr(user, "is_staff", False)
        and user.has_perm(permission)
    )


def user_can_deliver(user) -> bool:
    """True only for an authenticated, active staff user with the permission."""
    if settings.LOCAL_BILLING_ENABLED:
        return _staff_capability(user, "billing.email_local_invoice")
    return _staff_capability(user, DELIVERY_PERMISSION)


def user_can_recover(user) -> bool:
    """True only for staff allowed to recover/close an ambiguous attempt."""
    if settings.LOCAL_BILLING_ENABLED:
        return _staff_capability(user, "billing.recover_local_invoice_delivery")
    return _staff_capability(user, RECOVERY_PERMISSION)


def user_can_use_delivery_surface(user) -> bool:
    """The page capability: either delivery or manual recovery."""
    return user_can_deliver(user) or user_can_recover(user)


def is_test_document(document) -> bool:
    """True only inside the existing non-legal TEST-series boundary."""
    series = str(getattr(document, "series", "") or "").strip()
    return bool(SERIES_PATTERN.match(series)) and series.startswith("TEST-")


def delivery_allowed_for(document) -> bool:
    if settings.LOCAL_BILLING_ENABLED:
        return delivery_enabled() and series_allowed(document.series)
    return delivery_enabled() and is_test_document(document)


def parent_can_read(document, account) -> bool:
    """Authorize a verified owner for an issued local PDF or accepted TEST PDF."""
    local = settings.LOCAL_BILLING_ENABLED
    eligible = (
        native_issuance.series_allowed(document.series)
        if local
        else delivery_allowed_for(document)
    )
    if not eligible:
        return False
    if account is None or not getattr(account, "is_active", False):
        return False
    member = document.billing_record.member
    owner = member.guardian.parent_account
    if owner is None or not owner.is_active or owner.pk != account.pk:
        return False
    if local:
        evidence = document.billing_record.external_membership or getattr(member, "external_membership", None)
        if evidence and (not evidence.owns(member) or not recipient_verified(owner, owner.email.strip().lower())):
            return False
    try:
        # An absent/invalid digest is not readable evidence: the listing must not
        # promise a link the download would refuse.
        canonical_pdf(document)
    except DeliveryRejected:
        return False
    if local:
        return True
    return bool(NativeInvoiceDeliveryAttempt.objects.filter(
        document=document,
        status=NativeInvoiceDeliveryAttempt.Status.ACCEPTED,
    ).exists())


# ---------------------------------------------------------------------------
# Server-derived recipient and link
# ---------------------------------------------------------------------------


def recipient_verified(account, email: str, *, issued_since=None) -> bool:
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
    window = (
        {"created_at__gte": issued_since, "used_at__gte": issued_since}
        if issued_since else {}
    )
    if EmailVerificationCode.objects.filter(
        email__iexact=email, used_at__isnull=False, **window
    ).exists():
        return True
    return bool(
        MagicLinkToken.objects.filter(
            account=account,
            claimed_email__iexact=email,
            **window,
            used_at__isnull=False,
        ).exists()
    )


def is_synthetic_recipient(email: str) -> bool:
    local, separator, domain = email.partition("@")
    return bool(
        separator
        and local
        and "@" not in domain
        and not any(char.isspace() for char in email)
        and domain.endswith(SYNTHETIC_DOMAIN)
        and len(domain) > len(SYNTHETIC_DOMAIN)
    )


def recipient_for_record(record) -> str:
    """Resolve the current synthetic recipient from the canonical relations.

    Ownership is ParentAccount → Guardian → Member → BillingRecord → document.
    The account must be active, its address must sit under ``.invalid`` and it
    must carry durable verification evidence for that exact current address;
    anything else is refused before side effects.
    """
    account = record.member.guardian.parent_account
    if account is None or not account.is_active:
        raise DeliveryRejected("recipient_unavailable", 409)
    email = str(account.email or "").strip().lower()
    if not is_synthetic_recipient(email):
        raise DeliveryRejected("recipient_not_synthetic", 422)
    if not recipient_verified(account, email):
        raise DeliveryRejected("recipient_unverified", 422)
    return email


def recipient_for(document) -> str:
    return recipient_for_record(document.billing_record)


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


def _smtp_message_id() -> str:
    host = urlparse(site_origin()).hostname
    assert host
    domain = f"[IPv6:{host}]" if ":" in host else host.encode("idna").decode("ascii").rstrip(".")
    return f"mms-{uuid4().hex}@{domain}"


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


def build_message(document, *, recipient=None, link=None, pdf=None, imported_recipient=False) -> EmailMessage:
    """Build the invoice message: canonical PDF plus the single link."""
    recipient = recipient_for(document) if recipient is None else recipient
    link = portal_link(document) if link is None else link
    pdf = canonical_pdf(document) if pdf is None else pdf
    subject = SUBJECT_PREFIX
    body = MESSAGE_BODY
    if settings.LOCAL_BILLING_ENABLED:
        subject = "FK Cēsis — rēķins"
        body = (
            "Sveiki!\n\nPielikumā ir rēķins {number} par {covered_month}.\n"
            "Rēķins vecāku portālā: {link}\n"
        )
        if imported_recipient:
            body += (
                "Lai piekļūtu portālam, apstipriniet šo e-pasta adresi. "
                "Dalībnieka reģistrācijas anketa nav jāaizpilda, lai skatītu rēķinus.\n"
            )
    message = EmailMessage(
        subject=f"{subject} {document.number_display}",
        body=body.format(
            number=document.number_display,
            covered_month=document.period_label,
            link=link,
        ),
        from_email=settings.INVOICE_FROM_EMAIL or settings.DEFAULT_FROM_EMAIL,
        to=[recipient],
    )
    message.attach(f"{document.number_display}.pdf", pdf, "application/pdf")
    return message


def send_test_message(message: EmailMessage) -> int:
    """Deliver one message to the hardwired synthetic sink.

    An explicitly configured private directory persists the exact MIME
    message for local rehearsal. Otherwise use Django's in-memory backend.
    Neither path uses the configured default email backend.
    """
    from django.core.mail.backends.locmem import EmailBackend

    if not isinstance(message, EmailMessage):
        raise TypeError("send_test_message expects an EmailMessage")
    if directory := _synthetic_mail_directory():
        _store_test_message(message, directory)
        return 1
    backend = EmailBackend()
    return int(backend.send_messages([message]))


def _synthetic_mail_directory() -> Path | None:
    configured = getattr(settings, "W2_TEST_MAIL_DIRECTORY", "")
    if configured == "":
        return None
    try:
        directory = Path(configured)
        directory_stat = directory.stat()
        if (
            directory.is_absolute()
            and directory == directory.resolve(strict=True)
            and not under_public_root(directory)
            and directory.is_dir()
            and S_IMODE(directory_stat.st_mode) == 0o700
            and directory_stat.st_uid == os.geteuid()
            and os.access(directory, os.W_OK | os.X_OK)
        ):
            return directory
    except (OSError, RuntimeError, TypeError, ValueError):
        pass
    raise DeliveryRejected("test_mail_directory_unsafe", 409)


def _store_test_message(message: EmailMessage, directory: Path) -> None:
    # Operators provision a dedicated directory before starting the process.
    # The temporary file is private and the complete MIME appears atomically.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(message.message().as_bytes())
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(temporary.with_suffix(".eml"))
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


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


def _locked_document(document_pk: int) -> NativeInvoiceDocument:
    """Lock the billing record then the document, in the shared D4/D5 order."""
    pointer = (
        NativeInvoiceDocument.objects.only("pk", "billing_record_id")
        .filter(pk=document_pk)
        .first()
    )
    if pointer is None:
        raise NativeInvoiceDocument.DoesNotExist("native invoice document")
    BillingRecord.objects.select_for_update().get(pk=pointer.billing_record_id)
    return cast(
        NativeInvoiceDocument,
        NativeInvoiceDocument.objects.select_for_update(of=("self",))
        .select_related(
            "billing_record__member__guardian__parent_account",
            "billing_record__plan",
        )
        .get(pk=document_pk),
    )


def _audit_delivery(document, actor, request, outcome: str, *, import_confirmation_id=None) -> bool:
    """Write one redacted delivery audit; True when it was recorded."""
    metadata = {
        "series": document.series,
        "number": document.number,
        "covered_month": document.covered_month,
        "outcome": outcome,
    }
    if import_confirmation_id is not None:
        metadata["import_confirmation_id"] = import_confirmation_id
    return (
        record_audit_event(
            action=str(AuditEvent.Action.NATIVE_INVOICE_DELIVERY),
            actor=actor,
            request=request,
            target=document,
            metadata=metadata,
        )
        is not None
    )


def dev_smtp_configured() -> bool:
    return not settings.LOCAL_BILLING_ENABLED and smtp_configured()


def smtp_configured() -> bool:
    if settings.LOCAL_BILLING_ENABLED:
        enabled = settings.W2_DELIVERY_ENABLED and bool(configured_series())
    else:
        enabled = settings.W2_DEV_SMTP_VERIFIED_FROM is not None and configured_series() == "TEST-DEV"
    return bool(
        enabled
        and settings.W2_NATIVE_ONLY is True
        and settings.DEBUG is False
        and settings.EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend"
        and settings.EMAIL_USE_TLS != settings.EMAIL_USE_SSL
    )


def _smtp_recipient(document) -> tuple[str, int | None]:
    """Resolve the exact recipient and optional staff confirmation."""
    member = document.billing_record.member
    account = member.guardian.parent_account
    email = str(account.email or "").strip().lower() if account else ""
    try:
        validate_email(email)
    except ValidationError:
        raise DeliveryRejected("recipient_unavailable", 422) from None
    if not (
        smtp_configured()
        and (series_allowed(document.series) if settings.LOCAL_BILLING_ENABLED else document.series == configured_series())
        and account and account.is_active
        and document.guardian_name == document.billing_record.member.guardian.display_name
        and document.member_name == document.billing_record.member.full_name
        and not is_synthetic_recipient(email)
        and not any(c in email for c in ',;<>:"\\')
    ):
        raise DeliveryRejected("recipient_unavailable" if settings.LOCAL_BILLING_ENABLED else "recipient_not_synthetic", 422)
    confirmation = document.billing_record.external_membership or getattr(member, "external_membership", None)
    if confirmation and not confirmation.owns(member):
        raise DeliveryRejected("recipient_unavailable", 422)
    if recipient_verified(account, email, issued_since=settings.W2_DEV_SMTP_VERIFIED_FROM):
        return email, None
    if settings.LOCAL_BILLING_ENABLED:
        if (
            confirmation is not None
            and document.billing_record.external_membership_id == confirmation.pk
            and confirmation.replaced_at is None
            and confirmation.confirmed_email == email
        ):
            return email, confirmation.pk
    raise DeliveryRejected("recipient_unverified", 422)


def prepare(document, *, recipient=None, link=None, pdf=None, allow_smtp=False) -> PreparedDelivery:
    """Validate every server-derived input from the given (fresh) document."""
    _synthetic_mail_directory()
    smtp = False
    import_confirmation_id = None
    if settings.LOCAL_BILLING_ENABLED:
        if not allow_smtp:
            raise DeliveryRejected("delivery_changed", 409)
        # This also runs again under the billing-record and document locks
        # before reserving a send. The original PDF still carries the old sum.
        correction = NativeInvoiceCorrection.objects.filter(
            document_id=document.pk,
        ).values_list("kind", flat=True).first()
        if correction:
            code = "invoice_voided" if correction == NativeInvoiceCorrection.Kind.VOID else "invoice_credited"
            raise DeliveryRejected(code, 409)
        recipient, import_confirmation_id = _smtp_recipient(document)
        smtp = True
    elif recipient is None:
        try:
            recipient = recipient_for(document)
        except DeliveryRejected as exc:
            if not allow_smtp or exc.code != "recipient_not_synthetic":
                raise
            recipient, import_confirmation_id = _smtp_recipient(document)
            smtp = True
    if link is None:
        link = (
            site_origin() + str(reverse("registrations:start-registration"))
            if import_confirmation_id is not None
            else portal_link(document)
        )
    return PreparedDelivery(
        document=document,
        smtp=smtp,
        recipient=recipient,
        link=link,
        pdf=canonical_pdf(document) if pdf is None else pdf,
        import_confirmation_id=import_confirmation_id,
    )


def reserve_intent(
    document_pk: int, *, actor=None, request=None, expected_fingerprint: str | None = None,
    scheduled: bool = False,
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
    if not user_can_deliver(actor):
        raise DeliveryRejected("delivery_forbidden", 403)
    _require_delivery_operation()
    if transaction.get_connection().in_atomic_block:
        raise DeliveryRejected("ambient_transaction", 409)
    try:
        with transaction.atomic(durable=True):
            document = _locked_document(document_pk)
            if not delivery_allowed_for(document):
                raise DeliveryRejected("not_test_series", 409)
            if NativeInvoiceCorrection.objects.filter(
                document_id=document.pk,
                kind=NativeInvoiceCorrection.Kind.VOID,
            ).exists():
                raise DeliveryRejected("invoice_voided", 409)
            existing = NativeInvoiceDeliveryAttempt.objects.filter(
                document=document
            ).first()
            if existing is not None:
                return existing, False, None
            prepared = prepare(document, allow_smtp=expected_fingerprint is not None)
            if expected_fingerprint is not None and not constant_time_compare(
                prepared.fingerprint(), expected_fingerprint
            ):
                raise DeliveryRejected("delivery_changed", 409)
            _require_delivery_operation()
            if scheduled and document.series != configured_series():
                raise DeliveryRejected("delivery_changed", 409)
            attempt = NativeInvoiceDeliveryAttempt.objects.create(
                document=document,
                status=NativeInvoiceDeliveryAttempt.Status.PENDING,
                requested_by=actor if getattr(actor, "pk", None) else None,
                reserved_at=timezone.now(),
                outcome_code="smtp_reserved" if prepared.smtp else "",
                smtp_message_id=_smtp_message_id() if settings.LOCAL_BILLING_ENABLED else "",
            )
            _record_event(
                attempt, str(NativeInvoiceDeliveryEvent.Kind.RESERVED),
                outcome_code=attempt.outcome_code, actor=actor
            )
            outcome = "scheduled_reserved" if scheduled else "reserved"
            if not _audit_delivery(
                document, actor, request, outcome,
                import_confirmation_id=prepared.import_confirmation_id,
            ):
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


def _record_event(attempt, kind: str, *, outcome_code: str = "", actor=None):
    """Append one redacted history row to the durable intent."""
    return NativeInvoiceDeliveryEvent.objects.create(
        attempt=attempt,
        kind=kind,
        outcome_code=outcome_code,
        actor=actor if getattr(actor, "pk", None) else None,
    )


# Outcomes that are stored as history rows (and therefore rendered as tokens).
_EVENT_KINDS = {
    NativeInvoiceDeliveryAttempt.Status.REJECTED,
    NativeInvoiceDeliveryAttempt.Status.ACCEPTED,
    NativeInvoiceDeliveryAttempt.Status.FAILED,
    NativeInvoiceDeliveryAttempt.Status.UNKNOWN,
    NativeInvoiceDeliveryAttempt.Status.CLOSED,
}

# The history kind that names a status, used to preserve a legacy row's prior
# classification when closing an attempt that has no history rows yet.
_PRIOR_EVENT_KINDS = {
    NativeInvoiceDeliveryAttempt.Status.PENDING: str(
        NativeInvoiceDeliveryEvent.Kind.RESERVED
    ),
    NativeInvoiceDeliveryAttempt.Status.REJECTED: str(
        NativeInvoiceDeliveryEvent.Kind.REJECTED
    ),
    NativeInvoiceDeliveryAttempt.Status.ACCEPTED: str(
        NativeInvoiceDeliveryEvent.Kind.ACCEPTED
    ),
    NativeInvoiceDeliveryAttempt.Status.FAILED: str(
        NativeInvoiceDeliveryEvent.Kind.FAILED
    ),
    NativeInvoiceDeliveryAttempt.Status.UNKNOWN: str(
        NativeInvoiceDeliveryEvent.Kind.UNKNOWN
    ),
}


def _settle(attempt, outcome: str, outcome_code: str, actor=None) -> None:
    """Record the external fact atomically under the attempt's row lock.

    The same row lock that serializes :func:`close_attempt` and
    :func:`retry_attempt` also serializes settlement, so the state change and
    its history row commit together and an overlapping update can never
    interleave with a closure.

    Terminal rules (the evidence already recorded is never erased):

    * an acceptance is never downgraded by a late ambiguous or rejected result;
    * an explicitly closed attempt is never reopened by a late ambiguous or
      rejected result;
    * a *genuine late acceptance* does upgrade a closed attempt — the sink's own
      acknowledgement is the stronger evidence and the closure event stays in
      the history — but it never triggers another send or another retry.
    """
    with transaction.atomic():
        locked = (
            NativeInvoiceDeliveryAttempt.objects.select_for_update()
            .filter(pk=attempt.pk)
            .first()
        )
        if locked is None:
            return
        current = locked.status
        accepting = outcome == NativeInvoiceDeliveryAttempt.Status.ACCEPTED
        if accepting:
            if current == NativeInvoiceDeliveryAttempt.Status.ACCEPTED:
                return
        elif current in (
            NativeInvoiceDeliveryAttempt.Status.ACCEPTED,
            NativeInvoiceDeliveryAttempt.Status.CLOSED,
        ):
            return
        NativeInvoiceDeliveryAttempt.objects.filter(pk=locked.pk).update(
            status=outcome,
            outcome_code=outcome_code,
            finished_at=timezone.now(),
            updated_at=timezone.now(),
        )
        if outcome in _EVENT_KINDS:
            _record_event(
                locked, str(outcome), outcome_code=outcome_code, actor=actor
            )


def _send_and_record(attempt, prepared: PreparedDelivery, *, actor, request, scheduled=False) -> None:
    """Submit one message once, then persist the redacted outcome.

    Callers must have committed the reservation (and its audit) first and must
    not hold a transaction or a row lock here: the sink intentionally runs
    outside both. A typed :class:`VerifiedSinkRejection` is the only outcome
    that proves nothing was accepted; every other exception is ambiguous.
    """
    try:
        message = build_message(
            prepared.document,
            recipient=prepared.recipient,
            link=prepared.link,
            pdf=prepared.pdf,
            imported_recipient=prepared.import_confirmation_id is not None,
        )
        # A pause after reservation leaves the intent available for manual
        # review. A duplicate request cannot send the existing reservation.
        _require_delivery_operation()
        if prepared.smtp:
            fresh = prepare(_fresh_document(prepared.document.pk), allow_smtp=True)
            if not constant_time_compare(fresh.fingerprint(), prepared.fingerprint()):
                raise DeliveryRejected("delivery_changed", 409)
            if not settings.LOCAL_BILLING_ENABLED:
                message.body = (
                    f"TEST — {prepared.document.number_display}\n"
                    "Šis ir testa rēķins. Lūdzu, neveiciet maksājumu.\n"
                    f"Rēķins vecāku portālā: {prepared.link}\n"
                )
            _require_delivery_operation()
            if scheduled and fresh.document.series != configured_series():
                # Reservation is durable, but SMTP has definitely not started.
                _settle(
                    attempt, str(NativeInvoiceDeliveryAttempt.Status.REJECTED),
                    "year_changed_before_send", actor,
                )
                _audit_delivery(prepared.document, actor, request, "rejected")
                raise DeliveryRejected("delivery_changed", 409)
            # Bound socket waits independently of the login mail timeout.
            from django.core.mail.backends.smtp import EmailBackend

            message.connection = EmailBackend(timeout=5)
            if attempt.smtp_message_id:
                message.extra_headers["Message-ID"] = f"<{attempt.smtp_message_id}>"
            outcome = message.send()
        else:
            outcome = send_test_message(message)
    except DeliveryRejected:
        raise
    except VerifiedSinkRejection:
        # A *proven* pre-acceptance refusal: the only outcome an explicit staff
        # retry may act on. Still no recipient, exception text or stack trace.
        logger.warning("native invoice test delivery was refused before acceptance")
        _settle(
            attempt,
            str(NativeInvoiceDeliveryAttempt.Status.REJECTED),
            VerifiedSinkRejection.outcome_code,
            actor,
        )
        _audit_delivery(
            prepared.document,
            actor,
            request,
            str(NativeInvoiceDeliveryAttempt.Status.REJECTED),
        )
    except Exception:  # noqa: BLE001 — the sink boundary must never crash a request
        # Deliberately no recipient, no exception text and no stack trace: the
        # durable outcome code is the reviewable, redacted record.
        logger.warning("native invoice test delivery sink failed")
        _settle(
            attempt,
            str(NativeInvoiceDeliveryAttempt.Status.FAILED),
            "smtp_exception" if prepared.smtp else "sink_exception",
            actor,
        )
        _audit_delivery(
            prepared.document,
            actor,
            request,
            str(NativeInvoiceDeliveryAttempt.Status.FAILED),
        )
    else:
        if outcome == 1:
            _settle(
                attempt, str(NativeInvoiceDeliveryAttempt.Status.ACCEPTED),
                "smtp_accepted" if prepared.smtp else "", actor,
            )
            status = str(NativeInvoiceDeliveryAttempt.Status.ACCEPTED)
        else:
            _settle(
                attempt,
                str(NativeInvoiceDeliveryAttempt.Status.UNKNOWN),
                "smtp_uncertain" if prepared.smtp else "sink_uncertain",
                actor,
            )
            status = str(NativeInvoiceDeliveryAttempt.Status.UNKNOWN)
        _audit_delivery(prepared.document, actor, request, status)


def deliver(
    document, *, actor=None, request=None, expected_fingerprint: str | None = None,
    scheduled: bool = False,
):
    """Perform the single invoice delivery, returning ``(attempt, created)``.

    Capability, gate and active series boundaries are re-checked here, not trusted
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
    if not delivery_allowed_for(document):
        raise DeliveryRejected("not_test_series", 409)
    _require_delivery_operation()

    attempt, created, prepared = reserve_intent(
        document.pk, actor=actor, request=request, expected_fingerprint=expected_fingerprint,
        scheduled=scheduled,
    )
    if not created or prepared is None:
        return attempt, False

    _send_and_record(attempt, prepared, actor=actor, request=request, scheduled=scheduled)
    attempt.refresh_from_db()
    return attempt, True


# ---------------------------------------------------------------------------
# Recovery: an explicit retry of a proven rejection, an explicit closure
# ---------------------------------------------------------------------------


def reservation_moment(attempt):
    """When the attempt's *current* reservation was committed.

    The initial reservation sets ``reserved_at``; a retry re-sets it, so the
    threshold ages the live reservation rather than the original intent — a
    fresh retry of an old intent is never instantly "stranded". Rows created
    before ``reserved_at`` existed fall back to ``created_at``.
    """
    return getattr(attempt, "reserved_at", None) or attempt.created_at


def is_stranded(attempt) -> bool:
    """True only for a ``pending`` attempt older than the conservative threshold.

    A younger ``pending`` intent may still be in flight (or its sink call may
    still be running), so it is never treated as abandoned. The age is measured
    from the current reservation (:func:`reservation_moment`).
    """
    if attempt is None:
        return False
    if attempt.status != NativeInvoiceDeliveryAttempt.Status.PENDING:
        return False
    moment = reservation_moment(attempt)
    return bool(
        moment is not None
        and moment <= timezone.now() - timedelta(days=STRANDED_PENDING_DAYS)
    )


def close_blocked_reason(attempt) -> str:
    """The refusal code that blocks a closure, or ``""`` when it is allowed.

    Only an ambiguous outcome (``failed``/``unknown``), a proven rejection or a
    stranded ``pending`` may be closed. An acceptance was already settled, a
    closed attempt stays closed, and a fresh ``pending`` is still in flight.
    """
    if attempt is None:
        return "unknown_attempt"
    status = attempt.status
    if status == NativeInvoiceDeliveryAttempt.Status.ACCEPTED:
        return "already_accepted"
    if status == NativeInvoiceDeliveryAttempt.Status.CLOSED:
        return "already_closed"
    if status == NativeInvoiceDeliveryAttempt.Status.PENDING and not is_stranded(
        attempt
    ):
        return "pending_not_stranded"
    return ""


def retry_allowed(attempt) -> bool:
    """True only for one still-unused retry of a *proven* pre-acceptance refusal.

    ``failed`` and ``unknown`` are ambiguous: a legacy row that merely says
    ``failed`` is deliberately not retryable, and neither is ``pending``. The
    original rejection may be retried at most once: ``retried_at`` is stamped
    in the committed reservation, so a retry that is itself rejected still
    consumes the one permitted retry and the same intent id can never invoke
    another send.
    """
    return bool(
        attempt is not None
        and attempt.status == NativeInvoiceDeliveryAttempt.Status.REJECTED
        and attempt.retried_at is None
    )


def recovery_actions(attempt, user) -> dict:
    """The capability- and state-gated manual actions the viewer may take."""
    recover = user_can_recover(user)
    return {
        "can_retry": (
            not settings.LOCAL_BILLING_ENABLED and recover
            and user_can_deliver(user) and retry_allowed(attempt)
        ),
        "can_close": recover and close_blocked_reason(attempt) == "",
    }


def _locked_attempt(document, attempt_id) -> NativeInvoiceDeliveryAttempt:
    """Re-read the one durable intent of *document* under a row lock.

    Locking is what makes two concurrent retries call the sink at most once:
    the second request blocks until the first has committed its reservation and
    then sees a status that no longer allows a retry.
    """
    try:
        pk = int(attempt_id)
    except (TypeError, ValueError):
        raise DeliveryRejected("unknown_attempt", 409) from None
    attempt = (
        NativeInvoiceDeliveryAttempt.objects.select_for_update()
        .filter(pk=pk, document=document)
        .first()
    )
    if attempt is None:
        raise DeliveryRejected("unknown_attempt", 409)
    return cast(NativeInvoiceDeliveryAttempt, attempt)


def retry_attempt(
    document_pk: int, *, attempt_id, actor=None, request=None
) -> NativeInvoiceDeliveryAttempt:
    """Explicitly retry a *proven* pre-acceptance rejection, at most once.

    Capability (recovery *and* delivery), gate, TEST boundary, recipient, link
    and canonical PDF are all re-validated server-side; nothing comes from the
    request. The single durable intent is re-reserved together with its redacted
    audit in a committed outermost transaction — after the row lock, and before
    the sink is touched. ``retried_at`` is stamped in that same transaction, so
    a repeat or a concurrent request (and any replay after the retry itself was
    rejected) can never invoke another send; a failed reservation audit rolls
    the whole reservation back. The original ``requested_by`` is preserved.
    """
    if not delivery_enabled():
        raise DeliveryRejected("delivery_disabled", 404)
    if not user_can_recover(actor):
        raise DeliveryRejected("recovery_forbidden", 403)
    if not user_can_deliver(actor):
        raise DeliveryRejected("delivery_forbidden", 403)
    if transaction.get_connection().in_atomic_block:
        raise DeliveryRejected("ambient_transaction", 409)

    with transaction.atomic(durable=True):
        document = _locked_document(document_pk)
        if settings.LOCAL_BILLING_ENABLED or not is_test_document(document):
            raise DeliveryRejected("not_test_series", 409)
        if NativeInvoiceCorrection.objects.filter(
            document_id=document.pk,
            kind=NativeInvoiceCorrection.Kind.VOID,
        ).exists():
            raise DeliveryRejected("invoice_voided", 409)
        attempt = _locked_attempt(document, attempt_id)
        if not retry_allowed(attempt):
            raise DeliveryRejected("retry_not_allowed", 409)
        # Re-derive every cleared input from the canonical rows again: a now
        # unverified address, a bad SITE_URL or a tampered PDF refuses here,
        # before the intent is re-reserved and before the sink.
        prepared = prepare(document)
        _require_delivery_operation()
        now = timezone.now()
        attempt.status = NativeInvoiceDeliveryAttempt.Status.PENDING
        attempt.outcome_code = ""
        attempt.finished_at = None
        attempt.reserved_at = now
        attempt.retried_at = now
        attempt.save(
            update_fields=[
                "status",
                "outcome_code",
                "finished_at",
                "reserved_at",
                "retried_at",
                "updated_at",
            ]
        )
        _record_event(
            attempt, str(NativeInvoiceDeliveryEvent.Kind.RESERVED), actor=actor
        )
        if not _audit_delivery(document, actor, request, "retry_reserved"):
            # The reservation audit is part of re-reserving delivery: abort
            # (rolling the reservation back) rather than send un-audited.
            raise DeliveryRejected("delivery_audit_unavailable", 409)

    _send_and_record(attempt, prepared, actor=actor, request=request)
    attempt.refresh_from_db()
    return attempt


def close_attempt(
    document_pk: int, *, attempt_id, actor=None, request=None
) -> NativeInvoiceDeliveryAttempt:
    """Close an ambiguous attempt explicitly, without any further send.

    A closure is a staff acknowledgement of the persisted outcome; it never
    fabricates an acceptance and therefore never grants parent access. The row
    is closed, its history recorded and its audit written in one committed
    transaction under the attempt row lock, and an accepted attempt is never
    overwritten. When a legacy row has no history yet, its prior classification
    is recorded first so closing never erases what it originally was.
    """
    if not delivery_enabled():
        raise DeliveryRejected("delivery_disabled", 404)
    if not user_can_recover(actor):
        raise DeliveryRejected("recovery_forbidden", 403)
    if transaction.get_connection().in_atomic_block:
        raise DeliveryRejected("ambient_transaction", 409)

    with transaction.atomic(durable=True):
        document = _fresh_document(document_pk)
        if not delivery_allowed_for(document):
            raise DeliveryRejected("not_test_series", 409)
        attempt = _locked_attempt(document, attempt_id)
        reason = close_blocked_reason(attempt)
        if reason:
            raise DeliveryRejected(reason, 409)
        _require_delivery_operation(send=False)
        if not attempt.events.exists():
            # A legacy row may predate the history table. Preserve its prior
            # classification as a history row before closing it, so closing
            # never erases what the attempt originally was.
            prior_kind = _PRIOR_EVENT_KINDS.get(attempt.status)
            if prior_kind:
                _record_event(
                    attempt,
                    prior_kind,
                    outcome_code=attempt.outcome_code,
                    actor=attempt.requested_by,
                )
        attempt.status = NativeInvoiceDeliveryAttempt.Status.CLOSED
        attempt.outcome_code = "closed_without_send"
        attempt.finished_at = timezone.now()
        attempt.save(
            update_fields=[
                "status",
                "outcome_code",
                "finished_at",
                "updated_at",
            ]
        )
        _record_event(
            attempt,
            str(NativeInvoiceDeliveryEvent.Kind.CLOSED),
            outcome_code="closed_without_send",
            actor=actor,
        )
        if not _audit_delivery(document, actor, request, "closed"):
            raise DeliveryRejected("delivery_audit_unavailable", 409)

    attempt.refresh_from_db()
    return attempt
