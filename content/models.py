import html
import re
from pathlib import PurePosixPath

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.translation import get_language
from tinymce.models import HTMLField

from .market_models import EconomicRelease, MarketBar, MarketInsight, MarketQuote, MarketQuoteSample  # noqa: F401


BLOCK_END_TAGS = re.compile(r"</(?:p|div|h[1-6]|li|blockquote|figcaption|td|th)\s*>", re.IGNORECASE)


def content_text(value):
    """Return readable plain text from editor HTML without joining block elements."""
    spaced_html = BLOCK_END_TAGS.sub(" ", value or "")
    return " ".join(html.unescape(strip_tags(spaced_html)).split())


def word_excerpt(value, limit=15):
    words = content_text(value).split()
    if not words:
        return ""
    excerpt = " ".join(words[:limit])
    return f"{excerpt}…" if len(words) > limit else excerpt


def character_excerpt(value, limit=160):
    text = content_text(value)
    if len(text) <= limit:
        return text
    shortened = text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{shortened}…"


def localized_value(instance, field_name):
    if (get_language() or "ar").split("-")[0] == "ar":
        arabic_value = getattr(instance, f"{field_name}_ar", "")
        if arabic_value:
            return arabic_value
    return getattr(instance, field_name, "")


class SEOFields(models.Model):
    ROBOTS_CHOICES = [
        ("index,follow", "Index and follow"),
        ("noindex,follow", "Do not index; follow links"),
        ("noindex,nofollow", "Do not index or follow"),
    ]

    meta_title = models.CharField(
        max_length=70,
        blank=True,
        help_text="Aim for 50–60 characters. Falls back to the page title.",
    )
    meta_description = models.CharField(
        max_length=320,
        blank=True,
        help_text="Aim for 140–160 characters. Falls back to the excerpt.",
    )
    focus_keyword = models.CharField(max_length=120, blank=True)
    canonical_url = models.URLField(blank=True, help_text="Leave blank to use this page's public URL.")
    robots = models.CharField(max_length=24, choices=ROBOTS_CHOICES, default="index,follow")
    social_title = models.CharField(max_length=100, blank=True)
    social_description = models.CharField(max_length=240, blank=True)
    social_image = models.ImageField(upload_to="social/%Y/%m/", blank=True)

    class Meta:
        abstract = True

    @property
    def localized_seo_title(self):
        if localized_value(self, "meta_title"):
            return localized_value(self, "meta_title")
        for field_name in ("title", "name"):
            value = localized_value(self, field_name)
            if value:
                return value
        return getattr(self, "seo_title", "")

    @property
    def localized_seo_description(self):
        description = localized_value(self, "meta_description")
        if description:
            return description
        for field_name in ("excerpt", "short_description"):
            value = localized_value(self, field_name)
            if value:
                return character_excerpt(value, 160)
        return getattr(self, "seo_description", "")

    @property
    def localized_social_title(self):
        return localized_value(self, "social_title") or self.localized_seo_title

    @property
    def localized_social_description(self):
        return localized_value(self, "social_description") or self.localized_seo_description


class ArabicSEOFields(models.Model):
    meta_title_ar = models.CharField("Arabic SEO title", max_length=70, blank=True)
    meta_description_ar = models.CharField("Arabic meta description", max_length=320, blank=True)
    focus_keyword_ar = models.CharField("Arabic focus keyword", max_length=120, blank=True)
    social_title_ar = models.CharField("Arabic social title", max_length=100, blank=True)
    social_description_ar = models.CharField("Arabic social description", max_length=240, blank=True)

    class Meta:
        abstract = True


