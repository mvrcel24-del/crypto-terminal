"""PySide6 desktop client. Only the worker performs network requests."""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase, QIcon
from PySide6.QtCore import QSettings, QStandardPaths, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame,
    QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QPushButton, QSizePolicy,
    QSplitter, QStackedWidget, QVBoxLayout, QWidget, QWidgetAction,
)
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.dates import DateFormatter, date2num
from matplotlib.figure import Figure

import charts
import indicators
import kraken
import markets
from portfolio import Ledger, Quote, amount
from portfolio_ui import PortfolioPage
from market_worker import Fetch
from watchlist import Watchlist
from workspace_ui import (
    ASSETS, BLUE, BORDER, FG, GREEN, MUTED, NAMES, PANEL, RED, RIGHT,
    Crosshair, RangeBar, mono, panel, row, rule,
)

LABELS = {
    "sma20": "SMA 20", "sma50": "SMA 50", "ema20": "EMA 20",
    "rsi": "RSI 14", "volume": "Volume", "volatility": "Volatility",
}
EXTRA = indicators.warmup(set(LABELS))
INTERVALS = {"24h": (5, 15, 30, 60), "7d": (30, 60, 240), "30d": (240, 1440)}


def timestamp() -> str:
    return datetime.now().strftime("%H:%M:%S")


class Navigation(NavigationToolbar2QT):
    toolitems = [item for item in NavigationToolbar2QT.toolitems
                 if item[0] in ("Home", "Back", "Forward", "Pan", "Zoom")]


