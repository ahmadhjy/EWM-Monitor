import csv
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO, StringIO
from zipfile import ZipFile

from bs4 import BeautifulSoup

from .fundamentals import (
    FED_CSV, MARKET_SLUG, SOURCES, automatic_fundamentals, ecb_rate, euro_inflation,
    fed_rate, fetch, latest_month, percent, us_inflation,
)
from .i18n import is_arabic


SYMBOLS = {
    "eurusd-forecast": "EUR/USD", "audusd-forecast": "AUD/USD", "gbpusd-forecast": "GBP/USD",
    "usdcad-forecast": "USD/CAD", "usdjpy-forecast": "USD/JPY",
    "gold-forecast": "XAU/USD", "silver-forecast": "XAG/USD", "crude-oil-forecast": "",
    "btcusd-forecast": "BTC/USD", "ethusd-forecast": "ETH/USD",
    "dow-jones-forecast": "DJIA", "nasdaq-forecast": "Nasdaq", "sp-500-forecast": "S&P 500",
}
FX = {
    "audusd-forecast": ("AU", "AUS", ("Australia", "أستراليا"), False),
    "gbpusd-forecast": ("GB", "GBR", ("UK", "المملكة المتحدة"), False),
    "usdcad-forecast": ("CA", "CAN", ("Canada", "كندا"), True),
    "usdjpy-forecast": ("JP", None, ("Japan", "اليابان"), True),
}
US = ("US", "الولايات المتحدة")
POLICY = ("Policy rate", "سعر الفائدة")
CPI = ("Headline inflation (YoY)", "التضخم العام (سنويًا)")
FED = ("Fed target rate", "نطاق الفائدة للفيدرالي")
REAL_YIELD = ("US 10-year real yield", "العائد الحقيقي الأمريكي لأجل 10 سنوات")
NOMINAL_YIELD = ("US 10-year Treasury yield", "عائد الخزانة الأمريكية لأجل 10 سنوات")
DOLLAR = ("Broad US dollar index", "مؤشر الدولار الأمريكي الواسع")
LIQUIDITY = ("Federal Reserve total assets", "إجمالي أصول الاحتياطي الفيدرالي")
PRODUCTION = ("US industrial output (YoY)", "الإنتاج الصناعي الأمريكي (سنويًا)")
US_CPI = ("US headline inflation (YoY)", "التضخم العام الأمريكي (سنويًا)")

# Configurations list observations in display order.
MACRO_ROWS = {
    "gold-forecast": (("DFII10", REAL_YIELD), ("DTWEXBGS", DOLLAR), ("us_cpi", US_CPI)),
    "silver-forecast": (("DFII10", REAL_YIELD), ("DTWEXBGS", DOLLAR), ("INDPRO", PRODUCTION)),
    "crude-oil-forecast": (
        ("oil_stocks", ("US commercial crude stocks (excl. SPR)", "مخزونات الخام التجارية الأمريكية (دون الاحتياطي الاستراتيجي)")),
        ("oil_change", ("Weekly change in crude stocks", "التغير الأسبوعي في مخزونات الخام")),
        ("oil_output", ("US crude production", "إنتاج الخام الأمريكي")),
    ),
}
for slug in ("btcusd-forecast", "ethusd-forecast"):
    MACRO_ROWS[slug] = (("fed", FED), ("DFII10", REAL_YIELD), ("WALCL", LIQUIDITY))
for slug in ("dow-jones-forecast", "nasdaq-forecast", "sp-500-forecast"):
    MACRO_ROWS[slug] = (("fed", FED), ("DGS10", NOMINAL_YIELD), ("us_cpi", US_CPI))

