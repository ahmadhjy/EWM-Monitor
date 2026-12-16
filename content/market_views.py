from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.urls import translate_url
from django.utils import timezone, translation
from django.views.decorators.http import require_safe

from .market_data import GROUPS, INSTRUMENTS, PROVIDER_ERRORS, RANGES, quote_rows, sync_bars
from .market_models import EconomicRelease, MarketBar, MarketInsight
from .views import page_context


REGIONS = {
    "US": ("United States", "الولايات المتحدة"), "EA": ("Euro area", "منطقة اليورو"),
    "GB": ("United Kingdom", "المملكة المتحدة"), "JP": ("Japan", "اليابان"),
    "KR": ("South Korea", "كوريا الجنوبية"), "IN": ("India", "الهند"), "CN": ("China", "الصين"),
}


def preview_only():
    if not settings.DEBUG:
        raise Http404


def arabic():
    return translation.get_language() == "ar"


def localized(pair):
    return pair[int(arabic())]


def render_market(request, template, context):
    context = page_context(request, **context)
    for language in ("ar", "en"):
        context[f"alternate_{language}_url"] = request.build_absolute_uri(
            translate_url(request.get_full_path(), language)
        )
    return render(request, template, context)


def entry(item, quotes):
    return {"asset": item, "name": item.name_ar if arabic() else item.name, "quote": quotes.get(item.slug)}


def event_rows(releases):
    return [{"item": e, "title": (e.title_ar or e.title) if arabic() else e.title,
             "region": localized(REGIONS.get(e.country, (e.country, e.country)))} for e in releases]


@require_safe
def rates(request, group=None):
    preview_only()
    if group and group not in GROUPS:
        raise Http404
    items = [item for item in INSTRUMENTS.values() if group in (None, item.group)]
    quotes = quote_rows([item.slug for item in items])
    visible_groups = {group: GROUPS[group]} if group else GROUPS
    return render_market(request, "market/rates.html", {
        "page_title": localized(GROUPS[group]) if group else localized(("Rates & charts", "الأسعار والرسوم البيانية")),
        "group": group,
        "tabs": [(key, localized(label)) for key, label in GROUPS.items()],
        "groups": [{"slug": key, "name": localized(label), "rows": [entry(i, quotes) for i in items if i.group == key]}
                   for key, label in visible_groups.items()],
        "instrument_count": len(items), "site_indexing_enabled": False,
    })


def find_instrument(group, slug):
    item = INSTRUMENTS.get(slug)
    if not item or item.group != group:
        raise Http404
    return item


def releases_for(item):
    releases = EconomicRelease.objects.filter(country__in=item.regions)
    if item.slug not in ("wti", "brent"):
        releases = releases.exclude(series="petroleum")
    return releases


@require_safe
def instrument(request, group, slug):
    preview_only()
    item = find_instrument(group, slug)
    now = timezone.now()
    events = releases_for(item).filter(scheduled_at__gte=now, scheduled_at__lt=now + timedelta(days=30))
    if item.slug in ("wti", "brent"):
        events = events.filter(series__in=("petroleum", "rate-decision", "cpi", "gdp"))
    if item.group in ("crypto", "stocks", "indices"):
        events = events.filter(high_impact=True)
    insight = MarketInsight.objects.filter(instrument=slug, language="ar" if arabic() else "en").select_related("event").order_by("-updated_at").first()
    return render_market(request, "market/instrument.html", {
        "page_title": f"{item.symbol} | {localized(('Chart and events', 'الرسم البياني والأحداث'))}",
        "row": entry(item, quote_rows([slug])), "events": event_rows(events[:5]),
        "group_label": localized(GROUPS[group]), "insight": insight, "site_indexing_enabled": False,
    })


@require_safe
def calendar(request):
    if not (settings.DEBUG or settings.MARKET_CALENDAR_ENABLED):
        raise Http404
    now = timezone.now()
    regions = sorted(EconomicRelease.objects.values_list("country", flat=True).distinct().order_by("country"))
    requested_regions = [code for code in request.GET.get("regions", "").split(",") if code in REGIONS]
    region = request.GET.get("region", "")
    impact = request.GET.get("impact", "")
    period = request.GET.get("period", "next")
    if period == "past":
        events = EconomicRelease.objects.filter(scheduled_at__gte=now-timedelta(days=30), scheduled_at__lt=now).order_by("-scheduled_at")
    else:
        period = "next"
        events = EconomicRelease.objects.filter(scheduled_at__gte=now, scheduled_at__lt=now+timedelta(days=30))
    if region in regions:
        events = events.filter(country=region)
    elif requested_regions:
        events = events.filter(country__in=requested_regions)
    if impact == "high":
        events = events.filter(high_impact=True)
    return render_market(request, "market/calendar.html", {
        "page_title": localized(("Economic calendar", "المفكرة الاقتصادية")),
        "events": event_rows(events[:100]), "regions": [(code, localized(REGIONS[code])) for code in regions if code in REGIONS],
        "region": region, "region_filter": ",".join(requested_regions), "impact": impact, "period": period,
        "site_indexing_enabled": settings.SITE_INDEXING_ENABLED and settings.MARKET_CALENDAR_ENABLED,
    })


@require_safe
def rates_quotes(request):
    preview_only()
    return JsonResponse({"quotes": quote_rows(INSTRUMENTS)}, headers={"Cache-Control": "no-store"})


@require_safe
def market_chart(request, group, slug):
    preview_only()
    item = find_instrument(group, slug)
    range_key = request.GET.get("range", "7d")
    if range_key not in RANGES:
        return JsonResponse({"error": "Invalid range"}, status=400)
    interval, days, _ = RANGES[range_key]
    now = timezone.now()
    start = now - timedelta(days=days)
    # Avoid refetching for every tab or range change. Keep saved candles during feed outages.
    if cache.add(f"market-chart:{slug}:{range_key}", True, timeout=min(interval, 180)):
        try:
            sync_bars(item, range_key)
        except PROVIDER_ERRORS:
            pass
    candles = MarketBar.objects.filter(instrument=slug, interval=interval, opened_at__gte=start).order_by("opened_at")
    markers = releases_for(item).filter(scheduled_at__gte=start, scheduled_at__lte=now)
    markers = markers.filter(series__in=("petroleum", "rate-decision", "cpi", "gdp")) if slug in ("wti", "brent") else markers.filter(high_impact=True)
    return JsonResponse({
        "bars": [[int(b.opened_at.timestamp()), float(b.open), float(b.high), float(b.low), float(b.close)] for b in candles],
        "events": [{"time": int(e["item"].scheduled_at.timestamp()), "title": e["title"], "source": e["item"].source_url}
                   for e in event_rows(markers)],
    }, headers={"Cache-Control": "no-store"})
