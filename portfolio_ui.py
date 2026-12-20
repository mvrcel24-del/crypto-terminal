"""Desktop views for an educational simulation. No exchange accounts."""

import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
from matplotlib.figure import Figure
from matplotlib.ticker import StrMethodFormatter

from portfolio import MAX_AGE, amount, plain
from workspace_ui import BLUE, BORDER, FG, GREEN, MUTED, PANEL, RED, mono, panel, row

ERRORS = (ValueError, ArithmeticError, sqlite3.Error, OSError)


def money(value):
    if value is None:
        return "—"
    prefix = "-$" if value < 0 else "$"
    absolute = value.copy_abs()
    if absolute and absolute < Decimal("0.01"):
        return f"{prefix}{absolute:.6g}"
    return f"{prefix}{absolute:,.2f}"


def percent(value):
    return f"{value:+.2f}%" if value is not None else "—"


def color(value):
    if value is None or value == 0:
        return FG
    return GREEN if value > 0 else RED


def table(columns):
    grid = QTableWidget(0, len(columns))
    grid.setHorizontalHeaderLabels(columns)
    grid.verticalHeader().hide()
    grid.verticalHeader().setDefaultSectionSize(35)
    grid.setShowGrid(False)
    grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    grid.horizontalHeader().setMinimumSectionSize(100)
    return grid


def fill(grid, rows):
    grid.setRowCount(len(rows))
    for i, values in enumerate(rows):
        for j, text in enumerate(values):
            cell = QTableWidgetItem(text)
            cell.setToolTip(text)
            cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if text in ("Missing", "Stale"):
                cell.setForeground(QColor(RED))
            grid.setItem(i, j, cell)


