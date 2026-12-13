"""Aggregate visible document confirmations and period-specific browser counts."""
import re
from datetime import date, timedelta
from uuid import UUID, uuid4

from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import BrowserPageView, BrowserVisitor
from .traffic import eligible_document


VIEW_SALT = "ewm-browser-page-view"
VIEW_MAX_AGE = timedelta(hours=2)
VISITOR_ID = re.compile(r"[0-9a-f]{32}")


def browser_view_grant(request):
    if not eligible_document(request):
        return None
    day = timezone.localdate()
    return {
        "token": signing.dumps((uuid4().hex, day.isoformat(), request.path), salt=VIEW_SALT),
        "month": day.strftime("%Y-%m"),
    }


def confirm_browser_view(token, visitor, path):
    if not isinstance(token, str) or len(token) > 800:
        return
    try:
        document, day, granted_path = signing.loads(token, salt=VIEW_SALT, max_age=VIEW_MAX_AGE)
        document, day = UUID(document), date.fromisoformat(day)
    except (signing.BadSignature, ValueError, TypeError):
        return
    if path != granted_path:
        return

    with transaction.atomic():
        _, created = BrowserPageView.objects.get_or_create(document=document, defaults={"date": day})
        if created and isinstance(visitor, str) and VISITOR_ID.fullmatch(visitor):
            # Different hashes for every period keep the count rows unlinkable across periods.
            for period, start in (("day", day), ("month", day.replace(day=1))):
                digest = salted_hmac(f"ewm-browser-visitor:{period}:{start}", visitor, algorithm="sha256").hexdigest()
                BrowserVisitor.objects.get_or_create(period=period, start=start, digest=digest)

    today = timezone.localdate()
    if cache.add(f"browser-statistics-retention:{today}", True, 86400):
        cutoff = today - timedelta(days=settings.TRAFFIC_STATS_RETENTION_DAYS)
        BrowserPageView.objects.filter(date__lt=cutoff).delete()
        BrowserVisitor.objects.filter(start__lt=cutoff).delete()


def browser_report(start, today):
    views = BrowserPageView.objects.filter(date__range=(start, today))
    daily = dict(views.values("date").annotate(total=Count("pk")).values_list("date", "total"))
    unique_days = BrowserVisitor.objects.filter(period="day", start__range=(start, today))
    unique_days = dict(unique_days.values("start").annotate(total=Count("pk")).values_list("start", "total"))
    first = BrowserPageView.objects.order_by("date").values_list("date", flat=True).first()
    months = BrowserVisitor.objects.filter(period="month", start__range=(start.replace(day=1), today))
    months = dict(months.values("start").annotate(total=Count("pk")).values_list("start", "total"))
    return daily, unique_days, first, months
