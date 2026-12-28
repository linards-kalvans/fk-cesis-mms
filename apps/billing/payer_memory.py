"""Private, scoped identifiers for eligible payer accounts.

Store only keyed identifiers with explicit, revocable allocation support.
"""

import hashlib
import hmac
import re
from django.utils import timezone
from django.utils.crypto import salted_hmac, constant_time_compare


def payer_identifier(account: str, source: str, key: str) -> str | None:
    """Return a source-scoped identifier for a checksum-valid IBAN.

    Callers must obtain the account from an authorised verified statement row.
    Empty configuration disables recognition.
    """
    if not key or not source or not isinstance(account, str):
        return None
    iban = re.sub(r"\s+", "", account).upper()
    if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}", iban):
        return None
    # Enable only account formats with a validated country-specific length.
    if not re.fullmatch(
        r"(?:LV[0-9]{2}[A-Z]{4}[0-9A-Z]{13}|GB[0-9]{2}[A-Z]{4}[0-9]{14})", iban
    ):
        return None
    rearranged = iban[4:] + iban[:4]
    remainder = 0
    for char in rearranged:
        digits = char if char.isdigit() else str(ord(char) - 55)
        for digit in digits:
            remainder = (remainder * 10 + int(digit)) % 97
    if remainder != 1:
        return None
    payload = b"w2-payer-v1\0" + source.encode() + b"\0" + iban.encode()
    return hmac.new(key.encode(), payload, hashlib.sha256).hexdigest()


class Rejected(Exception):
    pass


def supported_members(receipt):
    return supported_members_for_source(
        receipt.source, getattr(receipt, "payer_digest", None)
    )


def supported_members_for_source(source: str, digest: str | None) -> dict[int, int]:
    from collections import defaultdict
    from . import native_reconciliation as ledger
    from .models import NativePayerLink

    if (
        not digest
        or not ledger.reconciliation_boundary_open()
        or source not in ledger.configured_sources()
    ):
        return {}
    links = NativePayerLink.objects.filter(
        source=source,
        digest=digest,
        revoked_at__isnull=True,
    ).select_related("receipt")
    support = defaultdict(set)
    for link in links:
        allocations = link.receipt.allocations.filter(
            created_at__lte=link.created_at,
            reversal__isnull=True,
            document__billing_record__member_id=link.member_id,
            document__corrections__isnull=True,
        ).select_related("document__billing_record")
        if any(
            ledger.document_eligible_for_receipt(
                a.document, a.document.billing_record, link.receipt
            )
            for a in allocations
        ):
            support[link.member_id].add(link.receipt_id)
    return {member: len(receipts) for member, receipts in support.items()}


def _audit(actor, link, action):
    from apps.core.models import AuditEvent

    AuditEvent.objects.create(
        action=AuditEvent.Action.NATIVE_PAYER_MEMORY,
        actor=actor,
        actor_label="",
        target_type="native_payer_link",
        target_id=str(link.pk),
        target_repr="payer link",
        metadata={"action": action},
        ip_address=None,
        user_agent="",
    )


def consent_token(actor, receipt):
    from .models import NativePayerLink

    evidence = list(
        receipt.allocations.filter(reversal__isnull=True)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    links = list(
        NativePayerLink.objects.filter(receipt=receipt)
        .order_by("pk")
        .values_list("pk", "created_at", "revoked_at")
    )
    state = (
        actor.pk,
        receipt.pk,
        getattr(receipt, "payer_digest", None),
        evidence,
        links,
    )
    return salted_hmac("w2.payer.consent", repr(state), algorithm="sha256").hexdigest()


def revoke_token(actor, link):
    return salted_hmac(
        "w2.payer.revoke", f"{actor.pk}/{link.pk}/{link.created_at}", algorithm="sha256"
    ).hexdigest()


def remember(actor, receipt_id, member_ids, *, token=None, renew=False):
    from django.db import transaction
    from . import (
        native_reconciliation as ledger,
        native_statement_import as bank,
        statement_details,
    )
    from .models import NativePaymentReceipt, NativePayerLink

    if (
        not ledger.reconciliation_boundary_open()
        or not ledger.user_can_allocate(actor)
        or not bank.statement_boundary_open()
        or not bank.user_can_import(actor)
    ):
        raise Rejected
    with transaction.atomic():
        from .models import NativePaymentAllocation

        pointers = list(
            NativePaymentAllocation.objects.filter(
                receipt_id=receipt_id,
                receipt__source__in=ledger.configured_sources(),
                reversal__isnull=True,
            ).values_list("document_id", "document__billing_record_id")
        )
        docs = sorted({doc for doc, _ in pointers})
        records = ledger._lock_affected_records(
            sorted({record for _, record in pointers})
        )
        ledger._lock_affected_documents(docs, records)
        ledger._lock_materialized_invoices(sorted(records))
        receipt = (
            NativePaymentReceipt.objects.select_for_update()
            .filter(
                pk=receipt_id, source__in=ledger.configured_sources(), currency="EUR"
            )
            .first()
        )
        if receipt is None or receipt.source not in bank.configured_accounts():
            raise Rejected
        statement_details.attach(actor, [receipt])
        digest = getattr(receipt, "payer_digest", None)
        if token is not None and not constant_time_compare(
            consent_token(actor, receipt), token
        ):
            raise Rejected
        members = set(member_ids)
        allocations = receipt.allocations.filter(
            reversal__isnull=True, document__corrections__isnull=True
        ).select_related("document__billing_record")
        if set(
            receipt.allocations.filter(reversal__isnull=True).values_list(
                "document_id", flat=True
            )
        ) != set(docs):
            raise Rejected
        valid = {
            a.document.billing_record.member_id
            for a in allocations
            if ledger.document_eligible_for_receipt(
                a.document, a.document.billing_record, receipt
            )
        }
        if not digest or not members or not members <= valid:
            raise Rejected
        ledger._require_operations_open()
        links = []
        for member in sorted(members):
            link, created = NativePayerLink.objects.get_or_create(
                receipt=receipt,
                member_id=member,
                defaults={"source": receipt.source, "digest": digest, "actor": actor},
            )
            if not created:
                if link.revoked_at is None and (not renew or link.digest != digest):
                    raise Rejected
                link.digest = digest
                link.revoked_at = None
                link.actor = actor
                link.created_at = timezone.now()
                link.save(update_fields=["digest", "revoked_at", "actor", "created_at"])
            _audit(actor, link, "remember")
            links.append(link)
        return links


def revoke(actor, link_id, *, token=None):
    from django.db import transaction
    from . import native_reconciliation as ledger, native_statement_import as bank
    from .models import NativePayerLink

    if (
        not ledger.reconciliation_boundary_open()
        or not ledger.user_can_allocate(actor)
        or not bank.statement_boundary_open()
        or not bank.user_can_import(actor)
    ):
        raise Rejected
    with transaction.atomic():
        link = (
            NativePayerLink.objects.select_for_update()
            .filter(
                pk=link_id,
                source__in=set(ledger.configured_sources())
                & set(bank.configured_accounts()),
                revoked_at__isnull=True,
            )
            .first()
        )
        if not link or (
            token is not None
            and not constant_time_compare(revoke_token(actor, link), token)
        ):
            raise Rejected
        ledger._require_operations_open()
        link.revoked_at = timezone.now()
        link.digest = ""
        link.save(update_fields=["revoked_at", "digest"])
        _audit(actor, link, "revoke")
