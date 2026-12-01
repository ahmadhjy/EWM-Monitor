import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from io import StringIO

from .i18n import is_arabic


MARKET_SLUG = "eurusd-forecast"
FED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"
ECB_SERIES = "D.U2.EUR.4F.KR.DFR.LEV"
ECB_CSV = f"https://data-api.ecb.europa.eu/service/data/FM/{ECB_SERIES}"
BLS_API = "https://api.bls.gov/publicAPI/v1/timeseries/data"
BLS_HEADLINE = "CUUR0000SA0"
BLS_CORE = "CUUR0000SA0L1E"
BLS_MONTHS = {f"M{month:02d}" for month in range(1, 13)}
EUROSTAT_API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/prc_hicp_minr"
EUROSTAT_CORE = "TOT_X_NRG_FOOD"
SOURCES = (
    ("Federal Reserve (FRED)", "https://fred.stlouisfed.org/graph/?id=DFEDTARL,DFEDTARU"),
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


def fed_rate(session, today):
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


def collect_snapshot(session, today):
    return {
        "checked_on": today.isoformat(),
        "fed": fed_rate(session, today),
        "ecb": ecb_rate(session, today),
        "us_cpi": us_inflation(session, today),
        "euro_hicp": euro_inflation(session, today),
    }


def snapshot_regresses(previous, incoming):
    if not previous:
        return False
    return any(incoming[series]["date"] < previous[series]["date"] for series in (
        "fed", "ecb", "us_cpi", "euro_hicp",
    )) or datetime.fromisoformat(incoming["euro_hicp"]["updated_at"]) < datetime.fromisoformat(previous["euro_hicp"]["updated_at"])


def automatic_fundamentals(snapshot):
    arabic = is_arabic()
    us = snapshot["us_cpi"]
    euro = snapshot["euro_hicp"]
    rows = [(
        "الفائدة (الفيدرالي / إيداع المركزي الأوروبي)" if arabic else "Policy rate (Fed target / ECB deposit)",
        {"first_value": snapshot["fed"]["value"], "second_value": snapshot["ecb"]["value"]},
    )]
    for key, label in (
        ("headline", "التضخم العام (سنويًا)" if arabic else "Headline inflation (YoY)"),
        ("core", "التضخم الأساسي (سنويًا)" if arabic else "Core inflation (YoY)"),
    ):
        rows.append((label, {
            "first_value": us[key],
            "first_period": us["date"][:7],
            "second_value": euro[key],
            "second_period": euro["date"][:7],
            "second_estimated": euro[f"{key}_estimated"],
        }))
    return {
        "fundamentals": rows,
        "fundamentals_first_column": "الولايات المتحدة" if arabic else "US",
        "fundamentals_second_column": "منطقة اليورو" if arabic else "Euro area",
        "fundamentals_checked_on": date.fromisoformat(snapshot["checked_on"]),
        "fundamentals_sources": SOURCES,
        "fundamentals_has_estimates": euro["headline_estimated"] or euro["core_estimated"],
    }
