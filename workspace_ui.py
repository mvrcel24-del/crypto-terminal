"""Small reusable widgets for the desktop workspace."""

from pathlib import Path

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from charts import format_price

ASSETS = Path(__file__).parent
GREEN, RED, BLUE = "#22AB94", "#F23645", "#5B8DEF"
FG, MUTED, PANEL, BORDER = "#E8EAED", "#969CA8", "#181A1F", "#292D35"
NAMES = {"BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana", "TRX": "TRON"}
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def mono(widget, size=14):
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    for name in ("JetBrains Mono", "JetBrainsMono Nerd Font Mono"):
        if name in QFontDatabase.families():
            font = QFont(name)
            break
    widget.setFont(font)
    widget.setStyleSheet(f"font-size:{size}px")
    return widget


def row(parent, margin=0, spacing=10):
    layout = QHBoxLayout()
    layout.setContentsMargins(margin, 0, margin, 0)
    layout.setSpacing(spacing)
    parent.addLayout(layout)
    return layout


def panel():
    frame = QFrame(objectName="panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(1, 16, 1, 16)
    layout.setSpacing(12)
    return frame, layout


def rule(layout):
    line = QFrame(objectName="rule")
    line.setFixedHeight(1)
    layout.addWidget(line)


class Spark(QWidget):
    """Small close-price trace, independent of the selected chart."""
    def __init__(self):
        super().__init__()
        self.values = []
        self.stale = False
        self.setFixedHeight(42)

    def paintEvent(self, event):
        if len(self.values) < 2:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        low, high = min(self.values), max(self.values)
        points = QPolygonF()
        for i, value in enumerate(self.values):
            x = 3 + (self.width() - 6) * i / (len(self.values) - 1)
            y = 20 - 16 * (value - low) / (high - low) if high > low else 12
            points.append(QPointF(x, y))
        painter.setPen(QPen(QColor(BORDER), 1, Qt.PenStyle.DashLine))
        painter.drawLine(points[0], QPointF(points.last().x(), points[0].y()))
        color = QColor(GREEN if self.values[-1] >= self.values[0] else RED)
        if self.stale:
            color = QColor(MUTED)
        painter.setPen(QPen(color, 1.6))
        painter.drawPolyline(points)
        painter.setBrush(color)
        painter.drawEllipse(points.last(), 2, 2)


class MarketRow(QPushButton):
    """Aligned columns with a single keyboard-selectable hit area per asset."""
    def __init__(self, symbol):
        super().__init__(objectName="market")
        self.setCheckable(True)
        self.setAccessibleName(symbol)
        self.setFixedHeight(78)
        self.last_price = self.daily_change = None
        self.updated = ""
        self.received = 0
        self.error = ""
        self.spark = Spark()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 4, 17, 4)
        outer.setSpacing(0)
        layout = QHBoxLayout()
        outer.addLayout(layout)
        self.spark.setFixedHeight(24)
        self.spark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        outer.addWidget(self.spark)
        layout.setSpacing(5)
        names = QVBoxLayout()
        names.setSpacing(1)
        names.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        names.addWidget(QLabel(symbol, objectName="heading"))
        self.status = QLabel("Waiting", objectName="small")
        names.addWidget(self.status)
        layout.addLayout(names)
        self.price = mono(QLabel("—"))
        self.change = mono(QLabel("—"))
        self.change.setFixedWidth(86)
        self.change.setAlignment(RIGHT)
        layout.addWidget(self.price, 1, RIGHT)
        layout.addWidget(self.change)
        for label in self.findChildren(QLabel):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def update_quote(self, data, error, now):
        self.error = error
        if data is None:
            self.status.setText("Stale" if self.updated else "Unavailable")
            self.status.setStyleSheet(f"color:{RED}")
            self.setToolTip(f"{error}   {self.updated}")
            self.spark.stale = True
        else:
            price, change, trace = data
            self.last_price = price
            self.daily_change = change
            self.price.setText(format_price(price))
            if change is None:
                self.status.setStyleSheet(f"color:{RED}" if error else "")
                self.change.setText("—")
                self.status.setText("24h pending" if not error else "24h error")
                self.setToolTip(error or "Waiting for hourly history")
                self.updated = now
                self.spark.values = []
                self.spark.update()
                return
            self.change.setText(f"{change:+.2f}%")
            self.change.setStyleSheet(f"color:{GREEN if change >= 0 else RED};font-size:14px")
            self.updated = now
            self.status.setText(NAMES.get(self.accessibleName(), "USD"))
            self.status.setStyleSheet("")
            self.setToolTip(f"Updated {now}")
            self.spark.stale = False
            self.spark.values = trace
        self.spark.update()


class RangeBar(QWidget):
    fraction = None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(BORDER))
        painter.drawRoundedRect(QRectF(5, 6, self.width()-10, 4), 2, 2)
        if self.fraction is not None:
            width = (self.width()-10) * self.fraction
            painter.setBrush(QColor(BLUE))
            painter.drawRoundedRect(QRectF(5, 6, width, 4), 2, 2)
            painter.drawEllipse(QPointF(5 + width, 8), 5, 5)


class Crosshair(QWidget):
    """Paint only the pointer overlay, without redrawing the Matplotlib artists."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def move_to(self, event, date, close, indexed=False):
        ax = event.inaxes
        if ax is None or event.ydata is None:
            self.hide()
            return
        canvas = self.parent()
        self.setGeometry(canvas.rect())
        scale = canvas.device_pixel_ratio
        price_axis = canvas.figure.axes[0]
        self.x = ax.transData.transform((event.xdata, 0))[0] / scale
        self.y = self.height() - event.y / scale
        self.left = ax.bbox.x0 / scale
        self.right = ax.bbox.x1 / scale
        self.top = self.height() - price_axis.bbox.y1 / scale
        self.bottom = self.height() - canvas.figure.axes[-1].bbox.y0 / scale
        self.date = date
        value = event.ydata if ax is price_axis else close
        self.price = format_price(value) if value > 0 and not indexed else f"{value:.2f}"
        self.label_y = self.height() - price_axis.transData.transform((0, value))[1] / scale
        self.show()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setPen(QPen(QColor(MUTED), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(self.left, self.y), QPointF(self.right, self.y))
        p.drawLine(QPointF(self.x, self.top), QPointF(self.x, self.bottom))
        p.setPen(QColor(FG))
        for text, x, y in ((self.date, self.x, self.bottom + 14),
                           (self.price, self.right + 44, self.label_y)):
            width = p.fontMetrics().horizontalAdvance(text) + 14
            x = max(0, min(self.width() - width, x - width / 2))
            y = max(0, min(self.height() - 24, y - 12))
            rect = QRectF(x, y, width, 24)
            p.fillRect(rect, QColor("#39445A"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
