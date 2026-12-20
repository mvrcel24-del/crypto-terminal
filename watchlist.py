"""Desktop controls for USD market discovery, ordering and comparison."""

import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFrame, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from workspace_ui import MarketRow, NAMES, RIGHT, panel, row, rule

NAMES.update({"DOGE": "Dogecoin", "XRP": "XRP", "ADA": "Cardano", "LTC": "Litecoin",
              "DOT": "Polkadot", "AVAX": "Avalanche", "LINK": "Chainlink", "XLM": "Stellar"})


class Watchlist:
    """Watchlist methods used by the terminal window."""

    def build_watchlist(self):
        watch, layout = panel()
        watch.setMinimumWidth(335)
        self.split.addWidget(watch)
        title = row(layout, 14)
        title.addWidget(QLabel("Watchlist", objectName="heading"))
        self.count = QLabel(objectName="tag")
        title.addWidget(self.count)
        title.addStretch()
        self.compare_button = QPushButton("Compare")
        self.compare_button.clicked.connect(self.choose_comparison)
        title.addWidget(self.compare_button)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search Kraken USD markets   Ctrl+K")
        self.search.setClearButtonEnabled(True)
        row(layout, 14).addWidget(self.search)
        self.results = QListWidget()
        self.results.setMaximumHeight(145)
        self.results.hide()
        row(layout, 14).addWidget(self.results)
        self.results.itemClicked.connect(self.add_result)
        self.results.itemActivated.connect(self.add_result)
        self.search.textChanged.connect(self.filter_markets)
        self.search.returnPressed.connect(lambda: self.add_result(self.results.currentItem()))
        self.catalog_note = QLabel("Loading Kraken markets…", objectName="small")
        row(layout, 14).addWidget(self.catalog_note)

        controls = row(layout, 12, 4)
        self.sort = QComboBox()
        self.sort.addItems(["Manual", "Name ↑", "Name ↓", "Price ↓", "Price ↑", "24h ↓", "24h ↑"])
        self.sort.setCurrentIndex(self.settings.value("sort", 0, type=int))
        controls.addWidget(self.sort, 1)
        for label, tip, action in (
            ("↑", "Move up · Alt+Up", lambda: self.move_selected(-1)),
            ("↓", "Move down · Alt+Down", lambda: self.move_selected(1)),
            ("Remove", "Remove selected · Ctrl+Delete", self.remove_selected),
        ):
            button = QPushButton(label)
            button.setToolTip(tip)
            button.clicked.connect(action)
            controls.addWidget(button)
        rule(layout)
        columns = row(layout, 17, 5)
        columns.addWidget(QLabel("Symbol", objectName="muted"))
        columns.addWidget(QLabel("Price", objectName="muted"), 1, RIGHT)
        daily = QLabel("24h (~)", objectName="muted")
        daily.setFixedWidth(86)
        daily.setAlignment(RIGHT)
        columns.addWidget(daily)
        self.group = QButtonGroup(self)
        self.cards = {}
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        self.rows = QVBoxLayout(holder)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        self.rows.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(holder)
        layout.addWidget(self.scroll, 1)
        self.sort.currentIndexChanged.connect(self.sort_rows)
        self.sync_cards()

    def shortcuts(self):
        for key, action in (
            ("Ctrl+K", self.search.setFocus), ("Ctrl+Delete", self.remove_selected),
            ("Alt+Up", lambda: self.move_selected(-1)), ("Alt+Down", lambda: self.move_selected(1)),
            ("Ctrl+M", self.choose_comparison), ("F5", self.reload.click),
            ("Ctrl+S", self.export.click), ("Ctrl+I", lambda: self.menu_button.isEnabled() and self.menu_button.showMenu()),
            ("Ctrl+B", self.stats_button.click), ("Ctrl+0", self.nav.home),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda run=action: run() if self.split.isVisible() else None)

    def sync_cards(self):
        for symbol in list(self.cards):
            if symbol not in self.watch:
                card = self.cards.pop(symbol)
                self.group.removeButton(card)
                self.rows.removeWidget(card)
                card.deleteLater()
        for symbol in self.watch:
            if symbol not in self.cards:
                card = MarketRow(symbol)
                self.group.addButton(card)
                self.cards[symbol] = card
                card.clicked.connect(lambda checked, asset=symbol: self.activate_market(asset))
        self.count.setText(str(len(self.watch)))
        self.cards[self.symbol].setChecked(True)
        self.sort_rows()

    def sort_rows(self):
        mode = self.sort.currentIndex()
        order = list(self.watch)
        if mode in (1, 2):
            order.sort(key=lambda s: NAMES.get(s, s).casefold(), reverse=mode == 2)
        elif mode >= 3:
            field = "last_price" if mode < 5 else "daily_change"
            def value(symbol):
                return getattr(self.cards[symbol], field)
            known = [s for s in order if value(s) is not None]
            order = sorted(known, key=value, reverse=mode in (3, 5)) + [s for s in order if value(s) is None]
        for position, symbol in enumerate(order):
            card = self.cards[symbol]
            if self.rows.indexOf(card) != position:
                self.rows.insertWidget(position, card)

    def filter_markets(self):
        text = self.search.text().upper().strip()
        self.results.clear()
        if text:
            matches = [symbol for symbol, pair in self.catalog.items()
                       if symbol not in self.watch and
                       text in f"{symbol}/USD {pair} {NAMES.get(symbol, '')}".upper()]
            for symbol in sorted(matches, key=lambda s: (not s.startswith(text), len(s), s)):
                item = QListWidgetItem(f"+  {symbol}/USD    {NAMES.get(symbol, '')}")
                item.setData(Qt.ItemDataRole.UserRole, symbol)
                self.results.addItem(item)
            if matches:
                self.results.setCurrentRow(0)
            else:
                self.results.addItem("No new matching USD market")
        self.results.setVisible(bool(text))

    def persist(self, items):
        try:
            self.store.save_watch(items)
        except (sqlite3.Error, ValueError) as error:
            self.statusBar().showMessage(str(error), 5000)
            return False
        self.watch = items
        return True

    def add_result(self, item):
        symbol = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not symbol or symbol in self.watch or symbol not in self.catalog:
            return
        if self.persist({**self.watch, symbol: self.catalog[symbol]}):
            self.search.clear()
            self.sync_cards()
            self.activate_market(symbol)
            self.scroll.ensureWidgetVisible(self.cards[symbol])

    def remove_selected(self):
        items = self.watch.copy()
        del items[self.symbol]
        if self.persist(items):
            self.symbol = next(iter(items))
            self.sync_cards()
            self.activate_market(self.symbol)
            self.filter_markets()

    def move_selected(self, direction):
        order = list(self.watch)
        pos = order.index(self.symbol)
        target = pos + direction
        if 0 <= target < len(order):
            order.insert(target, order.pop(pos))
            if self.persist({s: self.watch[s] for s in order}):
                self.sort.setCurrentIndex(0)
                self.sort_rows()
                self.scroll.ensureWidgetVisible(self.cards[self.symbol])

    def choose_comparison(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Compare markets")
        dialog.resize(360, 390)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Choose 1–3 additional markets · Base 100"))
        listing = QListWidget()
        layout.addWidget(listing)
        for symbol in self.watch:
            if symbol != self.symbol:
                item = QListWidgetItem(symbol)
                item.setCheckState(Qt.CheckState.Checked if symbol in self.comparison else Qt.CheckState.Unchecked)
                listing.addItem(item)
        single = QPushButton(f"Show only {self.symbol}")
        single.clicked.connect(lambda: dialog.done(2))
        layout.addWidget(single)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        def selected():
            return [listing.item(i).text() for i in range(listing.count())
                    if listing.item(i).checkState() == Qt.CheckState.Checked]

        def validate():
            buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(1 <= len(selected()) <= 3)

        listing.itemChanged.connect(validate)
        validate()
        result = dialog.exec()
        if result == 2:
            self.activate_market(self.symbol)
        elif result == 1:
            self.activate_market(self.symbol, selected())

    def activate_market(self, symbol, others=()):
        if len(others) > 3 or len(set([symbol, *others])) != len(others) + 1:
            raise ValueError("Choose up to four distinct markets")
        if not self.comparison and others:
            self.single_kind = self.kind.currentIndex()
        self.kind.blockSignals(True)
        if others:
            self.kind.setCurrentIndex(0)
        elif self.comparison:
            self.kind.setCurrentIndex(self.single_kind)
        self.kind.blockSignals(False)
        self.comparison = tuple(others)
        self.compare_button.setText(f"Compare · {1 + len(others)}" if others else "Compare")
        self.cards[symbol].setChecked(True)
        self.kind.setEnabled(not others)
        self.menu_button.setEnabled(not others)
        self.select(symbol)
