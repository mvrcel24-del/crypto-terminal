"""Display a one-time snapshot of USD cryptocurrency prices from Kraken."""

import logging
import math

import requests
from rich.console import Console
from rich.table import Table

logger = logging.getLogger(__name__)
URL = "https://api.kraken.com/0/public/OHLC"
INTERVAL_MINUTES = 60
CANDLE_COUNT = 25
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
    raw = candle[4]
    if isinstance(raw, bool) or not isinstance(raw, (str, float, int)):
        raise ValueError(f"Invalid {label} price type")
    try:
        price = float(raw)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"Invalid {label} price") from exc
    if not math.isfinite(price) or price <= 0:
        raise ValueError(f"Expected a positive finite {label} price")
    return price


def parse_market_data(data: object, pair: str) -> tuple[float, float]:
    """Return price and approximate daily change, or raise ValueError for bad data."""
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
    if len(candles) < CANDLE_COUNT:
        raise ValueError(f"Need {CANDLE_COUNT} hourly candles, received {len(candles)}")

    price = close_price(candles[-1], "current")
    old_price = close_price(candles[-CANDLE_COUNT], "historical")
    change = (price - old_price) / old_price * 100
    if not math.isfinite(change):
        raise ValueError("Percentage change is out of range")
    return price, change


def get_market_data(pair: str) -> tuple[float, float]:
    """Fetch hourly candles for a USD pair using Kraken's public API."""
    response = requests.get(
        URL,
        params={"pair": pair, "interval": INTERVAL_MINUTES},
        timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    try:
        data = response.json()
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid JSON response") from exc
    return parse_market_data(data, pair)


def format_price(price: float) -> str:
    """Format a validated USD price without rounding tiny values to zero."""
    if price < 1e-8:
        return f"${price:.4e}"
    decimals = 2 if price >= 1 else 4 if price >= 0.01 else 8
    return f"${price:,.{decimals}f}"


def main() -> None:
    """Print the market table and report individual pair failures to stderr."""
    table = Table(title="CRYPTO TERMINAL", border_style="cyan")
    table.add_column("Asset", style="cyan")
    table.add_column("Price", justify="right")
    table.add_column("24H Change (~)", justify="right")

    for name, pair in COINS.items():
        try:
            price, change = get_market_data(pair)
        except (requests.RequestException, ValueError) as exc:
            logger.warning("%s (%s) unavailable — %s: %s", name, pair, type(exc).__name__, exc)
            table.add_row(name, "Unavailable", "-")
            continue

        color = "green" if change >= 0 else "red"
        table.add_row(name, format_price(price), f"[{color}]{change:+.2f}%[/{color}]")

    Console().print(table)


if __name__ == "__main__":
    main()
