import json

from bs4 import BeautifulSoup
from django.core.management import call_command
from django.test import TestCase, override_settings

from .models import Page


@override_settings(SITE_URL="https://elliottwavemonitor.com", SITE_INDEXING_ENABLED=True)
class AboutUsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("publish_about_us")

    def test_bilingual_institutional_page_and_seo(self):
        paths = {"en": "/en/about-us/", "ar": "/about-us/"}
        for code, path in paths.items():
            with self.subTest(language=code):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "content/about_us.html")
                html = BeautifulSoup(response.content, "html.parser")
                self.assertEqual(html.html["dir"], "rtl" if code == "ar" else "ltr")
                self.assertEqual(html.select_one("main h1").get_text(), "من نحن" if code == "ar" else "About Us")
                self.assertEqual(len(html.select(".about-facts dt")), 5)
                self.assertEqual(len(html.select(".about-value-grid h3")), 6)
                self.assertEqual(len(html.select(".about-activity-grid h4")), 6)
                self.assertTrue(html.select_one('main a[href="mailto:info@elliottwavemonitor.com"]'))
                self.assertFalse(html.select_one("main aside"))
                self.assertTrue(html.select_one(f'footer a[href="{path}"]'))
                self.assertEqual(html.select_one('link[rel="canonical"]')["href"], "https://elliottwavemonitor.com" + path)
                for alternate, alt_path in paths.items():
                    self.assertEqual(html.select_one(f'link[hreflang="{alternate}"]')["href"], "https://elliottwavemonitor.com" + alt_path)
                schemas = [json.loads(script.string) for script in html.select('script[type="application/ld+json"]')]
                self.assertIn("AboutPage", [schema["@type"] for schema in schemas])
                self.assertNotIn("AnalysisNewsArticle", [schema["@type"] for schema in schemas])
                self.assertNotIn("V3.0", html.main.get_text())

    def test_page_is_listed_in_sitemap_and_republishing_preserves_edits(self):
        response = self.client.get("/sitemap.xml")
        self.assertContains(response, "about-us/")
        Page.objects.filter(slug="about-us").update(eyebrow="Editorial edit")
        call_command("publish_about_us")
        self.assertEqual(Page.objects.get(slug="about-us").eyebrow, "Editorial edit")
