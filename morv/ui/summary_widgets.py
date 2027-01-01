"""Reusable summary cards, details and amount rows for any central UI container."""
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHeaderView, QHBoxLayout, QLabel,
                               QScrollArea, QSizePolicy, QStackedLayout, QTableView, QVBoxLayout, QWidget)

from morv.core.text import RLM
from morv.ui import icons, tokens
from morv.ui.adaptive_layout import AdaptiveFields, AdaptiveTableColumns
from morv.ui.table_model import TupleModel
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import ScrollSettler, muted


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


def is_atomic_value(value: str) -> bool:
    """Keep numbers and short machine-readable references together."""
    clean_value = str(value).strip("\u2066\u2069\u200f")
    return bool(re.fullmatch(r"[-+]?[A-Za-z0-9٠-٩][A-Za-z0-9٠-٩ .,:/+%()_×=\-]*", clean_value))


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
        atomic = is_atomic_value(value)
        amount.setWordWrap(not atomic)
        if atomic:
            amount.setToolTip(clean_value)
        amount.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(caption)
        layout.addWidget(amount)
        grid.addWidget(tile, index // columns, index % columns)
    return wrapper


def details(details: list[tuple[str, str]], *, adaptive=False) -> QWidget:
    card = QFrame()
    card.setObjectName("summaryDetails")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(*([LAYOUT["summary_card_padding"]] * 4))
    layout.setSpacing(LAYOUT["summary_detail_gap"])
    rows = [SummaryDetailRow(key, str(value)) for key, value in details]
    if adaptive:
        layout.addWidget(AdaptiveFields(rows, minimum_width=LAYOUT["summary_field_stack_below"]))
    else:
        for row in rows:
            layout.addWidget(row)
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


def aligned_amount_rows(entries: list[tuple[str, bool]], *, headings=(), wrap_captions=False):
    group = QWidget()
    grid = QGridLayout(group)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(LAYOUT["document_metric_gap"])
    grid.setVerticalSpacing(LAYOUT["document_summary_spacing"])
    if wrap_captions:
        # Reserve the natural amount-column width and give captions the remaining space.
        grid.setColumnStretch(0, 1)
        grid.setVerticalSpacing(LAYOUT["summary_metric_gap"])
    rows = []
    header_labels = [muted(text) for text in headings]
    for col, header in enumerate(header_labels):
        header.setWordWrap(False)
        grid.addWidget(header, 0, col)
    for i, (caption, strong) in enumerate(entries, start=bool(headings)):
        label = QLabel(caption) if strong else muted(caption)
        label.setWordWrap(wrap_captions)
        if wrap_captions:
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute |
                               Qt.AlignmentFlag.AlignVCenter)
            label.setMinimumWidth(0)
        value = QLabel()
        if strong:
            label.setObjectName("cardTitle")
            value.setObjectName("totalValue")
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(label, i, 0)
        grid.addWidget(value, i, 1)
        extra_values = []
        for col in range(2, len(headings)):
            extra = QLabel()
            extra.setAlignment(value.alignment())
            if strong:
                extra.setObjectName("totalValue")
            grid.addWidget(extra, i, col)
            extra_values.append(extra)
        rows.append((label, value, *extra_values))
    return group, rows, header_labels


def _summary_cell_text(value: object, header: str, *, one_line_dates: bool = False) -> str:
    text = str(value)
    if not one_line_dates and header == "التاريخ" and re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", text):
        return text.replace(" ", "\n", 1)
    return text


class SummaryAdaptiveTable(QWidget):
    def __init__(self, table: QTableView, cards: QWidget, row_count: int, *, flow_rows=False):
        super().__init__()
        self.flow_rows = flow_rows
        self.cards = cards
        self.setObjectName("summaryAdaptiveTable")
        self.table = table
        self.stack = QStackedLayout(self)
        self.stack.setContentsMargins(0, 0, 0, 0)
        self.stack.addWidget(table)
        self.cards_scroll = None
        if flow_rows:
            self.stack.addWidget(cards)
        else:
            self.cards_scroll = QScrollArea()
            self.cards_scroll.setObjectName("summaryCardsScroll")
            self.cards_scroll.setWidgetResizable(True)
            self.cards_scroll.setFrameShape(QFrame.Shape.NoFrame)
            self.cards_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.cards_scroll.setWidget(cards)
            self.cards_scroll.setFixedHeight(min(
                LAYOUT["summary_cards_max_height"],
                max(LAYOUT["summary_cards_min_height"], row_count * LAYOUT["summary_cards_row_height"])))
            self.stack.addWidget(self.cards_scroll)
        self._adapt()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._adapt()

    def _adapt(self) -> None:
        use_cards = self.width() < LAYOUT["summary_table_cards_below"]
        target = (self.cards if self.flow_rows else self.cards_scroll) if use_cards else self.table
        if self.stack.currentWidget() is not target:
            self.stack.setCurrentWidget(target)
        if self.flow_rows and use_cards:
            height = max(self.cards.sizeHint().height(),
                         self.cards.layout().totalHeightForWidth(self.width()))
        else:
            height = target.height()
        if self.minimumHeight() != height or self.maximumHeight() != height:
            self.setFixedHeight(height)