class Terminal(QMainWindow, Watchlist):
    """Own the selected market, latest snapshots and one active worker."""

    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings or QSettings("CryptoTerminal", "Desktop")
        self.setWindowTitle("Crypto Terminal  ·  v0.9")
        self.setWindowIcon(QIcon(str(ASSETS / "terminal.svg")))
        if "Inter" in QFontDatabase.families():
            self.setFont(QFont("Inter"))
        self.resize(1600, 960)
        if self.settings.contains("geometry"):
            self.restoreGeometry(self.settings.value("geometry"))
        self.setStyleSheet((ASSETS / "terminal.qss").read_text(encoding="utf-8"))
        self.worker = None
        self.closing = self.pending = False
        self.chart_error = ""
        self.failed_quotes = []
        self.cache = {}
        self.visible = []
        folder = (Path(settings.fileName()).parent if settings is not None else
                  Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)))
        self.store = markets.Store(folder / "markets.sqlite3")
        self.ledger = Ledger(self.store.path, clock=lambda: kraken.time())
        self.watch = self.store.watch()
        self.catalog = {}
        self.comparison = ()
        self.budget = markets.RequestBudget()
        self.symbol = self.settings.value("symbol", "BTC")
        if self.symbol not in self.watch:
            self.symbol = next(iter(self.watch))
        self.timer = QTimer(self, interval=60_000)
        self.timer.timeout.connect(self.refresh)
        self.age_timer = QTimer(self, interval=15_000)
        self.age_timer.timeout.connect(self.check_age)
        self.age_timer.start()
        root = QWidget(objectName="root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.build_header(layout)
        self.split = QSplitter()
        self.split.setHandleWidth(8)
        self.split.setChildrenCollapsible(False)
        content = row(layout, 10)
        content.setContentsMargins(10, 10, 10, 10)
        self.pages = QStackedWidget()
        content.addWidget(self.pages)
        self.pages.addWidget(self.split)
        layout.setStretch(1, 1)
        self.build_watchlist()
        self.build_center()
        self.build_stats()
        self.portfolio = PortfolioPage(self, self.ledger)
        self.pages.addWidget(self.portfolio)
        for pair, (stamp, payload) in self.store.quotes().items():
            try:
                price, _ = json.loads(payload)
                self.portfolio.prices[pair] = Quote(amount(str(price), "cached price", 18), stamp, True)
            except (TypeError, ValueError):
                continue
        self.shortcuts()
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([360, 935, 265])
        if self.settings.contains("layout"):
            self.split.restoreState(self.settings.value("layout"))
        self.stats_button.toggled.connect(self.stats.setVisible)
        self.stats_button.setChecked(self.settings.value("stats", True, type=bool))
        self.stats.setVisible(self.stats_button.isChecked())
        footer = QFrame(objectName="footer")
        footer.setFixedHeight(36)
        layout.addWidget(footer)
        bottom = QHBoxLayout(footer)
        bottom.setContentsMargins(20, 0, 20, 0)
        self.connection = QLabel()
        bottom.addWidget(self.connection)
        self.source = QLabel("   Kraken   /   Spot USD", objectName="muted")
        bottom.addWidget(self.source)
        self.status = QLabel(objectName="muted")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setAlignment(RIGHT)
        bottom.addWidget(self.status, 1)
        self.render()
        self.refresh()

    def build_header(self, layout):
        header = QFrame(objectName="header")
        header.setFixedHeight(60)
        layout.addWidget(header)
        top = QHBoxLayout(header)
        top.setContentsMargins(20, 0, 20, 0)
        top.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(32, 32))
        top.addWidget(logo)
        top.addWidget(QLabel("Crypto Terminal", objectName="brand"))
        top.addWidget(QLabel("v0.9", objectName="tag"), 0, Qt.AlignmentFlag.AlignVCenter)
        self.markets_nav = QPushButton("Markets", checkable=True, checked=True)
        self.portfolio_nav = QPushButton("Portfolio", checkable=True)
        self.markets_nav.clicked.connect(lambda: self.navigate(False))
        self.portfolio_nav.clicked.connect(lambda: self.navigate(True))
        top.addWidget(self.markets_nav)
        top.addWidget(self.portfolio_nav)
        top.addStretch()
        self.auto = QCheckBox("Auto refresh · 60 s")
        self.auto.toggled.connect(self.toggle_timer)
        self.auto.setChecked(self.settings.value("auto", True, type=bool))
        top.addWidget(self.auto)
        self.reload = QPushButton("Refresh")
        self.reload.clicked.connect(lambda: self.refresh(force=True))
        top.addWidget(self.reload)
        self.stats_button = QPushButton("Statistics", checkable=True)
        top.addWidget(self.stats_button)
        self.export = QPushButton("Export PNG", objectName="primary")
        self.export.clicked.connect(self.save)
        top.addWidget(self.export)

    def navigate(self, portfolio):
        self.markets_nav.setChecked(not portfolio)
        self.portfolio_nav.setChecked(portfolio)
        self.stats_button.setVisible(not portfolio)
        self.export.setVisible(not portfolio)
        self.pages.setCurrentIndex(int(portfolio))
        if portfolio:
            self.portfolio.render()

    def receive_prices(self, exact, stamp):
        if not self.current():
            return
        prices = self.portfolio.prices
        for pair in prices.keys() - exact.keys():
            old = prices[pair]
            prices[pair] = Quote(old.price, old.received, True)
        prices.update({pair: Quote(value, stamp) for pair, value in exact.items()})
        try:
            self.ledger.mark_all(prices)
        except (sqlite3.Error, ValueError, ArithmeticError) as error:
            self.statusBar().showMessage(f"Portfolio snapshot failed: {error}", 10000)
        if self.portfolio.isVisible():
            self.portfolio.render()

    def build_center(self):
        center, layout = panel()
        self.split.addWidget(center)
        center.setMinimumWidth(660)
        controls = row(layout, 14, 7)
        self.period = QComboBox()
        self.period.addItems(list(kraken.PERIODS))
        self.period.setCurrentText(self.settings.value("period", "24h"))
        self.interval = QComboBox()
        self.load_intervals(self.settings.value("interval", 0, type=int))
        self.period.currentTextChanged.connect(lambda: self.change_period())
        self.interval.currentIndexChanged.connect(lambda: self.select(self.symbol))
        self.kind = QComboBox()
        self.kind.addItems(["Line", "Candle"])
        self.kind.setCurrentIndex(self.settings.value("kind", 0, type=int))
        self.kind.currentIndexChanged.connect(lambda: self.render())
        for label, box in (("Range", self.period), ("Interval", self.interval), ("Type", self.kind)):
            box.setAccessibleName(label)
            box.setToolTip(label)
            controls.addWidget(box)
        self.menu_button = QPushButton("Indicators")
        self.menu_button.setMinimumWidth(132)
        menu = QMenu(self.menu_button)
        self.options = {}
        for name, label in LABELS.items():
            box = QCheckBox(label)
            box.setContentsMargins(12, 8, 24, 8)
            box.setChecked(self.settings.value(name, False, type=bool))
            box.toggled.connect(lambda: self.render(keep_view=True))
            action = QWidgetAction(menu)
            action.setDefaultWidget(box)
            menu.addAction(action)
            self.options[name] = box
        self.menu_button.setMenu(menu)
        controls.addWidget(self.menu_button)
        controls.addStretch()
        self.figure = Figure(facecolor=PANEL, layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setMinimumHeight(370)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.cross = Crosshair(self.canvas)
        self.canvas.mpl_connect("motion_notify_event", self.hover)
        self.canvas.mpl_connect("figure_leave_event", lambda event: self.hover(None))
        self.canvas.mpl_connect("resize_event", lambda event: self.cross.hide())
        self.nav = Navigation(self.canvas, self, coordinates=False)
        self.nav.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.canvas_notice = QLabel(self.canvas)
        self.canvas_notice.setStyleSheet("color:#969CA8;font-size:16px")
        self.canvas_notice.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas_notice.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.canvas.mpl_connect("resize_event", lambda event: self.canvas_notice.setGeometry(self.canvas.rect()))
        controls.addWidget(self.nav)
        rule(layout)
        heading = row(layout, 17)
        self.title = QLabel(objectName="symbol")
        self.last = mono(QLabel(), 20)
        heading.addWidget(self.title)
        heading.addWidget(self.last)
        heading.addStretch()
        self.state = QLabel(objectName="muted")
        heading.addWidget(self.state)
        self.cursor = mono(QLabel(), 14)
        self.cursor.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        row(layout, 17).addWidget(self.cursor)
        layout.addWidget(self.canvas, 1)

    def build_stats(self):
        self.stats, layout = panel()
        self.stats.setMinimumWidth(245)
        self.split.addWidget(self.stats)
        title = row(layout, 16)
        title.addWidget(QLabel("Statistics", objectName="heading"))
        title.addStretch()
        self.stat_period = QLabel(objectName="tag")
        title.addWidget(self.stat_period)
        rule(layout)
        self.stat_name = QLabel(objectName="muted")
        self.stat_price = mono(QLabel(), 23)
        row(layout, 16).addWidget(self.stat_name)
        row(layout, 16).addWidget(self.stat_price)
        self.range = RangeBar()
        self.range.setFixedHeight(16)
        row(layout, 14).addWidget(self.range)
        self.fields = {}
        for name in ("Low", "High", "Start close", "Change", "Volume", "Bars",
                     "SMA 20", "SMA 50", "EMA 20", "RSI 14", "Volatility"):
            if name == "SMA 20":
                rule(layout)
                row(layout, 16).addWidget(QLabel("Indicators", objectName="heading"))
            line = row(layout, 16)
            line.addWidget(QLabel(name, objectName="muted"))
            self.fields[name] = mono(QLabel("—"), 14)
            line.addWidget(self.fields[name], 1, RIGHT)
        layout.addStretch()

    def load_intervals(self, preferred=0):
        self.interval.blockSignals(True)
        self.interval.clear()
        period = self.period.currentText()
        choices = INTERVALS[period]
        for minutes in choices:
            text = f"{minutes}m" if minutes < 60 else f"{minutes // 60}h"
            self.interval.addItem(text, minutes)
        default = kraken.PERIODS[period][0]
        self.interval.setCurrentIndex(choices.index(preferred if preferred in choices else default))
        self.interval.blockSignals(False)

    def change_period(self):
        self.load_intervals()
        self.select(self.symbol)

    @property
    def key(self):
        key = (self.symbol, self.period.currentText(), self.interval.currentData())
        if self.comparison:
            return (*key, (self.symbol, *self.comparison))
        return key

    def toggle_timer(self, active: bool) -> None:
        if active:
            self.timer.start()
        else:
            self.timer.stop()

    def select(self, symbol: str) -> None:
        if self.closing:
            return
        self.symbol = symbol
        self.render()
        if self.worker:
            self.pending = True
            self.message("Waiting for previous request…")
            self.worker.requestInterruption()
        else:
            self.refresh()

    def refresh(self, force=False) -> None:
        if self.worker or self.closing:
            return
        self.pending = False
        self.chart_error = ""
        self.failed_quotes.clear()
        self.reload.setEnabled(False)
        self.message("Loading…")
        self.worker = Fetch(self.key, self.watch, self.store, self.budget, EXTRA, force)
        try:
            self.worker.held_pairs = self.ledger.held_pairs()
        except sqlite3.Error as error:
            self.statusBar().showMessage(f"Portfolio database unavailable: {error}", 10000)
        self.worker.portfolio_prices.connect(self.receive_prices)
        self.worker.catalog.connect(self.receive_catalog)
        self.worker.failed.connect(self.worker_failed)
        self.worker.history.connect(self.receive_history)
        self.worker.quote.connect(self.receive_quote)
        self.worker.cached_quote.connect(self.receive_cached_quote)
        self.worker.finished.connect(self.finished)
        self.worker.start()

    def message(self, text: str, error: bool = False) -> None:
        updated = self.cache[self.key][1] if self.key in self.cache else "—"
        loading = "…" in text
        label = "Updating" if loading else "Connected"
        if error:
            label = "Data error" if not self.visible else "Partial data"
            if len(self.failed_quotes) == len(self.cards):
                label = "Offline"
        color = RED if error else BLUE if loading else GREEN
        self.connection.setText("●  " + label)
        self.connection.setStyleSheet(f"color:{color}")
        self.state.setText(text.split(" · ")[0] if self.chart_error and error else
                           text if loading else "Closed candles · UTC")
        self.state.setStyleSheet(f"color:{color if error or loading else MUTED}")
        quoted = [card.updated for card in self.cards.values() if card.updated and not card.error]
        quote_time = quoted[-1] if quoted else "—"
        self.status.setText(f"{text}    ·    Quotes {quote_time}    ·    Chart updated {updated} local")
        self.status.setToolTip(text)
        self.state.setToolTip(text)
        if not self.visible:
            self.canvas_notice.setGeometry(self.canvas.rect())
            self.canvas_notice.setText("History unavailable   ·   Try Refresh" if error else text)
            self.canvas.setToolTip(text)

    def current(self) -> bool:
        return (not self.closing and not self.pending and self.sender() is self.worker
                and self.worker.key == self.key and not self.worker.isInterruptionRequested())

    def receive_catalog(self, pairs, error):
        if self.current():
            self.catalog = pairs
            self.catalog_note.setText(("Stale catalog" if pairs else "Markets unavailable") if error
                                      else f"{len(pairs)} USD markets  ·  Enter to add")
            self.catalog_note.setToolTip(error)
            self.filter_markets()

    def worker_failed(self, error):
        if self.current():
            self.chart_error = f"Data error · {error}"

    def receive_history(self, series, stamp, error: str) -> None:
        if not self.current():
            return
        if series is None:
            state = "Stale" if self.key in self.cache else "Unavailable"
            self.chart_error = f"{state} · {error}"
            self.message(self.chart_error, True)
            return
        previous = self.cache.get(self.key)
        updated = datetime.fromtimestamp(stamp).strftime("%d %b %H:%M")
        # SQLite retains the underlying history. Bound in-memory comparison grids.
        self.cache.pop(self.key, None)
        self.cache[self.key] = series, updated
        if len(self.cache) > 24:
            del self.cache[next(iter(self.cache))]
        if error:
            self.chart_error = f"Stale · SQLite cache {updated} · {error}"
            self.message(self.chart_error, True)
        else:
            self.message("Updating quotes…")
        # Keep the user's zoom when the latest completed candle has not changed.
        if not previous or previous[0] != series:
            self.render(keep_view=previous is not None)

    def receive_cached_quote(self, symbol, data, stamp, error):
        if self.current():
            card = self.cards[symbol]
            self.failed_quotes.append(symbol)
            updated = datetime.fromtimestamp(stamp).strftime("%d %b %H:%M")
            card.update_quote(data, "", updated)
            card.update_quote(None, f"SQLite · {error}", updated)

    def check_age(self):
        """Keep freshness labels accurate when automatic polling is off."""
        if self.worker or self.closing:
            return
        now = kraken.time()
        expired = False
        for card in self.cards.values():
            if card.updated and not card.error and now - card.received > 90:
                card.update_quote(None, "Last quote is over 90 seconds old", card.updated)
                expired = True
        if self.visible and now - self.visible[-1].end.timestamp() >= self.key[2] * 60:
            self.chart_error = "Stale · New candle expected"
            self.message(self.chart_error, True)
        elif expired and not self.chart_error:
            self.message("Stale quotes · Refresh to update", True)

    def receive_quote(self, symbol, data, error) -> None:
        if self.current():
            if error:
                self.failed_quotes.append(symbol)
            self.cards[symbol].received = kraken.time()
            self.cards[symbol].update_quote(data, error, timestamp())

    def finished(self) -> None:
        worker = self.worker
        self.worker = None
        worker.deleteLater()
        if self.closing:
            self.close()
        elif self.pending:
            self.refresh()
        else:
            self.reload.setEnabled(True)
            self.sort_rows()
            if self.chart_error:
                self.message(self.chart_error, True)
            elif self.failed_quotes:
                self.message("Quote errors: " + ", ".join(self.failed_quotes), True)
            else:
                pending = sum(c.daily_change is None for c in self.cards.values())
                self.message(f"24h pending: {pending}" if pending else "Up to date")

    def update_stats(self, bars):
        self.stat_period.setText(self.key[1])
        self.stat_name.setText(f"{NAMES.get(self.symbol, self.symbol)}  /  USD   ·   Last close")
        self.stat_price.setText(charts.format_price(bars[-1].close) if bars else "—")
        self.range.fraction = None
        self.range.update()
        for field in self.fields.values():
            field.setText("—")
        if not bars:
            return
        self.stats.setToolTip("")
        prices = [b.close for b in bars]
        # The first close anchors the period. Its own candle predates the range.
        window = self.visible[1:]
        low = min(b.low for b in window)
        high = max(b.high for b in window)
        self.range.fraction = (prices[-1] - low) / (high - low) if high > low else 0.5
        change = (prices[-1] / self.visible[0].close - 1) * 100
        values = {
            "Low": charts.format_price(low), "High": charts.format_price(high),
            "Start close": charts.format_price(self.visible[0].close),
            "Change": f"{change:+.2f}%",
            "Volume": f"{sum(b.volume for b in window):,.1f} {self.symbol}",
            "Bars": str(len(window)),
            "SMA 20": charts.format_price(indicators.sma(prices, 20)[-1]),
            "SMA 50": charts.format_price(indicators.sma(prices, 50)[-1]),
            "EMA 20": charts.format_price(indicators.ema(prices)[-1]),
            "RSI 14": f"{indicators.rsi(prices)[-1]:.2f}",
            "Volatility": f"{indicators.volatility(prices)[-1]:.3f}%",
        }
        for name, value in values.items():
            self.fields[name].setText(value)
        self.fields["Change"].setStyleSheet(f"color:{GREEN if change >= 0 else RED}")

    def render(self, keep_view=False):
        limits = {}
        if keep_view:
            for axis, initial in zip(self.figure.axes, self.initial_limits):
                x, y = axis.get_xlim(), axis.get_ylim()
                limits[axis.get_label()] = (x if x != initial[0] else None,
                                            y if y != initial[1] else None)
        self.figure.clear()
        self.cross.hide()
        self.cursor.clear()
        self.visible = []
        self.initial_limits = []
        self.title.setText(f"{self.symbol} / USD")
        self.last.clear()
        self.canvas.setToolTip("")
        available = self.key in self.cache
        self.canvas_notice.setVisible(not available)
        self.export.setEnabled(available)
        self.nav.setEnabled(available)
        enabled = {name for name, box in self.options.items() if box.isChecked()}
        self.menu_button.setText(f"Indicators  {len(enabled)}" if enabled else "Indicators")
        bars = []
        if available:
            series, _ = self.cache[self.key]
            bars = series[self.symbol]
            panels = [name for name in ("rsi", "volume", "volatility") if name in enabled]
            history = bars[EXTRA - indicators.warmup(enabled):]
            self.visible = bars[EXTRA:]
            self.last.setText(charts.format_price(bars[-1].close))
            if self.comparison:
                self.draw_comparison(series)
            else:
                charts.draw_chart(self.figure, self.symbol, self.key[1], history,
                                  self.kind.currentText().lower(), enabled, panels, self.key[2])
                self.style_chart(panels)
            self.hover(None)
        try:
            self.update_stats(bars)
        except (ArithmeticError, ValueError) as error:
            self.update_stats([])
            self.stat_name.setText("Statistics unavailable")
            self.stats.setToolTip(str(error))
        self.nav.update()
        if self.figure.axes:
            self.nav.push_current()
            for axis in self.figure.axes:
                self.initial_limits.append((axis.get_xlim(), axis.get_ylim()))
            for axis in self.figure.axes:
                x, y = limits.get(axis.get_label(), (None, None))
                if x:
                    axis.set_xlim(x)
                if y:
                    axis.set_ylim(y)
            if any(x or y for x, y in limits.values()):
                self.nav.push_current()
        self.canvas.draw_idle()

    def draw_comparison(self, series):
        """Use only the visible aligned window for normalization."""
        self.normalized = markets.indexed({s: bars[EXTRA:] for s, bars in series.items()})
        self.title.setText("Comparison")
        self.last.setText("Base 100")
        self.menu_button.setText("Indicators")
        axis = self.figure.subplots()
        axis.set_label("comparison")
        axis.set_facecolor(PANEL)
        axis.grid(color=BORDER, linewidth=0.7)
        axis.spines[:].set_visible(False)
        axis.tick_params(colors=MUTED, labelsize=10, length=0, pad=8)
        axis.yaxis.tick_right()
        axis.axhline(100, linestyle="--", color=MUTED, linewidth=0.9)
        dates = [bar.end for bar in self.visible]
        for (symbol, values), color in zip(self.normalized.items(), (BLUE, GREEN, "#E4AB60", "#C29AF5")):
            axis.plot(dates, values, label=f"{symbol}   {values[-1]:.2f}", color=color, lw=1.8)
        axis.legend(ncols=2, facecolor=PANEL, edgecolor=BORDER, labelcolor=FG)
        axis.xaxis.set_major_formatter(DateFormatter("%H:%M" if self.key[1] == "24h" else "%d %b", tz=UTC))
        axis.margins(x=0.01, y=0.12)

    def style_chart(self, panels):
        self.figure.set_facecolor(PANEL)
        price = self.figure.axes[0]
        price.set_title("", loc="left")
        price.set_title("", loc="right")
        if price.get_legend():
            legend = price.get_legend()
            legend.get_frame().set_facecolor(PANEL)
            for label in legend.get_texts():
                label.set_color(FG)
        for name, axis in zip(["price", *panels], self.figure.axes):
            axis.set_label(name)
            axis.set_facecolor(PANEL)
            axis.grid(True, axis="both", color=BORDER, linewidth=0.65, alpha=0.85)
            axis.tick_params(colors=MUTED, labelsize=10, pad=8)
            axis.yaxis.tick_right()
            axis.set_xlabel("")
            axis.set_ylabel("")
            if name != "price":
                axis.text(0.008, 0.92, LABELS[name], transform=axis.transAxes, va="top",
                          color=FG, fontsize=9, bbox=dict(facecolor=PANEL, edgecolor="none"))
            if name == "rsi" and len(panels) > 1:
                axis.set_yticks([0, 50, 100])
        if self.kind.currentIndex() == 0:
            price.lines[0].set_color(BLUE)
            price.collections[0].set_color(BLUE)
        date_format = "%H:%M" if self.key[1] == "24h" else "%d %b"
        self.figure.axes[-1].xaxis.set_major_formatter(DateFormatter(date_format, tz=UTC))
        last = self.visible[-1].close
        price.axhline(last, color=BLUE, linestyle=(0, (4, 4)), linewidth=0.9)
        price.annotate(self.last.text(), xy=(1, last), xycoords=("axes fraction", "data"),
                       xytext=(5, 0), textcoords="offset points", zorder=10,
                       ha="left", va="center", color="#101114", fontsize=9, weight="bold",
                       bbox=dict(boxstyle="round,pad=0.3", facecolor=BLUE, edgecolor="none"))

    def hover(self, event):
        if not self.visible:
            return
        index = -1
        if event is not None and event.xdata is not None:
            step = self.key[2] / 1440
            index = round((event.xdata - date2num(self.visible[0].end)) / step)
        if 0 <= index < len(self.visible) and getattr(event, "inaxes", None):
            bar = self.visible[index]
            self.cross.move_to(event, f"{bar.end:%d %b %H:%M} UTC", bar.close, bool(self.comparison))
        else:
            self.cross.hide()
        bar = self.visible[index] if 0 <= index < len(self.visible) else self.visible[-1]
        parts = [f"{bar.end:%d %b %H:%M} UTC"]
        if self.comparison:
            pos = index if 0 <= index < len(self.visible) else -1
            parts.extend(f"{s} {values[pos]:.2f}" for s, values in self.normalized.items())
            self.cursor.setText("   ".join(parts))
            return
        for label, value in zip("OHLC", (bar.open, bar.high, bar.low, bar.close)):
            parts.append(f"{label} {charts.format_price(value)[1:]}")
        parts.append(f"V {bar.volume:,.2f}")
        self.cursor.setText("   ".join(parts))

    def save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export chart", "-".join([self.symbol, *self.comparison, self.key[1]]) + ".png",
                                              "PNG image (*.png)")
        if path:
            target = Path(path)
            if target.suffix.lower() != ".png":
                target = Path(path + ".png")
            try:
                axis = self.figure.axes[0]
                title = f"{self.symbol} / USD   ·   {self.key[1]}   ·   {self.interval.currentText()}   ·   UTC"
                if self.comparison:
                    title = f"Comparison · Base 100 · {self.key[1]} · {self.interval.currentText()} UTC"
                if self.chart_error:
                    title += " · STALE"
                axis.set_title(title, loc="left", color=FG, fontsize=14, pad=12)
                try:
                    self.figure.savefig(target, format="png", dpi=150)
                finally:
                    axis.set_title("", loc="left")
                    self.canvas.draw_idle()
            except (OSError, ValueError, RuntimeError) as error:
                self.statusBar().showMessage(str(error), 8000)
            else:
                self.statusBar().showMessage("PNG saved", 4000)

    def closeEvent(self, event) -> None:
        self.timer.stop()
        self.age_timer.stop()
        if self.worker:
            self.closing = True
            self.worker.requestInterruption()
            self.setEnabled(False)
            self.message("Closing after the current request…")
            event.ignore()
        else:
            if self.portfolio.account:
                self.settings.setValue("account", self.portfolio.account)
            self.settings.setValue("sort", self.sort.currentIndex())
            self.settings.setValue("symbol", self.symbol)
            self.settings.setValue("period", self.period.currentText())
            self.settings.setValue("interval", self.interval.currentData())
            self.settings.setValue("kind", self.single_kind if self.comparison else self.kind.currentIndex())
            self.settings.setValue("auto", self.auto.isChecked())
            self.settings.setValue("stats", self.stats_button.isChecked())
            self.settings.setValue("layout", self.split.saveState())
            self.settings.setValue("geometry", self.saveGeometry())
            for key, box in self.options.items():
                self.settings.setValue(key, box.isChecked())
            self.settings.sync()
            event.accept()


def run() -> int:
    app = QApplication([])
    app.setApplicationName("Crypto Terminal")
    try:
        window = Terminal()
    except (sqlite3.Error, OSError) as error:
        QMessageBox.critical(None, "Crypto Terminal", f"Cannot open local storage: {error}")
        return 1
    window.show()
    return app.exec()
