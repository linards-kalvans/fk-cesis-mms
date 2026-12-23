"""Report a redacted first-cycle billing preview without changing records."""

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.billing.native_preflight import InvalidPreflightInput, preflight


class Command(BaseCommand):
    help = "Summarize selected first-cycle obligations without issuing or delivering invoices."

    def add_arguments(self, parser):
        parser.add_argument("--record-id", dest="record_ids", action="append", type=int, required=True)
        parser.add_argument("--from-month", required=True, help="First covered month in YYYY-MM format.")
        parser.add_argument("--issue-date", required=True, help="Proposed Riga issue date in YYYY-MM-DD format.")
        parser.add_argument("--include-next-month", action="store_true", help="Include the month following the issue date.")
        parser.add_argument("--upfront-due-day", type=int, default=10, help="Day of month for the separate upfront proposal.")

    def handle(self, *args, **options):
        standalone = not connection.in_atomic_block
        try:
            with transaction.atomic():
                if standalone and connection.vendor == "postgresql":
                    with connection.cursor() as cursor:
                        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                report = preflight(
                    options["record_ids"],
                    from_month=options["from_month"],
                    issue_date=options["issue_date"],
                    include_next_month=options["include_next_month"],
                    upfront_due_day=options["upfront_due_day"],
                )
        except InvalidPreflightInput as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(json.dumps(report, indent=2))
