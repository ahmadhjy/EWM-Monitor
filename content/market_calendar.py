import logging
import re
from calendar import month_name
from datetime import UTC, datetime, time, timedelta
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from django.utils import timezone

from .market_models import EconomicRelease


logger = logging.getLogger(__name__)
SOURCES = {
    "BLS": ("https://www.bls.gov/schedule/news_release/bls.ics", "https://www.bls.gov/schedule/news_release/", "US"),
    "BEA": ("https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics", "https://www.bea.gov/news/schedule", "US"),
}
FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
ECB_URL = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
ONS_URL = "https://www.ons.gov.uk/releasecalendar?view=upcoming"
EIA_URL = "https://www.eia.gov/petroleum/supply/weekly/schedule.php"
SERIES = (
    ("consumer price index", "cpi", "مؤشر أسعار المستهلك", True),
    ("producer price index", "ppi", "مؤشر أسعار المنتجين", True),
    ("employment situation", "jobs", "تقرير الوظائف", True),
    ("job openings and labor turnover", "jolts", "الوظائف الشاغرة ودوران العمالة", False),
    ("gross domestic product", "gdp", "الناتج المحلي الإجمالي", True),
    ("gdp (", "gdp", "الناتج المحلي الإجمالي", True),
    ("personal income and outlays", "pce", "الدخل والإنفاق الشخصي", True),
    ("international trade in goods and services", "trade", "التجارة الدولية في السلع والخدمات", False),
    ("u.s. international transactions", "transactions", "المعاملات الدولية الأميركية", False),
    ("employment cost index", "eci", "مؤشر تكلفة التوظيف", False),
    ("productivity and costs", "productivity", "الإنتاجية والتكاليف", False),
    ("import and export price indexes", "trade-prices", "مؤشرات أسعار الواردات والصادرات", False),
    ("consumer price inflation", "cpi", "تضخم أسعار المستهلك", True),
    ("producer price inflation", "ppi", "تضخم أسعار المنتجين", True),
    ("retail sales", "retail-sales", "مبيعات التجزئة", True),
    ("labour market overview", "jobs", "تقرير سوق العمل", True),
    ("gdp monthly estimate", "gdp", "التقدير الشهري للناتج المحلي", True),
)


def read_feed(url):
    headers = {"User-Agent": "Mozilla/5.0 EWM-local-preview", "Accept": "*/*"}
    if not url.startswith("https://www.bls.gov/"):
        response = requests.get(url, headers=headers, timeout=(4, 10))
        response.raise_for_status()
        return response.text
    request = Request(url, headers=headers)
    with urlopen(request, timeout=8) as response:
        return response.read(2_000_000).decode("utf-8-sig")


def parse_ics(payload):
    payload = re.sub(r"(?:\r\n|\n)[ \t]", "", payload)
    for part in payload.split("BEGIN:VEVENT")[1:]:
        fields = {}
        for line in part.split("END:VEVENT", 1)[0].splitlines():
            key, _, value = line.partition(":")
            name = key.split(";", 1)[0]
            if name in {"UID", "DTSTART", "SUMMARY", "STATUS"}:
                fields[name] = (key, value)
        if not {"UID", "DTSTART", "SUMMARY"} <= fields.keys() or fields.get("STATUS", ("", ""))[1] == "CANCELLED":
            continue
        key, value = fields["DTSTART"]
        try:
            if value.endswith("Z"):
                timestamp = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            else:
                match = re.search(r";TZID=([^;]+)", key)
                if not match:
                    continue
                zone = match[1].strip('"')
                zone = "America/New_York" if zone == "US-Eastern" else zone
                timestamp = datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=ZoneInfo(zone))
        except (ValueError, KeyError):
            continue
        title = re.sub(r"\\([,;\\])", r"\1", fields["SUMMARY"][1]).strip()
        yield fields["UID"][1], title, timestamp.astimezone(UTC)


