"""Emit a safe, bounded inventory summary for legacy agreement reconciliation.

The output contains aggregate counts and a resume cursor only. It never emits
member identity, provider submission IDs, filenames or document content.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from apps.agreements.legacy_archive import (
    count_duplicate_external_id_groups,
    inventory_legacy_agreements,
)


class Command(BaseCommand):
    help = (
        "Summarise non-local agreements for legacy archive reconciliation "
        "without reading or printing document content."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument("--after-id", type=int, default=0, dest="after_id")
        parser.add_argument("--limit", type=int, default=100, dest="limit")

    def handle(self, *args, **options) -> None:
        after_id = int(options["after_id"])
        limit = int(options["limit"])
        if limit < 1:
            raise CommandError("--limit must be positive")
        page = inventory_legacy_agreements(after_id=after_id, limit=limit)
        summary = {
            "scanned": len(page.rows),
            # Archive presence is linked metadata, not proof that capture was
            # complete. Every count below is scoped to this page.
            "linked_archive_metadata": sum(
                1 for row in page.rows if row.archive_ids
            ),
            "unlinked_archive_metadata": sum(
                1 for row in page.rows if not row.archive_ids
            ),
            "multiple_linked_archives": sum(
                1 for row in page.rows if len(row.archive_ids) > 1
            ),
            "duplicate_external_id": count_duplicate_external_id_groups(
                external_ids=(row.external_id for row in page.rows)
            ),
            "missing_external_id": sum(
                1 for row in page.rows if not row.has_external_id
            ),
            "failed_sync": sum(
                1 for row in page.rows if row.external_error_code
            ),
            "next_cursor": page.next_cursor,
        }
        self.stdout.write(json.dumps(summary))
