"""Offline desktop integration tests with real Qt events and worker threads."""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from matplotlib.dates import date2num
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

import desktop
import main
from test_charts import history, NOW


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch("kraken.time", return_value=NOW))
        self.fetch = self.enterContext(patch("kraken.fetch_ohlc", side_effect=history))
        self.public = self.enterContext(patch("markets.public", side_effect=self.public_data))
        self.enterContext(patch("markets.RequestBudget.call",
                                lambda budget, function, *args: function(*args)))
        self.window = None
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.settings = QSettings(folder + "/test.ini", QSettings.Format.IniFormat)

    @staticmethod
    def public_data(endpoint):
        if endpoint == "Ticker":
            return {p: {"c": ["110"]} for p in (*desktop.kraken.COINS.values(), "ADAUSD")}
        return {"ADAUSD": {"status": "online", "wsname": "ADA/USD"}}

    def wait_for(self, condition):
        limit = time.monotonic() + 6
        while not condition():
            self.app.processEvents()
            if time.monotonic() > limit:
                self.fail("Timed out waiting for Qt")
            time.sleep(0.005)

    def launch(self):
        self.window = desktop.Terminal(self.settings)
        self.window.show()
        self.wait_for(lambda: self.window.worker is None)
        return self.window

    def tearDown(self):
        if self.window:
            self.window.close()
            self.wait_for(lambda: self.window.worker is None)
            self.app.processEvents()

    def test_gui_entry(self):
        with patch("desktop.run", return_value=0) as run:
            self.assertEqual(main.main(["--gui"]), 0)
            run.assert_called_once()

    def test_controls_cursor_and_png(self):
        window = self.launch()
        self.assertTrue(window.timer.isActive())
        self.assertEqual(window.timer.interval(), 60000)
        window.auto.click()
        self.assertFalse(window.timer.isActive())
        self.assertEqual(len(window.visible), 289)
        self.assertTrue(all(card.updated for card in window.cards.values()))
        window.kind.setCurrentIndex(1)
        for option in window.options.values():
            option.click()
        self.assertEqual(len(window.figure.axes), 4)
        self.assertEqual(len(window.figure.axes[0].patches), 289)
        self.assertEqual(self.fetch.call_count, 5)
        window.hover(SimpleNamespace(xdata=date2num(window.visible[1].end)))
        self.assertIn("UTC", window.cursor.text())
        window.nav.zoom()
        self.assertTrue(window.nav.mode)
        window.nav.zoom()
        window.nav.pan()
        self.assertTrue(window.nav.mode)
        window.nav.pan()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chart.png"
            with patch("desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                window.export.click()
            self.assertTrue(path.read_bytes().startswith(b"\x89PNG"))

    def test_stale_data_and_recovery(self):
        window = self.launch()
        old = window.visible[0]
        card = window.cards["BTC"]
        price = card.price.text()
        self.fetch.side_effect = ConnectionError("Offline")
        self.public.side_effect = ConnectionError("Offline")
        window.reload.click()
        self.wait_for(lambda: window.worker is None)
        self.assertIn("Stale", window.status.text())
        self.assertIn("Offline", window.status.text())
        self.assertIn("Stale", card.status.text())
        self.assertEqual(card.price.text(), price)
        self.assertIs(window.visible[0], old)
        window.cards["ETH"].click()
        self.wait_for(lambda: window.worker is None)
        self.assertFalse(window.visible)
        self.assertIn("Unavailable", window.status.text())
        self.fetch.side_effect = history
        self.public.side_effect = self.public_data
        window.timer.timeout.emit()
        self.wait_for(lambda: window.worker is None)
        self.assertIn("Up to date", window.status.text())
        self.assertNotIn("Stale", card.status.text())

    def test_worker_serializes_and_discards_obsolete_selection(self):
        entered = threading.Event()
        release = threading.Event()
        threads = []

        def blocked(pair, interval):
            threads.append(threading.get_ident())
            entered.set()
            release.wait(4)
            return history(pair, interval)

        self.fetch.side_effect = blocked
        self.window = window = desktop.Terminal(self.settings)
        self.wait_for(entered.is_set)
        try:
            window.timer.timeout.emit()
            window.cards["ETH"].click()
            window.cards["SOL"].click()
            window.period.setCurrentText("30d")
            self.assertEqual(self.fetch.call_count, 1)
            self.assertFalse(window.reload.isEnabled())
        finally:
            release.set()
        self.wait_for(lambda: window.worker is None)
        self.assertNotIn(threading.get_ident(), threads)
        self.assertEqual(list(window.cache), [("SOL", "30d", 240)])
        self.assertEqual(len(window.visible), 181)
        self.assertEqual(self.fetch.call_count, 6)

    def test_close_while_busy(self):
        release = threading.Event()
        self.fetch.side_effect = lambda *args: (release.wait(3), history(*args))[1]
        self.window = window = desktop.Terminal(self.settings)
        window.show()
        window.close()
        release.set()
        self.wait_for(lambda: window.worker is None)
        self.assertFalse(window.isVisible())

    def test_partial_failure_and_unchanged_chart(self):
        window = self.launch()
        axis = window.figure.axes[0]
        axis.set_xlim(10, 20)

        def one_error(pair, interval):
            if pair == "ETHUSD":
                raise TimeoutError("Quote timeout")
            return history(pair, interval)

        self.fetch.side_effect = one_error
        quotes = self.public_data("Ticker")
        del quotes["ETHUSD"]
        self.public.side_effect = lambda endpoint: quotes
        window.refresh()
        self.wait_for(lambda: window.worker is None)
        self.assertIn("Quote errors: ETH", window.status.text())
        self.assertIn("Stale", window.cards["ETH"].status.text())
        self.assertIn("Updated", window.cards["BTC"].toolTip())
        self.assertEqual(window.figure.axes[0].get_xlim(), (10, 20))

    def test_settings_and_interval_cache(self):
        window = self.launch()
        window.period.setCurrentText("7d")
        window.interval.setCurrentIndex(0)
        self.wait_for(lambda: window.worker is None)
        self.assertEqual(window.key, ("BTC", "7d", 30))
        self.assertEqual(len(window.visible), 337)
        window.stats_button.click()
        window.options["ema20"].click()
        window.kind.setCurrentIndex(1)
        window.auto.click()
        window.close()
        restored = self.launch()
        self.assertEqual(restored.key, ("BTC", "7d", 30))
        self.assertTrue(restored.options["ema20"].isChecked())
        self.assertTrue(restored.stats.isHidden())
        self.assertEqual(restored.kind.currentIndex(), 1)
        self.assertFalse(restored.timer.isActive())
        restored.stats_button.click()
        self.assertGreater(restored.stats.width(), 200)

    def test_new_candle_keeps_zoom_and_updates_stats(self):
        window = self.launch()
        axis = window.figure.axes[0]
        x, y = axis.get_xlim(), axis.get_ylim()
        zoom = (x[0] + 0.1, x[1] - 0.1)
        vertical = (y[0] + 1, y[1] - 1)
        axis.set_xlim(zoom)
        axis.set_ylim(vertical)
        previous = window.visible[-1].end
        def shifted(pair, interval):
            data = history(pair, interval)
            if interval == 5:
                for candle in data["result"][pair]:
                    candle[0] += 300
                data["result"][pair][-2][1:5] = [99, 110, 93, 104]
            return data
        self.fetch.side_effect = shifted
        with patch("kraken.time", return_value=NOW + 300):
            window.timer.timeout.emit()
            self.wait_for(lambda: window.worker is None)
        self.assertGreater(window.visible[-1].end, previous)
        self.assertEqual(window.stat_price.text(), "$104.00")
        self.assertEqual(window.fields["Low"].text(), "$93.00")
        self.assertEqual(window.figure.axes[0].get_xlim(), zoom)
        self.assertEqual(window.figure.axes[0].get_ylim(), vertical)
        window.nav.home()
        self.assertNotEqual(window.figure.axes[0].get_xlim(), zoom)

    def test_crosshair_and_splitter(self):
        from matplotlib.backend_bases import MouseEvent

        window = self.launch()
        window.resize(1920, 1080)
        self.app.processEvents()
        window.canvas.draw()
        axis = window.figure.axes[0]
        candle = window.visible[40]
        x, y = axis.transData.transform((date2num(candle.end), candle.close))
        window.hover(MouseEvent("motion_notify_event", window.canvas, x, y))
        self.assertTrue(window.cross.isVisible())
        self.assertIn(candle.end.strftime("%H:%M"), window.cross.date)
        self.assertIn("$", window.cross.price)
        window.hover(None)
        self.assertTrue(window.cross.isHidden())
        self.assertTrue(any(label.get_text() == window.last.text() for label in axis.texts))
        for width, height in ((1920, 1080), (2560, 1440)):
            window.resize(width, height)
            window.split.setSizes([350, width - 690, 300])
            self.app.processEvents()
            self.assertGreater(window.canvas.width(), width * 0.60)
            self.assertGreater(window.canvas.height(), height * 0.60)
            self.assertGreaterEqual(window.stats.width(), 245)

    def test_available_intervals(self):
        for period, choices in desktop.INTERVALS.items():
            hours = desktop.kraken.PERIODS[period][1]
            for minutes in choices:
                with self.subTest(period=period, interval=minutes):
                    self.assertEqual(hours * 60 % minutes, 0)
                    self.assertLessEqual(hours * 60 // minutes + 1 + desktop.EXTRA, 720)

    def test_interval_requests_and_ohlcv_bounds(self):
        for period, choices in desktop.INTERVALS.items():
            for interval in choices:
                with self.subTest(period=period, interval=interval):
                    bars = desktop.kraken.get_history("SOLUSD", period, desktop.EXTRA, interval)
                    visible = bars[desktop.EXTRA:]
                    hours = desktop.kraken.PERIODS[period][1]
                    self.assertEqual((visible[-1].end - visible[0].end).total_seconds(), hours * 3600)
                    self.fetch.assert_called_with("SOLUSD", interval)

    def test_loading_and_stale_trace(self):
        window = self.launch()
        row = window.cards["BTC"]
        trace = row.spark.values.copy()
        self.assertEqual(len(trace), 25)
        self.fetch.side_effect = TimeoutError("Offline")
        self.public.side_effect = TimeoutError("Offline")
        window.reload.click()
        self.assertIn("Loading", window.state.text())
        self.wait_for(lambda: window.worker is None)
        self.assertTrue(row.spark.stale)
        self.assertEqual(row.spark.values, trace)
        self.assertIn("Offline", window.connection.text())
        window.cards["SOL"].click()
        self.wait_for(lambda: window.worker is None)
        self.assertTrue(window.canvas_notice.isVisible())
        self.assertFalse(window.export.isEnabled())
        self.assertEqual(window.fields["Volume"].text(), "—")

    def test_edit_sort_and_restore_watchlist(self):
        window = self.launch()
        window.search.setText("ada")
        window.search.returnPressed.emit()
        self.wait_for(lambda: window.worker is None)
        self.assertEqual(window.symbol, "ADA")
        window.move_selected(-1)
        self.assertEqual(list(window.watch)[-2:], ["ADA", "TRX"])
        window.cards["ADA"].update_quote((2, -4, []), "", "12:00")
        window.sort.setCurrentIndex(4)
        self.assertIs(window.rows.itemAt(0).widget(), window.cards["ADA"])
        window.sort.setCurrentIndex(6)
        self.assertIs(window.rows.itemAt(0).widget(), window.cards["ADA"])
        window.sort.setCurrentIndex(1)
        self.assertIs(window.rows.itemAt(0).widget(), window.cards["BTC"])
        window.sort.setCurrentIndex(0)
        window.close()
        restored = self.launch()
        self.assertEqual(list(restored.watch)[-2:], ["ADA", "TRX"])
        restored.remove_selected()
        self.wait_for(lambda: restored.worker is None)
        self.assertNotIn("ADA", restored.store.watch())

    def test_compare_and_return_to_single(self):
        window = self.launch()
        window.kind.setCurrentIndex(1)
        window.activate_market("BTC", ["ETH", "SOL", "TRX"])
        self.wait_for(lambda: window.worker is None)
        self.assertEqual(len(window.normalized), 4)
        self.assertTrue(all(values[0] == 100 for values in window.normalized.values()))
        self.assertIn("Base 100", window.last.text())
        self.assertFalse(window.kind.isEnabled())
        self.assertEqual(window.kind.currentText(), "Line")
        self.assertNotIn("$", window.cursor.text())
        self.assertEqual(len(window.figure.axes[0].get_legend().texts), 4)
        window.cards["SOL"].click()
        self.wait_for(lambda: window.worker is None)
        self.assertFalse(window.comparison)
        self.assertTrue(window.kind.isEnabled())
        self.assertEqual(window.kind.currentText(), "Candle")
        self.assertIn("$", window.last.text())

    def test_cached_chart_after_restart_offline(self):
        window = self.launch()
        window.close()
        self.public.side_effect = TimeoutError("offline")
        self.fetch.side_effect = TimeoutError("offline")
        with patch("kraken.time", return_value=NOW + 600):
            window = self.launch()
            self.assertIn("SQLite", window.status.text())
            self.assertIn("Stale", window.cards["ETH"].status.text())
            self.assertIn("SQLite", window.cards["ETH"].toolTip())
            self.assertIn("Stale", window.state.text())
            self.assertTrue(window.visible)

    def test_shortcut_and_quote_age(self):
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt

        window = self.launch()
        window.auto.click()
        window.activateWindow()
        self.app.processEvents()
        QTest.keyClick(window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(window.search.hasFocus())
        QTest.keyClick(window, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(window.stats.isHidden())
        with patch("kraken.time", return_value=NOW + 95):
            window.check_age()
            self.assertIn("Stale", window.cards["BTC"].status.text())
        with patch("kraken.time", return_value=NOW + 301):
            window.check_age()
            self.assertIn("Stale", window.state.text())

    def test_warm_refresh_cost(self):
        window = self.launch()
        self.fetch.reset_mock()
        self.public.reset_mock()
        window.timer.timeout.emit()
        self.wait_for(lambda: window.worker is None)
        self.public.assert_called_once_with("Ticker")
        self.fetch.assert_not_called()

    def test_portfolio_navigation_and_held_pair_outside_watchlist(self):
        window = self.launch()
        page = window.portfolio
        window.portfolio_nav.click()
        self.assertTrue(page.isVisible())
        self.assertFalse(page.trade.isEnabled())
        account = window.ledger.create("Training", "1000", "1")
        window.ledger.trade(account, "BTC", "XBTUSD", "BUY", "2", page.prices)
        page.populate(account)
        self.assertEqual(page.positions.rowCount(), 1)
        self.assertEqual(page.trades.rowCount(), 1)
        self.assertEqual(page.tiles["Portfolio value"].text(), "$997.80")
        self.assertEqual(len(page.figure.axes), 2)
        window.markets_nav.click()
        self.public.reset_mock()
        window.remove_selected()
        self.wait_for(lambda: window.worker is None)
        self.assertNotIn("BTC", window.watch)
        self.public.assert_called_once_with("Ticker")
        window.portfolio_nav.click()
        self.assertEqual(page.tiles["Portfolio value"].text(), "$997.80")
        self.public.side_effect = TimeoutError("offline")
        window.refresh()
        self.wait_for(lambda: window.worker is None)
        self.assertIn("Stale", page.notice.text())
        self.assertEqual(page.tiles["Portfolio value"].text(), "—")
        self.assertEqual(page.tiles["Cash"].text(), "$777.80")
        self.assertIsNone(window.ledger.valuations(account)[-1]["total"])

    def test_portfolio_forms(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QLineEdit, QDialogButtonBox
        window = self.launch()
        window.portfolio_nav.click()
        page = window.portfolio

        def submit(text):
            dialog = self.app.activeModalWidget()
            dialog.findChildren(QLineEdit)[0].setText(text)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

        QTimer.singleShot(0, lambda: submit("Practice"))
        page.create()
        self.assertEqual(page.accounts.currentText(), "Practice")
        QTimer.singleShot(0, lambda: submit("2"))
        page.simulate()
        self.assertEqual(page.positions.rowCount(), 1)
        self.assertEqual(page.tiles["Cash"].text(), "$9,779.78")
        QTimer.singleShot(0, lambda: submit("0.5"))
        page.edit_fee()
        self.assertEqual(page.fees.text(), "Fee 0.5%")

    def test_exact_quote_and_cache_only_restart(self):
        from decimal import Decimal
        original = self.public_data("Ticker")
        original["XBTUSD"]["c"] = ["0.123456789012345678"]
        self.public.side_effect = lambda endpoint: original if endpoint == "Ticker" else self.public_data(endpoint)
        window = self.launch()
        page = window.portfolio
        self.assertEqual(page.prices["XBTUSD"].price, Decimal("0.123456789012345678"))
        account = window.ledger.create("Tiny", "5", "0")
        window.ledger.trade(account, "BTC", "XBTUSD", "BUY", "2", page.prices)
        page.populate(account)
        window.close()
        self.public.side_effect = TimeoutError("offline")
        restored = self.launch()
        restored.portfolio_nav.click()
        self.assertEqual(restored.portfolio.account, account)
        self.assertIn("Stale", restored.portfolio.notice.text())
        with self.assertRaises(ValueError):
            restored.ledger.trade(account, "BTC", "XBTUSD", "SELL", "1", restored.portfolio.prices)
