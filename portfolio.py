"""Local USD simulation ledger. No network or order-routing code."""

import csv
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, localcontext

ZERO = Decimal(0)
MAX_AGE = 90


def amount(raw, label, places=12, allow_zero=False):
    """Parse bounded, exact inputs without binary floating-point conversions."""
    if isinstance(raw, (float, bool)):
        raise ValueError(f"Invalid {label}")
    try:
        value = Decimal(raw)
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise ValueError(f"Invalid {label}") from exc
    if (not value.is_finite() or value < 0 or (not allow_zero and not value)
            or value.adjusted() > 15 or value.as_tuple().exponent < -places):
        raise ValueError(f"Invalid {label} (up to 16 integer and {places} decimal digits)")
    return value


def fee_rate(raw):
    rate = amount(raw, "fee percentage", 6, True)
    if rate >= 100:
        raise ValueError("Fee must be below 100%")
    return rate


def plain(value):
    """Serialize a Decimal as a plain number, including very small amounts."""
    return format(value, "f")


@dataclass(frozen=True)
class Quote:
    price: Decimal
    received: int
    cached: bool = False

    def fresh(self, now):
        return not self.cached and 0 <= now - self.received <= MAX_AGE


@dataclass(frozen=True)
class Position:
    symbol: str
    pair: str
    units: Decimal
    cost: Decimal

    @property
    def average(self):
        return self.cost / self.units


@dataclass(frozen=True)
class Summary:
    initial: Decimal
    cash: Decimal
    realized: Decimal
    fee: Decimal
    positions: dict
    values: dict
    issues: dict
    cost: Decimal
    total: Decimal | None
    unrealized: Decimal | None
    performance: Decimal | None


SCHEMA = """
CREATE TABLE IF NOT EXISTS portfolios (
    id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, created INTEGER NOT NULL,
    initial TEXT NOT NULL, cash TEXT NOT NULL, realized TEXT NOT NULL, fee TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (
    portfolio INTEGER REFERENCES portfolios(id), symbol TEXT NOT NULL, pair TEXT NOT NULL,
    units TEXT NOT NULL, cost TEXT NOT NULL, PRIMARY KEY(portfolio, pair)
);
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY, portfolio INTEGER REFERENCES portfolios(id), stamp INTEGER NOT NULL,
    symbol TEXT NOT NULL, pair TEXT NOT NULL, side TEXT CHECK(side IN ('BUY','SELL')),
    units TEXT NOT NULL, price TEXT NOT NULL, fee_pct TEXT NOT NULL, commission TEXT NOT NULL,
    realized TEXT NOT NULL, cash_after TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS valuations (
    id INTEGER PRIMARY KEY, portfolio INTEGER REFERENCES portfolios(id), stamp INTEGER NOT NULL,
    total TEXT, issue TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS trades_by_portfolio ON trades(portfolio,id);
CREATE INDEX IF NOT EXISTS values_by_portfolio ON valuations(portfolio,id);
"""


