import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from io import StringIO

from bs4 import BeautifulSoup
from requests import RequestException

from .i18n import is_arabic


MARKET_SLUG = "eurusd-forecast"
FED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"
FED_POLICY_RATES = "https://www.federalreserve.gov/monetarypolicy/openmarket.htm"
ECB_SERIES = "D.U2.EUR.4F.KR.DFR.LEV"
ECB_CSV = f"https://data-api.ecb.europa.eu/service/data/FM/{ECB_SERIES}"
BLS_API = "https://api.bls.gov/publicAPI/v1/timeseries/data"
BLS_HEADLINE = "CUUR0000SA0"
BLS_CORE = "CUUR0000SA0L1E"
BLS_MONTHS = {f"M{month:02d}" for month in range(1, 13)}
EUROSTAT_API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/prc_hicp_minr"
EUROSTAT_CORE = "TOT_X_NRG_FOOD"
SOURCES = (
    ("Federal Reserve", FED_POLICY_RATES),
    ("ECB", f"https://data.ecb.europa.eu/data/datasets/FM/FM.{ECB_SERIES}"),
    ("BLS", "https://www.bls.gov/news.release/cpi.htm"),
    ("Eurostat", "https://ec.europa.eu/eurostat/databrowser/product/view/prc_hicp_minr"),
)


def fetch(session, url, **params):
    response = session.get(url, params=params, timeout=(5, 10))
    response.raise_for_status()
    return response


def percent(value, places):
    if not value.is_finite():
        raise ValueError("Invalid percentage")
    return f"{value.quantize(Decimal(10) ** -places, rounding=ROUND_HALF_UP):f}%"


def board_target_rate(session, today):
    soup = BeautifulSoup(fetch(session, FED_POLICY_RATES).content, "html.parser")
    effective = {}
    for table in soup.select("table.pubtables"):
        headers = [cell.get_text(strip=True) for cell in table.select("tr:first-child th")]
        heading = table.find_previous("h4")
        if headers != ["Date", "Increase", "Decrease", "Level (%)"] or not heading:
            continue
        year = heading.get_text(strip=True)
        if not year.isdecimal() or len(year) != 4:
            continue
        for row in table.select("tr"):
            fields = row.find_all("td", recursive=False)
            if len(fields) != 4:
                continue
            observed = datetime.strptime(f"{fields[0].get_text(' ', strip=True).split('*')[0].strip()} {year}", "%B %d %Y").date()
            effective[observed] = fields[3].get_text(strip=True)
    last_change = max(day for day in effective if day <= today)
    bounds = effective[last_change].split("-")
    if len(bounds) != 2:
        raise ValueError("Unexpected Federal Reserve target range")
    lower, upper = map(Decimal, bounds)
    if not lower.is_finite() or not upper.is_finite() or lower > upper:
        raise ValueError("Invalid Federal Reserve target range")
    return {"date": today.isoformat(), "effective_on": last_change.isoformat(), "value": f"{percent(lower, 2)}–{percent(upper, 2)}"}


def fed_rate(session, today):
    try:
        return board_target_rate(session, today)
    except (RequestException, ValueError, ArithmeticError):
        return fred_target_rate(session, today)


def fred_target_rate(session, today):
    csv_data = fetch(session, FED_CSV, id="DFEDTARL,DFEDTARU", cosd=today - timedelta(days=14))
    recent = {}
    for row in csv.DictReader(StringIO(csv_data.text)):
        observed = date.fromisoformat(row["observation_date"])
        if today - timedelta(days=7) <= observed <= today and row["DFEDTARL"] not in ("", ".") and row["DFEDTARU"] not in ("", "."):
            recent[observed] = (Decimal(row["DFEDTARL"]), Decimal(row["DFEDTARU"]))
    observed = max(recent)
    lower, upper = recent[observed]
    if not lower.is_finite() or not upper.is_finite() or lower > upper:
        raise ValueError("Invalid Fed target range")
    return {"date": observed.isoformat(), "value": f"{percent(lower, 2)}–{percent(upper, 2)}"}


def ecb_rate(session, today):
    csv_data = fetch(session, ECB_CSV, format="csvdata", lastNObservations=10)
    recent = {}
    for row in csv.DictReader(StringIO(csv_data.text)):
        observed = date.fromisoformat(row["TIME_PERIOD"])
        if row["KEY"] == f"FM.{ECB_SERIES}" and row["OBS_VALUE"] and today - timedelta(days=10) <= observed <= today:
            recent[observed] = Decimal(row["OBS_VALUE"])
    observed = max(recent)
    return {"date": observed.isoformat(), "value": percent(recent[observed], 2)}


