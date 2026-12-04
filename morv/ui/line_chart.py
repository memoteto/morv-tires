"""Compact area line chart: straight segments, zero baseline, hover guide with a tooltip per point."""
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QToolTip, QWidget

MARGIN_X = 14
MARGIN_TOP = 10
LABEL_BAND = 22
GUIDES = 2          # horizontal guides above the zero baseline


@dataclass(frozen=True)
class ChartPoint:
    label: str
    value: int
    tip: str


class LineChart(QWidget):
    """Points run oldest at the left edge to newest at the right edge, whatever the layout direction."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.points: tuple[ChartPoint, ...] = ()
        self.hover = -1
        self.setMouseTracking(True)

    def set_points(self, points) -> None:
        if self.hover >= 0:
            QToolTip.hideText()
        self.points = tuple(points)
        self.hover = -1
        self.setAccessibleName("؛ ".join(p.tip.replace("\n", " ") for p in self.points))
        self.update()

    def plot_rect(self) -> QRectF:
        return QRectF(MARGIN_X, MARGIN_TOP, max(1, self.width() - 2 * MARGIN_X),
                      max(1, self.height() - MARGIN_TOP - LABEL_BAND))

    def x_at(self, index: int) -> float:
        plot = self.plot_rect()
        if len(self.points) < 2:
            return plot.center().x()
        return plot.left() + plot.width() * index / (len(self.points) - 1)

    def y_at(self, value: int, top: int, bottom: int = 0) -> float:
        plot = self.plot_rect()
        return plot.bottom() - plot.height() * ((value - bottom) / (top - bottom) if top != bottom else 0)

    def index_at(self, x: float) -> int:
        if not self.points:
            return -1
        return min(range(len(self.points)), key=lambda i: abs(self.x_at(i) - x))

    def mouseMoveEvent(self, event) -> None:
        index = self.index_at(event.position().x())
        if index != self.hover:
            self.hover = index
            self.update()
        if index >= 0:
            QToolTip.showText(event.globalPosition().toPoint(), self.points[index].tip, self)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self.hover = -1
        QToolTip.hideText()
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        pal = self.palette()
        line = pal.color(pal.ColorRole.Accent)
        grid = pal.color(pal.ColorRole.Mid)
        muted = pal.color(pal.ColorRole.PlaceholderText)
        surface = pal.color(pal.ColorRole.Base)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        plot = self.plot_rect()
        top = max(0, max((pt.value for pt in self.points), default=0))
        bottom = min(0, min((pt.value for pt in self.points), default=0))
        zero = self.y_at(0, top, bottom)
        p.setPen(QPen(grid, 1, Qt.PenStyle.DotLine))
        for k in range(1, GUIDES + 1):
            y = plot.bottom() - plot.height() * k / (GUIDES + 1)
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        p.setPen(QPen(muted, 1))
        p.drawLine(QPointF(plot.left(), zero), QPointF(plot.right(), zero))
        if not self.points:
            return
        coords = [QPointF(self.x_at(i), self.y_at(pt.value, top, bottom)) for i, pt in enumerate(self.points)]
        fill = QColor(line)
        fill.setAlpha(46)
        area = QPolygonF([QPointF(coords[0].x(), zero), *coords, QPointF(coords[-1].x(), zero)])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawPolygon(area)
        p.setPen(QPen(line, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(QPolygonF(coords))
        if self.hover >= 0:
            guide = QColor(line)
            guide.setAlpha(110)
            p.setPen(QPen(guide, 1))
            p.drawLine(QPointF(coords[self.hover].x(), plot.top()), QPointF(coords[self.hover].x(), plot.bottom()))
        for i, c in enumerate(coords):
            p.setPen(QPen(line, 1.6))
            p.setBrush(line if i == self.hover else surface)
            r = 5 if i == self.hover else 3.2
            p.drawEllipse(c, r, r)
        small = QFont(self.font())
        small.setPixelSize(max(10, int(self.font().pixelSize() * 0.8)) if self.font().pixelSize() > 0 else 11)
        p.setFont(small)
        p.setPen(muted)
        for i, pt in enumerate(self.points):
            box = QRectF(self.x_at(i) - 30, plot.bottom() + 4, 60, LABEL_BAND - 4)
            p.drawText(box, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, pt.label)
