from copy import deepcopy
from datetime import date
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, SimpleTestCase
from django.utils import timezone
from requests.exceptions import Timeout

from .fundamentals import us_inflation
from .models import Category, ForecastIndicator, ForecastMarket


SNAPSHOT = {
    "checked_on": "2026-12-01",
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

    @patch("content.management.commands.sync_fundamentals.collect_snapshot", return_value=SNAPSHOT)
    def test_enable_and_retain_manual_table(self, collect):
        call_command("sync_fundamentals", stdout=StringIO())
        collect.assert_not_called()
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

    @patch("content.management.commands.sync_fundamentals.collect_snapshot")
    def test_failed_or_older_refresh_keeps_last_snapshot(self, collect):
        self.market.fundamentals_auto_update = True
        self.market.fundamentals_snapshot = SNAPSHOT
        self.market.save()
        collect.side_effect = Timeout("Test provider timeout")
        with self.assertRaisesMessage(CommandError, "Previous figures retained"):
            call_command("sync_fundamentals", stdout=StringIO())
        collect.side_effect = None
        older = deepcopy(SNAPSHOT)
        older["euro_hicp"]["date"] = "2026-10-01"
        collect.return_value = older
        with self.assertRaisesMessage(CommandError, "A feed returned older data"):
            call_command("sync_fundamentals", stdout=StringIO())
        self.market.refresh_from_db()
        self.assertEqual(self.market.fundamentals_snapshot, SNAPSHOT)
