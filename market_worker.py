"""Serialized market requests and bounded background history updates."""

import json
import sqlite3

from PySide6.QtCore import QThread, Signal

import kraken
import markets
from portfolio import amount

ERRORS = (OSError, ValueError, ArithmeticError, sqlite3.Error)
MAX_BASELINES = 6


class Fetch(QThread):
    portfolio_prices = Signal(object, int)
    history = Signal(object, int, str)
    quote = Signal(str, object, str)
    cached_quote = Signal(str, object, int, str)
    catalog = Signal(object, str)
    failed = Signal(str)

    def __init__(self, key, watch, store, budget, extra, force=False):
        super().__init__()
        self.key = key
        self.watch = watch.copy()
        self.held_pairs = set()
        self.store = store
        self.budget = budget
        self.extra = extra
        self.force = force
        self.reader = markets.History(store, budget)

    def load_chart(self):
        symbol, period, interval = self.key[:3]
        symbols = self.key[3] if len(self.key) > 3 else (symbol,)
        count = kraken.PERIODS[period][1] * 60 // interval + 1
        series = {}
        stamps = []
        stale = []
        for asset in symbols:
            if self.isInterruptionRequested():
                return
            bars, stamp, error = self.reader.load(
                self.watch[asset], interval, count + self.extra, self.force
            )
            series[asset] = bars
            stamps.append(stamp)
            if error:
                stale.append(f"{asset}: {error}")
        if len(series) > 1:
            markets.indexed({s: bars[self.extra:] for s, bars in series.items()})
        self.history.emit(series, min(stamps), " · ".join(stale))

    def load_catalog(self):
        stamp, pairs = self.store.read("catalog", 0)
        if isinstance(pairs, dict) and pairs and 0 <= kraken.time() - stamp < 86400:
            self.catalog.emit(pairs, "")
            return
        try:
            pairs = self.budget.call(lambda: markets.catalog(markets.public("AssetPairs")))
            self.store.put("catalog", 0, pairs, int(kraken.time()))
        except ERRORS as error:
            self.catalog.emit(pairs if isinstance(pairs, dict) else {}, str(error))
        else:
            self.catalog.emit(pairs, "")

    def offline_quote(self, symbol, pair, error):
        if pair in self.saved:
            stamp, payload = self.saved[pair]
            try:
                price, trace = json.loads(payload)
                price = kraken.number(price, "cached price")
                trace = [kraken.number(p, "cached close") for p in trace]
                change = (price - trace[0]) / trace[0] * 100 if len(trace) == 25 else None
                if 0 < stamp <= kraken.time():
                    self.cached_quote.emit(symbol, (price, change, trace), stamp, str(error))
                    return
            except (TypeError, ValueError, ArithmeticError):
                pass
        self.quote.emit(symbol, None, str(error))

    def load_quotes(self):
        self.saved = self.store.quotes()
        # Omitting pair returns all tickers, independent of watchlist length.
        try:
            tickers = self.budget.call(markets.public, "Ticker")
        except ERRORS as error:
            self.portfolio_prices.emit({}, int(kraken.time()))
            for symbol, pair in self.watch.items():
                self.offline_quote(symbol, pair, error)
            return

        missing = []
        now = int(kraken.time())
        # Preserve the exchange's decimal text separately from plotting floats.
        exact = {}
        for pair in self.held_pairs.union(self.watch.values()):
            try:
                exact[pair] = amount(markets.ticker_raw(tickers, pair), "ticker", 18)
            except ValueError:
                continue
        self.portfolio_prices.emit(exact, now)
        snapshots = {pair: (str(price), []) for pair, price in exact.items()}
        for symbol, pair in self.watch.items():
            if self.isInterruptionRequested():
                return
            try:
                price = markets.ticker_price(tickers, pair)
                stamp, rows = self.store.read(pair, 60)
                if stamp // 3600 != now // 3600:
                    rows = None
                try:
                    data = markets.quote_data(price, rows, now)
                except (ValueError, ArithmeticError):
                    data = (price, None, [])
                self.quote.emit(symbol, data, "")
                snapshots[pair] = (str(exact.get(pair, price)), data[2])
                if data[1] is None:
                    missing.append((symbol, pair, price))
            except ERRORS as error:
                self.offline_quote(symbol, pair, error)
        self.store.save_quotes(snapshots, now)

        # Prevent a broken market from starving the rest of the queue.
        missing.sort(key=lambda item: self.budget.attempts.get(item[1], 0))
        for symbol, pair, price in missing[:MAX_BASELINES]:
            if self.isInterruptionRequested():
                return
            self.budget.attempts[pair] = kraken.time()
            try:
                rows = self.budget.call(self.reader.download, pair, 60)
                now = int(kraken.time())
                data = markets.quote_data(price, rows, now)
                self.store.put(pair, 60, rows[-721:], now)
                self.store.save_quotes({pair: (str(exact.get(pair, price)), data[2])}, now)
                self.quote.emit(symbol, data, "")
            except ERRORS as error:
                self.quote.emit(symbol, (price, None, []), str(error))

    def run(self):
        try:
            try:
                self.load_chart()
            except ERRORS as error:
                self.history.emit(None, 0, str(error))
            if not self.isInterruptionRequested():
                self.load_catalog()
            if not self.isInterruptionRequested():
                self.load_quotes()
        except ERRORS as error:
            self.failed.emit(str(error))
