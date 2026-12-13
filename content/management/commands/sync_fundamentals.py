from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
import requests
from zipfile import BadZipFile

from content.market_fundamentals import PROVIDERS, SYMBOLS, merge_snapshot, providers_for
from content.models import Category, ForecastMarket


class Command(BaseCommand):
    help = "Refresh forecast fundamentals from official public data feeds."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Fetch and validate the data without saving.")
        parser.add_argument("--enable", action="store_true", help="Create missing forecast records and enable verified feeds.")

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        enable = options["enable"]
        if dry_run and enable:
            raise CommandError("Choose either --dry-run or --enable.")

        categories = Category.objects.filter(is_published=True, slug__endswith="-forecast")
        if enable:
            for category in categories:
                ForecastMarket.objects.get_or_create(category=category, defaults={"symbol": SYMBOLS.get(category.slug, "")})

        markets = ForecastMarket.objects.filter(category__in=categories, category__slug__in=SYMBOLS).select_related("category")
        if dry_run:
            candidates = [(category.slug, None) for category in categories.filter(slug__in=SYMBOLS)]
        else:
            if not enable:
                markets = markets.filter(fundamentals_auto_update=True)
            candidates = [(market.category.slug, market.pk) for market in markets]

        provider_keys = tuple(dict.fromkeys(key for slug, _ in candidates for key in providers_for(slug)))
        today = timezone.localdate()
        feeds = {}
        with requests.Session() as session:
            for key in provider_keys:
                try:
                    feeds[key] = PROVIDERS[key](session, today)
                except (requests.RequestException, ValueError, TypeError, KeyError, ArithmeticError, AttributeError, StopIteration, BadZipFile) as exc:
                    self.stderr.write(f"{key}: {type(exc).__name__}.")

        failed = []
        refreshed = 0
        for slug, pk in candidates:
            if dry_run:
                snapshot, missing = merge_snapshot(slug, today, feeds, {})
                self.stdout.write(f"{slug}: {snapshot}")
            else:
                with transaction.atomic():
                    market = markets.select_for_update(of=("self",)).filter(pk=pk).first()
                    if market is None:
                        continue
                    snapshot, missing = merge_snapshot(slug, today, feeds, market.fundamentals_snapshot)
                    if snapshot and (snapshot != market.fundamentals_snapshot or not market.fundamentals_auto_update):
                        ForecastMarket.objects.filter(pk=pk).update(
                            fundamentals_snapshot=snapshot, fundamentals_auto_update=True,
                        )
                        refreshed += 1
            if missing:
                failed.append(f"{slug} ({', '.join(missing)})")

        if not dry_run:
            self.stdout.write(f"Refreshed {refreshed} forecast market(s).")
        if failed:
            raise CommandError(f"Previous figures retained where available for: {', '.join(failed)}.")