def fed_decisions(payload):
    soup = BeautifulSoup(payload, "html.parser")
    eastern = ZoneInfo("America/New_York")
    for panel in soup.select(".panel"):
        heading = panel.select_one(".panel-heading")
        year = re.search(r"(20\d{2}) FOMC", heading.get_text(" ", strip=True)) if heading else None
        if not year:
            continue
        for meeting in panel.select(".fomc-meeting"):
            month = meeting.select_one(".fomc-meeting__month")
            day = meeting.select_one(".fomc-meeting__date")
            if not month or not day:
                continue
            date_text = f"{month.get_text(strip=True)} {day.get_text(strip=True)}"
            parts = list(re.finditer(r"([A-Za-z]+)\s+(\d{1,2})(?:\s*-\s*(\d{1,2}))?", date_text))
            if not parts:
                continue
            name, first, last = parts[-1].groups()
            month_number = next((i for i, value in enumerate(month_name) if value.lower().startswith(name.lower())), None)
            if not month_number:
                continue
            timestamp = datetime(int(year[1]), month_number, int(last or first), 14, tzinfo=eastern)
            statement = meeting.select_one('a[href$="a.htm"][href*="pressreleases/monetary"]')
            yield timestamp, urljoin(FED_URL, statement["href"]) if statement else FED_URL


def ecb_decisions(payload):
    soup = BeautifulSoup(payload, "html.parser")
    for details in soup.select("dt + dd"):
        title = details.get_text(" ", strip=True).lower()
        if "monetary policy meeting" not in title or "day 2" not in title:
            continue
        date = details.find_previous_sibling("dt").get_text(strip=True)
        try:
            timestamp = datetime.strptime(date, "%d/%m/%Y").replace(hour=14, minute=15, tzinfo=ZoneInfo("Europe/Berlin"))
        except ValueError:
            continue
        yield timestamp, ECB_URL


def fed_rate_range(payload):
    soup = BeautifulSoup(payload, "html.parser")
    number = r"\d+(?:\.\d+|[-– ]\d+\s*/\s*\d+)?"
    pattern = rf"target range for the federal funds rate[^.]*?\b(?:at|to)\s+({number})\s+to\s+({number})\s+percent\b"
    for paragraph in soup.select("p"):
        text = paragraph.get_text(" ", strip=True).replace("⁄", "/")
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return f"{match[1]}–{match[2]}%"
    return ""


def sync_recent_fed_rates(now):
    events = list(EconomicRelease.objects.filter(source="Fed", scheduled_at__lt=now).order_by("-scheduled_at")[:3])
    for event in events:
        if event.actual or not event.source_url.startswith("https://www.federalreserve.gov/newsevents/pressreleases/monetary"):
            continue
        try:
            actual = fed_rate_range(read_feed(event.source_url))
        except (OSError, ValueError) as exc:
            logger.warning("Fed statement refresh failed: %s", type(exc).__name__)
            continue
        if actual:
            event.actual = actual
            event.save(update_fields=("actual",))
    for event, previous in zip(events, events[1:]):
        if not event.previous and previous.actual:
            event.previous = previous.actual
            event.save(update_fields=("previous",))


def ons_releases(payload):
    soup = BeautifulSoup(payload, "html.parser")
    for release in soup.select('a[data-gtm-release-date][data-gtm-release-time][href^="/releases/"]'):
        title = release.get_text(" ", strip=True)
        match = next((item for item in SERIES if item[0] in title.lower()), None)
        if match is None:
            continue
        try:
            stamp = datetime.strptime(release["data-gtm-release-date"] + release["data-gtm-release-time"], "%Y%m%d%H:%M")
        except ValueError:
            continue
        _, series, title_ar, high_impact = match
        url = urljoin(ONS_URL, release["href"])
        yield release["href"], title, title_ar, series, high_impact, stamp.replace(tzinfo=ZoneInfo("Europe/London")), url


