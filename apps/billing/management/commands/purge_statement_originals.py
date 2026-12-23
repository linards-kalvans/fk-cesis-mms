from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.billing.models import NativeStatementOriginal


class Command(BaseCommand):
    help = "Delete expired statement originals, preserving ledger and import evidence."

    def handle(self, *args, **options):
        _, counts = NativeStatementOriginal.objects.filter(
            expires_at__lte=timezone.now()
        ).delete()
        count = counts.get(NativeStatementOriginal._meta.label, 0)
        self.stdout.write(f"Deleted {count} expired statement originals")
