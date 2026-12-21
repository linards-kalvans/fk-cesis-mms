"""Offline recovery evidence. A successful comparison never releases a hold."""

import hashlib
import hmac
import json
import os
from collections import Counter
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.billing.controls import blocked_reason, under_public_root
from apps.billing.models import (
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
    NativeInvoiceSequence,
    NativeStatementOriginal,
    RecoveryHold,
)
from apps.billing.native_corrections import outstanding
from apps.billing.statement_retention import decrypt


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tree_digest(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise CommandError("Missing or unsafe storage root")
    result = hashlib.sha256()
    for base, directories, files in os.walk(root, onerror=storage_error):
        for name in sorted(directories + files):
            path = Path(base, name)
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise CommandError("Unsafe storage entry")
            if path.is_file():
                with path.open("rb") as stream:
                    result.update(hashlib.file_digest(stream, "sha256").digest())
            result.update(os.fsencode(path.relative_to(root)) + b"\0")
        directories.sort()
    return result.hexdigest()


def storage_error(error):
    raise CommandError("Storage unavailable") from None


def canonical(value):
    if isinstance(value, bytes | memoryview):
        return digest(bytes(value))
    return str(value)


def fingerprint(model):
    result = hashlib.sha256()
    for row in model._base_manager.order_by("pk").values().iterator():
        result.update(
            json.dumps(row, sort_keys=True, default=canonical).encode() + b"\n"
        )
    return result.hexdigest()


def evidence():
    sequences = dict(NativeInvoiceSequence.objects.values_list("series", "last_number"))
    documents = {}
    for doc in NativeInvoiceDocument.objects.order_by("pk").iterator():
        raw = bytes(doc.pdf_bytes)
        if (
            not raw.startswith(b"%PDF-")
            or len(raw) != doc.file_size
            or digest(raw) != doc.sha256
            or sequences.get(doc.series, 0) < doc.number
        ):
            raise CommandError("Invoice evidence invalid")
        documents[str(doc.pk)] = [doc.number_display, doc.sha256, str(outstanding(doc))]
    for original in NativeStatementOriginal.objects.select_related(
        "statement"
    ).iterator():
        try:
            decrypt(original)
        except Exception:
            raise CommandError("Original or statement key invalid") from None

    # Cover identity, guardian ownership, agreements and access grants too.
    models = [
        model
        for label in (
            "billing",
            "accounts",
            "members",
            "agreements",
            "core",
            "auth",
            "contenttypes",
            "registrations",
            "documents",
        )
        for model in apps.get_app_config(label).get_models(include_auto_created=True)
        if not model._meta.proxy
    ]
    return {
        "version": 1,
        "tables": {m._meta.label: fingerprint(m) for m in models if m != RecoveryHold},
        "documents": documents,
        "delivery": dict(
            Counter(
                NativeInvoiceDeliveryAttempt.objects.values_list("status", flat=True)
            )
        ),
        "private": tree_digest(settings.PRIVATE_DOCUMENTS_ROOT),
        "media": tree_digest(settings.MEDIA_ROOT),
        "key_check": hmac.digest(
            settings.SECRET_KEY.encode(),
            json.dumps(
                [
                    "w2-checkpoint-v1",
                    settings.OCR_ENCRYPTION_KEY,
                    settings.W2_PAYER_KEY,
                    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS,
                ],
                sort_keys=True,
            ).encode(),
            "sha256",
        ).hex(),
    }


class Command(BaseCommand):
    help = "Offline comparison only. Stop writers first. No command releases a recovery hold."

    def add_arguments(self, parser):
        parser.add_argument(
            "action", choices=["status", "hold", "checkpoint", "verify"]
        )
        parser.add_argument("path", nargs="?")

    @transaction.atomic
    def handle(self, action, path, **options):
        if action == "hold":
            # Each guard SELECT retains ACCESS SHARE through its transaction.
            # Wait for admitted transactions before acknowledging the hold.
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute(
                        "LOCK TABLE billing_recoveryhold IN ACCESS EXCLUSIVE MODE"
                    )
            hold = RecoveryHold.objects.first() or RecoveryHold.objects.create()
            self.stdout.write(f"Recovery hold {hold.pk}")
            return
        if action == "status":
            self.stdout.write(
                f"native_only={settings.W2_NATIVE_ONLY} hold={RecoveryHold.objects.exists()}"
            )
            for scope in ("operations", "issuance", "delivery"):
                self.stdout.write(
                    f"{scope}={blocked_reason(scope) or 'additional gate clear'}"
                )
            return
        if not settings.W2_NATIVE_ONLY or not path:
            raise CommandError(
                "Native-only configuration and private evidence path required"
            )
        if (
            Path(path).absolute() != Path(path).resolve()
            or under_public_root(Path(path))
            or Path(path)
            .resolve()
            .is_relative_to(Path(settings.PRIVATE_DOCUMENTS_ROOT).resolve())
        ):
            raise CommandError("Keep evidence outside application storage")
        if action == "verify" and not RecoveryHold.objects.exists():
            raise CommandError("Missing restore interlock")
        payload = json.dumps(evidence(), sort_keys=True).encode()
        if action == "checkpoint":
            with os.fdopen(
                os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as stream:
                stream.write(payload)
            self.stdout.write(
                "Checkpoint captured. Keep digest independently: " + digest(payload)
            )
        elif not hmac.compare_digest(Path(path).read_bytes(), payload):
            raise CommandError(
                "Evidence mismatch. Keep closed and reconcile from independent evidence"
            )
        else:
            self.stdout.write(
                "Snapshot matches. Hold retained. Check later activity separately."
            )