BIS = "https://stats.bis.org/api/v1/data/WS_CBPOL/D.AU+GB+CA+JP"
OECD = "https://sdmx.oecd.org/public/rest/data/OECD.SDD.TPS,DSD_PRICES@DF_PRICES_ALL,/AUS+CAN+GBR.M.N.CPI.PA._T.N.GY"
JAPAN = "https://www.stat.go.jp/english/"
EIA = "https://ir.eia.gov/wpsr/psw01.2.csv"
EIA_HISTORY = "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx"
FRED_METRICS = ("DFII10", "DGS10", "DTWEXBGS", "WALCL", "INDPRO")
EXTRA_SOURCES = {
    "bis": ("BIS policy rates", "https://data.bis.org/topics/CBPOL"),
    "oecd": ("OECD Consumer Price Indices", "https://www.oecd.org/en/data/indicators/inflation-cpi.html"),
    "japan": ("Statistics Bureau of Japan", "https://www.stat.go.jp/english/data/cpi/1581-z.html"),
    "eia": ("US EIA Weekly Petroleum Status Report", "https://www.eia.gov/petroleum/supply/weekly/"),
}


def reading(observed, value, monthly=False):
    return {"date": observed.isoformat(), "value": value, "monthly": monthly}


def csv_rows(text):
    return csv.DictReader(StringIO(text, newline=""))


def bis_rates(session, today):
    start = today - timedelta(days=21)
    response = fetch(session, BIS, startPeriod=start, format="csvfile")
    results = {}
    for row in csv_rows(response.text):
        observed = date.fromisoformat(row["TIME_PERIOD"])
        area = row["REF_AREA"]
        if row["FREQ"] == "D" and start <= observed <= today and row["OBS_VALUE"]:
            if area not in results or observed.isoformat() > results[area]["date"]:
                results[area] = reading(observed, percent(Decimal(row["OBS_VALUE"]), 2))
    return results


def oecd_inflation(session, today):
    response = fetch(session, OECD, startPeriod=(today - timedelta(days=125)).isoformat()[:7], format="csvfile")
    results = {}
    for row in csv_rows(response.text):
        observed = date.fromisoformat(row["TIME_PERIOD"] + "-01")
        area = row["REF_AREA"]
        if row["MEASURE"] != "CPI" or row["EXPENDITURE"] != "_T" or row["TRANSFORMATION"] != "GY":
            raise ValueError("Unexpected OECD inflation series")
        if row["OBS_VALUE"] and today - timedelta(days=125) <= observed <= today:
            if area not in results or observed.isoformat() > results[area]["date"]:
                results[area] = reading(observed, percent(Decimal(row["OBS_VALUE"]), 1), monthly=True)
    return results


def japan_inflation(session, today):
    html = BeautifulSoup(fetch(session, JAPAN).content, "html.parser")
    for card in html.select(".s25_top_newdata_list_desc"):
        title = card.select_one(".s25_top_newdata_list_ttl")
        if title is None or not title.get_text(strip=True).startswith("Consumer Price Index"):
            continue
        details = card.select_one(".s25_top_newdata_list_txt").get_text(" ", strip=True)
        month = re.fullmatch(r"([A-Za-z]+ \d{4})\s+change over the year", details, re.I)
        if month is None:
            raise ValueError("Unexpected Japanese CPI period")
        observed = datetime.strptime(month[1], "%B %Y").date()
        latest_month([observed], today)
        return reading(observed, percent(Decimal(title.span.get_text(strip=True)), 1), monthly=True)
    raise ValueError("Japan headline CPI was not found")


