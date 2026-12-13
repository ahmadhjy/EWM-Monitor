from datetime import timedelta
from bs4 import BeautifulSoup
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.utils import timezone, translation
from .models import Article, Category, ForecastIndicator, ForecastMarket, Page, SiteSettings
from .templatetags.content_extras import archive_content


class EditorialTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.news = Category.objects.create(name="News & Analysis", name_ar="الأخبار والتحليلات", slug="latest-news-and-analysis")
        cls.market = Category.objects.create(name="Gold Forecast", name_ar="توقعات الذهب", slug="gold-forecast", body="<p>English guide</p>")
        cls.education = Category.objects.create(name="Education", slug="education", nav_group="education")
        cls.stamp = timezone.now() - timedelta(days=1)
        for index in range(7):
            Article.objects.create(title=f"Forecast {index}", title_ar=f"توقع {index}", slug=f"forecast-{index}", category=cls.market, status="published", published_at=cls.stamp, body=f'<h1 id="outlook">Outlook</h1><p>Complete body {index}</p><a href="#outlook">Jump</a>', body_ar=f"<p>تحليل كامل {index}</p>")
        cls.report = Article.objects.create(title="News lead", title_ar="خبر رئيسي", body="<p>News</p>", body_ar="<p>خبر</p>", slug="news-lead", category=cls.news, status="published")
        cls.lesson = Article.objects.create(title="Education lesson", body="<p>Lesson</p>", slug="lesson", category=cls.education, status="published")
        Article.objects.create(title="Future report", body="<p>Not yet</p>", slug="future-report", category=cls.news, status="published", published_at=timezone.now() + timedelta(days=1))

    def test_home_sections_use_only_their_categories(self):
        response = self.client.get("/en/")
        self.assertEqual(response.context["featured"], self.report)
        self.assertEqual(len(response.context["forecasts"]), 7)
        self.assertEqual(list(response.context["education_articles"]), [self.lesson])
        soup = BeautifulSoup(response.content, "html.parser")
        self.assertNotIn("Forecast", soup.select_one(".news-gallery").get_text())
        self.assertNotIn("News lead", soup.select_one(".latest-forecasts").get_text())
        self.assertNotContains(response, "Future report")
        self.assertNotContains(self.client.get("/"), "Education lesson")
        self.assertNotContains(response, 'class="hero"')

    @override_settings(SITE_URL='https://elliottwavemonitor.com', SITE_INDEXING_ENABLED=True)
    def test_domain_launch_localizes_imported_self_canonicals(self):
        self.report.legacy_id = 991
        self.report.canonical_url = 'https://elliottwavemonitor.com/news-lead/'
        self.report.save()
        self.market.legacy_id = 992
        self.market.canonical_url = 'https://elliottwavemonitor.com/gold-forecast/'
        self.market.save()
        for prefix in ('/', '/en/'):
            for slug in ('news-lead', 'gold-forecast'):
                response = self.client.get(prefix + slug + '/')
                soup = BeautifulSoup(response.content, 'html.parser')
                self.assertEqual(soup.select_one('link[rel="canonical"]')['href'], 'https://elliottwavemonitor.com' + prefix + slug + '/')
                self.assertNotIn('noindex', response.get('X-Robots-Tag', ''))
        self.report.canonical_url = 'https://publisher.example/original-report/'
        self.report.save()
        soup = BeautifulSoup(self.client.get('/en/news-lead/').content, 'html.parser')
        self.assertEqual(soup.select_one('link[rel="canonical"]')['href'], self.report.canonical_url)

    @override_settings(SITE_INDEXING_ENABLED=True)
    def test_sitemap_respects_individual_noindex_settings(self):
        self.report.robots = 'noindex,follow'
        self.report.save()
        self.market.robots = 'noindex,nofollow'
        self.market.save()
        Page.objects.create(title='Privacy', slug='privacy-policy', body='<p>Policy</p>', robots='noindex,follow')
        Page.objects.create(title='Contact', slug='contact-us', body='<p>Contact</p>', robots='noindex,follow')
        sitemap = self.client.get('/sitemap.xml')
        self.assertEqual(sitemap.status_code, 200)
        for slug in ('news-lead', 'gold-forecast', 'privacy-policy', 'contact-us'):
            self.assertNotContains(sitemap, '/' + slug + '/')
        self.assertContains(sitemap, '/forecast-0/')
        self.assertContains(self.client.get('/en/privacy-policy/'), 'noindex,follow')

    def test_article_excerpts_stay_in_cards_and_metadata_not_reading_headers(self):
        article = Article.objects.get(slug='forecast-6')
        article.excerpt = 'Unique card summary'
        article.excerpt_ar = 'ملخص البطاقة فقط'
        article.meta_description = 'Dedicated SEO description'
        article.meta_description_ar = 'وصف خاص لمحركات البحث'
        article.save()
        for prefix, description, excerpt in (
            ('/en/', article.meta_description, article.excerpt),
            ('/', article.meta_description_ar, article.excerpt_ar),
        ):
            soup = BeautifulSoup(self.client.get(prefix + article.slug + '/').content, 'html.parser')
            self.assertFalse(soup.select('.article-standfirst'))
            self.assertNotIn(excerpt, soup.select_one('.article-hero').get_text())
            self.assertEqual(soup.select_one('meta[name="description"]')['content'], description)
            self.assertTrue(soup.select_one('[data-article-body]').get_text(strip=True))
            archive = BeautifulSoup(self.client.get(prefix + 'gold-forecast/?page=1').content, 'html.parser')
            self.assertNotIn(excerpt, archive.select_one('.news-gallery').get_text())
            self.assertIsNotNone(archive.select_one('.news-lead__link'))
            cards = BeautifulSoup(self.client.get(prefix + 'search/', {'q': excerpt}).content, 'html.parser')
            self.assertEqual(cards.select_one('.article-card__copy p').get_text(), excerpt)

    def test_news_gallery_has_twenty_stories_and_standard_pagination(self):
        for index in range(22):
            Article.objects.create(title=f"News {index}", title_ar=f"خبر {index}", slug=f"news-{index}", body="<p>News article body</p>", body_ar="<p>نص الخبر</p>", category=self.news, status="published", published_at=self.stamp)
        for prefix in ("/", "/en/"):
            response = self.client.get(prefix + "latest-news-and-analysis/")
            soup = BeautifulSoup(response.content, "html.parser")
            self.assertEqual(len(soup.select(".news-lead")), 1)
            self.assertEqual(len(soup.select(".news-small")), 19)
            self.assertEqual(len(soup.select(".latest-forecasts")), 1)
            self.assertEqual(len(soup.select("h1")), 1)
            self.assertEqual(soup.select_one('.news-pagination [rel="next"]')["href"], "?page=2")
            self.assertNotContains(response, "data-archive-feed")
            self.assertNotContains(response, "js/archive.js")
            self.assertNotContains(response, "News article body")
            second = self.client.get(prefix + "latest-news-and-analysis/?page=2")
            second_soup = BeautifulSoup(second.content, "html.parser")
            self.assertEqual(len(second_soup.select(".news-lead, .news-small")), 3)
            self.assertTrue(second_soup.select_one('link[rel="canonical"]')["href"].endswith("?page=2"))
            first_ids = {article.pk for article in response.context["articles"]}
            second_ids = {article.pk for article in second.context["articles"]}
            self.assertFalse(first_ids & second_ids)
            self.assertEqual(self.client.get(prefix + "latest-news-and-analysis/?page=3").status_code, 404)

    def test_forecast_dashboard_separates_weekly_outlook_and_published_analysis(self):
        market = ForecastMarket.objects.create(
            category=self.market, symbol="XAU/USD", weekly_chart="forecasts/gold.png",
            weekly_outlook="Weekly scenario", weekly_date=timezone.localdate(),
            target="123.45", fundamentals_date=timezone.localdate(),
            fundamentals_left="Gold", fundamentals_source="Example source",
        )
        ForecastIndicator.objects.create(market=market, label="Example indicator", first_value="2.5%")

        english = self.client.get("/en/gold-forecast/")
        self.assertEqual(english.context["latest_analysis"].slug, "forecast-6")
        self.assertEqual([a.slug for a in english.context["previous_analyses"]], ["forecast-5", "forecast-4", "forecast-3"])
        self.assertContains(english, "Weekly scenario")
        self.assertContains(english, "/media/forecasts/gold.png")
        dashboard = BeautifulSoup(english.content, "html.parser")
        self.assertEqual(dashboard.select_one("h1").get_text(strip=True), "Gold Forecast: Long-Term")
        self.assertEqual(
            [section.get("aria-labelledby") for section in dashboard.select(".forecast-dashboard__inner > section")][:3],
            ["forecast-market-title", "forecast-latest-heading", "forecasts-fundamentals"],
        )
        chart = dashboard.select_one(".forecast-chart img")
        self.assertEqual((chart["width"], chart["height"]), ("620", "620"))
        self.assertIsNone(dashboard.select_one("#forecast-at-a-glance, .forecast-more, .forecast-kicker"))
        self.assertContains(english, "Example indicator")
        self.assertContains(english, "2.5%")
        self.assertContains(english, 'href="?page=1"')
        self.assertNotContains(english, 'data-archive-feed')
        self.assertNotContains(self.client.get("/gold-forecast/"), "Weekly scenario")
        market.weekly_date = timezone.localdate() + timedelta(days=1)
        market.save()
        self.assertNotContains(self.client.get("/en/gold-forecast/"), "Weekly scenario")

    def test_forecast_archive_uses_market_cards_and_links_back_to_archive_page_one(self):
        for index in range(7, 23):
            Article.objects.create(
                title=f"Forecast {index}", title_ar=f"توقع {index}", slug=f"forecast-{index}",
                body="<p>Complete body</p>", body_ar="<p>تحليل كامل</p>", category=self.market,
                status="published", published_at=self.stamp,
            )
        for prefix in ("/", "/en/"):
            path = prefix + "gold-forecast/"
            first = self.client.get(path + "?page=1")
            second = self.client.get(path + "?page=2")
            for response, count in ((first, 20), (second, 3)):
                soup = BeautifulSoup(response.content, "html.parser")
                self.assertEqual(len(soup.select("h1")), 1)
                self.assertEqual(len(soup.select(".news-lead, .news-small")), count)
                self.assertIsNotNone(soup.select_one(".latest-forecasts"))
                self.assertNotContains(response, "data-archive-feed")
                self.assertNotContains(response, "js/archive.js")
                self.assertNotIn(self.report, list(response.context["articles"]))
                self.assertNotIn("Complete body", soup.select_one(".news-gallery").get_text())
            first_soup = BeautifulSoup(first.content, "html.parser")
            second_soup = BeautifulSoup(second.content, "html.parser")
            self.assertEqual(first_soup.select_one('.news-pagination [rel="next"]')["href"], "?page=2")
            self.assertEqual(second_soup.select_one('.news-pagination [rel="prev"]')["href"], path + "?page=1")
            self.assertTrue(second_soup.select_one('link[rel="canonical"]')["href"].endswith(path + "?page=2"))
            first_ids = {article.pk for article in first.context["articles"]}
            second_ids = {article.pk for article in second.context["articles"]}
            self.assertFalse(first_ids & second_ids)
            for invalid in ("0", "-1", "five", "3"):
                self.assertEqual(self.client.get(path + f"?page={invalid}").status_code, 404)

    def test_guide_languages_are_independent_and_optional(self):
        for url in ("/en/gold-forecast/", "/en/gold-forecast/?page=1"):
            guide = BeautifulSoup(self.client.get(url).content, "html.parser").select_one("details#market-guide")
            self.assertIsNotNone(guide)
            self.assertFalse(guide.has_attr("open"))
            self.assertIn("English guide", guide.get_text())
        self.assertNotContains(self.client.get("/gold-forecast/"), 'id="market-guide"')
        self.market.body_ar = "<p><br></p>"
        self.market.save()
        self.assertNotContains(self.client.get("/gold-forecast/"), 'id="market-guide"')
        self.market.body_ar = "<p>دليل السوق</p>"
        self.market.save()
        self.assertContains(self.client.get("/gold-forecast/"), 'id="market-guide"')
        self.assertNotContains(self.client.get("/gold-forecast/"), "English guide")

    def test_archive_namespaces_headings_and_inline_anchors(self):
        with translation.override("en"):
            html = archive_content('<h1 id="intro">Title</h1><a href="#intro">Jump</a><img src="/media/chart.png">', 42)
        self.assertIn('<h3 id="archive-42-intro">', html)
        self.assertIn('href="#archive-42-intro"', html)
        self.assertIn('loading="lazy"', html)

    def test_secondary_navigation_and_socials(self):
        settings = SiteSettings.load()
        settings.telegram_url = "https://t.me/testewm"
        settings.save()
        soup = BeautifulSoup(self.client.get("/en/").content, "html.parser")
        top = soup.select_one(".signal-bar")
        self.assertEqual(len(top.select(".market-watch a")), 5)
        self.assertIn("https://t.me/testewm", [a["href"] for a in top.select("a")])
        self.assertNotIn("Privacy", top.get_text())
        self.assertIn("Privacy policy", soup.select_one("footer").get_text())

    def test_imported_archive_canonical_uses_current_language_route(self):
        self.market.legacy_id = 999
        self.market.canonical_url = "https://elliottwavemonitor.com/category/gold-forecast/"
        self.market.save()
        response = self.client.get("/en/gold-forecast/")
        soup = BeautifulSoup(response.content, "html.parser")
        self.assertTrue(soup.select_one('link[rel="canonical"]')["href"].endswith("/en/gold-forecast/"))

    def test_editor_guide_fields_and_admin_remain_english(self):
        user = get_user_model().objects.create_superuser(username="editor-test", password="test-password-only")
        self.client.force_login(user)
        response = self.client.get(f"/admin/content/category/{self.market.pk}/change/")
        self.assertEqual(response.status_code, 200)
        for label in ("English archive title", "Arabic archive title", "English market guide (optional)", "Arabic market guide (optional)"):
            self.assertContains(response, label)
        self.assertContains(response, 'lang="en"')
        self.assertNotContains(response, '<html lang="ar"')

    def test_shared_sidebar_subscription_removal_and_forecast_sections(self):
        for route in ('/', '/en/', '/en/gold-forecast/', '/en/news-lead/', '/en/education/', '/en/latest-news-and-analysis/', '/en/search/?q=gold', '/en/contact-us/'):
            response = self.client.get(route)
            self.assertEqual(response.status_code, 200, route)
            soup = BeautifulSoup(response.content, 'html.parser')
            sidebar_count = 0 if route == '/en/gold-forecast/' else 1
            self.assertEqual(len(soup.select('aside.site-sidebar')), sidebar_count, route)
            self.assertFalse(soup.select('.newsletter-form, .newsletter-section, [data-guide-jump], .news-kicker'))
            self.assertTrue(soup.select('.forecast-meta time'))
        self.assertContains(self.client.get('/en/gold-forecast/'), 'class="forecast-latest"')

    def test_uploaded_logo_is_used_and_updates_without_code_changes(self):
        settings = SiteSettings.load()
        for filename in ('branding/client-logo.png', 'branding/revised-logo.png', 'branding/lOGO-SVG.gif'):
            settings.logo.name = filename
            settings.save()
            soup = BeautifulSoup(self.client.get('/en/').content, 'html.parser')
            for selector in ('.brand__logo--header', '.brand__logo--footer'):
                self.assertTrue(soup.select_one(selector)['src'].endswith(filename))
                self.assertIn('brand-logo-frame', soup.select_one(selector).parent.get('class'))

    def test_word_language_menu_and_mobile_menu_contents(self):
        soup = BeautifulSoup(self.client.get('/en/').content, 'html.parser')
        self.assertEqual([link.get('hreflang') for link in soup.select('.language-menu nav a')], ['ar', 'en'])
        self.assertFalse(soup.select('.language-menu img'))
        nav = soup.select_one('[data-navigation]')
        self.assertIn('mobile-menu-search', nav.find(recursive=False).get('class'))
        self.assertTrue(nav.select('.mobile-menu-socials'))
        self.assertIn('Trending:', soup.select_one('.market-watch').get_text())

    def test_footer_logo_is_independent_and_preserves_fallback(self):
        settings = SiteSettings.load()
        settings.logo.name = 'branding/client-logo.png'
        for filename in ('branding/footer/white-logo.png', 'branding/footer/revised-logo.webp'):
            settings.footer_logo.name = filename
            settings.save()
            for route in ('/', '/en/'):
                soup = BeautifulSoup(self.client.get(route).content, 'html.parser')
                self.assertTrue(soup.select_one('.brand__logo--header')['src'].endswith('branding/client-logo.png'))
                self.assertTrue(soup.select_one('.brand__logo--footer')['src'].endswith(filename))
                frame = soup.select_one('.brand-logo-frame--footer')
                self.assertIn('has-custom-logo', frame['class'])
                self.assertNotIn('is-uploaded', frame['class'])
        settings.footer_logo = ''
        settings.save()
        soup = BeautifulSoup(self.client.get('/en/').content, 'html.parser')
        self.assertTrue(soup.select_one('.brand__logo--footer')['src'].endswith('branding/client-logo.png'))
        settings.logo = ''
        settings.save()
        soup = BeautifulSoup(self.client.get('/en/').content, 'html.parser')
        self.assertTrue(soup.select_one('.brand__logo--footer')['src'].endswith('img/ewm-original.svg'))

    def test_footer_logo_field_is_available_in_english_admin(self):
        user = get_user_model().objects.create_superuser(username='footer-editor', password='test-password-only')
        self.client.force_login(user)
        settings = SiteSettings.load()
        response = self.client.get(f'/admin/content/sitesettings/{settings.pk}/change/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="footer_logo"')
        self.assertContains(response, 'Footer logo')
        self.assertContains(response, 'lang="en"')

    def test_home_education_limit_and_standard_education_archive(self):
        for index in range(23):
            Article.objects.create(title=f'Lesson {index}', slug=f'lesson-{index}', category=self.education, status='published', body='<p>Complete lesson content</p>')
        home = self.client.get('/en/')
        self.assertEqual(len(home.context['education_articles']), 3)
        soup = BeautifulSoup(home.content, 'html.parser')
        self.assertEqual(len(soup.select('.home-education .article-card')), 3)
        response = self.client.get('/en/education/')
        self.assertEqual(len(response.context['articles']), 20)
        self.assertNotContains(response, 'data-archive-feed')
        self.assertNotContains(response, 'js/archive.js')
        self.assertNotContains(response, 'archive-entry__body')
        self.assertEqual(len(self.client.get('/en/education/?page=2').context['articles']), 4)
