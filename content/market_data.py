import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

import requests
from django.db import transaction
from django.utils import timezone

from .market_models import MarketBar, MarketQuote, MarketQuoteSample


logger = logging.getLogger(__name__)
COINBASE = "https://api.exchange.coinbase.com"
HYPERLIQUID = "https://api.hyperliquid.xyz/info"
GROUPS = {
    "currencies": ("Currencies", "العملات"), "commodities": ("Commodities", "السلع"),
    "indices": ("Indices", "المؤشرات"), "crypto": ("Crypto", "العملات الرقمية"), "stocks": ("Stocks", "الأسهم"),
}
RANGES = {"1d": (300, 1, "5m"), "7d": (3600, 7, "1h"), "30d": (86400, 30, "1d")}
QUOTE_INTERVAL = 15
FRESH_SECONDS = 75


@dataclass(frozen=True)
class Instrument:
    slug: str
    symbol: str
    name: str
    name_ar: str
    code: str
    group: str
    regions: tuple[str, ...]
    precision: int = 2

    @property
    def provider(self):
        return "Coinbase" if self.group == "crypto" else "Trade[XYZ] · Hyperliquid"

    @property
    def source_url(self):
        if self.group == "crypto":
            return f"https://www.coinbase.com/advanced-trade/spot/{self.code}"
        return f"https://app.hyperliquid.xyz/trade/{self.code}"


INSTRUMENTS = {
    item.slug: item for item in (
        Instrument("eurusd", "EUR/USD", "Euro / US dollar", "اليورو / الدولار الأميركي", "xyz:EUR", "currencies", ("US", "EA"), 4),
        Instrument("gbpusd", "GBP/USD", "British pound / US dollar", "الجنيه الإسترليني / الدولار الأميركي", "xyz:GBP", "currencies", ("US", "GB"), 4),
        Instrument("usdjpy", "USD/JPY", "US dollar / Japanese yen", "الدولار الأميركي / الين الياباني", "xyz:JPY", "currencies", ("US", "JP")),
        Instrument("gold", "XAU", "Gold", "الذهب", "xyz:GOLD", "commodities", ("US", "EA")),
        Instrument("silver", "XAG", "Silver", "الفضة", "xyz:SILVER", "commodities", ("US",)),
        Instrument("wti", "WTI", "WTI crude oil", "خام غرب تكساس", "xyz:CL", "commodities", ("US",)),
        Instrument("brent", "BRENT", "Brent crude oil", "خام برنت", "xyz:BRENTOIL", "commodities", ("US",)),
        Instrument("copper", "COPPER", "Copper", "النحاس", "xyz:COPPER", "commodities", ("US", "CN"), 3),
        Instrument("natgas", "NATGAS", "Natural gas", "الغاز الطبيعي", "xyz:NATGAS", "commodities", ("US",), 3),
        Instrument("platinum", "PLATINUM", "Platinum", "البلاتين", "xyz:PLATINUM", "commodities", ("US",)),
        Instrument("sp500", "SP500", "S&P 500-linked contract", "عقد مرتبط بمؤشر إس آند بي 500", "xyz:SP500", "indices", ("US",)),
        Instrument("xyz100", "XYZ100", "US tech 100 contract", "عقد قطاع التقنية الأميركي 100", "xyz:XYZ100", "indices", ("US",)),
        Instrument("jp225", "JP225", "Japan 225-linked contract", "عقد مرتبط بمؤشر اليابان 225", "xyz:JP225", "indices", ("JP",)),
        Instrument("kr200", "KR200", "Korea 200-linked contract", "عقد مرتبط بمؤشر كوريا 200", "xyz:KR200", "indices", ("KR",)),
        Instrument("nifty", "NIFTY", "Nifty-linked contract", "عقد مرتبط بمؤشر نيفتي", "xyz:NIFTY", "indices", ("IN",)),
        Instrument("btcusd", "BTC/USD", "Bitcoin", "بيتكوين", "BTC-USD", "crypto", ("US", "EA")),
        Instrument("ethusd", "ETH/USD", "Ethereum", "إيثيريوم", "ETH-USD", "crypto", ("US", "EA")),
        Instrument("solusd", "SOL/USD", "Solana", "سولانا", "SOL-USD", "crypto", ("US",)),
        Instrument("linkusd", "LINK/USD", "Chainlink", "تشين لينك", "LINK-USD", "crypto", ("US",)),
        Instrument("dogeusd", "DOGE/USD", "Dogecoin", "دوج كوين", "DOGE-USD", "crypto", ("US",), 5),
        Instrument("adausd", "ADA/USD", "Cardano", "كاردانو", "ADA-USD", "crypto", ("US",), 4),
        Instrument("avaxusd", "AVAX/USD", "Avalanche", "أفالانش", "AVAX-USD", "crypto", ("US",)),
        Instrument("aapl", "AAPL", "Apple", "آبل", "xyz:AAPL", "stocks", ("US",)),
        Instrument("nvda", "NVDA", "NVIDIA", "إنفيديا", "xyz:NVDA", "stocks", ("US",)),
        Instrument("msft", "MSFT", "Microsoft", "مايكروسوفت", "xyz:MSFT", "stocks", ("US",)),
        Instrument("amzn", "AMZN", "Amazon", "أمازون", "xyz:AMZN", "stocks", ("US",)),
        Instrument("meta", "META", "Meta Platforms", "ميتا", "xyz:META", "stocks", ("US",)),
        Instrument("tsla", "TSLA", "Tesla", "تسلا", "xyz:TSLA", "stocks", ("US",)),
        Instrument("googl", "GOOGL", "Alphabet", "ألفابت", "xyz:GOOGL", "stocks", ("US",)),
    )
}


