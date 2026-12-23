"""Register the opt-in daily local invoice mail job without sending anything."""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django_q.models import Schedule

from apps.billing import native_delivery, scheduled_delivery


class Command(BaseCommand):
    help = "Register daily local invoice email at 09:00 Europe/Riga."

    def handle(self, *args, **options):
        if settings.TIME_ZONE != "Europe/Riga" or not scheduled_delivery.operator():
            raise CommandError("Check Riga time zone, local delivery configuration, staff grants and holds.")
        try:
            native_delivery.site_origin()
        except native_delivery.DeliveryRejected:
            raise CommandError("Set SITE_URL to the HTTPS portal origin.") from None
        now = timezone.localtime()
        start = now.replace(hour=9, minute=0, second=0, microsecond=0)
        if start <= now:
            start += timedelta(days=1)
        Schedule.objects.update_or_create(
            name="local-invoice-delivery",
            defaults={
                "func": "apps.billing.scheduled_delivery.dispatch",
                "kwargs": "{'q_options': {'sync': False}}",
                "schedule_type": Schedule.DAILY,
                "next_run": start,
                "repeats": -1,
            },
        )
        self.stdout.write("Daily local invoice delivery registered.")
