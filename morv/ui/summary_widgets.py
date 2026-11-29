"""Reusable summary cards, details and amount rows for any central UI container."""
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from morv.core.text import RLM
from morv.ui import icons, tokens
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import muted


class SummaryDetailRow(QWidget):
    def __init__(self, key: str, value: str):
        super().__init__()
        self.setObjectName("summaryDetailRow")
        self.key_label = muted(key)
        self.key_label.setWordWrap(False)
        self.value_label = QLabel(RLM + (value or "—"))
        self.value_label.setWordWrap(True)
        self.value_label.setMinimumWidth(0)
        self.value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.value_label.setToolTip(value or "—")
        self.row = QGridLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(LAYOUT["summary_gap"])
        self.row.setColumnStretch(1, 1)
        self.row.addWidget(self.key_label, 0, 0)
        self.row.addWidget(self.value_label, 0, 1)
        self._stacked = False
        self._adapt()

    def set_value(self, value: str) -> None:
        self.value_label.setText(value or "—")
        self.value_label.setToolTip(value or "—")
        self._adapt()
        self.updateGeometry()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._adapt()

    def _adapt(self) -> None:
        width = self.width()
        required = self.key_label.fontMetrics().horizontalAdvance(self.key_label.text()) + LAYOUT["summary_gap"]
        key_width = min(LAYOUT["field_label_max"],
                        max(LAYOUT["summary_field_label_min"], required))
        value_width = max(0, width - key_width - LAYOUT["summary_gap"])
        text_width = self.value_label.fontMetrics().horizontalAdvance(self.value_label.text())
        stacked = (width < LAYOUT["summary_field_stack_below"]
                   or required > LAYOUT["field_label_max"]
                   or value_width < LAYOUT["summary_field_value_min"]
                   or text_width > value_width * 2)
        if stacked != self._stacked:
            self.row.removeWidget(self.key_label)
            self.row.removeWidget(self.value_label)
            self.key_label.setWordWrap(stacked)
            if stacked:
                self.row.addWidget(self.key_label, 0, 0, 1, 2)
                self.row.addWidget(self.value_label, 1, 0, 1, 2)
            else:
                self.row.addWidget(self.key_label, 0, 0)
                self.row.addWidget(self.value_label, 0, 1)
            self._stacked = stacked
        self.row.setSpacing(LAYOUT["summary_metric_gap"] if stacked else LAYOUT["summary_gap"])
        self.row.setColumnMinimumWidth(0, 0 if stacked else key_width)
        self.key_label.setMinimumWidth(0 if stacked else key_width)
        self.key_label.setMaximumWidth(16777215 if stacked else key_width)


def section(title: str, icon_name: str | None = None) -> QWidget:
    section = QFrame()
    section.setObjectName("summarySection")
    row = QHBoxLayout(section)
    row.setContentsMargins(4, 10, 4, 8)
    row.setSpacing(LAYOUT["summary_gap"])
    if icon_name:
        image = QLabel()
        image.setPixmap(icons.icon(icon_name, tokens.ICON_MUTED, 18).pixmap(18, 18))
        row.addWidget(image)
    label = QLabel(title)
    label.setObjectName("summarySectionTitle")
    row.addWidget(label, 1)
    return section


def metrics(metrics: list[tuple[str, str]]) -> QWidget:
    wrapper = QWidget()
    grid = QGridLayout(wrapper)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(LAYOUT["summary_gap"])
    columns = len(metrics) if len(metrics) <= 3 else 2
    for index, (label, value) in enumerate(metrics):
        tile = QFrame()
        tile.setObjectName("summaryMetric")
        layout = QVBoxLayout(tile)
        layout.setContentsMargins(*([LAYOUT["summary_card_padding"]] * 4))
        layout.setSpacing(LAYOUT["summary_metric_gap"])
        caption = QLabel(label)
        caption.setObjectName("muted")
        caption.setWordWrap(True)
        caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter)
        amount = QLabel(str(value))
        amount.setObjectName("summaryMetricValue")
        amount.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter)
        clean_value = str(value).strip("\u2066\u2069\u200f")
        atomic = bool(re.fullmatch(r"[-+]?[A-Za-z0-9٠-٩][A-Za-z0-9٠-٩ .,:/+%()_×=\-]*", clean_value))
        amount.setWordWrap(not atomic)
        if atomic:
            amount.setToolTip(clean_value)
        amount.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(caption)
        layout.addWidget(amount)
        grid.addWidget(tile, index // columns, index % columns)
    return wrapper


def details(details: list[tuple[str, str]]) -> QWidget:
    card = QFrame()
    card.setObjectName("summaryDetails")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(*([LAYOUT["summary_card_padding"]] * 4))
    layout.setSpacing(LAYOUT["summary_detail_gap"])
    for key, value in details:
        layout.addWidget(SummaryDetailRow(key, str(value)))
    return card


def records(headers: list[str], rows: list[tuple]) -> QWidget:
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(LAYOUT["summary_gap"])
    for row in rows:
        if len(row) != len(headers):
            raise ValueError("Summary record fields do not match column headers")
        card = QFrame()
        card.setObjectName("summaryRecord")
        body = QVBoxLayout(card)
        body.setContentsMargins(*([LAYOUT["summary_card_padding"]] * 4))
        body.setSpacing(LAYOUT["summary_gap"])
        title = QLabel(str(row[0]))
        title.setObjectName("summaryRecordTitle")
        title.setWordWrap(True)
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        title.setToolTip(str(row[0]))
        body.addWidget(title)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(LAYOUT["summary_gap"])
        for col in range(LAYOUT["summary_record_columns"]):
            grid.setColumnStretch(col, 1)
        index = 0
        for header, value in zip(headers[1:], row[1:], strict=True):
            if value is None or value == "":
                continue
            cell = QWidget()
            cell.setMinimumWidth(0)
            cell.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            column = QVBoxLayout(cell)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(LAYOUT["summary_record_cell_gap"])
            caption = muted(header)
            caption.setObjectName("summaryRecordLabel")
            caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
            data = QLabel(str(value))
            data.setObjectName("summaryRecordValue")
            data.setAlignment(Qt.AlignmentFlag.AlignCenter)
            data.setWordWrap(True)
            data.setToolTip(str(value))
            data.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            column.addWidget(caption)
            column.addWidget(data)
            grid.addWidget(cell, index // LAYOUT["summary_record_columns"],
                           index % LAYOUT["summary_record_columns"])
            index += 1
        body.addLayout(grid)
        layout.addWidget(card)
    return wrapper


def note(message: str, icon_name: str = "alert") -> QWidget:
    note = QFrame()
    note.setObjectName("summaryNote")
    row = QHBoxLayout(note)
    row.setContentsMargins(*([LAYOUT["summary_card_padding"]] * 4))
    row.setSpacing(LAYOUT["summary_gap"])
    image = QLabel()
    image.setPixmap(icons.icon(icon_name, tokens.ICON_MUTED, 18).pixmap(18, 18))
    text = muted(message)
    row.addWidget(image, 0, Qt.AlignmentFlag.AlignTop)
    row.addWidget(text, 1)
    return note


def amount_row(layout, caption, *, strong=False):
    widget = QWidget()
    row = QHBoxLayout(widget)
    row.setContentsMargins(0, 0, 0, 0)
    label = QLabel(caption) if strong else muted(caption)
    value = QLabel()
    if strong:
        label.setObjectName("cardTitle")
        value.setObjectName("totalValue")
    row.addWidget(label)
    row.addStretch(1)
    row.addWidget(value)
    layout.addWidget(widget)
    return value
