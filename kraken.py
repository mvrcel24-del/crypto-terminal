"""Kraken public OHLC data and validation."""

from dataclasses import dataclass
from datetime import UTC, datetime
import math
from time import time

import requests

URL = "https://api.kraken.com/0/public/OHLC"
INTERVAL_MINUTES = 60
CANDLE_COUNT = 25
# Period -> (candle length in minutes, duration in hours).
PERIODS = {"24h": (5, 24), "7d": (60, 168), "30d": (240, 720)}
TIMEOUT_SECONDS = 15
COINS = {
    "BTC": "XBTUSD",
    "ETH": "ETHUSD",
    "SOL": "SOLUSD",
    "TRX": "TRXUSD",
}
# Kraken may return an internal market name instead of the requested alias.
PAIR_KEYS = {"XBTUSD": "XXBTZUSD", "ETHUSD": "XETHZUSD"}


def close_price(candle: object, label: str) -> float:
    """Read a positive finite closing price from a Kraken candle."""
    if not isinstance(candle, list) or len(candle) < 5:
        raise ValueError(f"Missing {label} closing price")
    return number(candle[4], f"{label} price")


def number(raw: object, label: str, *, allow_zero: bool = False) -> float:
    """Parse a finite positive market value, allowing zero for volume."""

    if isinstance(raw, bool) or not isinstance(raw, (str, float, int)):
        raise ValueError(f"Invalid {label} type")
    try:
        price = float(raw)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"Invalid {label}") from exc
    if not math.isfinite(price) or price < 0 or (price == 0 and not allow_zero):
        raise ValueError(f"Invalid sign or non-finite {label}")
    return price


def read_candles(data: object, pair: str) -> list:
    """Extract the requested pair, including Kraken's internal aliases."""
    if not isinstance(data, dict) or not isinstance(data.get("error"), list):
        raise ValueError("Invalid Kraken response or missing error list")
    if data["error"]:
        raise ValueError(f"Kraken returned {data['error']!r}")
    result = data.get("result")
    if not isinstance(result, dict):
        raise ValueError("Missing or invalid result")
    key = pair if pair in result else PAIR_KEYS.get(pair, pair)
    candles = result.get(key)
    if not isinstance(candles, list):
        raise ValueError("Missing or invalid candles for requested pair")
    return candles


def validate_window(candles: list, interval: int, count: int, now: int | None = None) -> list:
    """Require consecutive candles ending in the current UTC interval."""
    if len(candles) < count:
        raise ValueError(f"Need {count} candles, received {len(candles)}")
    window = candles[-count:]
    step = interval * 60
    if now is None:
        now = int(time())
    current = now - now % step
    expected = current - (count - 1) * step
    for candle in window:
        if not isinstance(candle, list) or len(candle) < 5:
            raise ValueError("Incomplete candle")
        timestamp = candle[0]
        if type(timestamp) is not int or timestamp != expected:
            raise ValueError(f"Invalid or missing candle at UTC timestamp {expected}")
        expected += step
    return window


def parse_market_data(data: object, pair: str) -> tuple[float, float]:
    """Return price and approximate daily change for the table."""
    candles = read_candles(data, pair)
    window = validate_window(candles, INTERVAL_MINUTES, CANDLE_COUNT)
    price = close_price(window[-1], "current")
    old_price = close_price(window[0], "historical")
    change = (price - old_price) / old_price * 100
    if not math.isfinite(change):
        raise ValueError("Percentage change is out of range")
    return price, change


def fetch_ohlc(pair: str, interval: int) -> object:
    """Fetch candles for a USD pair using Kraken's public API."""
    response = requests.get(
        URL,
        params={"pair": pair, "interval": interval},
        timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    try:
        data = response.json()
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid JSON response") from exc
    return data


def get_market_data(pair: str) -> tuple[float, float]:
    """Fetch the latest hourly data for a table row."""
    return parse_market_data(fetch_ohlc(pair, INTERVAL_MINUTES), pair)


@dataclass(frozen=True)
class Candle:
    """Completed candle with its closing time in UTC."""

    end: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


def parse_candle(row: list, interval: int) -> Candle:
    """Validate OHLC bounds and volume after timestamp validation."""
    if len(row) < 7:
        raise ValueError("Missing OHLCV fields")
    opening = number(row[1], "open")
    high = number(row[2], "high")
    low = number(row[3], "low")
    close = number(row[4], "close")
    volume = number(row[6], "volume", allow_zero=True)
    if not (low <= opening <= high and low <= close <= high):
        raise ValueError(f"Inconsistent OHLC at {row[0]}")
    end = datetime.fromtimestamp(row[0] + interval * 60, UTC)
    return Candle(end, opening, high, low, close, volume)


def get_history(pair: str, period: str, extra: int = 0, interval: int | None = None) -> list[Candle]:
    """Include preceding candles for indicators, excluding the unfinished candle."""
    default, hours = PERIODS[period]
    interval = interval or default
    visible = hours * 60 // interval + 1
    count = visible + extra
    if count > 720:
        raise ValueError("History exceeds Kraken's 720 completed candles")
    rows = read_candles(fetch_ohlc(pair, interval), pair)
    window = validate_window(rows, interval, count + 1)
    return [parse_candle(row, interval) for row in window[:-1]]