def fred_indicators(session, today):
    response = fetch(session, FED_CSV, id=",".join(FRED_METRICS), cosd=today - timedelta(days=460))
    history = {series: {} for series in FRED_METRICS}
    with ZipFile(BytesIO(response.content)) as archive:
        for member in archive.infolist():
            if not member.filename.endswith(".csv") or member.file_size > 2_000_000:
                continue
            for row in csv_rows(archive.read(member).decode("utf-8-sig")):
                observed = date.fromisoformat(row["observation_date"])
                if observed <= today:
                    for series, values in history.items():
                        if row.get(series) not in (None, "", "."):
                            value = Decimal(row[series])
                            if value.is_finite():
                                values[observed] = value

    results = {}
    for series, values in history.items():
        if not values:
            continue
        if series == "INDPRO":
            try:
                observed = latest_month((period for period in values if period.replace(year=period.year - 1) in values), today)
            except ValueError:
                continue
            previous = observed.replace(year=observed.year - 1)
            value = percent(100 * (values[observed] / values[previous] - 1), 1)
        else:
            observed = max(values)
            if observed < today - timedelta(days=21 if series == "WALCL" else 10):
                continue
            number = values[observed]
            if series == "WALCL":
                value = f"${number / 1_000_000:.2f}T"
            elif series == "DTWEXBGS":
                value = f"{number:.2f}"
            else:
                value = percent(number, 2)
        results[series] = reading(observed, value, monthly=series == "INDPRO")
    return results


def oil_indicators(session, today):
    series = {"WCESTUS1": ("thousand barrels", "oil_stocks"), "WCRFPUS2": ("thousand barrels per day", "oil_output")}
    results = {}
    stocks = None
    for row in csv_rows(fetch(session, EIA).text.lstrip("\ufeff")):
        code = row["Sourcekey"]
        if code not in series or row["Frequency"] != "Weekly" or row.get("Suppression_Flag") or not row["Value"]:
            continue
        units, key = series[code]
        observed = date.fromisoformat(row["Date"])
        if row["Units"] != units or not today - timedelta(days=21) <= observed <= today:
            continue
        amount = Decimal(row["Value"]) / 1000
        if not amount.is_finite() or key in results and observed.isoformat() < results[key]["date"]:
            continue
        if key == "oil_stocks":
            stocks = (observed, amount)
            results[key] = reading(observed, f"{amount:,.1f}M bbl")
        else:
            results[key] = reading(observed, f"{amount:,.2f}M b/d")

    if stocks:
        observed, amount = stocks
        try:
            previous = previous_oil_stocks(session, observed - timedelta(days=7))
            results["oil_change"] = reading(observed, f"{amount - previous:+,.1f}M bbl")
        except (RequestException, ValueError, ArithmeticError):
            pass
    return results


def previous_oil_stocks(session, day):
    response = fetch(session, EIA_HISTORY, n="PET", s="WCESTUS1", f="W")
    soup = BeautifulSoup(response.content, "html.parser")
    for month in soup.select("td.B6"):
        if month.get_text(strip=True) == day.strftime("%Y-%b"):
            for date_cell in month.parent.select("td.B5"):
                if date_cell.get_text(strip=True) == day.strftime("%m/%d"):
                    value = date_cell.find_next_sibling("td", class_="B3")
                    if value:
                        previous = Decimal(value.get_text(strip=True).replace(",", "")) / 1000
                        if previous.is_finite():
                            return previous
    raise ValueError("Previous week of EIA stock data unavailable")


PROVIDERS = {
    "fed": fed_rate, "us_cpi": us_inflation, "ecb": ecb_rate, "euro_hicp": euro_inflation,
    "bis": bis_rates, "oecd": oecd_inflation, "japan": japan_inflation,
    "fred": fred_indicators, "eia": oil_indicators,
}


def providers_for(slug):
    if slug == MARKET_SLUG:
        return ["fed", "us_cpi", "ecb", "euro_hicp"]
    if slug in FX:
        return ["fed", "us_cpi", "bis", "japan" if slug == "usdjpy-forecast" else "oecd"]
    if slug == "crude-oil-forecast":
        return ["eia"]
    return list(dict.fromkeys(key if key in PROVIDERS else "fred" for key, _ in MACRO_ROWS[slug]))


