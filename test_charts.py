"""Offline v0.4 tests with deterministic UTC candles."""

import io
import math
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from matplotlib.image import imread

import main

NOW = 1_800_000_123


def history(pair: str, interval: int) -> dict:
    """Return extra history and a distinctive unfinished candle."""
    step = interval * 60
    current = NOW - NOW % step
    rows = []
    for i in range(400):
        price = 100 + math.sin(i / 10) + i / 50
        rows.append([current - (399 - i) * step, 0, 0, 0, price])
    rows[-1][4] = 9999
    return {"error": [], "result": {pair: rows}}


@patch("main.time", return_value=NOW)
class ChartTests(unittest.TestCase):
    def test_all_periods_and_assets(self, clock):
        for pair in main.COINS.values():
            for period, interval, hours in (("24h", 5, 24), ("7d", 60, 168), ("30d", 240, 720)):
                with self.subTest(pair=pair, period=period), patch("main.requests.get") as get:
                    get.return_value.json.return_value = history(pair, interval)
                    dates, prices = main.get_history(pair, period)
                    self.assertEqual(get.call_args.kwargs["params"], {"pair": pair, "interval": interval})
                    self.assertEqual(dates[-1] - dates[0], timedelta(hours=hours))
                    latest = NOW - NOW % (interval * 60)
                    self.assertEqual(dates[-1], datetime.fromtimestamp(latest, UTC))
                    self.assertEqual(len(prices), hours * 60 // interval + 1)
                    self.assertNotIn(9999, prices)

    def test_bad_timestamps(self, clock):
        rows = history("SOLUSD", 5)["result"]["SOLUSD"]
        valid = rows[-5][0]
        for bad in (None, True, str(valid), float(valid), 0, valid + 1, valid - 300,
                    valid + 300, NOW + 300):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                rows[-5][0] = bad
                main.validate_window(rows, 5, 290)

    def test_stale_and_gapped_table(self, clock):
        for index in (-1, -12):
            data = history("ETHUSD", 60)
            data["result"]["ETHUSD"][index][0] -= 3600
            with self.assertRaises(ValueError):
                main.parse_market_data(data, "ETHUSD")

    def test_short_history_and_bad_closes(self, clock):
        for bad in (None, [], [1], 0, "NaN", "inf", -1, True):
            data = history("TRXUSD", 240)
            data["result"]["TRXUSD"][-90][4] = bad
            with patch("main.fetch_ohlc", return_value=data), self.assertRaises(ValueError):
                main.get_history("TRXUSD", "30d")
        data["result"]["TRXUSD"] = history("TRXUSD", 240)["result"]["TRXUSD"][-181:]
        with patch("main.fetch_ohlc", return_value=data), self.assertRaisesRegex(ValueError, "182"):
            main.get_history("TRXUSD", "30d")

    def test_cli(self, clock):
        with patch("main.show_chart") as chart:
            self.assertEqual(main.main(["--chart", "btc"]), 0)
            chart.assert_called_once_with("BTC", "24h", None)
        for args in (["--chart", "DOGE"], ["--period", "7d"], ["--save", "a.png"],
                     ["--chart", "SOL", "--period", "1y"], ["--chart", "TRX", "--save", "a.jpg"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main.main(args)
            self.assertEqual(error.exception.code, 2)

    def test_chart_failure(self, clock):
        with patch("main.fetch_ohlc", side_effect=main.requests.Timeout("offline")):
            with self.assertLogs(main.logger, level="ERROR"):
                self.assertEqual(main.main(["--chart", "SOL"]), 1)

    def test_png(self, clock):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "eth.png"
            with patch("main.fetch_ohlc", return_value=history("ETHUSD", 60)):
                with redirect_stdout(io.StringIO()):
                    result = main.main(["--chart", "ETH", "--period", "7d", "--save", str(output)])
            self.assertEqual(result, 0)
            self.assertEqual(output.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            pixels = imread(output)
            self.assertEqual(pixels.shape[:2], (825, 1650))
            self.assertEqual(tuple(round(float(c) * 255) for c in pixels[0, 0, :3]), (26, 27, 38))

    def test_interactive_chart(self, clock):
        import matplotlib.pyplot as plt

        with patch("main.fetch_ohlc", return_value=history("TRXUSD", 5)), \
                patch.object(plt, "get_backend", return_value="interactive"), \
                patch.object(plt, "figure", return_value=plt.Figure()) as create, \
                patch.object(plt, "show") as show:
            self.assertEqual(main.main(["--chart", "TRX"]), 0)
            show.assert_called_once()
            ax = create.return_value.axes[0]
            self.assertEqual(ax.lines[0].get_color(), "#7aa2f7")
            self.assertEqual(ax.yaxis.label.get_color(), "#c0caf5")
            self.assertIn("USD", ax.get_ylabel())
            self.assertIn("UTC", ax.get_xlabel())

    def test_missing_output_folder(self, clock):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "missing" / "btc.png"
            with patch("main.fetch_ohlc", return_value=history("XBTUSD", 5)):
                with self.assertLogs(main.logger, level="ERROR") as logs:
                    self.assertEqual(main.main(["--chart", "BTC", "--save", str(output)]), 1)
            self.assertIn("btc.png", logs.output[0])
