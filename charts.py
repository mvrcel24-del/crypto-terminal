"""Tokyo Night market charts and price formatting."""

from datetime import UTC
from pathlib import Path
from typing import TYPE_CHECKING

import indicators
from kraken import COINS, PERIODS, Candle, get_history

if TYPE_CHECKING:
    from matplotlib.figure import Figure

BACKGROUND = "#1a1b26"
TEXT = "#c0caf5"
ACCENT = "#7aa2f7"


def format_price(price: float) -> str:
    """Format a validated USD price without rounding tiny values to zero."""
    if price < 1e-8:
        return f"${price:.4e}"
    decimals = 2 if price >= 1 else 4 if price >= 0.01 else 8
    return f"${price:,.{decimals}f}"


GREEN = "#9ece6a"
RED = "#f7768e"
PURPLE = "#bb9af7"
GOLD = "#e0af68"
CYAN = "#7dcfff"


def draw_chart(
    figure: "Figure",
    symbol: str,
    period: str,
    history: list[Candle],
    kind: str,
    enabled: set[str],
    panels: list[str],
    interval: int | None = None,
) -> None:
    """Compute on full history, then draw only the requested UTC window."""
    import matplotlib.dates as mdates

    start = indicators.warmup(enabled)
    visible = history[start:]
    prices = [bar.close for bar in history]
    dates = [bar.end for bar in visible]
    green, red = ("#22AB94", "#F23645") if interval else (GREEN, RED)
    colors = [green if bar.close >= bar.open else red for bar in visible]
    width = 0.72 * (interval or PERIODS[period][0]) / (24 * 60)  # Matplotlib measures dates in days.

    figure.set_facecolor(BACKGROUND)
    axes = figure.subplots(len(panels) + 1, sharex=True, squeeze=False,
                           height_ratios=[4] + [1.35] * len(panels))[:, 0]
    for axis in axes:
        axis.set_facecolor(BACKGROUND)
        axis.grid(axis="y", color=TEXT, alpha=0.15)
        axis.set_axisbelow(True)
        axis.spines[:].set_visible(False)
        axis.tick_params(colors=TEXT, length=0, pad=8)
        axis.margins(x=0.01, y=0.12)
        axis.ticklabel_format(axis="y", useOffset=False, style="plain")

    ax = axes[0]
    ax.set_title(f"{symbol} / USD   ·   {period}", loc="left", color=TEXT,
                 fontsize=17, weight="bold", pad=18)
    ax.set_title(f"Last close   {format_price(prices[-1])}", loc="right", color=ACCENT)
    ax.set_ylabel("Price (USD)", color=TEXT)
    if kind == "line":
        ax.plot(dates, prices[start:], color=ACCENT, linewidth=1.8)
        ax.scatter(dates[-1], prices[-1], color=ACCENT, s=35, zorder=3)
    else:
        ax.vlines(dates, [b.low for b in visible], [b.high for b in visible],
                  colors=colors, linewidth=0.8)
        bottoms = [min(b.open, b.close) for b in visible]
        heights = [abs(b.close - b.open) for b in visible]
        ax.bar(dates, heights, width=width, bottom=bottoms, color=colors,
               edgecolor=colors, linewidth=0.5)

    for name, length, color in (("sma20", 20, GOLD), ("sma50", 50, PURPLE), ("ema20", 20, CYAN)):
        if name in enabled:
            values = indicators.ema(prices) if name == "ema20" else indicators.sma(prices, length)
            ax.plot(dates, values[start:], color=color, label=f"{name[:3].upper()} {length}", lw=1.25)
    if ax.get_legend_handles_labels()[0]:
        ax.legend(loc="upper left", ncols=3, facecolor=BACKGROUND, edgecolor="none", labelcolor=TEXT)

    for panel, axis in zip(panels, axes[1:]):
        if panel == "rsi":
            axis.plot(dates, indicators.rsi(prices)[start:], color=PURPLE)
            axis.set_ylim(0, 100)
            axis.set_yticks([0, 30, 50, 70, 100])
            axis.set_ylabel("RSI 14", color=TEXT)
        elif panel == "volume":
            axis.bar(dates, [b.volume for b in visible], width=width, color=colors)
            axis.set_ylabel(f"Volume\n({symbol})", color=TEXT)
        elif panel == "volatility":
            axis.plot(dates, indicators.volatility(prices)[start:], color=GOLD)
            axis.set_ylabel("Volatility\n20 (%)", color=TEXT)
            axis.set_ylim(bottom=0)

    bottom = axes[-1]
    bottom.set_xlabel("Close time (UTC)", color=TEXT, labelpad=12)
    bottom.xaxis.set_major_locator(mdates.AutoDateLocator(tz=UTC, minticks=4, maxticks=8))
    date_format = "%H:%M\n%d %b" if period == "24h" else "%d %b\n%Y"
    bottom.xaxis.set_major_formatter(mdates.DateFormatter(date_format, tz=UTC))


def show_chart(symbol: str, period: str, output: Path | None, kind: str, enabled: set[str]) -> None:
    """Load one history window and render to a desktop window or PNG."""
    from matplotlib.figure import Figure

    history = get_history(COINS[symbol], period, indicators.warmup(enabled))
    panels = [name for name in ("rsi", "volume", "volatility") if name in enabled]
    size = (11, 5.5 + 1.65 * len(panels))
    if output:
        figure = Figure(figsize=size, layout="constrained")
    else:
        import matplotlib.pyplot as plt

        if plt.get_backend().lower() == "agg":
            raise RuntimeError("No interactive display. Use --save chart.png")
        figure = plt.figure(figsize=size, layout="constrained")

    try:
        draw_chart(figure, symbol, period, history, kind, enabled, panels)
        if output:
            figure.savefig(output, format="png", dpi=150)
            print(f"Saved {output}")
        else:
            plt.show()
    finally:
        if not output:
            plt.close(figure)
