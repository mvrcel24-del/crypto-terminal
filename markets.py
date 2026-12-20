"""Public USD market data, local snapshots and comparison calculations."""

import json
import math
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import requests

import kraken


class Store:
    """Open short-lived connections so the GUI and worker never share one."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS watch (
                    position INTEGER PRIMARY KEY, symbol TEXT UNIQUE, pair TEXT UNIQUE
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                    pair TEXT, minutes INTEGER, updated INTEGER, payload TEXT,
                    PRIMARY KEY (pair, minutes)
                );
            """)
            if not db.execute("SELECT 1 FROM watch LIMIT 1").fetchone():
                self.replace(db, kraken.COINS)

    @staticmethod
    def replace(db, items):
        db.execute("DELETE FROM watch")
        db.executemany("INSERT INTO watch VALUES (?, ?, ?)",
                       ((i, symbol, pair) for i, (symbol, pair) in enumerate(items.items())))

    def save_watch(self, items):
        if not items:
            raise ValueError("Keep at least one asset")
        with closing(sqlite3.connect(self.path)) as db, db:
            self.replace(db, items)

    def watch(self):
        with closing(sqlite3.connect(self.path)) as db:
            return dict(db.execute("SELECT symbol, pair FROM watch ORDER BY position"))

    def put(self, pair, minutes, value, updated):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR REPLACE INTO snapshots VALUES (?, ?, ?, ?)",
                       (pair, minutes, updated, json.dumps(value, allow_nan=False)))

    def quotes(self):
        """One short read for the most recent quote for each market."""
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT pair, updated, payload FROM snapshots WHERE minutes=-1")
            return {pair: (stamp, payload) for pair, stamp, payload in rows}

    def save_quotes(self, quotes, stamp):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT OR REPLACE INTO snapshots VALUES (?, -1, ?, ?)",
                           ((pair, stamp, json.dumps(value, allow_nan=False))
                            for pair, value in quotes.items()))

    def read(self, pair, minutes):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT updated, payload FROM snapshots WHERE pair=? AND minutes=?",
                             (pair, minutes)).fetchone()
        if row:
            try:
                return row[0], json.loads(row[1])
            except (ValueError, RecursionError):
                pass
        return 0, None


def public(endpoint, **params):
    response = requests.get(f"https://api.kraken.com/0/public/{endpoint}",
                            params=params, timeout=kraken.TIMEOUT_SECONDS)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or data.get("error") != []:
        raise ValueError(str(data.get("error")) if isinstance(data, dict) else "Invalid response")
    if not isinstance(data.get("result"), dict) or not data["result"]:
        raise ValueError("Missing Kraken result")
    return data["result"]


def catalog(result):
    """Keep canonical Kraken keys, including legacy X/Z prefixes."""
    pairs = {}
    for pair, item in result.items():
        if not isinstance(item, dict) or item.get("status") != "online":
            continue
        name = item.get("wsname")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Z0-9]+/USD", name):
            continue
        if not re.fullmatch(r"[A-Z0-9]+", pair):
            continue
        symbol = name.split("/")[0]
        if symbol in {"EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD", "USD"}:
            continue
        symbol = {"XBT": "BTC", "XDG": "DOGE"}.get(symbol, symbol)
        pairs[symbol] = kraken.COINS.get(symbol, pair)
    if not pairs:
        raise ValueError("No online USD pairs")
    return pairs


class RequestBudget:
    """One sequential worker per app, at most one REST call per second."""

    def __init__(self):
        self.next_call = 0
        self.blocked_until = 0
        self.attempts = {}

    def call(self, operation, *args, **kwargs):
        now = time.monotonic()
        if now < self.blocked_until:
            raise ValueError("Kraken rate limit · retry later")
        time.sleep(max(0, self.next_call - now))
        self.next_call = time.monotonic() + 1.05
        try:
            return operation(*args, **kwargs)
        except (ValueError, requests.HTTPError) as error:
            response = getattr(error, "response", None)
            if response is not None and response.status_code == 429:
                retry = response.headers.get("Retry-After", "")
                delay = int(retry) if retry.isdecimal() and len(retry) < 8 else 60
                self.blocked_until = time.monotonic() + max(15, delay)
            elif "rate limit" in str(error).lower() or "throttled" in str(error).lower():
                self.blocked_until = time.monotonic() + 60
            raise


def indexed(series):
    """Normalize matching complete close-time grids, without interpolating gaps."""
    if not 2 <= len(series) <= 4:
        raise ValueError("Select two to four markets")
    dates = None
    result = {}
    for symbol, bars in series.items():
        stamps = [bar.end for bar in bars]
        if not stamps or (dates is not None and stamps != dates):
            raise ValueError("Comparison needs matching timestamps")
        dates = stamps
        if any(not math.isfinite(b.close) or b.close <= 0 for b in bars):
            raise ValueError("Invalid comparison close")
        values = [b.close / bars[0].close * 100 for b in bars]
        if not all(math.isfinite(v) for v in values):
            raise ValueError("Comparison out of range")
        result[symbol] = values
    return result


class History:
    """Read through SQLite, validate before use, retain a dated offline fallback."""

    def __init__(self, store, budget):
        self.store = store
        self.budget = budget

    @staticmethod
    def validate(rows, interval, count, stamp):
        if not isinstance(rows, list) or type(stamp) is not int:
            raise ValueError("Missing cached candles")
        window = kraken.validate_window(rows, interval, count + 1, stamp)
        return [kraken.parse_candle(row, interval) for row in window[:-1]]

    def download(self, pair, interval):
        data = kraken.fetch_ohlc(pair, interval)
        return kraken.read_candles(data, pair)

    def load(self, pair, interval, count, force=False):
        stamp, rows = self.store.read(pair, interval)
        now = int(kraken.time())
        step = interval * 60
        cached = None
        if rows and 0 < stamp <= now:
            try:
                cached = self.validate(rows, interval, count, stamp)
            except (ValueError, TypeError, OverflowError, OSError):
                pass
        if cached and not force and stamp // step == now // step:
            return cached, stamp, ""
        try:
            rows = self.budget.call(self.download, pair, interval)
            now = int(kraken.time())
            bars = self.validate(rows, interval, count, now)
            self.store.put(pair, interval, rows[-721:], now)
            return bars, now, ""
        except (OSError, ValueError, ArithmeticError) as error:
            if cached:
                return cached, stamp, str(error)
            raise


def ticker_raw(tickers, pair):
    item = tickers.get(pair, tickers.get(kraken.PAIR_KEYS.get(pair)))
    if not isinstance(item, dict) or not isinstance(item.get("c"), list) or not item["c"]:
        raise ValueError("No ticker price")
    return item["c"][0]


def ticker_price(tickers, pair):
    return kraken.number(ticker_raw(tickers, pair), "ticker")


def quote_data(price, rows, hour):
    """Use a rolling hourly baseline, never the ticker's midnight open."""
    if not isinstance(rows, list):
        return price, None, []
    window = kraken.validate_window(rows, 60, 25, hour)
    trace = [kraken.close_price(row, "hourly") for row in window[:-1]]
    change = (price - trace[0]) / trace[0] * 100
    if not math.isfinite(change):
        raise ValueError("Change out of range")
    return price, change, trace + [price]
