from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
import requests

from content.fundamentals import MARKET_SLUG, collect_snapshot, snapshot_regresses
from content.models import ForecastMarket


class Command(BaseCommand):
    help = "Refresh the EUR/USD fundamentals from official public data feeds."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Fetch and validate the data without saving.")
        parser.add_argument("--enable", action="store_true", help="Turn on EUR/USD automatic updates after a successful refresh.")

    def handle(self, *args, **options):
        if options["dry_run"] and options["enable"]:
            raise CommandError("Choose either --dry-run or --enable.")
        markets = ForecastMarket.objects.filter(category__slug=MARKET_SLUG, category__is_published=True)
        if not options["dry_run"] and not markets.filter(fundamentals_auto_update=True).exists():
            if not options["enable"]:
                self.stdout.write("Automatic EUR/USD fundamentals are disabled.")
                return
            if not markets.exists():
                raise CommandError("Create a Forecast market record for EUR/USD first.")

        try:
            with requests.Session() as session:
                snapshot = collect_snapshot(session, timezone.localdate())
        except (requests.RequestException, ValueError, TypeError, KeyError, ArithmeticError) as exc:
            raise CommandError(f"Could not refresh EUR/USD fundamentals: {exc}. Previous figures retained.") from exc

        if options["dry_run"]:
            for series, values in snapshot.items():
                self.stdout.write(f"{series}: {values}")
            return

        with transaction.atomic():
            market = markets.select_for_update(of=("self",)).first()
            if market is None or (not market.fundamentals_auto_update and not options["enable"]):
                self.stdout.write("Automatic EUR/USD fundamentals are disabled.")
                return
            if snapshot_regresses(market.fundamentals_snapshot, snapshot):
                raise CommandError("A feed returned older data. Previous figures retained.")
            market.fundamentals_snapshot = snapshot
            if options["enable"]:
                market.fundamentals_auto_update = True
                market.save(update_fields=["fundamentals_snapshot", "fundamentals_auto_update"])
            else:
                market.save(update_fields=["fundamentals_snapshot"])
        self.stdout.write(self.style.SUCCESS("EUR/USD fundamentals refreshed successfully."))