def bls_index(session, series_id):
    payload = fetch(session, f"{BLS_API}/{series_id}").json()
    if payload["status"] != "REQUEST_SUCCEEDED":
        raise ValueError("BLS did not return a successful response")
    series, = payload["Results"]["series"]
    if series["seriesID"] != series_id:
        raise ValueError("Unexpected BLS series")
    return {
        date(int(row["year"]), int(row["period"][1:]), 1): Decimal(row["value"])
        for row in series["data"]
        if row["period"] in BLS_MONTHS and row["value"] not in ("", "-", ".")
    }


def latest_month(periods, today):
    return max(period for period in periods if today - timedelta(days=125) <= period <= today)


def us_inflation(session, today):
    headline = bls_index(session, BLS_HEADLINE)
    core = bls_index(session, BLS_CORE)
    common = {period for period in headline.keys() & core.keys() if all(
        period.replace(year=period.year - 1) in series
        for series in (headline, core)
    )}
    observed = latest_month(common, today)
    previous = observed.replace(year=observed.year - 1)
    return {
        "date": observed.isoformat(),
        "headline": percent(100 * (headline[observed] / headline[previous] - 1), 1),
        "core": percent(100 * (core[observed] / core[previous] - 1), 1),
    }


def euro_inflation(session, today):
    raw = fetch(
        session, EUROSTAT_API, freq="M", unit="RCH_A", geo="EA",
        coicop18=["TOTAL", EUROSTAT_CORE], lastTimePeriod=6,
    ).json()
    dimensions = raw["dimension"]
    periods = dimensions["time"]["category"]["index"]
    groups = dimensions["coicop18"]["category"]["index"]
    if (
        raw["id"] != ["freq", "unit", "coicop18", "geo", "time"]
        or raw["size"] != [1, 1, 2, 1, len(periods)]
        or set(groups) != {"TOTAL", EUROSTAT_CORE}
        or any(set(dimensions[key]["category"]["index"]) != {value} for key, value in (
            ("freq", "M"), ("unit", "RCH_A"), ("geo", "EA"),
        ))
    ):
        raise ValueError("Unexpected Eurostat series structure")
    values = raw["value"]
    status = raw.get("status") or {}

    def index(group, period):
        return str(groups[group] * len(periods) + periods[period])

    observed = latest_month((
        date.fromisoformat(f"{period}-01") for period in periods
        if all(values.get(index(group, period)) is not None for group in groups)
    ), today)
    month = observed.isoformat()[:7]
    result = {"date": observed.isoformat(), "updated_at": datetime.fromisoformat(raw["updated"]).isoformat()}
    for name, group in (("headline", "TOTAL"), ("core", EUROSTAT_CORE)):
        key = index(group, month)
        result[name] = percent(Decimal(str(values[key])), 1)
        result[f"{name}_estimated"] = any(flag in status.get(key, "").split() for flag in ("e", "p"))
    return result


def automatic_fundamentals(snapshot):
    arabic = is_arabic()
    us = snapshot.get("us_cpi", {})
    euro = snapshot.get("euro_hicp", {})
    fed, ecb = snapshot.get("fed", {}), snapshot.get("ecb", {})
    rows = [(
        "الفائدة (الفيدرالي / إيداع المركزي الأوروبي)" if arabic else "Policy rate (Fed target / ECB deposit)",
        {"first_value": fed.get("value"), "second_value": ecb.get("value"),
         "first_period": fed.get("effective_on", fed.get("date")), "second_period": ecb.get("date")},
    )]
    for key, label in (
        ("headline", "التضخم العام (سنويًا)" if arabic else "Headline inflation (YoY)"),
        ("core", "التضخم الأساسي (سنويًا)" if arabic else "Core inflation (YoY)"),
    ):
        rows.append((label, {
            "first_value": us.get(key),
            "first_period": us.get("date", "")[:7],
            "second_value": euro.get(key),
            "second_period": euro.get("date", "")[:7],
            "second_estimated": euro.get(f"{key}_estimated", False),
        }))
    return {
        "fundamentals": rows,
        "fundamentals_first_column": "الولايات المتحدة" if arabic else "US",
        "fundamentals_second_column": "منطقة اليورو" if arabic else "Euro area",
        "fundamentals_checked_on": date.fromisoformat(snapshot["checked_on"]),
        "fundamentals_partial": snapshot.get("partial", False),
        "fundamentals_sources": SOURCES,
        "fundamentals_has_estimates": euro.get("headline_estimated", False) or euro.get("core_estimated", False),
    }
