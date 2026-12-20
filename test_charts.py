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
import kraken

NOW = 1_800_000_123


def history(pair: str, interval: int) -> dict:
    """Return extra history and a distinctive unfinished candle."""
    step = interval * 60
    current = NOW - NOW % step
    rows = []
    for i in range(600):
        price = 100 + math.sin(i / 10) + i / 50
        rows.append([current - (599 - i) * step, price + (-1)**i * 0.12, price + 0.2, price - 0.2, price, price, i % 23, 1])
    rows[-1][4] = 9999
    return {"error": [], "result": {pair: rows}}


@patch("kraken.time", return_value=NOW)
class ChartTests(unittest.TestCase):
    def test_all_periods_and_assets(self, clock):
        for pair in main.COINS.values():
            for period, interval, hours in (("24h", 5, 24), ("7d", 60, 168), ("30d", 240, 720)):
                with self.subTest(pair=pair, period=period), patch("kraken.requests.get") as get:
                    get.return_value.json.return_value = history(pair, interval)
                    bars = kraken.get_history(pair, period)
                    dates = [bar.end for bar in bars]
                    prices = [bar.close for bar in bars]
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
                kraken.validate_window(rows, 5, 290)

    def test_stale_and_gapped_table(self, clock):
        for index in (-1, -12):
            data = history("ETHUSD", 60)
            data["result"]["ETHUSD"][index][0] -= 3600
            with self.assertRaises(ValueError):
                kraken.parse_market_data(data, "ETHUSD")

    def test_short_history_and_bad_closes(self, clock):
        for bad in (None, [], [1], 0, "NaN", "inf", -1, True):
            data = history("TRXUSD", 240)
            data["result"]["TRXUSD"][-90][4] = bad
            with patch("kraken.fetch_ohlc", return_value=data), self.assertRaises(ValueError):
                kraken.get_history("TRXUSD", "30d")
        data["result"]["TRXUSD"] = history("TRXUSD", 240)["result"]["TRXUSD"][-181:]
        with patch("kraken.fetch_ohlc", return_value=data), self.assertRaisesRegex(ValueError, "182"):
            kraken.get_history("TRXUSD", "30d")

    def test_cli(self, clock):
        with patch("main.show_chart") as chart:
            self.assertEqual(main.main(["--chart", "btc"]), 0)
            chart.assert_called_once_with("BTC", "24h", None, "line", set())
        for args in (["--chart", "DOGE"], ["--period", "7d"], ["--save", "a.png"],
                     ["--chart", "SOL", "--period", "1y"], ["--chart", "TRX", "--save", "a.jpg"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main.main(args)
            self.assertEqual(error.exception.code, 2)

    def test_chart_failure(self, clock):
        with patch("kraken.fetch_ohlc", side_effect=kraken.requests.Timeout("offline")):
            with self.assertLogs(main.logger, level="ERROR"):
                self.assertEqual(main.main(["--chart", "SOL"]), 1)

    def test_png(self, clock):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "eth.png"
            with patch("kraken.fetch_ohlc", return_value=history("ETHUSD", 60)):
                with redirect_stdout(io.StringIO()):
                    result = main.main(["--chart", "ETH", "--period", "7d", "--save", str(output)])
            self.assertEqual(result, 0)
            self.assertEqual(output.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            pixels = imread(output)
            self.assertEqual(pixels.shape[:2], (825, 1650))
            self.assertEqual(tuple(round(float(c) * 255) for c in pixels[0, 0, :3]), (26, 27, 38))

    def test_interactive_chart(self, clock):
        import matplotlib.pyplot as plt

        with patch("kraken.fetch_ohlc", return_value=history("TRXUSD", 5)), \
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
            with patch("kraken.fetch_ohlc", return_value=history("XBTUSD", 5)):
                with self.assertLogs(main.logger, level="ERROR") as logs:
                    self.assertEqual(main.main(["--chart", "BTC", "--save", str(output)]), 1)
            self.assertIn("btc.png", logs.output[0])

    def test_all_panels(self, clock):
        from matplotlib.figure import Figure
        from matplotlib.colors import to_hex
        from charts import GREEN, RED

        figure = Figure()
        with patch("kraken.fetch_ohlc", return_value=history("XBTUSD", 5)), \
                patch("matplotlib.figure.Figure", return_value=figure), \
                patch.object(figure, "savefig"), redirect_stdout(io.StringIO()):
            result = main.main("--chart BTC --type candle --sma20 --sma50 --ema20 "
                               "--volume --rsi --volatility --save test.png".split())
        self.assertEqual(result, 0)
        price, rsi, volume, volatility = figure.axes
        self.assertEqual(len(price.patches), 289)
        self.assertEqual(len(volume.patches), 289)
        self.assertEqual({to_hex(p.get_facecolor()) for p in price.patches}, {GREEN, RED})
        self.assertEqual(len(price.lines), 3)
        for line in [*price.lines, rsi.lines[0], volatility.lines[0]]:
            self.assertEqual(len(line.get_ydata()), 289)
            self.assertTrue(all(math.isfinite(x) for x in line.get_ydata()))
        self.assertEqual(rsi.get_ylim(), (0, 100))

    def test_history_including_warmup(self, clock):
        for period, interval, count in (("24h", 5, 489), ("7d", 60, 369), ("30d", 240, 381)):
            data = history("SOLUSD", interval)
            with patch("kraken.fetch_ohlc", return_value=data):
                self.assertEqual(len(kraken.get_history("SOLUSD", period, 200)), count)
                data["result"]["SOLUSD"] = data["result"]["SOLUSD"][-count:]
                with self.assertRaisesRegex(ValueError, "Need"):
                    kraken.get_history("SOLUSD", period, 200)
        with self.assertRaisesRegex(ValueError, "720"):
            kraken.get_history("SOLUSD", "24h", 432)

    def test_bad_ohlcv_in_warmup(self, clock):
        for field, value in ((1, 0), (2, "inf"), (3, -1), (4, None), (6, -1),
                             (6, True), (6, "NaN"), (2, 1), (3, 500), (1, 500)):
            data = history("SOLUSD", 5)
            data["result"]["SOLUSD"][-350][field] = value
            with self.subTest(field=field, value=value), patch("kraken.fetch_ohlc", return_value=data):
                with self.assertRaises(ValueError):
                    kraken.get_history("SOLUSD", "24h", 200)

    def test_chart_only_flags(self, clock):
        for args in (["--rsi"], ["--volume"], ["--type", "line"], ["--chart", "BTC", "--type", "bad"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main.main(args)
            self.assertEqual(error.exception.code, 2)
