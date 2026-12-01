from django.conf import settings
from django.contrib import messages
from django.core.mail import EmailMessage
from django.core.cache import cache
from django.core.paginator import Paginator, InvalidPage
from django.utils.http import url_has_allowed_host_and_scheme
import hashlib
import logging
from urllib.parse import urlsplit
from django.db.models import Q
from django.http import Http404, HttpResponse, HttpResponsePermanentRedirect, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils import translation
from django.views.decorators.cache import cache_page
from django.views.decorators.http import require_POST

from .forms import ContactForm, NewsletterForm
from .market_fundamentals import SYMBOLS, fundamentals_context as automated_market_fundamentals
from .i18n import is_arabic, ui_text
from .models import Article, Category, NewsletterSubscriber, Page, Redirect, SiteSettings, localized_value


def form_rate_limited(request, purpose, limit):
    address = request.META.get("REMOTE_ADDR", "unknown")
    if settings.TRUST_PROXY_CLIENT_IP:
        address = request.META.get("HTTP_X_REAL_IP", address)
    key = f"form:{purpose}:{hashlib.sha256(address.encode()).hexdigest()}"
    if cache.add(key, 1, 600):
        return False
    try:
        return cache.incr(key) > limit
    except ValueError:
        return False


def published_articles():
    queryset = (
        Article.objects.filter(status="published", published_at__lte=timezone.now())
        .select_related("category")
        .prefetch_related("additional_categories")
        .order_by("-published_at", "-pk")
    )
    if is_arabic():
        queryset = queryset.exclude(title_ar="").exclude(body_ar="")
    return queryset


def page_context(request, obj=None, **extra):
    canonical = settings.SITE_URL + request.path
    if obj and getattr(obj, "canonical_url", "") and not is_arabic():
        old_url = urlsplit(obj.canonical_url)
        legacy_paths = {f"/{obj.slug}"}
        if isinstance(obj, Category):
            legacy_paths.add(f"/category/{obj.slug}")
        imported_self_url = (
            getattr(obj, "legacy_id", None)
            and old_url.hostname in {"elliottwavemonitor.com", "www.elliottwavemonitor.com"}
            and old_url.path.rstrip("/") in legacy_paths
            and not old_url.query
        )
        # WordPress self-canonicals predate the /en/ language prefix. Do not
        # consolidate the English edition into today's Arabic root route.
        if not imported_self_url:
            canonical = obj.canonical_url
    alternates = {}
    match = request.resolver_match
    if match and match.view_name:
        for code in ("ar", "en"):
            with translation.override(code):
                route = reverse(match.view_name, kwargs=match.kwargs or None, args=match.args or None)
            alternates[code] = settings.SITE_URL + route
    if isinstance(obj, Article) and not obj.has_arabic_translation:
        alternates["ar"] = ""
    return {
        "seo_object": obj,
        "canonical_url": canonical,
        "alternate_ar_url": alternates.get("ar", settings.SITE_URL + "/"),
        "alternate_en_url": alternates.get("en", settings.SITE_URL + "/en/"),
        **extra,
    }


def home(request):
    articles = published_articles()
    news = list(articles.filter(Q(category__slug="latest-news-and-analysis") | Q(additional_categories__slug="latest-news-and-analysis")).distinct()[:4])
    forecasts = articles.filter(Q(category__slug__endswith="-forecast") | Q(additional_categories__slug__endswith="-forecast")).distinct()[:7]
    education = articles.filter(Q(category__nav_group="education") | Q(category__slug="education") | Q(additional_categories__slug="education")).distinct()[:3]
    return render(
        request,
        "content/home.html",
        page_context(
            request,
            featured=news[0] if news else None,
            news_cards=news[1:],
            forecasts=forecasts,
            education_articles=education,
            is_home=True,
            page_title=("توقعات موجات إليوت وتحليل الأسواق" if is_arabic() else "Elliott Wave Forecasts & Market Analysis"),
            page_description=SiteSettings.load().display_tagline,
        ),
    )


def article_detail(request, article):
    related = (
        published_articles()
        .filter(category=article.category)
        .exclude(pk=article.pk)[:3]
    )
    return render(
        request,
        "content/article_detail.html",
        page_context(request, article, article=article, related=related),
    )


