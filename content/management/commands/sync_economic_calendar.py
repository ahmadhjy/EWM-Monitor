from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from content.market_calendar import sync_calendar
from content.market_models import EconomicRelease


class Command(BaseCommand):
    help = "Refresh the economic calendar from official release schedules."

    def handle(self, *args, **options):
        counts = sync_calendar()
        if not EconomicRelease.objects.filter(scheduled_at__gte=timezone.now()).exists():
            raise CommandError("No upcoming economic releases could be loaded.")
        self.stdout.write(str(counts))