def petroleum_releases(payload, now):
    if "standard release time and day of the week" not in payload.lower():
        return
    soup = BeautifulSoup(payload, "html.parser")
    eastern = ZoneInfo("America/New_York")
    exceptions = {}
    for row in soup.select("table tr"):
        cells = [cell.get_text(" ", strip=True) for cell in row.select("td")]
        if len(cells) < 4:
            continue
        try:
            reference = datetime.strptime(cells[0], "%B %d, %Y").date()
            release = datetime.strptime(f"{cells[1]} {cells[3].replace('.', '')}", "%B %d, %Y %I:%M %p")
        except ValueError:
            continue
        exceptions[reference] = release.replace(tzinfo=eastern)
    local_day = now.astimezone(eastern).date()
    # The source's exceptions are keyed by the reference Friday, five days before the regular release.
    friday = local_day - timedelta(days=(local_day.weekday() - 4) % 7 + 28)
    for week in range(10):
        reference = friday + timedelta(weeks=week)
        standard = datetime.combine(reference + timedelta(days=5), time(10, 30), eastern)
        yield reference.isoformat(), exceptions.get(reference, standard)


def sync_calendar():
    now = timezone.now()
    counts = {}
    for source, (feed_url, source_url, country) in SOURCES.items():
        try:
            payload = read_feed(feed_url)
            if "BEGIN:VEVENT" not in payload:
                raise ValueError("Calendar response has no events")
        except (OSError, ValueError) as exc:
            logger.warning("%s calendar refresh failed: %s", source, type(exc).__name__)
            counts[source] = None
            continue
        count = 0
        for uid, title, start in parse_ics(payload):
            if not now - timedelta(days=540) <= start <= now + timedelta(days=370):
                continue
            match = next((item for item in SERIES if item[0] in title.lower()), None)
            if match is None:
                continue
            _, series, title_ar, high_impact = match
            EconomicRelease.objects.update_or_create(
                source=source, source_id=uid[:160], defaults={
                    "country": country, "title": title[:250], "title_ar": title_ar,
                    "scheduled_at": start, "series": series, "high_impact": high_impact, "source_url": source_url,
                },
            )
            count += 1
        counts[source] = count
    for source, url, parser, country, title, title_ar in (
        ("Fed", FED_URL, fed_decisions, "US", "Federal Reserve rate decision", "قرار الفائدة للاحتياطي الفيدرالي"),
        ("ECB", ECB_URL, ecb_decisions, "EA", "ECB rate decision", "قرار الفائدة للبنك المركزي الأوروبي"),
    ):
        try:
            decisions = list(parser(read_feed(url)))
        except (OSError, ValueError) as exc:
            logger.warning("%s calendar refresh failed: %s", source, type(exc).__name__)
            counts[source] = None
            continue
        count = 0
        for start, source_url in decisions:
            if now - timedelta(days=540) <= start <= now + timedelta(days=370):
                EconomicRelease.objects.update_or_create(source=source, source_id=start.date().isoformat(), defaults={
                    "country": country, "title": title, "title_ar": title_ar, "series": "rate-decision",
                    "scheduled_at": start, "high_impact": True, "source_url": source_url,
                })
                count += 1
        counts[source] = count
    try:
        ons = {}
        for page in (1, 2, 3):
            try:
                for release in ons_releases(read_feed(f"{ONS_URL}&page={page}")):
                    ons[release[0]] = release
            except OSError:
                if page == 1:
                    raise
                break
        for uid, title, title_ar, series, impact, start, url in ons.values():
            EconomicRelease.objects.update_or_create(source="ONS", source_id=uid[:160], defaults={
                "country": "GB", "title": title[:250], "title_ar": title_ar, "series": series,
                "scheduled_at": start, "high_impact": impact, "source_url": url,
            })
        counts["ONS"] = len(ons)
    except (OSError, ValueError) as exc:
        logger.warning("ONS calendar refresh failed: %s", type(exc).__name__)
        counts["ONS"] = None
    try:
        releases = list(petroleum_releases(read_feed(EIA_URL), now))
        for uid, start in releases:
            EconomicRelease.objects.update_or_create(source="EIA", source_id=uid, defaults={
                "country": "US", "title": "Weekly Petroleum Status Report", "title_ar": "التقرير الأسبوعي لحالة البترول",
                "series": "petroleum", "scheduled_at": start, "high_impact": False, "source_url": EIA_URL,
            })
        counts["EIA"] = len(releases)
    except (OSError, ValueError) as exc:
        logger.warning("EIA calendar refresh failed: %s", type(exc).__name__)
        counts["EIA"] = None
    sync_recent_fed_rates(now)
    return counts