class PortfolioPage(QWidget):
    def __init__(self, terminal, ledger):
        super().__init__()
        self.terminal = terminal
        self.ledger = ledger
        self.prices = {}
        self.expiry = QTimer(self, singleShot=True)
        self.expiry.timeout.connect(self.render)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 4, 2, 2)
        layout.setSpacing(12)
        top = row(layout)
        top.addWidget(QLabel("Portfolio Analytics", objectName="symbol"))
        top.addWidget(QLabel("Simulation only · USD", objectName="tag"))
        self.accounts = QComboBox()
        self.accounts.setMinimumWidth(160)
        self.accounts.setMaximumWidth(260)
        self.accounts.currentIndexChanged.connect(self.render)
        top.addWidget(self.accounts)
        top.addStretch()
        add = QPushButton("New portfolio")
        add.clicked.connect(self.create)
        top.addWidget(add)
        self.fees = QPushButton("Fee")
        self.fees.clicked.connect(self.edit_fee)
        top.addWidget(self.fees)
        self.export = QPushButton("Export CSV")
        self.export.clicked.connect(self.save)
        top.addWidget(self.export)
        self.trade = QPushButton("Simulate trade", objectName="primary")
        self.trade.clicked.connect(self.simulate)
        top.addWidget(self.trade)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.tiles = {}
        cards = row(layout)
        for label in ("Portfolio value", "Cash", "Open cost basis", "Realized P&L", "Unrealized P&L", "Return"):
            card, content = panel()
            row(content, 12).addWidget(QLabel(label, objectName="muted"))
            value = mono(QLabel("—"), 18)
            value.setMinimumWidth(110)
            self.tiles[label] = value
            row(content, 12).addWidget(value)
            cards.addWidget(card, 1)

        self.figure = Figure(facecolor=PANEL, layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setMinimumHeight(230)
        layout.addWidget(self.canvas, 3)
        self.tabs = QTabWidget()
        self.positions = table(["Asset", "Units", "Avg cost", "Basis", "Price", "Value", "Open P&L", "Return"])
        self.trades = table(["Time (UTC)", "Market", "Side", "Units", "Price", "Fee", "Realized P&L", "Cash after"])
        self.tabs.addTab(self.positions, "Positions")
        self.tabs.addTab(self.trades, "Transactions")
        layout.addWidget(self.tabs, 2)
        self.populate(terminal.settings.value("account", 0, type=int))

    @property
    def account(self):
        return self.accounts.currentData()

    def populate(self, selected):
        self.accounts.blockSignals(True)
        self.accounts.clear()
        for key, name in self.ledger.accounts().items():
            self.accounts.addItem(name, key)
        self.accounts.setCurrentIndex(max(0, self.accounts.findData(selected)))
        self.accounts.blockSignals(False)
        self.render()

    def form(self, title, fields, submit):
        """Keep user input on validation errors and commit only on confirmation."""
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setMinimumWidth(410)
        layout = QFormLayout(dialog)
        layout.setSpacing(14)
        layout.addRow(QLabel("Educational simulation · Virtual USD only", objectName="tag"))
        for label, widget in fields:
            layout.addRow(label, widget)
        error = QLabel()
        error.setStyleSheet(f"color:{RED}")
        error.setWordWrap(True)
        layout.addRow(error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(title)
        buttons.rejected.connect(dialog.reject)

        def confirm():
            try:
                submit()
            except ERRORS as exc:
                error.setText(str(exc))
                return
            dialog.accept()

        buttons.accepted.connect(confirm)
        layout.addRow(buttons)
        if dialog.exec():
            self.render()

    def create(self):
        name = QLineEdit()
        name.setMaxLength(48)
        capital = QLineEdit("10000")
        fee = QLineEdit("0.10")

        def submit():
            key = self.ledger.create(name.text(), capital.text(), fee.text())
            self.populate(key)

        self.form("Create portfolio", [("Name", name), ("Starting USD", capital), ("Fee (%)", fee)], submit)

    def edit_fee(self):
        account = self.account
        fee = QLineEdit(plain(self.ledger.summary(account, self.prices).fee))
        self.form("Update fee", [("Fee on future trades (%)", fee)],
                  lambda: self.ledger.set_fee(account, fee.text()))

    def simulate(self):
        account = self.account
        state = self.ledger.summary(account, self.prices)
        pairs = self.terminal.watch.copy()
        pairs.update({p.symbol: p.pair for p in state.positions.values()})
        asset = QComboBox()
        asset.addItems(list(pairs))
        asset.setCurrentText(self.terminal.symbol)
        side = QComboBox()
        side.addItems(["BUY", "SELL"])
        units = QLineEdit()
        price = QLabel()
        held = QLabel()
        preview = QLabel()
        quotes = self.prices.copy()

        def update():
            pair = pairs[asset.currentText()]
            position = state.positions.get(pair)
            held.setText(plain(position.units) if position else "0")
            quote = quotes.get(pair)
            preview.setText("—")
            if not quote or not quote.fresh(int(self.ledger.clock())):
                price.setText("Missing or stale · Refresh required")
                return
            price.setText("$" + plain(quote.price))
            try:
                gross = amount(units.text(), "quantity") * quote.price
            except ValueError:
                return
            commission = gross * state.fee / 100
            delta = -gross - commission if side.currentText() == "BUY" else gross - commission
            preview.setText(f"{money(commission)}   /   {money(delta)}")

        def submit():
            symbol = asset.currentText()
            pair = pairs[symbol]
            if self.prices.get(pair) != quotes.get(pair):
                quotes.update(self.prices)
                update()
                raise ValueError("Quote changed. Review the price and confirm again.")
            self.ledger.trade(account, symbol, pair, side.currentText(), units.text(), self.prices)

        for box in (asset, side):
            box.currentIndexChanged.connect(update)
        units.textChanged.connect(update)
        update()
        self.form("Simulate trade", [("Portfolio", QLabel(self.accounts.currentText())),
                  ("Cash", QLabel(money(state.cash))), ("Market", asset), ("Side", side),
                  ("Held units", held), ("Quote (USD)", price), ("Units", units),
                  (f"Fee ({state.fee}%) / Cash Δ", preview)], submit)

    def save(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export transactions", f"portfolio-{self.account}.csv",
                                              "CSV (*.csv)")
        if path:
            try:
                self.ledger.export(self.account, Path(path if path.lower().endswith(".csv") else path + ".csv"))
            except ERRORS as error:
                QMessageBox.warning(self, "CSV export", str(error))

    def render(self):
        self.expiry.stop()
        active = self.account is not None
        for button in (self.fees, self.trade, self.export):
            button.setEnabled(active)
        if not active:
            self.notice.setText("Create a virtual portfolio to start tracking its value. No real orders or funds.")
            self.figure.clear()
            self.figure.text(.5, .5, "No portfolio yet", color=MUTED, ha="center", fontsize=16)
            self.canvas.draw_idle()
            return
        try:
            self.show_account()
        except ERRORS as error:
            for label in self.tiles.values():
                label.setText("—")
            self.figure.clear()
            self.canvas.draw_idle()
            self.positions.setRowCount(0)
            self.trades.setRowCount(0)
            self.notice.setText(f"Portfolio unavailable · {error}")
            self.notice.setStyleSheet(f"color:{RED}")

    def show_account(self):
        state = self.ledger.summary(self.account, self.prices)
        if state.values:
            first = min(self.prices[pair].received for pair in state.values)
            seconds = first + MAX_AGE + 1 - self.ledger.clock()
            self.expiry.start(max(100, int(seconds * 1000) + 10))
        self.fees.setText(f"Fee {state.fee}%")
        if state.issues:
            labels = [state.positions[p].symbol + " " + reason for p, reason in state.issues.items()]
            self.notice.setText("Incomplete valuation · " + " · ".join(labels) + " · Refresh prices")
            self.notice.setStyleSheet(f"color:{RED}")
        else:
            stamp = ""
            if state.values:
                stamp = datetime.fromtimestamp(first, UTC).strftime("   ·   Quotes %H:%M:%S UTC")
            self.notice.setText(f"Starting capital {money(state.initial)}   ·   Net of fees   ·   USD{stamp}")
            self.notice.setStyleSheet(f"color:{MUTED}")
        for (name, label), value in zip(self.tiles.items(), (state.total, state.cash, state.cost,
                                                               state.realized, state.unrealized, state.performance)):
            label.setText(percent(value) if name == "Return" else money(value))
            label.setToolTip(plain(value) if value is not None else "Incomplete valuation")
            tint = color(value) if "P&L" in name or name == "Return" else FG
            label.setStyleSheet(f"font-size:18px;color:{tint}")

        rows = []
        for pair, pos in state.positions.items():
            value = state.values.get(pair)
            pnl = value - pos.cost if value is not None else None
            roi = pnl * 100 / pos.cost if pnl is not None else None
            price = state.issues[pair] if pair in state.issues else money(self.prices[pair].price)
            rows.append([pos.symbol, plain(pos.units), money(pos.average), money(pos.cost), price,
                         money(value), money(pnl), percent(roi)])
        fill(self.positions, rows)
        trades = self.ledger.history(self.account)
        fill(self.trades, [[datetime.fromtimestamp(t["stamp"], UTC).strftime("%Y-%m-%d %H:%M:%S"),
                            t["symbol"], t["side"], t["units"], t["price"], t["commission"],
                            money(Decimal(t["realized"])), money(Decimal(t["cash_after"]))]
                           for t in reversed(trades)])
        self.plot(state)

    def plot(self, state):
        self.figure.clear()
        chart, allocation = self.figure.subplots(1, 2, width_ratios=(2, 1))
        for axis, title in ((chart, "Portfolio value · USD / UTC"), (allocation, "Allocation")):
            axis.set_facecolor(PANEL)
            axis.set_title(title, color=FG, loc="left", fontsize=12, pad=12)
            axis.spines[:].set_visible(False)
            axis.tick_params(colors=MUTED, labelsize=9, length=0, pad=8)
        history = self.ledger.valuations(self.account)
        dates = [datetime.fromtimestamp(r["stamp"], UTC) for r in history]
        values = [float(r["total"]) if r["total"] is not None else float("nan") for r in history]
        chart.plot(dates, values, color=BLUE, lw=1.8, marker=".", markersize=5)
        if dates[0] == dates[-1]:
            chart.set_xlim(dates[0], dates[0] + timedelta(seconds=60))
        else:
            chart.set_xlim(dates[0], dates[-1])
        chart.grid(axis="y", color=BORDER)
        locator = AutoDateLocator(tz=UTC, minticks=3, maxticks=7)
        chart.xaxis.set_major_locator(locator)
        chart.xaxis.set_major_formatter(ConciseDateFormatter(locator, tz=UTC))
        chart.xaxis.get_offset_text().set_color(MUTED)
        chart.yaxis.set_major_formatter(StrMethodFormatter("{x:,.2f}"))
        allocation.set_axis_off()
        if state.total is None:
            allocation.text(.5, .5, "Incomplete valuation", color=RED, ha="center")
        else:
            weights = [(p.symbol, state.values[pair]) for pair, p in state.positions.items()]
            weights.sort(key=lambda item: item[1], reverse=True)
            if len(weights) > 5:
                weights = weights[:5] + [("Other", sum(v for _, v in weights[5:]))]
            if state.cash:
                weights.insert(0, ("Cash", state.cash))
            wedges, _ = allocation.pie([float(v / state.total) for _, v in weights],
                                      colors=[BLUE, GREEN, "#B49BEC", "#E6AD57", "#E57086", "#5EC5DF", MUTED],
                                      wedgeprops={"width": .30, "edgecolor": PANEL}, startangle=90)
            labels = [f"{s}   {v * 100 / state.total:.1f}%" for s, v in weights]
            allocation.legend(wedges, labels, frameon=False, labelcolor=FG, loc="center left",
                              bbox_to_anchor=(1, .5), fontsize=9)
        self.canvas.draw_idle()
