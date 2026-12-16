import time
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils import timezone

from content.market_calendar import sync_calendar
from content.market_data import QUOTE_INTERVAL, sync_quotes
from content.market_models import MarketQuoteSample


class Command(BaseCommand):
    help = "Sync public market quotes and official schedules for the local market preview."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true", help="Continue refreshing quotes and calendars.")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("The market preview requires the local development settings.")
        next_calendar = 0
        try:
            while True:
                started = time.monotonic()
                close_old_connections()
                count = sync_quotes()
                if started >= next_calendar:
                    calendar = sync_calendar()
                    MarketQuoteSample.objects.filter(observed_at__lt=timezone.now()-timedelta(days=7)).delete()
                    self.stdout.write(f"Quotes refreshed: {count}. Calendar rows checked by source: {calendar}")
                    next_calendar = started + (600 if None in calendar.values() else 3600)
                if not options["watch"]:
                    return
                time.sleep(max(1, QUOTE_INTERVAL - (time.monotonic() - started)))
        except KeyboardInterrupt:
            self.stdout.write("Market refresh stopped.")
