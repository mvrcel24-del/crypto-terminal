"""Crypto Terminal command line interface."""

import argparse
import logging
from pathlib import Path

import requests
from rich.console import Console
from rich.table import Table

from charts import format_price, show_chart
from kraken import COINS, PERIODS, get_market_data

logger = logging.getLogger(__name__)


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


def main(argv: list[str] | None = None) -> int:
    """Run the default table or the requested chart."""
    parser = argparse.ArgumentParser(description="Show Kraken USD prices or a historical chart.")
    parser.add_argument("--version", action="version", version="Crypto Terminal v0.9")
    parser.add_argument("--gui", action="store_true", help="Open the PySide6 desktop app")
    parser.add_argument("--chart", type=str.upper, choices=list(COINS), help="Chart one asset")
    parser.add_argument("--period", choices=list(PERIODS), help="Chart duration (default 24h)")
    parser.add_argument("--save", type=Path, metavar="FILE.png", help="Save instead of opening a window")
    parser.add_argument("--type", choices=["line", "candle"], help="Price chart (default line)")
    options = {
        "sma20": "20-period simple moving average",
        "sma50": "50-period simple moving average",
        "ema20": "20-period exponential moving average",
        "rsi": "Wilder RSI (14)",
        "volume": "Volume in base asset units",
        "volatility": "Sample deviation of 20 returns (percent)",
    }
    for name, description in options.items():
        parser.add_argument(f"--{name}", action="store_true", help=description)
    args = parser.parse_args(argv)
    enabled = {name for name in options if getattr(args, name)}
    if args.gui:
        if args.chart or args.period or args.save or args.type or enabled:
            parser.error("--gui cannot be combined with chart options")
        from desktop import run

        return run()
    if not args.chart:
        if args.period or args.save or args.type or enabled:
            parser.error("Chart options require --chart")
        show_table()
        return 0
    if args.save and args.save.suffix.lower() != ".png":
        parser.error("--save requires a .png filename")
    try:
        show_chart(args.chart, args.period or "24h", args.save, args.type or "line", enabled)
    except (OSError, ValueError, ArithmeticError, RuntimeError, ImportError) as exc:
        logger.error("%s chart unavailable: %s", args.chart, exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
