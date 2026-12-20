"""Show a Kraken price table or a historical USD chart."""

import argparse
import logging
import math
from time import time
from datetime import UTC, datetime
from pathlib import Path

import requests
from rich.console import Console
from rich.table import Table

logger = logging.getLogger(__name__)
URL = "https://api.kraken.com/0/public/OHLC"
INTERVAL_MINUTES = 60
CANDLE_COUNT = 25
# Period -> (candle length in minutes, duration in hours).
PERIODS = {"24h": (5, 24), "7d": (60, 168), "30d": (240, 720)}
BACKGROUND = "#1a1b26"
TEXT = "#c0caf5"
ACCENT = "#7aa2f7"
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


def validate_window(candles: list, interval: int, count: int) -> list:
    """Require consecutive candles ending in the current UTC interval."""
    if len(candles) < count:
        raise ValueError(f"Need {count} candles, received {len(candles)}")
    window = candles[-count:]
    step = interval * 60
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


def get_history(pair: str, period: str) -> tuple[list[datetime], list[float]]:
    """Build a full period from completed candles, including both endpoints."""
    interval, hours = PERIODS[period]
    steps = hours * 60 // interval
    candles = read_candles(fetch_ohlc(pair, interval), pair)
    # One extra close for the starting point and one unfinished candle.
    window = validate_window(candles, interval, steps + 2)
    dates = []
    prices = []
    for candle in window[:-1]:
        # Kraken timestamps mark the start, not the close, of a candle.
        end = candle[0] + interval * 60
        dates.append(datetime.fromtimestamp(end, UTC))
        prices.append(close_price(candle, "historical"))
    return dates, prices


def format_price(price: float) -> str:
    """Format a validated USD price without rounding tiny values to zero."""
    if price < 1e-8:
        return f"${price:.4e}"
    decimals = 2 if price >= 1 else 4 if price >= 0.01 else 8
    return f"${price:,.{decimals}f}"


def show_table() -> None:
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


def show_chart(symbol: str, period: str, output: Path | None) -> None:
    """Display a Tokyo Night chart or save it without opening a GUI."""
    dates, prices = get_history(COINS[symbol], period)
    import matplotlib.dates as mdates
    from matplotlib.figure import Figure

    if output:
        figure = Figure(figsize=(11, 5.5), layout="constrained")
    else:
        import matplotlib.pyplot as plt

        if plt.get_backend().lower() == "agg":
            raise RuntimeError("No interactive display. Use --save chart.png")
        figure = plt.figure(figsize=(11, 5.5), layout="constrained")

    try:
        figure.set_facecolor(BACKGROUND)
        ax = figure.subplots()
        ax.set_facecolor(BACKGROUND)
        ax.set_title(f"{symbol} / USD   ·   {period}", loc="left", color=TEXT,
                     fontsize=17, weight="bold", pad=18)
        ax.set_title(f"Last close   {format_price(prices[-1])}", loc="right", color=ACCENT)
        ax.plot(dates, prices, color=ACCENT, linewidth=1.8)
        ax.scatter(dates[-1], prices[-1], color=ACCENT, s=35, zorder=3)
        ax.grid(axis="y", color=TEXT, alpha=0.15)
        ax.spines[:].set_visible(False)
        ax.tick_params(colors=TEXT, length=0, pad=8)
        ax.margins(x=0.02, y=0.12)
        ax.set_ylabel("Price (USD)", color=TEXT, labelpad=12)
        ax.set_xlabel("Close time (UTC)", color=TEXT, labelpad=12)
        ax.ticklabel_format(axis="y", useOffset=False, style="plain")
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(tz=UTC, minticks=4, maxticks=8))
        date_format = "%H:%M\n%d %b" if period == "24h" else "%d %b\n%Y"
        ax.xaxis.set_major_formatter(mdates.DateFormatter(date_format, tz=UTC))
        if output:
            figure.savefig(output, format="png", dpi=150)
            print(f"Saved {output}")
        else:
            plt.show()
    finally:
        if not output:
            plt.close(figure)


def main(argv: list[str] | None = None) -> int:
    """Run the default table or the requested chart."""
    parser = argparse.ArgumentParser(description="Show Kraken USD prices or a historical chart.")
    parser.add_argument("--version", action="version", version="Crypto Terminal v0.4")
    parser.add_argument("--chart", type=str.upper, choices=list(COINS), help="Chart one asset")
    parser.add_argument("--period", choices=list(PERIODS), help="Chart duration (default 24h)")
    parser.add_argument("--save", type=Path, metavar="FILE.png", help="Save instead of opening a window")
    args = parser.parse_args(argv)
    if not args.chart:
        if args.period or args.save:
            parser.error("--period and --save require --chart")
        show_table()
        return 0
    if args.save and args.save.suffix.lower() != ".png":
        parser.error("--save requires a .png filename")
    try:
        show_chart(args.chart, args.period or "24h", args.save)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        logger.error("%s chart unavailable: %s", args.chart, exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