class SiteSettings(models.Model):
    site_name = models.CharField(max_length=100, default="Elliott Wave Monitor")
    tagline = models.CharField(
        max_length=180,
        default="Independent Elliott Wave forecasts, market structure and trading education.",
    )
    hero_title = models.CharField(max_length=180, default="See the market structure before the move")
    hero_text = models.TextField(
        default="Actionable Elliott Wave analysis across forex, commodities, crypto and global indices."
    )
    site_name_ar = models.CharField("Arabic site name", max_length=100, blank=True)
    tagline_ar = models.CharField("Arabic tagline", max_length=180, blank=True)
    hero_title_ar = models.CharField("Arabic hero title", max_length=180, blank=True)
    hero_text_ar = models.TextField("Arabic hero text", blank=True)
    logo = models.ImageField(upload_to="branding/", blank=True)
    footer_logo = models.ImageField(
        "Footer logo", upload_to="branding/footer/", blank=True,
        help_text="Optional logo for the dark footer. Use a tightly cropped, transparent PNG or WebP with white/light artwork. It fits within 168 × 77 px without stretching. Leave blank to keep the existing footer logo.",
    )
    default_social_image = models.ImageField(upload_to="branding/", blank=True)
    contact_email = models.EmailField(blank=True)
    telegram_url = models.URLField(blank=True)
    youtube_url = models.URLField(blank=True)
    x_url = models.URLField("X / Twitter URL", blank=True)
    instagram_url = models.URLField(blank=True)
    facebook_url = models.URLField(blank=True)
    linkedin_url = models.URLField(blank=True)
    footer_disclaimer = models.TextField(blank=True)
    footer_disclaimer_ar = models.TextField("Arabic footer disclaimer", blank=True)
    google_site_verification = models.CharField(max_length=160, blank=True)
    google_analytics_id = models.CharField(max_length=32, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Site settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        return super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Elliott Wave Monitor settings"

    @property
    def display_site_name(self):
        return localized_value(self, "site_name")

    @property
    def display_tagline(self):
        return localized_value(self, "tagline")

    @property
    def display_hero_title(self):
        return localized_value(self, "hero_title")

    @property
    def display_hero_text(self):
        return localized_value(self, "hero_text")

    @property
    def display_footer_disclaimer(self):
        return localized_value(self, "footer_disclaimer")


class Category(SEOFields, ArabicSEOFields):
    GROUP_CHOICES = [
        ("currencies", "Currencies Forecast"),
        ("commodities", "Commodities Forecast"),
        ("markets", "Other Markets"),
        ("education", "Education"),
    ]

    name = models.CharField(max_length=120)
    name_ar = models.CharField("Arabic name", max_length=120, blank=True)
    slug = models.SlugField(max_length=140, unique=True)
    short_description = models.TextField(blank=True)
    short_description_ar = models.TextField("Arabic short description", blank=True)
    body = HTMLField(blank=True, help_text="Evergreen introduction shown below the latest analysis.")
    body_ar = HTMLField("Arabic evergreen guide", blank=True, help_text="Arabic guide shown on the main-language page.")
    nav_group = models.CharField(max_length=24, choices=GROUP_CHOICES, default="markets")
    order = models.PositiveSmallIntegerField(default=0)
    featured_image = models.ImageField(upload_to="categories/%Y/%m/", blank=True)
    legacy_id = models.PositiveIntegerField(null=True, blank=True, unique=True)
    is_visible = models.BooleanField(default=True)
    is_published = models.BooleanField(default=True, help_text="Uncheck to unpublish the archive page in both languages. Its articles remain available independently.")

    class Meta:
        ordering = ["order", "name"]
        verbose_name_plural = "Categories"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("content_detail", kwargs={"slug": self.slug})

    @property
    def display_name(self):
        return localized_value(self, "name")

    @property
    def display_short_description(self):
        return localized_value(self, "short_description")

    @property
    def display_body(self):
        # A missing Arabic market guide must not expose its English counterpart.
        guide = self.body_ar if (get_language() or "ar").split("-")[0] == "ar" else self.body
        return guide if content_text(guide) or re.search(r"<(?:img|iframe)\b", guide or "", re.I) else ""

    @property
    def seo_title(self):
        return self.meta_title or self.name


class ForecastMarket(models.Model):
    category = models.OneToOneField(Category, on_delete=models.CASCADE, related_name="forecast_market")
    symbol = models.CharField(max_length=24, blank=True)
    weekly_chart = models.ImageField(upload_to="forecasts/%Y/%m/", blank=True)
    weekly_outlook = models.TextField("English technical outlook", blank=True)
    weekly_outlook_ar = models.TextField("Arabic technical outlook", blank=True)
    weekly_date = models.DateField("Weekly forecast date", blank=True, null=True)
    target = models.CharField(max_length=32, blank=True)
    invalidation = models.CharField(max_length=32, blank=True)
    update_policy = models.TextField("English forecast update policy", blank=True)
    update_policy_ar = models.TextField("Arabic forecast update policy", blank=True)
    fundamentals_left = models.CharField("First data column", max_length=60, blank=True)
    fundamentals_left_ar = models.CharField("First data column in Arabic", max_length=60, blank=True)
    fundamentals_right = models.CharField("Second data column", max_length=60, blank=True)
    fundamentals_right_ar = models.CharField("Second data column in Arabic", max_length=60, blank=True)
    fundamentals_date = models.DateField("Figures as of", blank=True, null=True)
    fundamentals_source = models.CharField("Data source", max_length=120, blank=True)
    fundamentals_source_url = models.URLField("Data source URL", blank=True)
    fundamentals_auto_update = models.BooleanField(
        "Use automatic fundamentals",
        default=False,
        help_text="Turning this off shows the manually entered figures below.",
    )
    fundamentals_snapshot = models.JSONField(default=dict, blank=True, editable=False)

    def __str__(self):
        return self.category.name


class ForecastIndicator(models.Model):
    market = models.ForeignKey(ForecastMarket, on_delete=models.CASCADE, related_name="indicators")
    label = models.CharField("English indicator label", max_length=100)
    label_ar = models.CharField("Arabic indicator label", max_length=100, blank=True)
    first_value = models.CharField(max_length=48)
    second_value = models.CharField(max_length=48, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return self.label


class Article(SEOFields, ArabicSEOFields):
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("published", "Published"),
        ("scheduled", "Scheduled"),
    ]

    title = models.CharField(max_length=220)
    title_ar = models.CharField("Arabic title", max_length=220, blank=True)
    slug = models.SlugField(max_length=240, unique=True)
    excerpt = models.TextField(
        blank=True,
        help_text="Used on cards and below the title. Leave blank to generate the first 15 words automatically.",
    )
    excerpt_ar = models.TextField(
        "Arabic excerpt",
        blank=True,
        help_text="Leave blank to generate the first 15 Arabic words when an Arabic body is present.",
    )
    body = HTMLField()
    body_ar = HTMLField("Arabic body", blank=True)
    category = models.ForeignKey(Category, related_name="articles", on_delete=models.PROTECT)
    additional_categories = models.ManyToManyField(Category, blank=True, related_name="additional_articles")
    author_name = models.CharField(max_length=100, default="EWM Team")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="draft", db_index=True)
    published_at = models.DateTimeField(default=timezone.now, db_index=True)
    featured_image = models.ImageField(upload_to="articles/%Y/%m/", blank=True)
    featured_image_url = models.URLField(blank=True, max_length=500)
    featured_image_alt = models.CharField(max_length=220, blank=True)
    featured_image_alt_ar = models.CharField("Arabic image alt text", max_length=220, blank=True)
    is_featured = models.BooleanField(default=False)
    is_trending = models.BooleanField(default=False)
    legacy_id = models.PositiveIntegerField(null=True, blank=True, unique=True)
    source_url = models.URLField(blank=True, max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-published_at"]
        indexes = [
            models.Index(fields=["status", "-published_at"]),
            models.Index(fields=["category", "status", "-published_at"]),
        ]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("content_detail", kwargs={"slug": self.slug})

    def save(self, *args, **kwargs):
        populated_fields = []
        if not (self.excerpt or "").strip():
            self.excerpt = word_excerpt(self.body, 15)
            populated_fields.append("excerpt")
        if not (self.author_name or "").strip():
            self.author_name = "EWM Team"
            populated_fields.append("author_name")
        if (self.body_ar or "").strip() and not (self.excerpt_ar or "").strip():
            self.excerpt_ar = word_excerpt(self.body_ar, 15)
            populated_fields.append("excerpt_ar")
        if kwargs.get("update_fields") is not None and populated_fields:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | set(populated_fields)
        result = super().save(*args, **kwargs)
        from .image_variants import featured_source_name, generate_featured_variants
        generate_featured_variants(featured_source_name(self))
        return result

    @property
    def image_url(self):
        return self.featured_image.url if self.featured_image else self.featured_image_url

    def _variant_url(self, variant):
        from .image_variants import featured_source_name
        source = featured_source_name(self)
        if not source:
            return self.featured_image_url
        path = PurePosixPath(source)
        name = f"{path.with_suffix('')}.{variant}.webp"
        if not default_storage.exists(name):
            return self.image_url
        return f"{settings.MEDIA_URL.rstrip('/')}/{str(name).lstrip('/')}"

    @property
    def card_image_url(self):
        return self._variant_url("card-hq")

    @property
    def hero_image_url(self):
        return self._variant_url("hero-hq")

    @property
    def article_mobile_image_url(self):
        return self._variant_url("article-mobile")

    @property
    def article_desktop_image_url(self):
        return self._variant_url("article-desktop")

    @property
    def mobile_image_url(self):
        return self._variant_url("mobile-hq")

    @property
    def compact_image_url(self):
        return self._variant_url("compact-hq")

    @property
    def seo_title(self):
        return self.meta_title or self.title

    @property
    def seo_description(self):
        return self.meta_description or character_excerpt(self.body, 160) or self.excerpt[:160]

    @property
    def has_arabic_translation(self):
        return bool((self.title_ar or "").strip() and (self.body_ar or "").strip())

    @property
    def display_title(self):
        return localized_value(self, "title")

    @property
    def display_excerpt(self):
        return localized_value(self, "excerpt")

    @property
    def display_body(self):
        return localized_value(self, "body")

    @property
    def display_featured_image_alt(self):
        return localized_value(self, "featured_image_alt")


class Page(SEOFields, ArabicSEOFields):
    title = models.CharField(max_length=180)
    title_ar = models.CharField("Arabic title", max_length=180, blank=True)
    slug = models.SlugField(max_length=200, unique=True)
    eyebrow = models.CharField(max_length=80, blank=True)
    eyebrow_ar = models.CharField("Arabic eyebrow", max_length=80, blank=True)
    excerpt = models.TextField(blank=True)
    excerpt_ar = models.TextField("Arabic excerpt", blank=True)
    body = HTMLField()
    body_ar = HTMLField("Arabic body", blank=True)
    featured_image = models.ImageField(upload_to="pages/%Y/%m/", blank=True)
    status = models.CharField(
        max_length=16,
        choices=[("draft", "Draft"), ("published", "Published")],
        default="published",
        db_index=True,
    )
    show_in_sitemap = models.BooleanField(default=True)
    legacy_id = models.PositiveIntegerField(null=True, blank=True, unique=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("content_detail", kwargs={"slug": self.slug})

    @property
    def display_title(self):
        return localized_value(self, "title")

    @property
    def display_eyebrow(self):
        return localized_value(self, "eyebrow")

    @property
    def display_excerpt(self):
        return localized_value(self, "excerpt")

    @property
    def display_body(self):
        return localized_value(self, "body")

    @property
    def seo_title(self):
        return self.meta_title or self.title


class MediaAsset(models.Model):
    title = models.CharField(max_length=180)
    file = models.ImageField(upload_to="library/%Y/%m/", blank=True)
    source_url = models.URLField(blank=True, max_length=500)
    alt_text = models.CharField(max_length=220, blank=True)
    caption = models.TextField(blank=True)
    credit = models.CharField(max_length=180, blank=True)
    legacy_id = models.PositiveIntegerField(null=True, blank=True, unique=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return self.title

    @property
    def image_url(self):
        return self.file.url if self.file else self.source_url


class MenuItem(models.Model):
    label = models.CharField(max_length=80)
    label_ar = models.CharField("Arabic label", max_length=80, blank=True)
    url = models.CharField(max_length=300, blank=True, help_text="Local path or full URL. Leave blank for a dropdown heading or coming-soon item.")
    group = models.CharField(
        max_length=24,
        choices=[("primary", "Primary navigation"), ("footer", "Footer navigation")],
        default="primary",
    )
    parent = models.ForeignKey("self", null=True, blank=True, related_name="children", on_delete=models.CASCADE)
    order = models.PositiveSmallIntegerField(default=0)
    open_in_new_tab = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["group", "order", "label"]

    def __str__(self):
        return self.label

    @property
    def display_label(self):
        return localized_value(self, "label")


class Redirect(models.Model):
    old_path = models.CharField(max_length=500, unique=True, help_text="Must start with /.")
    new_path = models.CharField(max_length=500)
    permanent = models.BooleanField(default=True)
    hits = models.PositiveIntegerField(default=0, editable=False)

    def __str__(self):
        return f"{self.old_path} → {self.new_path}"


class ContactMessage(models.Model):
    name = models.CharField(max_length=100)
    email = models.EmailField()
    subject = models.CharField(max_length=180)
    message = models.TextField()
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.subject} — {self.name}"


class NewsletterSubscriber(models.Model):
    email = models.EmailField(unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.email


class TrafficDaily(models.Model):
    date = models.DateField(db_index=True)
    path = models.CharField(max_length=300)
    language = models.CharField(max_length=2)
    device = models.CharField(max_length=12)
    referrer = models.CharField(max_length=253, default="Direct / unknown")
    views = models.PositiveBigIntegerField(default=1)
    country = models.CharField(max_length=2, blank=True, default="")

    class Meta:
        verbose_name = "Statistics"
        verbose_name_plural = "Statistics"
        default_permissions = ("view",)
        constraints = [models.UniqueConstraint(fields=("date", "path", "language", "device", "referrer", "country"), name="unique_traffic_daily_bucket")]


class BrowserPageView(models.Model):
    """One confirmation per document, with no reader or page identifier."""

    document = models.UUIDField(primary_key=True, editable=False)
    date = models.DateField(db_index=True)

    class Meta:
        default_permissions = ()


class BrowserVisitor(models.Model):
    """A distinct browser within one calendar day or month."""

    period = models.CharField(max_length=5)
    start = models.DateField(db_index=True)
    digest = models.CharField(max_length=64)

    class Meta:
        default_permissions = ()
        constraints = [models.UniqueConstraint(fields=("period", "start", "digest"), name="unique_browser_visitor_period")]


class LivePresence(models.Model):
    """Short lived, anonymous browser tab presence for the editor dashboard."""

    session_hash = models.CharField(max_length=64, unique=True)
    last_seen = models.DateTimeField(db_index=True)
    path = models.CharField(max_length=300)
    country = models.CharField(max_length=2, blank=True)
    referrer = models.CharField(max_length=253, default="Direct / unknown")

    class Meta:
        default_permissions = ()


class TelegramAnnouncement(models.Model):
    """One delivery record per article; edits must never create another post."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("sending", "Sending — review if stuck"),
        ("sent", "Sent"),
        ("failed", "Failed — will retry"),
        ("uncertain", "Outcome uncertain — check channel"),
        ("historical", "Historical — not sent"),
    ]
    article = models.OneToOneField(Article, on_delete=models.CASCADE, related_name="telegram_announcement")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="pending", db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    message_id = models.BigIntegerField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Telegram announcement"

    def __str__(self):
        return f"{self.article.title} — {self.get_status_display()}"
