"""Shared adaptive card layout and page chrome without business dependencies."""
from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLayout,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from morv.ui.tokens import LAYOUT
from morv.ui.widgets import InvoiceFooter, Notice, action_row, icon_button, muted, primary_button


def scroll_content(content: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    area.setWidget(content)
    return area


class AdaptiveCards(QScrollArea):
    def __init__(self, cards, *, minimum_width, max_columns=2, column_weights=None, fill_height=False,
                 spacing=None, content_margins=(0, 0, 0, 0)):
        super().__init__()
        self.cards = tuple(cards)
        self.minimum_width = minimum_width
        self.max_columns = max_columns
        self.column_weights = column_weights
        self.fill_height = fill_height
        self.columns = 0
        self._reflowing = False
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.content = QWidget()
        self.grid = QGridLayout(self.content)
        self.grid.setContentsMargins(*content_margins)
        self.grid.setSpacing(LAYOUT["pane_gap"] if spacing is None else spacing)
        if not fill_height:
            self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.grid.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        for card in self.cards:
            card.setMinimumWidth(minimum_width)
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setWidget(self.content)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._reflow)
        self.viewport().installEventFilter(self)
        self.content.installEventFilter(self)
        self._reflow()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.Type.Resize, QEvent.Type.LayoutRequest, QEvent.Type.Show,
                    QEvent.Type.FontChange, QEvent.Type.StyleChange):
            # A deferred pass catches secondary changes caused by scrollbars and style updates.
            self._timer.start(0)
            if self.isVisible() and (
                (watched is self.viewport() and kind in (QEvent.Type.Resize, QEvent.Type.Show))
                or (watched is self.content and kind == QEvent.Type.LayoutRequest)
            ):
                self._reflow()
        return super().eventFilter(watched, event)

    def _reflow(self):
        if self._reflowing:
            return
        self._reflowing = True
        try:
            self._apply_columns()
        finally:
            self._reflowing = False

    def _apply_columns(self):
        gap = self.grid.horizontalSpacing()
        minimum = max((max(self.minimum_width, c.minimumWidth(), c.minimumSizeHint().width())
                       for c in self.cards), default=self.minimum_width)
        margins = self.grid.contentsMargins()
        width = max(0, self.viewport().width() - margins.left() - margins.right())
        if self.column_weights is None:
            columns = max(1, min(self.max_columns, len(self.cards), (width + gap) // (minimum + gap)))
        else:
            # A weighted pair has different natural minima, not two copies of the wider one.
            needed = sum(max(self.minimum_width, c.minimumWidth(), c.minimumSizeHint().width())
                         for c in self.cards) + gap * (len(self.cards) - 1)
            columns = len(self.cards) if width >= needed else 1
        if columns == self.columns:
            return
        for card in self.cards:
            self.grid.removeWidget(card)
        for col in range(self.max_columns):
            weight = self.column_weights[col] if self.column_weights and columns > 1 else 1
            self.grid.setColumnStretch(col, weight if col < columns else 0)
        if self.fill_height:
            for row in range(len(self.cards)):
                self.grid.setRowStretch(row, int(row == (len(self.cards) - 1) // columns))
        for index, card in enumerate(self.cards):
            self.grid.addWidget(card, index // columns, index % columns)
        self.columns = columns
        self.grid.invalidate()
        self.grid.activate()


class InvoiceWorkspace(QWidget):
    """Keep approval outside scroll areas; stack the same content when the width is limited."""

    def __init__(self, primary, summary, footer, *, spacing, content_margins=(0, 0, 0, 0),
                 line_table=None, fill_summary=False, full_width=False):
        super().__init__()
        self.fill_summary = fill_summary
        self.full_width = full_width
        self.primary, self.summary, self.footer = primary, summary, footer
        self.line_table = line_table
        self.summary.setObjectName("invoiceSummaryBody")
        self.columns = 0
        self._reflowing = False
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(*content_margins)
        self.grid.setSpacing(spacing)
        self.grid.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._main_host = QWidget()
        self._main_layout = QVBoxLayout(self._main_host)
        self._main_layout.setContentsMargins(0, 0, 0, 0)
        self._main_layout.setSpacing(spacing)
        self._main_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self._main_layout.addWidget(primary, 1)
        self._summary_host = QWidget()
        self._summary_layout = QVBoxLayout(self._summary_host)
        self._summary_layout.setContentsMargins(0, 0, 0, 0)
        self._summary_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        if fill_summary:
            self._summary_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.primary_area = scroll_content(self._main_host)
        self.summary_area = scroll_content(self._summary_host)
        self.areas = (self.primary_area, self.summary_area)
        self._summary_panel = QFrame(self)
        self._summary_panel.setObjectName("invoiceSummaryPane")
        self._panel_layout = QVBoxLayout(self._summary_panel)
        self._panel_layout.setContentsMargins(0, 0, 0, 0)
        self._panel_layout.setSpacing(LAYOUT["compact_card_spacing"])
        self._panel_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._panel_layout.addWidget(self.summary_area, 1)
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._reflow)
        for widget in (primary, summary, footer, self._main_host, self._summary_host):
            widget.installEventFilter(self)
        self._reflow()

    def _column_minima(self):
        primary = max(self.primary.minimumWidth(), self.primary.minimumSizeHint().width())
        summary = max(self.summary.minimumWidth(), self.summary.minimumSizeHint().width())
        footer = max(self.footer.minimumWidth(), self.footer.minimumSizeHint().width())
        # The summary panel's themed frame consumes space outside both children.
        self._summary_panel.ensurePolished()
        frame = self._summary_panel.contentsMargins()
        return (primary + self.primary_area.verticalScrollBar().sizeHint().width(),
                max(footer, summary + self.summary_area.verticalScrollBar().sizeHint().width())
                + frame.left() + frame.right())

    def minimumSizeHint(self):
        margins = self.grid.contentsMargins()
        return QSize(0, self.footer.minimumSizeHint().height() + margins.top()
                     + margins.bottom() + self.grid.verticalSpacing() + 40)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    def showEvent(self, event):
        super().showEvent(event)
        self._reflow()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._timer.start(0)
            if self.isVisible():
                self._reflow()
        return super().eventFilter(watched, event)

    def _reflow(self):
        if self._reflowing:
            return
        self._reflowing = True
        try:
            self._apply_columns()
        finally:
            self._reflowing = False

    def _apply_columns(self):
        left, right = self._column_minima()
        margins = self.grid.contentsMargins()
        available = self.width() - margins.left() - margins.right()
        if self.line_table is not None:
            # Reserve summary and card chrome before choosing the line table layout.
            overhead = max(0, left - self.line_table.minimumSizeHint().width())
            reserve = 0 if self.full_width else right + self.grid.horizontalSpacing()
            self.line_table.set_discount_budget(max(0, available - reserve - overhead))
            left, right = self._column_minima()
        columns = 2 if not self.full_width and available >= left + right + self.grid.horizontalSpacing() else 1
        if columns != self.columns:
            focus = self.focusWidget()
            restore_focus = focus is not None and self.summary.isAncestorOf(focus)
            self._main_layout.removeWidget(self.summary)
            self._summary_layout.removeWidget(self.summary)
            for widget in (self.primary_area, self._summary_panel, self.footer):
                self.grid.removeWidget(widget)
            self._panel_layout.removeWidget(self.footer)
            self.columns = columns
            if columns == 2:
                self._summary_layout.insertWidget(0, self.summary)
                self.grid.addWidget(self.primary_area, 0, 0)
                self.grid.addWidget(self._summary_panel, 0, 1, Qt.AlignmentFlag.AlignTop)
                self._panel_layout.addWidget(self.footer)
                self._summary_panel.show()
                self.summary_area.show()
            else:
                self._summary_panel.hide()
                self._main_layout.addWidget(self.summary)
                self.grid.addWidget(self.primary_area, 0, 0)
                self.grid.addWidget(self.footer, 1, 0)
            self.footer.show()
            self.summary.show()
            self.grid.setColumnStretch(0, 3 if columns == 2 else 1)
            self.grid.setColumnStretch(1, 1 if columns == 2 else 0)
            self.grid.setRowStretch(0, 1)
            self.grid.setRowStretch(1, 0)
            if restore_focus:
                focus.setFocus()
        self.footer.set_row_width(available if columns == 1 else 0)
        room = self.footer.notice_room() if isinstance(self.footer, InvoiceFooter) else 0
        if room:
            # A message may only push things when there is spare height: otherwise its slot stays open (blank)
            shown = self.footer.notice_shown()
            reserve = True
            if columns == 2:
                frame = self._summary_panel.contentsMargins()
                need = (self._summary_host.sizeHint().height() + self.footer.sizeHint().height()
                        + (0 if shown else room) + self._panel_layout.spacing() + frame.top() + frame.bottom())
                reserve = need > self.height() - margins.top() - margins.bottom()
            self.footer.reserve_notice(reserve)
        if columns == 2:
            # Use only the height needed by the summary, while reserving the footer on short screens.
            height = self.height() - margins.top() - margins.bottom()
            footer_height = self.footer.sizeHint().height()
            frame = self._summary_panel.contentsMargins()
            frame_height = frame.top() + frame.bottom()
            natural = (self._summary_host.sizeHint().height() + footer_height
                       + self._panel_layout.spacing() + frame_height)
            target = max(footer_height + self._panel_layout.spacing() + frame_height,
                         height if self.fill_summary else min(height, natural))
            if self._summary_panel.minimumHeight() != target:
                self._summary_panel.setFixedHeight(target)
        self.grid.setColumnMinimumWidth(0, left if columns == 2 else 0)
        self.grid.setColumnMinimumWidth(1, right if columns == 2 else 0)
        self.grid.activate()


class AdaptiveSplit(QWidget):
    """Two panes with a single-pane fallback and preserved widget state."""

    mode_changed = Signal(bool)

    def __init__(self, primary, detail, *, detail_max=None, detail_first=False):
        super().__init__()
        self.primary, self.detail = primary, detail
        self.detail_max = LAYOUT["preview_max"] if detail_max is None else detail_max
        self.compact = False
        self._detail_open = False
        self._state = None
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(LAYOUT["pane_gap"])
        self.row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        panes = ((detail, 2), (primary, 3)) if detail_first else ((primary, 3), (detail, 2))
        for pane, stretch in panes:
            self.row.addWidget(pane, stretch)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._reflow)
        for pane in (primary, detail):
            pane.installEventFilter(self)
        self._timer.start(0)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._timer.start(0)
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._timer.start(0)

    def show_detail(self):
        self._detail_open = True
        self._reflow()

    def show_primary(self):
        self._detail_open = False
        self._reflow()

    def _reflow(self):
        primary_min = max(LAYOUT["list_min"], self.primary.minimumSizeHint().width())
        detail_min = max(LAYOUT["preview_min"], self.detail.minimumSizeHint().width())
        compact = self.width() < primary_min + detail_min + LAYOUT["pane_gap"]
        state = (compact, self._detail_open if compact else False, primary_min, detail_min)
        if state == self._state:
            return
        self._state = state
        self.compact = compact
        self.primary.setMinimumWidth(0 if compact else primary_min)
        self.detail.setMinimumWidth(0 if compact else detail_min)
        self.detail.setMaximumWidth(16777215 if compact else max(detail_min, self.detail_max))
        self.primary.setVisible(not compact or not self._detail_open)
        self.detail.setVisible(not compact or self._detail_open)
        self.mode_changed.emit(compact)


class AdaptiveTableColumns(QObject):
    """Opt-in measured column allocation for tables with flexible text and compact controls."""

    def __init__(self, table, text_weights, controls, *, multiline_rows=True, compact_columns=None):
        super().__init__(table)
        self.table = table
        self.text_weights = dict(text_weights)
        self.controls = dict(controls)
        self.compact_columns = dict(compact_columns or {})
        header = table.horizontalHeader()
        # Qt's automatic minimum can be wider than an entire check-state cell.
        header.setMinimumSectionSize(1)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setStretchLastSection(False)
        rows = table.verticalHeader()
        rows.setMinimumSectionSize(LAYOUT["adaptive_table_row_min"])
        rows.setDefaultSectionSize(LAYOUT["adaptive_table_row_min"])
        self.multiline_rows = multiline_rows
        table.setWordWrap(multiline_rows)
        if not multiline_rows:
            header.setResizeContentsPrecision(0)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.reflow)
        table.installEventFilter(self)
        table.viewport().installEventFilter(self)
        self.schedule()

    def schedule(self):
        self.timer.start(0)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show,
                            QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.schedule()
        return super().eventFilter(watched, event)

    def _headers(self, compact):
        for col, (label, icon) in self.controls.items():
            item = self.table.horizontalHeaderItem(col)
            text = "" if compact else label
            if item.text() != text or item.icon().isNull() == compact:
                item.setText(text)
                item.setIcon(icon if compact else QIcon())

    def _natural_width(self, col):
        return max(1, self.table.sizeHintForColumn(col),
                   self.table.horizontalHeader().sectionSizeHint(col)) + 1

    def _weighted_widths(self, budget, minima):
        # Honor measured minima before dividing the remaining width by the reference weights.
        if budget <= sum(minima.values()):
            return dict(minima)
        result = {}
        pending = list(minima)
        while pending:
            total_weight = sum(self.text_weights[c] for c in pending)
            constrained = [c for c in pending
                           if budget * self.text_weights[c] < minima[c] * total_weight]
            if not constrained:
                for col in pending[:-1]:
                    result[col] = budget * self.text_weights[col] // total_weight
                result[pending[-1]] = budget - sum(result[c] for c in pending[:-1])
                break
            for col in constrained:
                result[col] = minima[col]
                budget -= minima[col]
                pending.remove(col)
        return result

    def reflow(self):
        if not self.table.isVisible():
            return
        width = self.table.viewport().width()
        if width <= 0:
            return
        header = self.table.horizontalHeader()
        self._headers(False)
        text_need = {c: self._natural_width(c) for c in self.text_weights if not self.table.isColumnHidden(c)}
        controls = {c: max(LAYOUT["adaptive_table_control_target"], self._natural_width(c))
                    for c in self.controls if not self.table.isColumnHidden(c)}
        if sum(text_need.values()) + sum(controls.values()) > width:
            controls = {c: self._natural_width(c) for c in self.controls if not self.table.isColumnHidden(c)}
        if sum(text_need.values()) + sum(controls.values()) > width:
            self._headers(True)
            controls = {c: self._natural_width(c) for c in self.controls if not self.table.isColumnHidden(c)}
        compact = {c: max(1, measure()) if measure else self._natural_width(c)
                   for c, measure in self.compact_columns.items() if not self.table.isColumnHidden(c)}
        budget = width - sum(controls.values()) - sum(compact.values())
        minima = text_need
        if sum(minima.values()) > budget:
            minima = {c: max(1, header.sectionSizeHint(c)) + 1 for c in text_need}
        widths = self._weighted_widths(budget, minima)
        widths.update(controls)
        widths.update(compact)
        for col, size in widths.items():
            if self.table.columnWidth(col) != size:
                self.table.setColumnWidth(col, size)
        if self.multiline_rows:
            self.table.resizeRowsToContents()


class AdaptiveFields(QWidget):
    def __init__(self, fields, *, minimum_width=None, max_columns=2, column_weights=(),
                 vertical_spacing=None, fit_individual_columns=False):
        super().__init__()
        self.fields = tuple(fields)
        self.max_columns = max(1, max_columns)
        self.column_weights = tuple(column_weights)
        self.fit_individual_columns = fit_individual_columns
        self.minimum_width = LAYOUT["form_field_min"] if minimum_width is None else minimum_width
        self.columns = 0
        self._placed_fields = None
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(LAYOUT["pane_gap"])
        if vertical_spacing is not None:
            self.grid.setVerticalSpacing(vertical_spacing)
        self.grid.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        for i, widget in enumerate(self.fields):
            self.grid.addWidget(widget, i, 0)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._reflow)
        self._reflow()

    def _visible_fields(self):
        # A hidden ancestor must not remove its children from the form.
        return tuple(w for w in self.fields if not (
            w.isHidden() and w.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide)))

    def _minimum_for_field(self, widget):
        return max(self.minimum_width, widget.minimumWidth(), widget.minimumSizeHint().width())

    def _field_minimum(self):
        return max((self._minimum_for_field(w) for w in self._visible_fields()), default=0)

    def _columns_that_fit(self, visible):
        gap = self.grid.horizontalSpacing()
        maximum = min(len(visible), self.max_columns)
        if self.fit_individual_columns:
            # A wide search field must not reserve its minimum in every narrower column.
            widths = [self._minimum_for_field(widget) for widget in visible]
            margins = self.grid.contentsMargins()
            available = self.width() - margins.left() - margins.right()
            for columns in range(maximum, 1, -1):
                required = sum(max(widths[col::columns]) for col in range(columns))
                if required + gap * (columns - 1) <= available:
                    return columns
            return 1
        return max(1, min(maximum, (self.width() + gap) // max(1, self._field_minimum() + gap)))

    def minimumSizeHint(self):
        # Permit the parent card to shrink before rearranging the same inputs.
        return QSize(self._field_minimum(), self.grid.minimumSize().height())

    def event(self, event):
        if hasattr(self, "_timer") and event.type() in (
                QEvent.Type.Resize, QEvent.Type.LayoutRequest, QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._timer.start(0)
        return super().event(event)

    def _reflow(self):
        visible = self._visible_fields()
        columns = self._columns_that_fit(visible)
        if columns == self.columns and visible == self._placed_fields:
            return
        for widget in self.fields:
            self.grid.removeWidget(widget)
        for col in range(self.max_columns):
            weight = self.column_weights[col] if col < len(self.column_weights) else 1
            self.grid.setColumnStretch(col, weight if col < columns else 0)
        # Keep hidden inputs owned by the same layout, after the visible inputs.
        order = visible + tuple(w for w in self.fields if w not in visible)
        for i, widget in enumerate(order):
            self.grid.addWidget(widget, i // columns, i % columns)
        self.columns = columns
        self._placed_fields = visible
        self.grid.invalidate()
        self.updateGeometry()


class PackedFields(QWidget):
    """Fields packed into rows by their own measured widths; compact ones (checkboxes) keep natural width."""

    reflowed = Signal()

    def __init__(self, fields, *, minimum_width=150, minimums=None, compact=()):
        super().__init__()
        self.fields = tuple(fields)
        self.minimum_width = minimum_width
        self._minimums = dict(minimums or {})
        self._compact = frozenset(compact)
        self._gap = LAYOUT["form_row_gap"]
        self.placed_rows = ()
        self.rows_layout = QVBoxLayout(self)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(self._gap)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._reflow)
        self._reflow()

    @staticmethod
    def rows_for(fields, width, *, minimum_width=150, minimums=None, compact=()) -> list:
        """The balanced rows these fields take at a width, without building the region."""
        minimums, compact, gap = minimums or {}, frozenset(compact), LAYOUT["form_row_gap"]

        def need(widget):
            natural = max(widget.minimumWidth(), widget.minimumSizeHint().width())
            return natural if widget in compact else max(minimums.get(widget, minimum_width), natural)

        def group_width(start):
            """Width of the run of checkboxes starting here, so a group of options is not split."""
            end = start
            while end < len(fields) and fields[end] in compact:
                end += 1
            return sum(need(w) for w in fields[start:end]) + gap * (end - start - 1)

        def pack(cap):
            rows, row, used, plain = [], [], 0, 0
            for index, widget in enumerate(fields):
                extra = need(widget) + (gap if row else 0)
                is_compact = widget in compact
                starts_group = is_compact and (index == 0 or fields[index - 1] not in compact)
                group_overflows = starts_group and used + gap + group_width(index) > width >= group_width(index)
                if row and (used + extra > width or group_overflows
                            or (cap and not is_compact and plain >= cap)):
                    rows.append(row)
                    row, used, plain, extra = [], 0, 0, need(widget)
                row.append(widget)
                used += extra
                plain += 0 if is_compact else 1
            return rows + ([row] if row else [])

        rows = pack(0)
        if len(rows) > 1:
            # Even rows read better than a full row followed by one stray field.
            balanced = pack(-(-len([w for w in fields if w not in compact]) // len(rows)))
            rows = balanced if len(balanced) <= len(rows) else rows
        return rows

    def _need(self, widget) -> int:
        natural = max(widget.minimumWidth(), widget.minimumSizeHint().width())
        if widget in self._compact:
            return natural
        return max(self._minimums.get(widget, self.minimum_width), natural)

    def minimumSizeHint(self):
        return QSize(max((self._need(w) for w in self.fields), default=0), self.rows_layout.minimumSize().height())

    def event(self, event):
        if hasattr(self, "_timer") and event.type() in (
                QEvent.Type.Resize, QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._timer.start(0)
        return super().event(event)

    def _reflow(self):
        rows = self.rows_for(self.fields, self.width(), minimum_width=self.minimum_width,
                             minimums=self._minimums, compact=self._compact)
        placed = tuple(tuple(row) for row in rows)
        if placed == self.placed_rows:
            return
        while self.rows_layout.count():
            old = self.rows_layout.takeAt(0).layout()
            while old.count():
                old.takeAt(0)
            old.deleteLater()
        for row in rows:
            line = QHBoxLayout()
            line.setSpacing(self._gap)
            for widget in row:
                line.addWidget(widget, 0 if widget in self._compact else self._need(widget))
            if all(widget in self._compact for widget in row):
                line.addStretch(1)
            self.rows_layout.addLayout(line)
        self.placed_rows = placed
        self.rows_layout.invalidate()
        self.updateGeometry()
        self.reflowed.emit()


class FoldedFields(QWidget):
    """A checkbox that reveals optional field regions; hiding never discards what was typed."""

    toggled = Signal(bool)

    def __init__(self, text: str, regions, *, expanded=False):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(LAYOUT["pane_gap"])
        self.toggle = QCheckBox(text)
        self.box = QWidget()
        box_lay = QVBoxLayout(self.box)
        box_lay.setContentsMargins(0, 0, 0, 0)
        box_lay.setSpacing(LAYOUT["pane_gap"])
        for region in regions:
            box_lay.addWidget(region)
        lay.addWidget(self.toggle)
        lay.addWidget(self.box)
        self.toggle.toggled.connect(self._apply)
        self.toggle.setChecked(expanded)
        self._apply(expanded)

    def _apply(self, expanded: bool) -> None:
        self.box.setVisible(expanded)
        self.toggled.emit(expanded)


class FormBody(QWidget):
    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(LAYOUT["pane_gap"])
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        root.addLayout(self.body, 1)
        self.footer = QWidget()
        self.footer.setMinimumHeight(LAYOUT["page_footer_min"])
        actions = QVBoxLayout(self.footer)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(LAYOUT["page_back_gap"])
        self.notice = Notice()
        self.save_btn = primary_button("حفظ", "save")
        self.save_btn.clicked.connect(self.save)
        actions.addWidget(self.notice)
        actions.addLayout(action_row(self.save_btn))
        root.addWidget(self.footer)

    def notify_success(self, title: str, details: str = ""):
        from morv.ui.notifications import notify

        self.notice.show_message("")
        return notify(self, title, details)


class HeaderPlacement:
    def __init__(self, header, root):
        self.header = header
        self._root = root
        self._header_host = None

    def header_fits(self, width: int, height: int) -> bool:
        layout = self.header.layout()
        minimum = layout.minimumSize().expandedTo(self.header.minimumSize())
        if width < minimum.width() or height < minimum.height():
            return False
        needed = layout.totalHeightForWidth(width)
        return max(minimum.height(), needed) <= height

    def set_header_host(self, host=None):
        """Move the same header between the page and an optional shell layout."""
        if host is self._header_host:
            return
        if self._header_host is None:
            self._root.removeWidget(self.header)
        else:
            self._header_host.removeWidget(self.header)
        self._header_host = host
        if host is None:
            self._root.insertWidget(0, self.header)
        else:
            host.addWidget(self.header)
        self.header.show()
        # Apply the new geometry now: a deferred pass would make the page jump by the header's height after opening.
        self._root.activate()


class PageFrame(QWidget):
    header_changed = Signal()

    def __init__(self, back_text, back_icon):
        super().__init__()
        root = self._root = QVBoxLayout(self)
        root.setContentsMargins(LAYOUT["page_margin"], LAYOUT["page_margin_y"],
                                LAYOUT["page_margin"], LAYOUT["page_margin_y"])
        root.setSpacing(LAYOUT["pane_gap"])
        self.header = QWidget()
        self.header.setMinimumHeight(LAYOUT["page_header_min"])
        head = QHBoxLayout(self.header)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(LAYOUT["page_back_gap"])
        self.back = icon_button("", back_icon)
        self.back.setIconSize(QSize(LAYOUT["page_back_icon"], LAYOUT["page_back_icon"]))
        self.back.setMinimumSize(LAYOUT["page_back_min"], LAYOUT["page_back_min"])
        self.back.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.back.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.back.setToolTip(back_text)
        self.back.setAccessibleName(back_text)
        head.addWidget(self.back, 0, Qt.AlignmentFlag.AlignVCenter)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        self.title = QLabel()
        self.title.setObjectName("pageTitle")
        self.title.setWordWrap(True)
        self.description = muted("")
        titles.addWidget(self.title)
        titles.addWidget(self.description)
        head.addLayout(titles, 1)
        root.addWidget(self.header)
        self.header_placement = HeaderPlacement(self.header, root)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        root.addLayout(self.body, 1)
        self.footer = QWidget()
        self.footer.setMinimumHeight(LAYOUT["page_footer_min"])
        self.footer_layout = QHBoxLayout(self.footer)
        self.footer_layout.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.footer)
        self.footer.hide()

    def header_fits(self, width: int, height: int) -> bool:
        return self.header_placement.header_fits(width, height)

    def set_header_host(self, host=None):
        self.header_placement.set_header_host(host)

    def set_header(self, title, description="", *, back=False):
        self.title.setText(title)
        self.description.setText(description)
        self.description.setVisible(bool(description))
        self.back.setVisible(back)
        self.header_changed.emit()
