"""Offline regression tests for Crypto Terminal."""

import io
import time
import unittest
from unittest.mock import Mock, patch

import requests
from rich.console import Console

import main
import kraken


def payload(pair="XBTUSD", old="100", current="110"):
    """Build 25 hourly candles with configurable closing prices."""
    start = int(time.time() // 3600 - 24) * 3600
    candles = [[start + i * 3600, "0", "0", "0", "100", "0", "0", 1] for i in range(25)]
    candles[0][4] = old
    candles[-1][4] = current
    return {"error": [], "result": {"last": 123, pair: candles}}


class MarketTests(unittest.TestCase):
    def test_request_and_internal_names(self):
        with patch("kraken.requests.get") as get:
            get.return_value.json.return_value = payload("XXBTZUSD")
            self.assertEqual(kraken.get_market_data("XBTUSD"), (110, 10))
            get.assert_called_once_with(
                kraken.URL, params={"pair": "XBTUSD", "interval": 60}, timeout=15
            )
            get.return_value.raise_for_status.assert_called_once_with()
        self.assertEqual(kraken.parse_market_data(payload("XETHZUSD", current=75), "ETHUSD"),
                         (75, -25))

    def test_invalid_structure(self):
        for data in (None, [], {}, {"error": None}, {"error": ["Unknown pair"]},
                     {"error": []}, payload("ETHUSD")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                kraken.parse_market_data(data, "XBTUSD")
        for result in (None, [], {}, {"last": 1}, {"XBTUSD": {}},
                       {"XBTUSD": []}, {"XBTUSD": [[0] * 5] * 24}):
            with self.subTest(result=result), self.assertRaises(ValueError):
                kraken.parse_market_data({"error": [], "result": result}, "XBTUSD")

    def test_bad_candles(self):
        for index in (0, -1):
            for candle in (None, {}, "12345", [1, 2, 3, 4]):
                data = payload()
                data["result"]["XBTUSD"][index] = candle
                with self.subTest(index=index, candle=candle), self.assertRaises(ValueError):
                    kraken.parse_market_data(data, "XBTUSD")

    def test_invalid_prices(self):
        for field in ("old", "current"):
            for value in (0, "0", -1, True, None, [], {}, "", "bad", "NaN",
                          "Infinity", "-inf", float("nan"), float("inf"), 10**400):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    kraken.parse_market_data(payload(**{field: value}), "XBTUSD")

    def test_change_overflow(self):
        with self.assertRaisesRegex(ValueError, "out of range"):
            kraken.parse_market_data(payload(old="1e-300", current="1e300"), "XBTUSD")

    def test_price_precision(self):
        for value, expected in ((1234.567, "$1,234.57"), (1, "$1.00"), (0.28374, "$0.2837"),
                                (0.01, "$0.0100"), (0.00431, "$0.00431000"),
                                (1e-8, "$0.00000001"), (1e-9, "$1.0000e-09")):
            with self.subTest(value=value):
                self.assertEqual(main.format_price(value), expected)

    def test_one_bad_pair_does_not_stop_table(self):
        output = io.StringIO()
        console = Console(file=output, width=100, color_system=None)
        with patch("main.Console", return_value=console), patch("kraken.requests.get") as get:
            get.return_value.json.side_effect = [
                payload(), payload("ETHUSD", old=0), payload("SOLUSD", current=80),
                payload("TRXUSD", old="0.25", current="0.25"),
            ]
            with self.assertLogs(main.logger, level="WARNING") as logs:
                main.main([])
        self.assertEqual(get.call_count, 4)
        self.assertIn("ETH (ETHUSD)", logs.output[0])
        self.assertIn("historical", logs.output[0])
        table = output.getvalue()
        self.assertIn("CRYPTO TERMINAL", table)
        self.assertIn("24H Change (~)", table)
        for row in (r"BTC.*\+10.00%", "ETH.*Unavailable", "SOL.*-20.00%", r"TRX.*\$0.2500"):
            self.assertRegex(table, row)

    def test_all_requests_fail(self):
        http_error = Mock()
        http_error.raise_for_status.side_effect = requests.HTTPError("503")
        bad_json = Mock()
        bad_json.json.side_effect = ValueError()
        with patch("main.Console") as console, patch("kraken.requests.get") as get:
            get.side_effect = [requests.Timeout("timed out"), http_error, bad_json,
                               requests.ConnectionError("offline")]
            with self.assertLogs(main.logger, level="WARNING") as logs:
                main.main([])
        table = console.return_value.print.call_args.args[0]
        self.assertEqual(table.row_count, 4)
        self.assertEqual(len(logs.output), 4)
        for log, reason in zip(logs.output, ("timed out", "503", "Invalid JSON", "offline")):
            self.assertIn(reason, log)


if __name__ == "__main__":
    unittest.main()
