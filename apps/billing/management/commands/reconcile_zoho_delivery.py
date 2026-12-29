"""Compare a private Zoho Delivery Logs export to local SMTP reservations."""

import csv
import json
import re
import sys
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models.functions import Coalesce

from apps.billing.models import NativeInvoiceDeliveryAttempt as Attempt
from apps.billing.native_issuance import configured_series, local_series_scope

RIGA = ZoneInfo("Europe/Riga")
MESSAGE_ID = re.compile(r"mms-[0-9a-f]{32}@[^@<>\s]+")
STATUSES = {"delivered", "bounced", "failed", "deferred", "rejected", "sent", "pending"}


def _midnight(value: str, *, following=False) -> datetime:
    try:
        day = date.fromisoformat(value)
        if day.isoformat() != value:
            raise ValueError
        if following:
            day += timedelta(days=1)
        return datetime.combine(day, time.min, RIGA)
    except (ValueError, OverflowError):
        raise CommandError("Use valid YYYY-MM-DD dates.") from None


def _provider_rows():
    # Keep only application IDs, allowlisted outcomes and CSV record positions.
    rows = defaultdict(list)
    ignored = 0
    try:
        reader = csv.reader(sys.stdin, strict=True)
        headers = [re.sub(r"[\s_-]", "", h.lstrip("\ufeff").lower()) for h in next(reader, [])]
        if headers.count("messageid") != 1 or headers.count("status") != 1:
            raise CommandError("Expected one MessageID and one Status column.")
        key, status = headers.index("messageid"), headers.index("status")
        for position, row in enumerate(reader, 2):
            if not row:
                continue
            if len(row) != len(headers):
                raise CommandError(f"Invalid column count at record {position}.")
            identifier = row[key].strip()
            if identifier.startswith("<") and identifier.endswith(">"):
                identifier = identifier[1:-1]
            if MESSAGE_ID.fullmatch(identifier):
                value = row[status].strip().lower()
                rows[identifier].append((position, value if value in STATUSES else "unknown"))
            else:
                ignored += 1
    except (csv.Error, UnicodeError, OSError):
        raise CommandError("Cannot read the UTF-8 delivery CSV.") from None
    return rows, ignored


class Command(BaseCommand):
    help = "Compare Zoho CSV on stdin to local attempts by inclusive Riga reservation dates."

    def add_arguments(self, parser):
        parser.add_argument("--from-date", required=True)
        parser.add_argument("--to-date", required=True)

    def handle(self, from_date, to_date, **options):
        if not settings.LOCAL_BILLING_ENABLED or not configured_series():
            raise CommandError("Local invoice configuration required.")
        start = _midnight(from_date)
        stop = _midnight(to_date, following=True)
        if start >= stop:
            raise CommandError("The end date must be on or after the start date.")
        provider, ignored = _provider_rows()
        attempts = Attempt.objects.annotate(
            reserved=Coalesce("reserved_at", "created_at")
        ).filter(
            document__series__in=local_series_scope(), reserved__gte=start, reserved__lt=stop
        ).order_by("pk").values_list("pk", "document_id", "status", "smtp_message_id")
        rows = []
        for pk, document_id, app, identifier in attempts.iterator():
            matches = provider.pop(identifier, [])
            statuses = [value for _, value in matches]
            if not identifier:
                result = "untracked"
            elif not matches:
                result = "missing"
            elif len(matches) > 1:
                result = "duplicate"
            elif app == Attempt.Status.ACCEPTED and statuses == ["delivered"]:
                result = "matched"
            else:
                result = "review"
            rows.append({
                "attempt_id": pk, "document_id": document_id, "app": app, "provider": statuses,
                "records": [position for position, _ in matches], "result": result,
            })
        self.stdout.write(json.dumps({
            "rows": rows, "provider_only": len(provider), "ignored_records": ignored,
            "provider_only_records": sorted(i for group in provider.values() for i, _ in group),
        }))