def forecast_detail(request, category, articles):
    market = getattr(category, "forecast_market", None)
    code = category.slug.removesuffix("-forecast")
    is_pair = len(code) == 6 and (category.nav_group == "currencies" or code in {"btcusd", "ethusd", "ltcusd"})
    base, quote = (code[:3].upper(), code[3:].upper()) if is_pair else ("", "")
    symbol = (market.symbol if market else "") or (f"{base}/{quote}" if is_pair else "")
    market_type = {"currencies": "Currencies", "commodities": "Commodities"}.get(category.nav_group, "Markets")
    if code in {"btcusd", "ethusd", "ltcusd", "cryptocurriencies"}:
        market_type = "Crypto"
    elif code in {"dow-jones", "nasdaq", "sp-500", "stocks"}:
        market_type = "Indices"
    latest = list(articles[:4])
    outlook = ""
    fundamentals_context = {}
    today = timezone.localdate()

    if market:
        if market.weekly_chart and market.weekly_date and market.weekly_date <= today:
            outlook = (market.weekly_outlook_ar if is_arabic() else market.weekly_outlook).strip()
        if category.slug in SYMBOLS and market.fundamentals_auto_update and market.fundamentals_snapshot:
            fundamentals_context = automated_market_fundamentals(category.slug, market.fundamentals_snapshot)
        else:
            first_column = localized_value(market, "fundamentals_left")
            if first_column and market.fundamentals_source and market.fundamentals_date and market.fundamentals_date <= today:
                fundamentals_context = {
                    "fundamentals": [(localized_value(row, "label"), row) for row in market.indicators.all()],
                    "fundamentals_first_column": first_column,
                    "fundamentals_second_column": localized_value(market, "fundamentals_right"),
                }

    return render(request, "content/forecast_detail.html", page_context(
        request, category, category=category, market=market, symbol=symbol, base=base, quote=quote,
        market_type=ui_text(market_type), weekly_outlook=outlook,
        update_policy=(market.update_policy_ar if is_arabic() else market.update_policy) if outlook else "",
        latest_analysis=latest[0] if latest else None, previous_analyses=latest[1:],
        **fundamentals_context,
    ))


def category_detail(request, category):
    articles = published_articles().filter(Q(category=category) | Q(additional_categories=category)).distinct()
    is_news = category.slug == "latest-news-and-analysis"
    is_education = category.slug == "education" or category.nav_group == "education"
    is_forecast = category.slug.endswith("-forecast") and not is_education and not is_news
    if is_forecast and "page" not in request.GET:
        return forecast_detail(request, category, articles)
    try:
        page = Paginator(articles, 20 if is_news or is_education else 2).page(request.GET.get("page", 1))
    except InvalidPage:
        raise Http404("Archive page not found")
    context = page_context(request, category, category=category, articles=page, archive_page_number=page.number, forecast_archive=is_forecast)
    if page.number > 1:
        # Each paginated archive is independently reachable without JavaScript.
        context["canonical_url"] = settings.SITE_URL + request.path + f"?page={page.number}"
        # Different language editions can have different page counts/content.
        # Link language alternatives to their archive entry pages, not nonexistent pages.
    if is_news:
        stories = list(page.object_list)
        context.update(
            news_archive=True,
            featured=stories[0] if stories else None,
            news_cards=stories[1:],
            forecasts=published_articles().filter(Q(category__slug__endswith="-forecast") | Q(additional_categories__slug__endswith="-forecast")).distinct()[:7],
            page_numbers=page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        )
        return render(request, "content/news_archive.html", context)
    if is_education:
        context["page_numbers"] = page.paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1)
        return render(request, "content/education_archive.html", context)
    return render(request, "content/category_detail.html", context)


def page_detail(request, page):
    return render(request, "content/page_detail.html", page_context(request, page, page=page))


def content_detail(request, slug):
    article = published_articles().filter(slug=slug).first()
    if article:
        return article_detail(request, article)

    # Hidden categories stay out of navigation but their historical URLs remain valid.
    category = Category.objects.filter(slug=slug, is_published=True).first()
    if category:
        return category_detail(request, category)

    page = Page.objects.filter(slug=slug, status="published").first()
    if page:
        return page_detail(request, page)

    redirect_rule = Redirect.objects.filter(old_path=request.path).first()
    if redirect_rule:
        Redirect.objects.filter(pk=redirect_rule.pk).update(hits=redirect_rule.hits + 1)
        response_class = HttpResponsePermanentRedirect if redirect_rule.permanent else HttpResponseRedirect
        return response_class(redirect_rule.new_path)
    raise Http404


