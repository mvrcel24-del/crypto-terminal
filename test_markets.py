"""Offline tests for persistence, market data and comparison math."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

import markets
import market_worker
from test_charts import NOW, history


class MarketDataTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = markets.Store(Path(folder) / "markets.sqlite3")
        self.budget = markets.RequestBudget()

    def test_persistent_order_and_rollback(self):
        self.store.save_watch({"SOL": "SOLUSD", "BTC": "XBTUSD"})
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.save_watch({"BAD": "SOLUSD", "DUP": "SOLUSD"})
        self.assertEqual(list(markets.Store(self.store.path).watch()), ["SOL", "BTC"])

    def test_legacy_and_dynamic_symbols(self):
        pairs = markets.catalog({
            "XXBTZUSD": {"wsname": "XBT/USD", "status": "online"},
            "XXDGZUSD": {"wsname": "XDG/USD", "status": "online"},
            "SOLUSD": {"wsname": "SOL/USD", "status": "cancel_only"},
            "EURUSD": {"wsname": "EUR/USD", "status": "online"},
            "XBTEUR": {"wsname": "XBT/EUR", "status": "online"},
            "XBTUSD.d": {"wsname": "XBT/USD", "status": "online"},
            "invalid": None,
        })
        self.assertEqual(pairs, {"BTC": "XBTUSD", "DOGE": "XXDGZUSD"})
        self.assertEqual(markets.ticker_price({"XXBTZUSD": {"c": ["101"]}}, "XBTUSD"), 101)
        with self.assertRaises(ValueError):
            markets.ticker_price({"XXBTZUSD": {"c": ["NaN"]}}, "XBTUSD")

    def test_comparison_math_and_rejections(self):
        def bars(a, b):
            return [SimpleNamespace(end=i, close=p) for i, p in enumerate([a, b])]
        left, right = bars(200, 220), bars(2, 1)
        result = markets.indexed({"A": left, "B": right})
        self.assertEqual(result["A"][0], 100)
        self.assertAlmostEqual(result["A"][1], 110)
        self.assertEqual(result["B"], [100, 50])
        for series in ({"A": left}, {str(i): left for i in range(5)},
                       {"A": left, "B": bars(0, 1)}, {"A": left, "B": right[:1]}):
            with self.assertRaises(ValueError):
                markets.indexed(series)
        right[-1].end = 3
        with self.assertRaisesRegex(ValueError, "timestamp"):
            markets.indexed({"A": left, "B": right})

    def test_cache_hit_and_dated_offline_fallback(self):
        reader = markets.History(self.store, self.budget)
        with patch("kraken.time", return_value=NOW), patch("kraken.fetch_ohlc", side_effect=history) as get:
            result = reader.load("SOLUSD", 5, 489)
            self.assertEqual(reader.load("SOLUSD", 5, 489), result)
            self.assertEqual(get.call_count, 1)
        with patch("kraken.time", return_value=NOW + 300), patch.object(self.budget, "call", side_effect=TimeoutError("offline")):
            cached, stamp, error = reader.load("SOLUSD", 5, 489)
            self.assertEqual(cached, result[0])
            self.assertEqual((stamp, error), (NOW, "offline"))
            with self.assertRaises(TimeoutError):
                reader.load("SOLUSD", 60, 369)

    def test_rate_limit_and_cooldown(self):
        cause = requests.HTTPError(response=Mock(status_code=429, headers={"Retry-After": "75"}))
        call = Mock(side_effect=[1, cause])
        with patch("markets.time.monotonic", return_value=100), patch("markets.time.sleep") as wait:
            self.assertEqual(self.budget.call(call), 1)
            with self.assertRaises(requests.HTTPError):
                self.budget.call(call)
            self.assertGreaterEqual(wait.call_args.args[0], 1)
            with self.assertRaisesRegex(ValueError, "rate limit"):
                self.budget.call(call)
            self.assertEqual(call.call_count, 2)
            self.assertEqual(self.budget.blocked_until, 175)

    def test_large_watchlist_has_bounded_requests(self):
        watch = {f"C{i}": f"C{i}USD" for i in range(100)}
        tickers = {pair: {"c": ["100"]} for pair in watch.values()}
        self.budget.call = lambda operation, *args: operation(*args)
        worker = market_worker.Fetch(("C0", "24h", 5), watch, self.store, self.budget, 200)
        with patch("kraken.time", return_value=NOW), patch("markets.public", return_value=tickers) as get, \
                patch("kraken.fetch_ohlc", side_effect=history) as fetch:
            worker.load_quotes()
            get.assert_called_once_with("Ticker")
            self.assertEqual(fetch.call_count, 6)
            first = {c.args[0] for c in fetch.call_args_list}
            fetch.reset_mock()
            worker.load_quotes()
            self.assertFalse(first.intersection(c.args[0] for c in fetch.call_args_list))
