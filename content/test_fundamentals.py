from copy import deepcopy
from datetime import date
from io import StringIO
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, SimpleTestCase
from django.utils import timezone
from requests.exceptions import Timeout

from .fundamentals import us_inflation
from .market_fundamentals import PROVIDERS
from .models import Category, ForecastIndicator, ForecastMarket


SNAPSHOT = {
    "checked_on": timezone.localdate().isoformat(),
    "fed": {"date": "2026-11-30", "value": "3.75%–4.00%"},
    "ecb": {"date": "2026-11-30", "value": "2.50%"},
    "us_cpi": {"date": "2026-09-01", "headline": "3.7%", "core": "2.6%"},
    "euro_hicp": {
        "date": "2026-11-01", "updated_at": "2026-12-01T11:00:00+01:00",
        "headline": "3.7%", "core": "2.4%",
        "headline_estimated": True, "core_estimated": True,
    },
}


class InflationFeedTests(SimpleTestCase):
    @patch("content.fundamentals.bls_index")
    def test_us_inflation_skips_a_month_without_previous_year_data(self, index):
        from decimal import Decimal

        october = date(2026, 10, 1)
        september = date(2026, 9, 1)
        prior_september = date(2025, 9, 1)
        index.side_effect = [
            {october: Decimal("338"), september: Decimal("103.7"), prior_september: Decimal("100")},
            {october: Decimal("340"), september: Decimal("102.6"), prior_september: Decimal("100")},
        ]
        self.assertEqual(us_inflation(None, date(2026, 12, 1)), SNAPSHOT["us_cpi"])


class FundamentalsSyncTests(TestCase):
    def setUp(self):
        category = Category.objects.create(slug="eurusd-forecast", name="EUR/USD Forecast")
        self.market = ForecastMarket.objects.create(
            category=category, fundamentals_left="US", fundamentals_date=timezone.localdate(),
            fundamentals_source="Manual source", weekly_outlook="Existing editorial text",
        )
        ForecastIndicator.objects.create(market=self.market, label="Manual rate", first_value="3.75%")
        self.feeds = {key: Mock(return_value=value) for key, value in SNAPSHOT.items() if key != "checked_on"}
        self.enterContext(patch.dict(PROVIDERS, self.feeds))

    def test_enable_and_retain_manual_table(self):
        call_command("sync_fundamentals", stdout=StringIO())
        self.feeds["fed"].assert_not_called()
        call_command("sync_fundamentals", enable=True, stdout=StringIO())
        self.market.refresh_from_db()
        self.assertTrue(self.market.fundamentals_auto_update)
        self.assertEqual(self.market.fundamentals_snapshot, SNAPSHOT)
        self.assertEqual(self.market.weekly_outlook, "Existing editorial text")
        self.assertEqual(self.market.indicators.get().label, "Manual rate")
        page = self.client.get("/en/eurusd-forecast/")
        self.assertContains(page, "Preliminary Eurostat estimate")
        self.assertContains(page, "2026-09")
        self.assertNotContains(page, "Manual rate")
        self.market.fundamentals_auto_update = False
        self.market.save(update_fields=["fundamentals_auto_update"])
        self.assertContains(self.client.get("/en/eurusd-forecast/"), "Manual rate")

    def test_failed_or_older_source_preserves_its_values_but_updates_the_rate(self):
        self.market.fundamentals_auto_update = True
        self.market.fundamentals_snapshot = SNAPSHOT
        self.market.save()
        new_rate = {"date": "2026-12-10", "value": "4.00%–4.25%"}
        self.feeds["fed"].return_value = new_rate
        self.feeds["euro_hicp"].side_effect = Timeout("Test provider timeout")
        with self.assertRaisesMessage(CommandError, "Previous figures retained"):
            call_command("sync_fundamentals", stdout=StringIO(), stderr=StringIO())
        self.feeds["euro_hicp"].side_effect = None
        older = deepcopy(SNAPSHOT)
        older["euro_hicp"]["date"] = "2026-10-01"
        self.feeds["euro_hicp"].return_value = older["euro_hicp"]
        with self.assertRaisesMessage(CommandError, "feed returned older data"):
            call_command("sync_fundamentals", stdout=StringIO())
        self.market.refresh_from_db()
        self.assertEqual(self.market.fundamentals_snapshot, dict(SNAPSHOT, fed=new_rate, partial=True))
        page = self.client.get("/en/eurusd-forecast/")
        self.assertContains(page, new_rate["value"])
        self.assertContains(page, "Some readings could not be refreshed")

    def test_fred_indicators_failure_does_not_block_bitcoin_rate(self):
        category = Category.objects.create(slug="btcusd-forecast", name="Bitcoin Forecast")
        market = ForecastMarket.objects.create(category=category, fundamentals_auto_update=True, fundamentals_snapshot={
            "checked_on": "2026-12-09", "observations": {
                "fed": SNAPSHOT["fed"], "DFII10": {"date": "2026-12-07", "value": "2.89%"},
            },
        })
        self.feeds["fed"].return_value = {"date": "2026-12-10", "value": "4.00%–4.25%"}
        with patch.dict(PROVIDERS, {"fred": Mock(side_effect=Timeout())}):
            with self.assertRaisesMessage(CommandError, "btcusd-forecast"):
                call_command("sync_fundamentals", stdout=StringIO(), stderr=StringIO())
        market.refresh_from_db()
        self.assertEqual(market.fundamentals_snapshot["observations"]["DFII10"]["value"], "2.89%")
        self.assertContains(self.client.get("/en/btcusd-forecast/"), "4.00%–4.25%")

    def test_unavailable_eurostat_does_not_block_cad_and_keeps_currency_order(self):
        from bs4 import BeautifulSoup

        category = Category.objects.create(slug="usdcad-forecast", name="USD/CAD Forecast")
        self.feeds["euro_hicp"].side_effect = Timeout()
        with patch.dict(PROVIDERS, {
            "bis": Mock(return_value={"CA": {"date": "2026-11-24", "value": "2.50%"}}),
            "oecd": Mock(return_value={"CAN": {"date": "2026-10-01", "value": "3.1%", "monthly": True}}),
        }):
            with self.assertRaisesMessage(CommandError, "eurusd-forecast"):
                call_command("sync_fundamentals", enable=True, stdout=StringIO(), stderr=StringIO())
        self.feeds["fed"].assert_called_once()
        self.assertTrue(ForecastMarket.objects.get(category=category).fundamentals_auto_update)
        self.market.refresh_from_db()
        self.assertTrue(self.market.fundamentals_snapshot["partial"])
        page = BeautifulSoup(self.client.get("/en/usdcad-forecast/").content, "html.parser")
        self.assertEqual([th.get_text(strip=True) for th in page.select(".forecast-table thead th")], ["Indicator", "US", "Canada"])
        self.assertIn("2.50%", page.select(".forecast-table tbody td")[1].get_text())