def quote_value(value):
    result = Decimal(str(value))
    if not result.is_finite() or not 0 < result < 10**12:
        raise ValueError("Invalid market price")
    return result


def request_json(url, *, body=None, params=None):
    if body is None:
        response = requests.get(url, params=params, timeout=(3, 6))
    else:
        response = requests.post(url, json=body, timeout=(3, 6))
    response.raise_for_status()
    return response.json()


def hyperliquid_mids():
    return request_json(HYPERLIQUID, body={"type": "allMids", "dex": "xyz"}), timezone.now()


def spot_quote(instrument):
    result = request_json(f"{COINBASE}/products/{instrument.code}/ticker")
    return quote_value(result["price"]), datetime.fromisoformat(result["time"])


@transaction.atomic
def store_quote(instrument, price, timestamp):
    # Preserve the most recent upstream observation if requests return out of order.
    if not timezone.is_aware(timestamp) or timestamp > timezone.now() + timedelta(seconds=10):
        raise ValueError("Invalid quote timestamp")
    MarketQuoteSample.objects.get_or_create(instrument=instrument.slug, observed_at=timestamp, defaults={"price": price})
    existing, created = MarketQuote.objects.get_or_create(
        instrument=instrument.slug, defaults={"price": price, "observed_at": timestamp},
    )
    if not created and timestamp > existing.observed_at:
        MarketQuote.objects.filter(pk=existing.pk, observed_at__lt=timestamp).update(price=price, observed_at=timestamp)


PROVIDER_ERRORS = (requests.RequestException, ValueError, KeyError, TypeError, InvalidOperation, IndexError)


def sync_quotes():
    count = 0
    with ThreadPoolExecutor(max_workers=5) as executor:
        perps = executor.submit(hyperliquid_mids)
        spots = {item: executor.submit(spot_quote, item) for item in INSTRUMENTS.values() if item.group == "crypto"}
        try:
            mids, observed_at = perps.result()
            if not isinstance(mids, dict):
                raise ValueError("Invalid quote snapshot")
            for item in INSTRUMENTS.values():
                value = mids.get(item.code)
                if value is not None:
                    try:
                        store_quote(item, quote_value(value), observed_at)
                        count += 1
                    except (ValueError, InvalidOperation):
                        logger.warning("Invalid quote for %s", item.slug)
        except PROVIDER_ERRORS:
            logger.warning("Hyperliquid quote refresh failed")
        for instrument, future in spots.items():
            try:
                store_quote(instrument, *future.result())
                count += 1
            except PROVIDER_ERRORS:
                logger.warning("Coinbase quote refresh failed for %s", instrument.slug)
    return count


def fetch_bars(instrument, interval, exchange_interval, start, until):
    if instrument.group == "crypto":
        rows = request_json(f"{COINBASE}/products/{instrument.code}/candles", params={
            "granularity": interval, "start": start.isoformat(), "end": until.isoformat(),
        })
        values = ((datetime.fromtimestamp(ts, UTC), o, h, low, c) for ts, low, h, o, c, _ in rows)
    else:
        rows = request_json(HYPERLIQUID, body={"type": "candleSnapshot", "req": {
            "coin": instrument.code, "interval": exchange_interval,
            "startTime": int(start.timestamp() * 1000), "endTime": int(until.timestamp() * 1000),
        }})
        values = ((datetime.fromtimestamp(row["t"] / 1000, UTC), row["o"], row["h"], row["l"], row["c"]) for row in rows)
    bars = []
    for ts, o, h, low, c in values:
        o, h, low, c = map(quote_value, (o, h, low, c))
        if ts > until or ts + timedelta(seconds=interval) < start or not low <= min(o, c) <= max(o, c) <= h:
            continue
        bars.append(MarketBar(instrument=instrument.slug, interval=interval, opened_at=ts, open=o, high=h, low=low, close=c))
    return bars


def sync_bars(instrument, range_key):
    interval, days, exchange_interval = RANGES[range_key]
    until = timezone.now()
    return store_bars(fetch_bars(instrument, interval, exchange_interval, until - timedelta(days=days), until))


def store_bars(bars):
    MarketBar.objects.bulk_create(bars, update_conflicts=True, unique_fields=("instrument", "interval", "opened_at"),
                                  update_fields=("open", "high", "low", "close"))
    return len(bars)


def quote_rows(slugs):
    fresh_after = timezone.now() - timedelta(seconds=FRESH_SECONDS)
    return {
        row.instrument: {
            "price": format(row.price, f",.{INSTRUMENTS[row.instrument].precision}f"),
            "time": row.observed_at.isoformat(), "live": row.observed_at >= fresh_after,
        }
        for row in MarketQuote.objects.filter(instrument__in=slugs)
    }
