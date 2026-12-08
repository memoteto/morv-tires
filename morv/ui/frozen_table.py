"""Shared model/view table with fixed leading columns and a horizontally aligned summary."""
from PySide6.QtCore import QEvent, QItemSelectionModel, Qt, QTimer
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QLabel, QTableView, QVBoxLayout, QWidget


class FrozenDocumentTable(QWidget):
    def __init__(self, model, summary_model, widths, parent=None, *, summary_caption='',
                 hidden_prefix_columns=(), fit_all_suppliers=False):
        super().__init__(parent)
        self.model, self.prefix = model, len(widths)
        self.widths = tuple(widths)
        self.hidden_prefix_columns = frozenset(hidden_prefix_columns)
        self.fit_all_suppliers = fit_all_suppliers
        self.supplier_minimum = 180
        self.fixed = self._view(model)
        self.view = self._view(model)
        self.summary = self._view(summary_model)
        self.summary.horizontalHeader().hide()
        self.summary.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.summary.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.summary.setFixedHeight(self.fontMetrics().lineSpacing()*2+16)
        self.summary.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.summary.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.summary.verticalHeader().setDefaultSectionSize(self.summary.height())
        self.fixed.setSelectionModel(self.view.selectionModel())
        self.fixed.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.fixed.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.caption = QLabel(summary_caption)
        self.caption.setWordWrap(True)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._bottom_gap, self._side_gap = QWidget(), QWidget()
        fixed_box = QWidget()
        layout = QVBoxLayout(fixed_box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.fixed, 1)
        layout.addWidget(self._bottom_gap)
        summary_box = QWidget()
        layout = QHBoxLayout(summary_box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.summary, 1)
        layout.addWidget(self._side_gap)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        body, footer = QHBoxLayout(), QHBoxLayout()
        body.setSpacing(0)
        footer.setSpacing(0)
        body.addWidget(fixed_box)
        body.addWidget(self.view, 1)
        footer.addWidget(self.caption)
        footer.addWidget(summary_box, 1)
        layout.addLayout(body, 1)
        layout.addLayout(footer)
        self._fixed_box = fixed_box
        self._summary_box = summary_box
        self._fit_timer = QTimer(self, singleShot=True, interval=0)
        self._fit_timer.timeout.connect(self._fit)
        for view in (self.fixed, self.view):
            view.installEventFilter(self)
            view.viewport().installEventFilter(self)
        self.view.horizontalScrollBar().valueChanged.connect(self.summary.horizontalScrollBar().setValue)
        self.view.verticalScrollBar().valueChanged.connect(self.fixed.verticalScrollBar().setValue)
        self.fixed.verticalScrollBar().valueChanged.connect(self.view.verticalScrollBar().setValue)
        for bar in (self.view.horizontalScrollBar(), self.view.verticalScrollBar()):
            bar.rangeChanged.connect(self._schedule)
        model.modelReset.connect(self._columns)
        summary_model.modelReset.connect(self._columns)
        self._columns()

    def _view(self, model):
        view = QTableView(self)
        view.setModel(model)
        view.verticalHeader().hide()
        view.horizontalHeader().setMinimumSectionSize(20)
        view.horizontalHeader().setFixedHeight(self.fontMetrics().lineSpacing()*2+14)
        view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        view.setWordWrap(True)
        view.setMinimumWidth(0)
        return view

    def _columns(self):
        for col in range(self.model.columnCount()):
            self.fixed.setColumnHidden(col, col >= self.prefix or col in self.hidden_prefix_columns)
            for view in (self.view, self.summary):
                view.setColumnHidden(col, col < self.prefix)
        for col, width in enumerate(self.widths):
            self.fixed.setColumnWidth(col, width)
        width = sum(w for col,w in enumerate(self.widths) if col not in self.hidden_prefix_columns) + self.fixed.frameWidth()*2
        self._fixed_box.setFixedWidth(width)
        self.caption.setFixedWidth(width)
        self.set_row_height(self.fontMetrics().lineSpacing()*3+18)
        self._schedule()

    def set_row_height(self, height):
        for view in (self.fixed, self.view):
            view.verticalHeader().setDefaultSectionSize(height)

    def set_summary_visible(self, visible):
        self.caption.setVisible(visible)
        self._summary_box.setVisible(visible)

    def _schedule(self, *_args):
        if not self._fit_timer.isActive():
            self._fit_timer.start()

    def _fit(self):
        count = self.model.columnCount() - self.prefix
        if count:
            visible_count = count if self.fit_all_suppliers else min(3, count)
            width = max(self.supplier_minimum, self.view.viewport().width() // visible_count)
            for col in range(self.prefix, self.model.columnCount()):
                for view in (self.view, self.summary):
                    if view.columnWidth(col) != width:
                        view.setColumnWidth(col, width)
        hbar, vbar = self.view.horizontalScrollBar(), self.view.verticalScrollBar()
        self._bottom_gap.setFixedHeight(hbar.height() if hbar.isVisible() else 0)
        self._side_gap.setFixedWidth(vbar.width() if vbar.isVisible() else 0)
        self.summary.horizontalScrollBar().setValue(hbar.value())
        # Commit the gap geometry before the next scroll event can observe stale layout.
        self.layout().activate()
        self._fixed_box.layout().activate()
        self._summary_box.layout().activate()

    def _leave_table(self, watched, backwards):
        candidate = watched.previousInFocusChain() if backwards else watched.nextInFocusChain()
        while candidate is not watched:
            if (not self.isAncestorOf(candidate) and candidate.isVisible() and candidate.isEnabled()
                    and candidate.focusPolicy() & Qt.FocusPolicy.TabFocus):
                reason = Qt.FocusReason.BacktabFocusReason if backwards else Qt.FocusReason.TabFocusReason
                candidate.setFocus(reason)
                return True
            candidate = candidate.previousInFocusChain() if backwards else candidate.nextInFocusChain()
        return False

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self._schedule()
        if event.type() == QEvent.Type.KeyPress and watched in (self.fixed, self.view):
            index = watched.currentIndex()
            row, col = index.row(), index.column()
            key = event.key()
            columns = [c for c in range(self.model.columnCount()) if c not in self.hidden_prefix_columns]
            count = len(columns)
            if col not in columns:
                return super().eventFilter(watched, event)
            position = columns.index(col)
            backwards = key == Qt.Key.Key_Backtab or bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                pos = row*count+position+(-1 if backwards else 1)
                if not 0 <= pos < self.model.rowCount()*count:
                    return self._leave_table(watched, backwards)
                row, position = divmod(pos, count)
                col = columns[position]
            elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                step = 1 if key == Qt.Key.Key_Right else -1
                if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
                    step = -step
                col = columns[max(0, min(count-1, position+step))]
            else:
                return super().eventFilter(watched, event)
            if index.isValid():
                target = self.fixed if col < self.prefix else self.view
                next_index = self.model.index(row, col)
                target.selectionModel().setCurrentIndex(next_index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
                target.setFocus()
                target.scrollTo(next_index)
                return True
        return super().eventFilter(watched, event)