def fit_table_rows(table):
    """Size a bounded table for its entire contents when its parent owns vertical scrolling."""
    table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    header = table.horizontalHeader()
    height = header.sizeHint().height() + table.verticalHeader().length()
    bar = table.horizontalScrollBar()
    if bar.maximum() > 0 or header.length() > table.viewport().width():
        height += bar.sizeHint().height()
    height += 2 * table.frameWidth() + 2
    if table.minimumHeight() != height or table.maximumHeight() != height:
        table.setFixedHeight(height)
    if not getattr(table, "_flow_rows_connected", False):
        table._flow_rows_connected = True
        bar.rangeChanged.connect(lambda *_: fit_table_rows(table))


def add_table(layout, headers: list[str], rows: list[tuple], *,
              column_alignments=None, one_line_dates: bool = False,
              keep_table: bool = False, multiline_rows: bool = False,
              flow_rows: bool = False, records_factory=records) -> QTableView:
    """Add a read-only summary table or responsive cards and return the table."""
    table = QTableView()
    table.setObjectName("summaryTable")
    model = TupleModel(
        [(header, lambda row, pos=index, name=header:
          _summary_cell_text(row[pos], name, one_line_dates=one_line_dates))
         for index, header in enumerate(headers)],
        column_alignments=column_alignments)
    table._summary_model = model
    table.setModel(model)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.verticalHeader().hide()
    timestamp_columns = [i for i, name in enumerate(headers)
                         if name == "التاريخ" and any(
                             re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", str(row[i]))
                             for row in rows)]
    row_height = (LAYOUT["summary_table_datetime_row_height"]
                  if timestamp_columns and not one_line_dates else LAYOUT["summary_table_row_height"])
    if multiline_rows:
        row_height = max(row_height, 2 * LAYOUT["summary_table_row_height"])
    table.verticalHeader().setDefaultSectionSize(row_height)
    table.setWordWrap(multiline_rows or not one_line_dates)
    if multiline_rows:
        table.verticalHeader().setMinimumSectionSize(row_height)
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header = table.horizontalHeader()
    header.setMinimumSectionSize(LAYOUT["summary_table_min_column"])
    if len(headers) <= 3:
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for index in timestamp_columns:
            header.setSectionResizeMode(index, QHeaderView.ResizeMode.ResizeToContents)
    else:
        header.setMaximumSectionSize(LAYOUT["summary_table_max_column"])
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    ScrollSettler(table)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    table.setTextElideMode(Qt.TextElideMode.ElideNone)
    table.setFixedHeight(40 + row_height *
                         min(len(rows), LAYOUT["summary_table_visible_rows"]) +
                         (18 if len(headers) > 3 else 0))
    if flow_rows:
        model.reset_rows(rows)
        fit_table_rows(table)
    if len(headers) > 3 and not keep_table:
        cards = records_factory(headers, rows)
        adaptive = SummaryAdaptiveTable(table, cards, len(rows), flow_rows=flow_rows)
        layout.addWidget(adaptive)
    else:
        layout.addWidget(table)
    # Avoid measuring populated cells while the table is still being configured.
    if not flow_rows:
        model.reset_rows(rows)
    return table


def read_only_table(model, layout, weights, *, multiline_rows=False):
    """Own the shared table styling for bounded document drafts, histories and summaries."""
    view = QTableView()
    view.setObjectName("summaryTable")
    view.setModel(model)
    ScrollSettler(view)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    view.setAlternatingRowColors(True)
    view.setShowGrid(False)
    view.verticalHeader().hide()
    view.setMinimumHeight(LAYOUT["document_table_min"])
    layout.addWidget(view, 1)
    view.columns = AdaptiveTableColumns(view, weights, {}, multiline_rows=multiline_rows)
    return view
