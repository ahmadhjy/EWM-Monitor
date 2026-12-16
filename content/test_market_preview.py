from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from .market_calendar import fed_rate_range, parse_ics
from .market_data import INSTRUMENTS, store_quote
from .market_insights import create_brief, reactions
from .market_models import EconomicRelease, MarketBar, MarketQuote, MarketQuoteSample


class CalendarFeedTests(SimpleTestCase):
    def test_fed_statement_extracts_the_new_target_range(self):
        self.assertEqual(fed_rate_range("<p>The Committee decided to raise the target range for the federal funds rate "
                                       "by 1/4 percentage point to 4 to 4-1/4 percent.</p>"), "4–4-1/4%")

    def test_release_time_uses_eastern_dst_and_skips_cancelled_entries(self):
        payload = (
            "BEGIN:VEVENT\r\nUID:cpi\r\nDTSTART;TZID=US-Eastern:20260714T083000\r\n"
            "SUMMARY:Consumer Price\r\n  Index\\, July\r\nEND:VEVENT\r\n"
            "BEGIN:VEVENT\r\nUID:cancelled\r\nDTSTART:20260714T123000Z\r\nSUMMARY:Cancelled\r\n"
            "STATUS:CANCELLED\r\nEND:VEVENT\r\n"
        )
        self.assertEqual(list(parse_ics(payload)), [
            ("cpi", "Consumer Price Index, July", datetime(2026, 7, 14, 12, 30, tzinfo=UTC)),
        ])

    @patch("content.market_insights.requests.post")
    def test_responses_request_sends_bearer_key_and_disables_storage(self, post):
        post.return_value = Mock()
        post.return_value.json.return_value = {"status": "completed", "output": [
            {"type": "reasoning"}, {"type": "message", "content": [{"type": "output_text", "text": "Event brief"}]},
        ]}
        self.assertEqual(create_brief("test-key", "gpt-5-mini", {"language": "en"}), "Event brief")
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-key")
        self.assertIs(kwargs["json"]["store"], False)
        self.assertNotIn("test-key", kwargs["json"]["input"])


@override_settings(DEBUG=True)
class MarketPreviewTests(TestCase):
    def test_language_switch_preserves_market_page_and_calendar_filters(self):
        for path in ("/rates/", "/rates/currencies/eurusd/", "/economic-calendar/?impact=high&period=past"):
            self.assertEqual(self.client.get(path).context["alternate_en_url"], "http://testserver/en" + path)
            self.assertEqual(self.client.get("/en" + path).context["alternate_ar_url"], "http://testserver" + path)

    def test_older_quote_is_archived_without_replacing_latest_quote(self):
        asset = INSTRUMENTS["eurusd"]
        now = timezone.now()
        store_quote(asset, Decimal("1.1"), now)
        store_quote(asset, Decimal("1.2"), now-timedelta(seconds=120))
        store_quote(asset, Decimal("1.2"), now-timedelta(seconds=120))
        self.assertEqual(MarketQuote.objects.get(pk=asset.slug).price, Decimal("1.1"))
        self.assertEqual(MarketQuoteSample.objects.count(), 2)
        quote = self.client.get("/en/rates/quotes/").json()["quotes"][asset.slug]
        self.assertIs(quote["live"], True)

    @patch("content.market_insights.fetch_bars")
    def test_market_reactions_use_the_release_boundary_and_actual_saved_bars(self, fetch):
        stamp = datetime(2026, 1, 5, 14, 0, tzinfo=UTC)
        asset = INSTRUMENTS["eurusd"]
        self.make_event(stamp)
        for offset, price in ((-5, "1.000"), (10, "1.010"), (55, "0.995")):
            MarketBar.objects.create(instrument=asset.slug, interval=300, opened_at=stamp+timedelta(minutes=offset),
                                     open=price, high=price, low=price, close=price)
        self.assertEqual(reactions(asset, EconomicRelease.objects.get()), {"15": 1.0, "60": -0.5})
        fetch.assert_not_called()

    @patch("content.market_views.sync_bars")
    def test_chart_and_calendar_only_show_matching_instrument_and_events(self, sync):
        cache.clear()
        self.addCleanup(cache.clear)
        stamp = timezone.now() - timedelta(days=1)
        self.make_event(stamp)
        MarketBar.objects.create(instrument="eurusd", interval=3600, opened_at=stamp,
                                 open="1.1", high="1.2", low="1.0", close="1.12")
        response = self.client.get("/en/rates/currencies/eurusd/chart/?range=7d")
        self.assertEqual(len(response.json()["bars"]), 1)
        self.assertEqual(response.json()["events"][0]["title"], "Consumer price index")
        self.assertEqual(self.client.get("/en/rates/stocks/eurusd/").status_code, 404)
        response = self.client.get("/economic-calendar/?period=past&impact=high")
        self.assertContains(response, "مؤشر أسعار المستهلك")
        self.assertContains(response, 'content="noindex,nofollow,')

    @override_settings(DEBUG=False)
    def test_market_preview_stays_disabled_outside_local_development(self):
        self.assertEqual(self.client.get("/en/rates/").status_code, 404)

    @override_settings(DEBUG=False, MARKET_CALENDAR_ENABLED=True)
    def test_public_calendar_is_available_while_preview_rates_stay_private(self):
        self.assertEqual(self.client.get("/en/economic-calendar/").status_code, 200)
        self.assertEqual(self.client.get("/economic-calendar/").status_code, 200)
        self.assertEqual(self.client.get("/en/rates/").status_code, 404)

    def make_event(self, scheduled_at):
        return EconomicRelease.objects.create(source="BLS", source_id="test-cpi", source_url="https://www.bls.gov/cpi/",
                                              country="US", series="cpi", title="Consumer price index",
                                              title_ar="مؤشر أسعار المستهلك", scheduled_at=scheduled_at, high_impact=True)
