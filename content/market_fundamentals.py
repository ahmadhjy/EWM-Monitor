import csv
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO, StringIO
from zipfile import ZipFile

from bs4 import BeautifulSoup

from .fundamentals import (
    FED_CSV, MARKET_SLUG, SOURCES, automatic_fundamentals, ecb_rate, euro_inflation,
    fed_rate, fetch, latest_month, percent, snapshot_regresses, us_inflation,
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
EIA = "https://ir.eia.gov/wpsr/table1.csv"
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
            observed = latest_month((period for period in values if period.replace(year=period.year - 1) in values), today)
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
    rows = list(csv.reader(StringIO(fetch(session, EIA).text, newline="")))
    stock_header = next(row for row in rows if row and row[0] == "STUB_1" and row[1] != "STUB_2")
    supply_header = next(row for row in rows if row[:2] == ["STUB_1", "STUB_2"])
    observed = datetime.strptime(stock_header[1], "%m/%d/%y").date()
    supply_date = datetime.strptime(supply_header[2], "%m/%d/%y").date()
    if observed != supply_date or not today - timedelta(days=21) <= observed <= today:
        raise ValueError("EIA weekly observation dates do not match or are out of range")
    stocks = next(row for row in rows if row and row[0] == "Commercial (Excluding SPR)")
    output = next(row for row in rows if len(row) > 2 and row[0].strip() == "Crude Oil Supply" and "Domestic Production" in row[1])
    return {
        "oil_stocks": reading(observed, f"{Decimal(stocks[1]):,.1f}M bbl"),
        "oil_change": reading(observed, f"{Decimal(stocks[3]):+,.1f}M bbl"),
        "oil_output": reading(observed, f"{Decimal(output[2].replace(',', '')) / 1000:,.2f}M b/d"),
    }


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


def snapshot_for(slug, today, data):
    sources = {key: data[key] for key in providers_for(slug)}
    if slug == MARKET_SLUG:
        return {"checked_on": today.isoformat(), **sources}
    if slug in FX:
        area, country, _, _ = FX[slug]
        observations = {
            "fed": sources["fed"], "local_rate": sources["bis"][area],
            "us_cpi": reading(date.fromisoformat(sources["us_cpi"]["date"]), sources["us_cpi"]["headline"], monthly=True),
            "local_cpi": sources["oecd"][country] if country else sources["japan"],
        }
    else:
        available = {**sources, **sources.get("fred", {}), **sources.get("eia", {})}
        if "us_cpi" in available:
            cpi = available["us_cpi"]
            available["us_cpi"] = reading(date.fromisoformat(cpi["date"]), cpi["headline"], monthly=True)
        observations = {key: available[key] for key, _ in MACRO_ROWS[slug]}
    return {"checked_on": today.isoformat(), "observations": observations}


def would_regress(slug, previous, snapshot):
    if not previous:
        return False
    if slug == MARKET_SLUG:
        return snapshot_regresses(previous, snapshot)
    return any(value["date"] < previous["observations"].get(key, {}).get("date", "")
               for key, value in snapshot["observations"].items())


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
                cells[f"{name}_period"] = item["date"][:7] if item.get("monthly") else item["date"]
        return cells

    if slug in FX:
        _, _, name, usd_first = FX[slug]
        column_names = (US, name) if usd_first else (name, US)
        rows = []
        for label, us_key, local_key in ((POLICY, "fed", "local_rate"), (CPI, "us_cpi", "local_cpi")):
            us, local = inputs[us_key], inputs[local_key]
            rows.append((label[language], cells(us, local) if usd_first else cells(local, us)))
        sources = (SOURCES[0], SOURCES[2], EXTRA_SOURCES["bis"], EXTRA_SOURCES["japan" if slug == "usdjpy-forecast" else "oecd"])
    else:
        column_names = (("Latest reading", "أحدث قراءة"), ("", ""))
        rows = [(label[language], cells(inputs[key])) for key, label in MACRO_ROWS[slug]]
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
        "fundamentals_sources": sources,
        "fundamentals_is_crypto_macro": slug in {"btcusd-forecast", "ethusd-forecast"},
    }
