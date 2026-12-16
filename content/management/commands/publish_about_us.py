from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from content.models import Article, Category, Page


class Command(BaseCommand):
    help = "Publish the approved bilingual institutional About Us page."

    @transaction.atomic
    def handle(self, *args, **options):
        slug = "about-us"
        if Article.objects.filter(slug=slug, status="published").exists() or Category.objects.filter(slug=slug, is_published=True).exists():
            raise CommandError("The About Us URL is already used by published content.")
        path = settings.BASE_DIR / "data" / "pages"
        page, created = Page.objects.get_or_create(slug=slug, defaults={
            "title": "About Us",
            "title_ar": "من نحن",
            "eyebrow": "About Elliott Wave Monitor",
            "eyebrow_ar": "عن Elliott Wave Monitor",
            "excerpt": "Discover Elliott Wave Monitor (EWM), an independent global financial intelligence platform combining financial journalism, market analysis, financial data, education, research and artificial intelligence.",
            "excerpt_ar": "تعرّف على Elliott Wave Monitor (EWM)، المنصة العالمية المستقلة للإعلام المالي وذكاء الأسواق، التي تجمع بين الصحافة المالية وتحليل الأسواق والبيانات المالية والتعليم والبحث والذكاء الاصطناعي.",
            "meta_title": "About Us",
            "meta_title_ar": "من نحن",
            "meta_description": "Meet Elliott Wave Monitor, an independent financial media platform covering global markets through journalism, market analysis, research and financial education.",
            "meta_description_ar": "تعرّف على Elliott Wave Monitor، المنصة المستقلة التي تغطي الأسواق العالمية بالصحافة المالية والتحليل والبحث والتثقيف المالي.",
            "body": (path / "about-us.en.html").read_text(encoding="utf-8").strip(),
            "body_ar": (path / "about-us.ar.html").read_text(encoding="utf-8").strip(),
            "status": "published",
            "show_in_sitemap": True,
            "robots": "index,follow",
        })
        if not created and page.status != "published":
            raise CommandError("An About Us draft already exists. Existing editorial content was preserved.")
        self.stdout.write(self.style.SUCCESS("Published About Us in English and Arabic." if created else "Preserved the published About Us page."))