class Ledger:
    def __init__(self, path, clock=time.time):
        self.path = path
        self.clock = clock
        with closing(sqlite3.connect(path)) as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connection(self, write=False):
        """Lock before checking balances. Commit or roll back the whole operation."""
        with closing(sqlite3.connect(self.path)) as db, db, localcontext() as ctx:
            ctx.prec = 100
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def accounts(self):
        with self.connection() as db:
            return dict(db.execute("SELECT id,name FROM portfolios ORDER BY id"))

    def held_pairs(self):
        with self.connection() as db:
            return {r[0] for r in db.execute("SELECT DISTINCT pair FROM positions")}

    def create(self, name, capital, rate):
        name = name.strip()
        if not 1 <= len(name) <= 48:
            raise ValueError("Enter a name of 1–48 characters")
        initial = plain(amount(capital, "starting capital"))
        fee = plain(fee_rate(rate))
        with self.connection(True) as db:
            now = int(self.clock())
            account = db.execute(
                "INSERT INTO portfolios(name,created,initial,cash,realized,fee) VALUES(?,?,?,?,'0',?)",
                (name, now, initial, initial, fee),
            ).lastrowid
            self._record(db, account, now, {})
            return account

    def set_fee(self, account, rate):
        with self.connection(True) as db:
            if not db.execute("UPDATE portfolios SET fee=? WHERE id=?",
                              (plain(fee_rate(rate)), account)).rowcount:
                raise ValueError("Unknown portfolio")

    @staticmethod
    def _account(db, account):
        row = db.execute("SELECT * FROM portfolios WHERE id=?", (account,)).fetchone()
        if row is None:
            raise ValueError("Unknown portfolio")
        return row

    def _summary(self, db, account, prices, now):
        row = self._account(db, account)
        initial, cash, realized, rate = (Decimal(row[k]) for k in ("initial", "cash", "realized", "fee"))
        positions, values, issues = {}, {}, {}
        cost = ZERO
        for item in db.execute("SELECT * FROM positions WHERE portfolio=? ORDER BY symbol", (account,)):
            pair = item["pair"]
            position = Position(item["symbol"], pair, Decimal(item["units"]), Decimal(item["cost"]))
            positions[pair] = position
            cost += position.cost
            quote = prices.get(pair)
            if quote is None:
                issues[pair] = "Missing"
            elif not quote.fresh(now):
                issues[pair] = "Stale"
            else:
                values[pair] = position.units * amount(quote.price, "price", 18)
        total = unrealized = performance = None
        if not issues:
            invested = sum(values.values(), ZERO)
            total = cash + invested
            unrealized = invested - cost
            performance = (total - initial) * 100 / initial
        return Summary(initial, cash, realized, rate, positions, values, issues,
                       cost, total, unrealized, performance)

    def summary(self, account, prices):
        with self.connection() as db:
            return self._summary(db, account, prices, int(self.clock()))

    def _record(self, db, account, now, prices):
        result = self._summary(db, account, prices, now)
        if now < self._account(db, account)["created"]:
            raise ValueError("System clock precedes portfolio creation")
        total = plain(result.total) if result.total is not None else None
        issue = ", ".join(f"{key} {reason}" for key, reason in result.issues.items())
        db.execute("INSERT INTO valuations(portfolio,stamp,total,issue) VALUES(?,?,?,?)",
                   (account, now, total, issue))
        return result

    def mark_all(self, prices):
        """Record actual observations only. NULL preserves a gap in the chart."""
        with self.connection(True) as db:
            now = int(self.clock())
            for row in db.execute("SELECT id FROM portfolios"):
                self._record(db, row[0], now, prices)

    def trade(self, account, symbol, pair, side, quantity, prices):
        """Execute a simulated fill against a fresh quote and update its cost basis."""
        units = amount(quantity, "quantity")
        if side not in ("BUY", "SELL") or not all(re.fullmatch("[A-Z0-9]+", s) for s in (symbol, pair)):
            raise ValueError("Invalid market or side")
        with self.connection(True) as db:
            now = int(self.clock())
            quote = prices.get(pair)
            if not quote or not quote.fresh(now):
                raise ValueError("A fresh quote is required. Refresh prices first.")
            price = amount(quote.price, "price", 18)
            state = self._summary(db, account, prices, now)
            holding = state.positions.get(pair, Position(symbol, pair, ZERO, ZERO))
            gross = units * price
            commission = gross * state.fee / 100
            pnl = ZERO
            if side == "BUY":
                cash = state.cash - gross - commission
                if cash < ZERO:
                    raise ValueError("Insufficient virtual cash including the fee")
                balance = holding.units + units
                basis = holding.cost + gross + commission
            else:
                if units > holding.units:
                    raise ValueError("Quantity exceeds units held")
                balance = holding.units - units
                # A final sale releases the entire remaining basis, including rounding.
                released = holding.cost if not balance else (
                    holding.cost * units / holding.units
                ).quantize(Decimal("1e-40"))
                basis = holding.cost - released
                cash = state.cash + gross - commission
                pnl = gross - commission - released

            db.execute("UPDATE portfolios SET cash=?,realized=? WHERE id=?",
                       (plain(cash), plain(state.realized + pnl), account))
            if balance:
                db.execute("INSERT OR REPLACE INTO positions VALUES(?,?,?,?,?)",
                           (account, symbol, pair, plain(balance), plain(basis)))
            else:
                db.execute("DELETE FROM positions WHERE portfolio=? AND pair=?", (account, pair))
            db.execute("""INSERT INTO trades(portfolio,stamp,symbol,pair,side,units,price,
                          fee_pct,commission,realized,cash_after) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                       (account, now, symbol, pair, side, plain(units), plain(price),
                        plain(state.fee), plain(commission), plain(pnl), plain(cash)))
            return self._record(db, account, now, prices)

    def history(self, account):
        with self.connection() as db:
            return db.execute("SELECT * FROM trades WHERE portfolio=? ORDER BY id", (account,)).fetchall()

    def valuations(self, account):
        with self.connection() as db:
            return db.execute("SELECT stamp,total,issue FROM valuations WHERE portfolio=? ORDER BY id",
                              (account,)).fetchall()

    def export(self, account, path):
        with open(path, "w", newline="", encoding="utf-8") as file:
            csv_out = csv.writer(file)
            fields = ("symbol", "pair", "side", "units", "price", "fee_pct", "commission",
                      "realized", "cash_after")
            csv_out.writerow(["time_utc", *fields])
            for row in self.history(account):
                stamp = datetime.fromtimestamp(row["stamp"], UTC).isoformat()
                csv_out.writerow([stamp, *(row[field] for field in fields)])
