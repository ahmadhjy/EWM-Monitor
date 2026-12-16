import getpass
import os
import sys

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from content.market_data import INSTRUMENTS
from content.market_insights import build_evidence, create_brief
from content.market_models import EconomicRelease, MarketInsight


class Command(BaseCommand):
    help = "Generate a private preview of one event insight with the OpenAI Responses API."

    def add_arguments(self, parser):
        parser.add_argument("--instrument", default="eurusd", choices=INSTRUMENTS)
        parser.add_argument("--language", default="en", choices=("en", "ar"))
        parser.add_argument("--event", type=int, help="ID of a connected calendar release.")
        parser.add_argument("--series", help="Select the next release of this series, e.g. cpi.")
        parser.add_argument("--prompt-key", action="store_true", help="Read your API key without echoing or saving it.")
        parser.add_argument("--dry-run", action="store_true", help="Check evidence without calling OpenAI.")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("The market preview requires the local development settings.")
        item = INSTRUMENTS[options["instrument"]]
        events = EconomicRelease.objects.filter(country__in=item.regions)
        if options["series"]:
            events = events.filter(series=options["series"])
        event = (events.filter(pk=options["event"]).first() if options["event"] is not None
                 else events.filter(scheduled_at__gt=timezone.now(), high_impact=True).first())
        if event is None:
            raise CommandError("No matching calendar release. Run sync_market_preview or choose a connected release.")
        language = options["language"]
        evidence = build_evidence(item, event, language)
        self.stdout.write(f"{item.symbol} · {event.title} (calendar event {event.pk}) · {evidence['kind']}")
        if options["dry_run"]:
            self.stdout.write(f"Comparable historical moves: {evidence['comparable_price_moves_percentage'] or 'none available'}")
            self.stdout.write(f"Moves after this release (%): {evidence['current_price_move_percentage'] or 'none available'}")
            return
        if options["prompt_key"]:
            if not sys.stdin.isatty():
                raise CommandError("Open PowerShell directly to enter a key securely.")
            key = getpass.getpass("OpenAI API key (hidden): ").strip()
        else:
            key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not key:
            raise CommandError("Supply the key using --prompt-key or the OPENAI_API_KEY environment variable.")
        model = os.environ.get("OPENAI_MARKET_MODEL", "gpt-5-mini")
        try:
            body = create_brief(key, model, evidence)
        except requests.HTTPError as exc:
            raise CommandError(f"OpenAI returned HTTP {exc.response.status_code}. Check project billing, model access and key permissions.") from None
        except (requests.RequestException, ValueError):
            raise CommandError("Could not generate a complete OpenAI brief. Retry once the connection and model are available.") from None
        MarketInsight.objects.update_or_create(instrument=item.slug, event=event, language=language, kind=evidence["kind"],
                                               defaults={"model": model, "body": body})
        self.stdout.write(self.style.SUCCESS("Saved. Refresh the instrument page to read the brief."))