def search(request):
    query = request.GET.get("q", "").strip()
    results = published_articles().none()
    if query:
        if is_arabic():
            results = published_articles().filter(
                Q(title_ar__icontains=query)
                | Q(excerpt_ar__icontains=query)
                | Q(body_ar__icontains=query)
                | Q(focus_keyword_ar__icontains=query)
            )[:30]
        else:
            results = published_articles().filter(
                Q(title__icontains=query)
                | Q(excerpt__icontains=query)
                | Q(body__icontains=query)
                | Q(focus_keyword__icontains=query)
            )[:30]
    return render(
        request,
        "content/search.html",
        page_context(
            request,
            query=query,
            results=results,
            page_title=(f"نتائج البحث عن {query}" if query else "بحث") if is_arabic() else (f"Search results for {query}" if query else "Search"),
            page_description=("ابحث في توقعات Elliott Wave Monitor والتحليلات والمحتوى التعليمي." if is_arabic() else "Search Elliott Wave Monitor forecasts, analysis and trading education."),
        ),
    )


def contact(request):
    page = Page.objects.filter(slug="contact-us", status="published").first()
    form = ContactForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if form_rate_limited(request, "contact", 10):
            return HttpResponse(ui_text("Too many requests. Please try again later."), status=429)
        contact_message = form.save()
        recipient = SiteSettings.load().contact_email
        if settings.CONTACT_EMAIL_NOTIFICATIONS and recipient:
            try:
                EmailMessage(
                    subject=f"EWM contact: {contact_message.subject}",
                    body=f"From: {contact_message.name} <{contact_message.email}>\n\n{contact_message.message}",
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    to=[recipient],
                    reply_to=[contact_message.email],
                ).send(fail_silently=False)
            except Exception:
                logging.getLogger(__name__).exception("Contact notification failed; message %s remains saved in admin", contact_message.pk)
        messages.success(request, ui_text("Thanks — your message has been received."))
        return redirect("contact")
    return render(
        request,
        "content/contact.html",
        page_context(
            request,
            page,
            page=page,
            form=form,
            page_title=page.localized_seo_title if page else ui_text("Contact us"),
            page_description=(page.localized_seo_description if page else ("تواصل مع Elliott Wave Monitor." if is_arabic() else "Contact Elliott Wave Monitor.")),
        ),
    )


@require_POST
def newsletter_subscribe(request):
    form = NewsletterForm(request.POST)
    if form.is_valid():
        if form_rate_limited(request, "newsletter", 20):
            return HttpResponse(ui_text("Too many requests. Please try again later."), status=429)
        email = form.cleaned_data["email"]
        existing = NewsletterSubscriber.objects.filter(email__iexact=email).first()
        if existing:
            existing.is_active = True
            existing.save(update_fields=["is_active"])
        else:
            NewsletterSubscriber.objects.get_or_create(email=email, defaults={"is_active": True})
        messages.success(request, ui_text("You're subscribed to EWM updates."))
    else:
        messages.error(request, ui_text("Please enter a valid email address."))
    destination = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(destination, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        destination = reverse("home")
    return redirect(destination or reverse("home"))


def robots_txt(request):
    if not settings.SITE_INDEXING_ENABLED:
        return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain; charset=utf-8")
    body = """User-agent: *
Allow: /

User-agent: GPTBot
Allow: /

User-agent: ChatGPT-User
Allow: /

User-agent: Google-Extended
Allow: /

User-agent: ClaudeBot
Allow: /

User-agent: PerplexityBot
Allow: /

Sitemap: {site}/sitemap.xml
""".format(site=settings.SITE_URL)
    return HttpResponse(body, content_type="text/plain; charset=utf-8")


def llms_txt(request):
    settings_obj = SiteSettings.load()
    lines = [
        f"# {settings_obj.display_site_name}",
        "",
        f"> {settings_obj.display_tagline}",
        "",
        "## Core sections",
    ]
    lines.extend(f"- [{category.display_name}]({settings.SITE_URL}{category.get_absolute_url()})" for category in Category.objects.filter(is_visible=True, is_published=True))
    lines.extend(["", "## Latest analysis"])
    lines.extend(f"- [{article.display_title}]({settings.SITE_URL}{article.get_absolute_url()}): {article.display_excerpt[:180]}" for article in published_articles()[:20])
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")


def health(request):
    return JsonResponse({"status": "ok", "service": "elliott-wave-monitor"})


def error_404(request, exception):
    return render(request, "404.html", page_context(request, page_title=("الصفحة غير موجودة" if is_arabic() else "Page not found")), status=404)


def error_500(request):
    return render(request, "500.html", {"page_title": ("حدث خطأ ما" if is_arabic() else "Something went wrong")}, status=500)
