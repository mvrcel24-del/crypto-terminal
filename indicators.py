"""Indicators aligned with input closes. NaN marks the initial undefined values."""

from math import isfinite, nan
from statistics import fmean, stdev


def warmup(enabled: set[str]) -> int:
    """Reserve extra closes before the first visible point."""
    if enabled & {"ema20", "rsi"}:
        return 200  # Reduce sensitivity to the initial averages.
    if "sma50" in enabled:
        return 49
    if "volatility" in enabled:
        return 20
    if "sma20" in enabled:
        return 19
    return 0


def sma(prices: list[float], period: int) -> list[float]:
    """Average each trailing window of closes."""
    result = [nan] * len(prices)
    for end in range(period, len(prices) + 1):
        result[end - 1] = fmean(prices[end - period:end])
    return result


def ema(prices: list[float], period: int = 20) -> list[float]:
    """Seed with a simple average, then smooth with weight 2/(period+1)."""
    result = [nan] * len(prices)
    if len(prices) < period:
        return result
    result[period - 1] = fmean(prices[:period])
    weight = 2 / (period + 1)
    for i in range(period, len(prices)):
        previous = result[i - 1]
        result[i] = previous + weight * (prices[i] - previous)
    return result


def rsi(prices: list[float], period: int = 14) -> list[float]:
    """Wilder RSI seeded with arithmetic means of the first period changes."""
    result = [nan] * len(prices)
    if len(prices) <= period:
        return result
    changes = [prices[i] - prices[i - 1] for i in range(1, period + 1)]
    gain = fmean(max(change, 0) for change in changes)
    loss = fmean(max(-change, 0) for change in changes)
    for i in range(period, len(prices)):
        if i > period:
            change = prices[i] - prices[i - 1]
            gain += (max(change, 0) - gain) / period
            loss += (max(-change, 0) - loss) / period
        total = gain + loss
        result[i] = 100 * (gain / total) if total else 50.0
    return result


def volatility(prices: list[float], period: int = 20) -> list[float]:
    """Rolling sample standard deviation of simple returns, in percent per bar."""
    returns = [current / previous - 1 for previous, current in zip(prices, prices[1:])]
    if not all(isfinite(value) for value in returns):
        raise ValueError("Return is out of range")
    result = [nan] * len(prices)
    for end in range(period, len(returns) + 1):
        result[end] = 100 * stdev(returns[end - period:end])
        if not isfinite(result[end]):
            raise ValueError("Volatility is out of range")
    return result
