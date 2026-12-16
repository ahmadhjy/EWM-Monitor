import json
from datetime import date, timedelta
from unittest.mock import patch
from bs4 import BeautifulSoup

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .live_presence import current_presence
from .models import BrowserPageView, BrowserVisitor, LivePresence


@override_settings(TRAFFIC_STATS_ENABLED=True, SITE_INDEXING_ENABLED=True,
                   SITE_URL="https://elliottwavemonitor.com")
class LivePresenceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client.cookies["ewm_analytics_consent"] = "yes"
        self.payload = {"session": "a" * 32, "path": "/en/news/",
                        "referrer": "https://google.com/search?q=ewm"}

    def ping(self, **headers):
        with patch("content.live_presence.request_country", return_value="US"):
            return self.client.post(reverse("presence_ping"), json.dumps(self.payload),
                                    content_type="application/json", HTTP_USER_AGENT="Mozilla/5.0",
                                    **headers)

    def test_presence_requires_positive_analytics_consent(self):
        self.payload.update(path="/en/", view=self.get_view_token(), visitor="b" * 32)
        del self.client.cookies["ewm_analytics_consent"]
        self.assertEqual(self.ping(HTTP_ORIGIN="https://elliottwavemonitor.com").status_code, 204)
        self.client.cookies["ewm_analytics_consent"] = "no"
        self.assertEqual(self.ping(HTTP_ORIGIN="https://elliottwavemonitor.com").status_code, 204)
        self.assertFalse(LivePresence.objects.exists())
        self.assertFalse(BrowserPageView.objects.exists())
        self.assertFalse(BrowserVisitor.objects.exists())

    def test_one_active_tab_updates_without_retaining_token_or_ip(self):
        self.assertEqual(self.ping().status_code, 204)
        self.payload["path"] = "/en/gold-forecast/"
        self.assertEqual(self.ping().status_code, 204)
        self.assertEqual(LivePresence.objects.count(), 1)
        record = LivePresence.objects.get()
        self.assertNotEqual(record.session_hash, self.payload["session"])
        self.assertEqual(record.path, self.payload["path"])
        self.assertEqual(record.country, "US")
        self.assertEqual(record.referrer, "google.com")
        report = current_presence()
        self.assertEqual(report["active"], 1)
        self.assertEqual(report["pages"][0]["label"], "/en/gold-forecast/")
        self.assertEqual(report["countries"][0]["label"], "United States")

    def test_expiry_and_opt_out(self):
        self.ping()
        LivePresence.objects.update(last_seen=timezone.now() - timedelta(minutes=3))
        self.assertEqual(current_presence()["active"], 0)
        self.assertEqual(self.ping(HTTP_DNT="1").status_code, 204)
        self.assertEqual(current_presence()["active"], 0)

    def test_invalid_and_cross_site_requests(self):
        self.payload["session"] = "not-a-token"
        self.assertEqual(self.ping().status_code, 400)
        self.payload["session"] = "a" * 32
        self.assertEqual(self.ping(HTTP_ORIGIN="https://other.example").status_code, 403)
        self.assertFalse(LivePresence.objects.exists())

    def get_view_token(self, path="/en/", **headers):
        response = self.client.get(path, HTTP_USER_AGENT="Mozilla/5.0", **headers)
        grant = BeautifulSoup(response.content, "html.parser").select_one('meta[name="ewm-browser-view"]')
        return grant["content"] if grant else None

    def test_confirmations_deduplicate_per_page_and_visitors_per_period(self):
        self.payload.update(path="/en/", visitor="b" * 32)
        origin = "https://elliottwavemonitor.com"
        for day in (date(2026, 12, 11), date(2026, 12, 11), date(2026, 12, 12), date(2027, 1, 1)):
            with patch("content.browser_statistics.timezone.localdate", return_value=day):
                self.payload["view"] = self.get_view_token()
                self.assertEqual(self.ping(HTTP_ORIGIN=origin).status_code, 204)
                self.assertEqual(self.ping(HTTP_ORIGIN=origin).status_code, 204)
        self.assertEqual(BrowserPageView.objects.count(), 4)
        self.assertEqual(BrowserVisitor.objects.filter(period="day").count(), 3)
        self.assertEqual(BrowserVisitor.objects.filter(period="month").count(), 2)
        digests = list(BrowserVisitor.objects.values_list("digest", flat=True))
        self.assertEqual(len(set(digests)), 5)
        self.assertNotIn(self.payload["visitor"], digests)

    def test_confirmations_require_a_matching_signed_document_and_origin(self):
        self.payload.update(view=self.get_view_token(), visitor="b" * 32)
        self.ping(HTTP_ORIGIN="https://elliottwavemonitor.com")  # Wrong path.
        self.payload["path"] = "/en/"
        self.ping()  # Missing origin.
        self.ping(HTTP_ORIGIN="https://elliottwavemonitor.com", HTTP_SEC_GPC="1")
        self.assertFalse(BrowserPageView.objects.exists())
        self.assertIsNone(self.get_view_token(HTTP_DNT="1"))
        self.assertIsNone(self.get_view_token(path="/en/invalid-page-for-analytics/"))
        self.payload["visitor"] = None
        self.ping(HTTP_ORIGIN="https://elliottwavemonitor.com")
        self.assertEqual(BrowserPageView.objects.count(), 1)
        self.assertFalse(BrowserVisitor.objects.exists())

    def test_admin_endpoint_requires_staff_view_permission(self):
        url = reverse("admin:content_trafficdaily_live")
        self.assertEqual(self.client.get(url).status_code, 302)
        user = get_user_model().objects.create_user(username="staff", password="test-password", is_staff=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get(url).status_code, 403)
        user.user_permissions.add(Permission.objects.get(codename="view_trafficdaily", content_type__app_label="content"))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["active"], 0)
