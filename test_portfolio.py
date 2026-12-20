"""Accounting reference examples and real SQLite transaction tests."""

import csv
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from pathlib import Path

from portfolio import Ledger, Quote


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = 1_800_000_000
        self.ledger = Ledger(self.root / "test.sqlite3", clock=lambda: self.now)
        self.account = self.ledger.create("First", "10000", "1")

    def quote(self, price):
        return {"XBTUSD": Quote(D(price), self.now)}

    def fill(self, side, quantity, price):
        return self.ledger.trade(self.account, "BTC", "XBTUSD", side, quantity, self.quote(price))

    def test_weighted_average_and_partial_sale(self):
        self.fill("BUY", "2", "100")
        state = self.fill("BUY", "1", "130")
        self.assertEqual(state.cost, D("333.30"))
        self.assertEqual(state.positions["XBTUSD"].average, D("111.10"))
        state = self.fill("SELL", "1", "150")
        self.assertEqual(state.cash, D("9815.20"))
        self.assertEqual(state.realized, D("37.40"))
        self.assertEqual(state.cost, D("222.20"))
        self.assertEqual(state.unrealized, D("77.80"))
        self.assertEqual(state.total, D("10115.20"))
        self.assertEqual(state.performance, D("1.152"))
        state = self.fill("SELL", "2", "90")
        self.assertFalse(state.positions)
        self.assertEqual(state.realized, D("-6.60"))
        self.assertEqual(state.total, state.initial + state.realized)
        self.assertEqual(state.unrealized, 0)

    def test_fee_change_is_prospective(self):
        self.fill("BUY", "1", "100")
        self.ledger.set_fee(self.account, "0.5")
        state = self.fill("SELL", "1", "100")
        self.assertEqual(state.realized, D("-1.50"))
        fees = [D(t["commission"]) for t in self.ledger.history(self.account)]
        self.assertEqual(fees, [D("1"), D("0.50")])

    def test_repeated_fractional_sales_release_all_cost(self):
        self.ledger.set_fee(self.account, "0")
        self.fill("BUY", "0.1", "0.1")
        self.fill("BUY", "0.2", "0.2")
        for _ in range(3):
            state = self.fill("SELL", "0.1", "0.2")
        self.assertEqual(state.cost, 0)
        self.assertEqual(state.realized, D("0.01"))
        self.assertEqual(state.cash, D("10000.01"))

    def test_fee_overdraft_and_oversell_leave_no_partial_writes(self):
        with self.assertRaises(ValueError):
            self.fill("BUY", "100", "100")
        self.fill("BUY", "1", "100")
        with self.assertRaises(ValueError):
            self.fill("SELL", "1.000000000001", "100")
        self.assertEqual(self.ledger.summary(self.account, {}).cash, 9899)
        self.assertEqual(len(self.ledger.history(self.account)), 1)
        self.assertEqual(len(self.ledger.valuations(self.account)), 2)

    def test_invalid_inputs(self):
        for bad in ("NaN", "Infinity", "", "-0.1", "0", "1e-13", 0.1, True):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                self.fill("BUY", bad, "1")
        for bad in ("100", "-1", "Infinity"):
            with self.assertRaises(ValueError):
                self.ledger.set_fee(self.account, bad)
        with self.assertRaises(ValueError):
            self.ledger.create("Bad", "-1", "0")
        self.assertEqual(len(self.ledger.accounts()), 1)

    def test_old_missing_and_cached_quotes(self):
        self.fill("BUY", "1", "100")
        for prices in ({}, {"XBTUSD": Quote(D(100), self.now - 91)},
                       {"XBTUSD": Quote(D(100), self.now, True)}, {"XBTUSD": Quote(D(100), self.now + 1)}):
            state = self.ledger.summary(self.account, prices)
            self.assertIsNone(state.total)
            self.assertIsNone(state.unrealized)
            self.assertIsNone(state.performance)
            with self.assertRaises(ValueError):
                self.ledger.trade(self.account, "BTC", "XBTUSD", "SELL", "1", prices)

    def test_partial_valuation_records_gap_not_subtotal(self):
        self.fill("BUY", "1", "100")
        self.now += 60
        self.ledger.trade(self.account, "ETH", "ETHUSD", "BUY", "2", {"ETHUSD": Quote(D(20), self.now)})
        prices = self.quote("110")
        self.ledger.mark_all(prices)
        state = self.ledger.summary(self.account, prices)
        self.assertEqual(state.values, {"XBTUSD": D("110")})
        self.assertEqual(state.issues, {"ETHUSD": "Missing"})
        self.assertIsNone(self.ledger.valuations(self.account)[-1]["total"])
        prices["ETHUSD"] = Quote(D(30), self.now)
        self.ledger.mark_all(prices)
        self.assertEqual(D(self.ledger.valuations(self.account)[-1]["total"]), D("10028.60"))

    def test_independent_portfolios_restart_and_creation_dates(self):
        self.fill("BUY", "1", "100")
        self.now += 120
        second = self.ledger.create("Second", "80.05", "0")
        reopened = Ledger(self.ledger.path, clock=lambda: self.now)
        self.assertEqual(reopened.summary(second, {}).cash, D("80.05"))
        self.assertFalse(reopened.history(second))
        self.assertEqual(reopened.held_pairs(), {"XBTUSD"})
        self.assertEqual([r["stamp"] for r in reopened.valuations(second)], [self.now])
        self.assertEqual(reopened.summary(self.account, {}).cash, 9899)
        self.now -= 1
        with self.assertRaises(ValueError):
            reopened.mark_all({})
        self.assertEqual(len(reopened.valuations(self.account)), 2)

    def test_late_sql_error_rolls_back_trade_and_position(self):
        with self.ledger.connection(True) as db:
            db.execute("""CREATE TRIGGER reject_snapshot BEFORE INSERT ON valuations
                          BEGIN SELECT RAISE(ABORT, 'snapshot failed'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.fill("BUY", "1", "100")
        self.assertEqual(self.ledger.summary(self.account, {}).cash, 10000)
        self.assertFalse(self.ledger.history(self.account))
        self.assertFalse(self.ledger.held_pairs())

    def test_concurrent_buy_cannot_spend_same_cash_twice(self):
        def attempt(_):
            try:
                self.fill("BUY", "1", "6000")
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(attempt, range(2))), 1)
        self.assertEqual(self.ledger.summary(self.account, {}).cash, 3940)

    def test_csv_is_scoped_and_exact(self):
        self.fill("BUY", "0.00001", "1234.56789")
        other = self.ledger.create("Other", "5", "0")
        self.ledger.trade(other, "BTC", "XBTUSD", "BUY", "1", self.quote("1"))
        path = self.root / "trades.csv"
        self.ledger.export(self.account, path)
        with path.open(newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["price"], "1234.56789")
        self.assertEqual(D(rows[0]["commission"]), D("0.000123456789"))