def market_readings(slug, data):
    if slug == MARKET_SLUG:
        return {key: data.get(key) for key in providers_for(slug)}
    us = data.get("us_cpi")
    us_cpi = reading(date.fromisoformat(us["date"]), us["headline"], monthly=True) if us else None
    if slug in FX:
        area, country, _, _ = FX[slug]
        return {
            "fed": data.get("fed"), "local_rate": data.get("bis", {}).get(area),
            "us_cpi": us_cpi, "local_cpi": data.get("oecd", {}).get(country) if country else data.get("japan"),
        }
    available = {**data.get("fred", {}), **data.get("eia", {}), "fed": data.get("fed"), "us_cpi": us_cpi}
    return {key: available.get(key) for key, _ in MACRO_ROWS[slug]}


def merge_snapshot(slug, today, data, previous):
    readings = market_readings(slug, data)
    saved = previous if slug == MARKET_SLUG else previous.get("observations", {})
    observations, failed = {}, []
    refreshed = False
    for key, incoming in readings.items():
        existing = saved.get(key)
        if incoming is None:
            failed.append(f"{key} unavailable")
        elif existing and (
            incoming["date"] < existing["date"]
            or (key == "fed" and incoming.get("effective_on", existing.get("effective_on", "")) < existing.get("effective_on", "")) or (
                key == "euro_hicp" and datetime.fromisoformat(incoming["updated_at"]) < datetime.fromisoformat(existing["updated_at"])
            )
        ):
            failed.append(f"{key} feed returned older data")
        else:
            observations[key] = incoming
            refreshed = True
            continue
        if existing:
            observations[key] = existing

    if not refreshed:
        return (dict(previous, partial=True) if previous else None), failed
    snapshot = {"checked_on": max(today.isoformat(), previous.get("checked_on", ""))}
    snapshot.update(observations if slug == MARKET_SLUG else {"observations": observations})
    if failed:
        snapshot["partial"] = True
    return snapshot, failed


def fundamentals_context(slug, snapshot):
    if slug == MARKET_SLUG:
        return automatic_fundamentals(snapshot)

    language = int(is_arabic())
    inputs = snapshot["observations"]

    def cells(first, second=None):
        cells = {}
        for name, item in (("first", first), ("second", second)):
            if item:
                cells[f"{name}_value"] = item["value"]
                cells[f"{name}_period"] = item["date"][:7] if item.get("monthly") else item.get("effective_on", item["date"])
        return cells

    if slug in FX:
        _, _, name, usd_first = FX[slug]
        column_names = (US, name) if usd_first else (name, US)
        rows = []
        for label, us_key, local_key in ((POLICY, "fed", "local_rate"), (CPI, "us_cpi", "local_cpi")):
            us, local = inputs.get(us_key), inputs.get(local_key)
            rows.append((label[language], cells(us, local) if usd_first else cells(local, us)))
        sources = (SOURCES[0], SOURCES[2], EXTRA_SOURCES["bis"], EXTRA_SOURCES["japan" if slug == "usdjpy-forecast" else "oecd"])
    else:
        column_names = (("Latest reading", "أحدث قراءة"), ("", ""))
        rows = [(label[language], cells(inputs.get(key))) for key, label in MACRO_ROWS[slug]]
        sources = []
        if "eia" in providers_for(slug):
            sources.append(EXTRA_SOURCES["eia"])
        if "fed" in inputs:
            sources.append(SOURCES[0])
        if "us_cpi" in inputs:
            sources.append(SOURCES[2])
        series = [key for key in FRED_METRICS if key in inputs]
        if series:
            sources.append(("Federal Reserve data via FRED", f"https://fred.stlouisfed.org/graph/?id={','.join(series)}"))
    return {
        "fundamentals": rows,
        "fundamentals_first_column": column_names[0][language],
        "fundamentals_second_column": column_names[1][language],
        "fundamentals_checked_on": date.fromisoformat(snapshot["checked_on"]),
        "fundamentals_partial": snapshot.get("partial", False),
        "fundamentals_sources": sources,
        "fundamentals_is_crypto_macro": slug in {"btcusd-forecast", "ethusd-forecast"},
    }
