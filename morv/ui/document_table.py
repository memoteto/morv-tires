"""Shared table-document layout: business rules stay in each document model."""
from datetime import date

from PySide6.QtCore import QEvent, QItemSelectionModel, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPainter, QPalette, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QGridLayout, QHeaderView, QHBoxLayout, QLabel, QSpinBox,
                               QStyledItemDelegate, QTableView, QVBoxLayout, QWidget, QSizePolicy,
                               QAbstractScrollArea, QDialog, QLayout, QScrollArea, QFrame, QCheckBox,
                               QStyle, QStyleOptionButton, QStyleOptionViewItem, QComboBox, QLineEdit)

from morv.core.money import fmt
from morv.core.text import ltr, norm_ar
from morv.ui.workers import run_async
from morv.ui.adaptive_layout import AdaptiveFields, AdaptiveTableColumns
from morv.ui import icons, theme, tokens
from morv.ui.modal import Modal
from morv.ui.table_model import TupleModel
from morv.ui.summary_widgets import amount_row, is_atomic_value, read_only_table
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import DateEdit, ScrollSettler, action_row, card, field, icon_button, muted


class DocumentEditor(QStyledItemDelegate):
    """Commit an open editor before approval, including the keyboard shortcut."""

    def __init__(self, parent, *, consume_return=False, highlight_editable=False):
        super().__init__(parent)
        self.active_editor = None
        self.consume_return = consume_return
        self.highlight_editable = highlight_editable

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if self.highlight_editable and index.flags() & Qt.ItemFlag.ItemIsEditable:
            option.backgroundBrush = QBrush(QColor(theme.current_colors()["primary_soft"]))
            option.font.setBold(True)

    def check_indicator_rect(self, index, rect=None):
        view = self.parent()
        option = QStyleOptionViewItem()
        option.initFrom(view)
        option.widget = view
        option.rect = view.visualRect(index) if rect is None else rect
        self.initStyleOption(option, index)
        return view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, view)

    def eventFilter(self, watched, event):
        if (self.consume_return and watched is self.active_editor and event.type()==QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
            self.finish()
            event.accept()
            return True
        return super().eventFilter(watched,event)

    @staticmethod
    def quantity_editor(parent, maximum):
        editor = QSpinBox(parent)
        editor.setRange(0, maximum)
        editor.setKeyboardTracking(False)
        return editor

    def destroyEditor(self, editor, index):
        if self.active_editor is editor:
            self.active_editor = None
        super().destroyEditor(editor, index)

    def finish(self):
        editor = self.active_editor
        if editor is not None:
            self.commitData.emit(editor)
            if self.active_editor is editor:
                self.closeEditor.emit(editor, QStyledItemDelegate.EndEditHint.NoHint)


class CheckAllHeader(QHeaderView):
    """Keep the shared checkbox in its logical header section, including RTL and scrolling."""

    def __init__(self, view, select_all):
        super().__init__(Qt.Orientation.Horizontal, view)
        self._select_all = select_all
        self._view = view
        self._rows = view.model()
        self.checkbox = QCheckBox(self.viewport())
        self.checkbox.setAccessibleName("تحديد كل الأصناف")
        self.checkbox.setToolTip("تحديد الكل أو إلغاء التحديد")
        self.checkbox.clicked.connect(self._clicked)
        self.sectionResized.connect(self._place)
        self.sectionMoved.connect(self._place)
        self.geometriesChanged.connect(self._place)
        view.horizontalScrollBar().valueChanged.connect(self._place)
        for signal in (self._rows.dataChanged, self._rows.rowsInserted,
                       self._rows.rowsRemoved, self._rows.modelReset):
            signal.connect(self.sync)
        self.sync()

    def indicator_rect(self):
        option = QStyleOptionButton()
        option.initFrom(self.checkbox)
        option.rect = self.checkbox.rect()
        return self.checkbox.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self.checkbox)

    def _row_indicator(self, rect=None):
        index = self._rows.index(0, 0)
        delegate = self._view.itemDelegate()
        if index.isValid() and isinstance(delegate, DocumentEditor):
            return delegate.check_indicator_rect(index, rect)
        return QRect()

    def preferred_width(self):
        size = self.checkbox.sizeHint()
        probe = QRect(0, 0, max(self.sectionSize(0), size.width() + LAYOUT["document_margin_x"]),
                      LAYOUT["adaptive_table_row_min"])
        indicator = self._row_indicator(probe)
        if not indicator.isValid():
            return size.width() + LAYOUT["document_margin_x"]
        inset = (probe.right() - indicator.right() if self.layoutDirection() == Qt.LayoutDirection.RightToLeft
                 else indicator.left() - probe.left())
        return max(size.width(), indicator.width() + 2 * max(0, inset) + 1)

    def _place(self, *_args):
        if not self.count():
            return
        size = self.checkbox.sizeHint()
        self.checkbox.resize(size)
        indicator = self._row_indicator()
        center = self.sectionViewportPosition(0) + self.sectionSize(0) // 2
        if indicator.isValid():
            global_point = self._view.viewport().mapToGlobal(indicator.center())
            center = self.viewport().mapFromGlobal(global_point).x()
        x = center - self.indicator_rect().center().x()
        y = (self.viewport().height() - size.height()) // 2
        self.checkbox.move(x, y)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def sync(self, *_args):
        total = self._rows.rowCount()
        selected = len(self._rows.checked_ids)
        state = (Qt.CheckState.Unchecked if not selected else
                 Qt.CheckState.Checked if selected == total else Qt.CheckState.PartiallyChecked)
        self.checkbox.setCheckState(state)
        self.checkbox.setEnabled(bool(total))
        self._place()

    def _clicked(self):
        self._select_all(len(self._rows.checked_ids) != self._rows.rowCount())
        self.sync()


class DocumentTableView(QTableView):
    def __init__(self, empty_text=""):
        super().__init__()
        self.empty_text = empty_text

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.empty_text and self.model() is not None and not self.model().rowCount():
            painter = QPainter(self.viewport())
            painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
            painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, self.empty_text)
            painter.end()


class AccountFiltersMixin:
    """Same search and date controls for party and contract registers."""

    def init_account_filters(self, *, allow_future=False):
        self.search = QLineEdit()
        self.search.setPlaceholderText("بحث عن مستند…")
        self.search.setToolTip("رقم المستند أو مرجعه أو ملاحظاته")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("fa6-magnifying-glass", tokens.ICON_MUTED, 16),
                              QLineEdit.ActionPosition.LeadingPosition)
        self.period_filter = QComboBox()
        for key, label in (("all", "جميع التواريخ"), ("today", "اليوم"), ("month", "هذا الشهر"),
                           ("previous", "الشهر السابق"), ("custom", "فترة مخصصة")):
            self.period_filter.addItem(label, key)
        self.date_from, self.date_to = (DateEdit(allow_future=allow_future),
                                        DateEdit(allow_future=allow_future))
        self.date_from.setText(date.today().replace(day=1).isoformat())
        self.date_to.setText(date.today().isoformat())
        self.dates = self.fields([("من تاريخ", self.date_from), ("إلى تاريخ", self.date_to)])
        self.dates.hide()

    def _period(self):
        period = self.period_filter.currentData()
        today = date.today()
        if period == "today":
            return today.isoformat(), today.isoformat()
        if period == "month":
            return today.replace(day=1).isoformat(), today.isoformat()
        if period == "previous":
            from datetime import timedelta

            last = today.replace(day=1) - timedelta(days=1)
            return last.replace(day=1).isoformat(), last.isoformat()
        if period == "custom":
            return self.date_from.text(), self.date_to.text()
        return "", ""


class DocumentTableDialog(Modal):
    """Fixed controls, summary and footer; only the document table scrolls."""

    def __init__(self, title, parent=None):
        super().__init__(title, parent, size="table")
        x, y = LAYOUT["document_margin_x"], LAYOUT["document_margin_y"]
        self.body.setContentsMargins(x, y, x, y)
        self.body.setSpacing(LAYOUT["document_spacing"])

    @staticmethod
    def fields(entries):
        return AdaptiveFields([field(caption, widget) for caption, widget in entries])

    @staticmethod
    def document_card():
        box, layout = card(compact=True)
        x, y = LAYOUT["document_card_padding_x"], LAYOUT["document_card_padding_y"]
        layout.setContentsMargins(x, y, x, y)
        layout.setSpacing(LAYOUT["document_summary_spacing"])
        return box, layout

    def add_document_metrics(self, entries, *, columns=3, adaptive=False):
        grid = QGridLayout()
        grid.setSpacing(LAYOUT["document_spacing"])
        labels = {}
        cards = []
        # Prefer one line; wrap captions rather than clipping financial values.
        alignment = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter
        for i, (caption, value) in enumerate(entries):
            box, layout = self.document_card()
            row = QHBoxLayout()
            row.setSpacing(LAYOUT["document_metric_gap"])
            title = muted(caption)
            title.setAlignment(alignment)
            label = QLabel(value)
            label.setObjectName("cardTitle")
            label.setAlignment(alignment)
            label.setWordWrap(not is_atomic_value(value))
            label.setToolTip(value)
            row.addWidget(title)
            row.addWidget(label, 1)
            layout.addLayout(row)
            cards.append(box)
            if not adaptive:
                grid.addWidget(box, i // columns, i % columns)
                grid.setColumnStretch(i % columns, 1)
            labels[caption] = label
        if adaptive:
            self.body.addWidget(AdaptiveFields(cards, minimum_width=0, max_columns=columns,
                                               vertical_spacing=LAYOUT["document_spacing"]))
        else:
            self.body.addLayout(grid)
        return labels

    def add_quantity_toolbar(self, title, hint):
        toolbar = QHBoxLayout()
        heading = QLabel(title)
        heading.setObjectName("cardTitle")
        heading.setToolTip(hint)
        toolbar.addWidget(heading)
        toolbar.addStretch(1)
        self.all_btn = icon_button("إرجاع الكل", "check")
        self.clear_btn = icon_button("تصفير", "close")
        self.all_btn.clicked.connect(lambda: self._bulk_quantities(True))
        self.clear_btn.clicked.connect(lambda: self._bulk_quantities(False))
        toolbar.addWidget(self.all_btn)
        toolbar.addWidget(self.clear_btn)
        self.body.addLayout(toolbar)

    def _bulk_quantities(self, all_available):
        self.editor.finish()
        if all_available:
            self.model.select_all()
        else:
            self.model.clear_quantities()
        self.refresh_quantity_actions()

    def refresh_quantity_actions(self):
        self.all_btn.setEnabled(any(r.available > 0 for r in self.model.rows))
        self.clear_btn.setEnabled(any(self.model.quantities))

    def add_document_table(self, model, delegate, *, stretch_column, select_all=None,
                           column_weights=None, compact_columns=(), empty_text="", multiline_rows=False):
        view = DocumentTableView(empty_text) if empty_text else QTableView()
        view.setModel(model)
        if select_all is not None:
            view.setObjectName("checkedList")
            view.setHorizontalHeader(CheckAllHeader(view, select_all))
        ScrollSettler(view)
        self.editor = delegate(view)
        view.setItemDelegate(self.editor)
        view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        view.setEditTriggers(QAbstractItemView.EditTrigger.CurrentChanged |
                             QAbstractItemView.EditTrigger.SelectedClicked |
                             QAbstractItemView.EditTrigger.EditKeyPressed |
                             QAbstractItemView.EditTrigger.AnyKeyPressed)
        view.setAlternatingRowColors(True)
        view.verticalHeader().hide()
        view.verticalHeader().setDefaultSectionSize(LAYOUT["adaptive_table_row_min"])
        view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        view.horizontalHeader().setSectionResizeMode(stretch_column, QHeaderView.ResizeMode.Stretch)
        if column_weights is not None:
            compact = dict(compact_columns)
            if select_all is not None:
                compact[0] = view.horizontalHeader().preferred_width
            view.columns = AdaptiveTableColumns(view, column_weights, {}, multiline_rows=multiline_rows,
                                                compact_columns=compact)
            for signal in (model.rowsInserted, model.rowsRemoved, model.modelReset):
                signal.connect(view.columns.schedule)
        elif select_all is not None:
            header = view.horizontalHeader()
            header.setMinimumSectionSize(1)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
            header.resizeSection(0, header.preferred_width())
        view.setMinimumHeight(LAYOUT["document_table_min"])
        self.body.addWidget(view, 1)
        return view

    @staticmethod
    def read_only_table(model, layout, weights, *, multiline_rows=False):
        return read_only_table(model, layout, weights, multiline_rows=multiline_rows)

    @staticmethod
    def amount_row(layout, caption, *, strong=False):
        return amount_row(layout, caption, strong=strong)


class PagedDocumentTableDialog(DocumentTableDialog):
    """Shared selection and paging controls for read-only document lists."""

    PAGE_SIZE = 100

    def add_page_footer(self, action, *, extra_actions=(), compact=False, close_primary=True,
                        grow_only=False):
        self._compact_history = compact
        self._grow_history = grow_only
        if compact:
            self._history_fit_timer = QTimer(self)
            self._history_fit_timer.setSingleShot(True)
            self._history_fit_timer.timeout.connect(self._fit_history_content)
        self.previous = icon_button("السابق", "fa6-chevron-right")
        self.next = icon_button("التالي", "fa6-chevron-left")
        self.previous.clicked.connect(lambda: self.move_page(-self.PAGE_SIZE))
        self.next.clicked.connect(lambda: self.move_page(self.PAGE_SIZE))
        for button in (action, *extra_actions, self.previous, self.next):
            self.add_footer_widget(button)
        close = self.add_close_footer(primary=close_primary)
        self.view.selectionModel().selectionChanged.connect(self.update_selection)
        return close

    def selected(self):
        rows = self.view.selectionModel().selectedRows()
        return self.model.rows[rows[0].row()] if len(rows) == 1 else None

    def set_page_records(self, records, empty_text):
        self.model.reset_rows(records)
        self.count.setText(f"النتائج {self.offset + 1} — {self.offset + len(records)}" if records else empty_text)
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(len(records) == self.PAGE_SIZE)
        self.update_selection()
        self.view.columns.schedule()
        if getattr(self, "_compact_history", False):
            multiple = self.offset > 0 or self.next.isEnabled()
            self.previous.setVisible(multiple)
            self.next.setVisible(multiple)
            if self.isVisible():
                self._history_fit_timer.start(0)

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "_compact_history", False):
            self._history_fit_timer.start(0)

    def _history_table(self):
        return self.view

    def _fit_history_content(self):
        if not self.isVisible():
            return
        self.body.activate()
        if self._grow_history:
            # Measure after column reflow; keep the initial or previously reached height.
            active = self._history_table()
            active.columns.reflow()
            self.body.activate()
            missing = max(0, active.verticalHeader().length() - active.viewport().height())
            screen = self.screen()
            limit = max(1, screen.availableGeometry().height() - LAYOUT["modal_screen_margin_y"])
            wanted = max(self._preferred_height, min(self.height() + missing, limit))
            self.set_table_content_size(self._preferred_width, wanted)
            return
        margins = self.body.contentsMargins()
        heights = []
        for i in range(self.body.count()):
            item = self.body.itemAt(i)
            widget = item.widget()
            if isinstance(widget, QTableView) and widget.isVisibleTo(self):
                header = widget.horizontalHeader()
                heights.append(max(LAYOUT["document_table_min"], header.sizeHint().height()
                                   + widget.verticalHeader().length() + 2 * widget.frameWidth()))
            elif widget is not None and widget.isVisibleTo(self):
                hint = widget.sizeHint().height()
                heights.append(max(hint, widget.heightForWidth(widget.width()))
                               if widget.hasHeightForWidth() else hint)
            elif item.layout() is not None:
                heights.append(item.layout().sizeHint().height())
        chrome = self.height() - self.body.parentWidget().height()
        height = chrome + margins.top() + margins.bottom() + sum(heights)
        height += max(0, len(heights) - 1) * self.body.spacing()
        self.set_table_content_size(self._preferred_width, min(LAYOUT["document_dialog_height"], height))

    def move_page(self, delta):
        self.offset = max(0, self.offset + delta)
        self.reload()


class _DraftFormScroll(QScrollArea):
    """Use the current reflowed form height instead of Qt's cached initial size hint."""

    def __init__(self, content):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidget(content)
        content.installEventFilter(self)

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self.widget().sizeHint().height())

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.LayoutRequest:
            # Only a changed form invalidates our size hint. Invalidating the parent
            # while handling its own request would post the same request forever.
            if watched is self.widget():
                self.updateGeometry()
            owner = self.window()
            if hasattr(owner, "_form_fit"):
                owner._form_fit.start()
        return super().eventFilter(watched, event)


class DocumentDraftDialog(DocumentTableDialog):
    """A bounded draft, compact accounting summary and separate final approval footer."""

    release_on_close = True

    def __init__(self, title, parent=None, *, prioritize_form=False):
        super().__init__(title, parent)
        self.prioritize_form = prioritize_form
        form = QWidget()
        self.form = QVBoxLayout(form)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setSpacing(LAYOUT["document_spacing"])
        self.form.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.form.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.form_scroll = _DraftFormScroll(form)
        self.form_scroll.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents)
        self.form_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.body.addWidget(self.form_scroll)
        self.lines_panel, self.lines_layout = self.document_card()
        self.summary_panel, self.summary_layout = self.document_card()
        self.summary_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.workspace = AdaptiveFields([self.lines_panel, self.summary_panel],
                                        minimum_width=LAYOUT["document_summary_min_width"], column_weights=(3, 2))
        self.workspace.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.body.addWidget(self.workspace, 1)
        self.line_actions = QHBoxLayout()
        self.line_actions.setContentsMargins(0, 0, 0, 0)
        self.lines_layout.addLayout(self.line_actions)
        self.summary = muted("لم تُضف أسطر بعد.")
        self.summary_layout.addWidget(self.summary)
        self.preview_button = icon_button("معاينة القيد", "fa6-eye")
        self.preview_button.clicked.connect(self.review)
        self.summary_layout.addLayout(action_row(self.preview_button))
        self.add_button = icon_button("إضافة السطر", "fa6-plus")
        self.add_button.clicked.connect(self.add_line)
        self._form_fit = QTimer(self, singleShot=True, interval=0)
        self._form_fit.timeout.connect(self._fit_form)
        self.workspace.parentWidget().installEventFilter(self.form_scroll)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_form_fit"):
            self._form_fit.start()

    def _fit_form(self):
        margins = self.body.contentsMargins()
        pinned = getattr(self, "pinned_entry", None)
        reserved = pinned.sizeHint().height() + self.body.spacing() if pinned is not None else 0
        workspace_height = self.workspace.minimumSizeHint().height()
        if pinned is not None and self.workspace.hasHeightForWidth():
            workspace_height = max(workspace_height,self.workspace.heightForWidth(self.workspace.width()))
        needed = self.form_scroll.widget().sizeHint().height()
        budget = (self.form_scroll.parentWidget().height() - margins.top() - margins.bottom() -
                  self.body.spacing() - reserved)
        if self.prioritize_form:
            # Spare table rows must not hide a compact document header.
            workspace_height = max(self.workspace.minimumSizeHint().height(),
                                   min(workspace_height, budget - needed))
        available = budget - workspace_height
        height = max(0, min(needed, available))
        if height != self.form_scroll.minimumHeight():
            self.form_scroll.setMinimumHeight(height)

    def draft_fields(self, entries, *, column_weights=()):
        box = AdaptiveFields([field(caption, editor) for caption, editor in entries], max_columns=LAYOUT["document_entry_columns"], column_weights=column_weights)
        self.form.addWidget(box)
        return box

    def pin_entry(self, entries, *, column_weights=()):
        """Keep daily fields and the add action outside optional metadata scrolling, when requested."""
        self.pinned_entry = QWidget()
        row = QHBoxLayout(self.pinned_entry)
        row.setContentsMargins(0,0,0,0)
        fields = AdaptiveFields([field(caption,editor) for caption,editor in entries],
                                max_columns=LAYOUT["document_entry_columns"],column_weights=column_weights)
        row.addWidget(fields,1)
        row.addWidget(self.add_button,0,Qt.AlignmentFlag.AlignBottom)
        self.body.insertWidget(1,self.pinned_entry)
        return fields

    def optional_fields(self, title, entries, *, fixed_toggle=False):
        toggle = icon_button(title, "fa6-chevron-left")
        toggle.setCheckable(True)
        if fixed_toggle:
            self.line_actions.insertWidget(0,toggle)
        else:
            self.form.addWidget(toggle)
        fields = self.draft_fields(entries)
        fields.hide()
        toggle.toggled.connect(fields.setVisible)
        toggle.toggled.connect(lambda _checked: self._form_fit.start())
        return toggle, fields

    def field_error(self, editor, message):
        editor.parentWidget().set_error(message)
        self.form_scroll.ensureWidgetVisible(editor)
        editor.setFocus()

    def finish_line_entry(self):
        self.form.addLayout(action_row(self.add_button))

    def add_draft_table(self, columns, *, remove_row=None, model_factory=TupleModel):
        if remove_row is not None:
            columns = [*columns,('حذف',lambda row:'')]
        self.line_model = model_factory(columns)
        if remove_row is not None:
            self.line_model.cell_icons[len(columns)-1] = 'fa6-trash-can'
        self.line_table = self.read_only_table(
            self.line_model, self.lines_layout, dict.fromkeys(range(len(columns)), 1))
        self.columns = self.line_table.columns
        if remove_row is not None:
            self.line_table.clicked.connect(lambda index:remove_row() if index.column()==len(columns)-1 else None)
            shortcut=QShortcut(QKeySequence('Delete'),self.line_table)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(remove_row)
        return self.line_table

    def add_totals(self, captions, *, strong_last=False):
        self.totals = QWidget()
        layout = QVBoxLayout(self.totals)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(LAYOUT["document_summary_spacing"])
        self.total_labels = [self.amount_row(layout, caption, strong=strong_last and index==len(captions)-1)
                             for index,caption in enumerate(captions)]
        self.summary_layout.addWidget(self.totals)
        self.totals.hide()
        return self.total_labels


class HistoryRecord:
    """Keep business identity separate from the sorted, filtered visible row number."""

    def __init__(self, key, cells, reversible, details=""):
        self.key, self.cells, self.reversible, self.details = key, tuple(cells), reversible, details
        self.search_text = norm_ar(" ".join(map(str, self.cells)) + " " + details)


class _HistoryModel(TupleModel):
    def __init__(self, headings, money_columns):
        super().__init__([(title, lambda row, col=i: row.cells[col]) for i, title in enumerate(headings)])
        self.money_columns = frozenset(money_columns)
        self.search_text = []

    def reset_rows(self, rows):
        rows = list(rows)
        self.search_text = [row.search_text for row in rows]
        super().reset_rows(rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return self.search_text[index.row()]
        value = row.cells[index.column()]
        if role == Qt.ItemDataRole.UserRole + 1:
            return value
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return ltr(fmt(value)) if index.column() in self.money_columns else str(value)
        return super().data(index, role)


class HistoryDialog(DocumentTableDialog):
    """Searchable document history; only an explicit valid selection permits reversal."""

    release_on_close = True

    def __init__(self, title, parent=None, *, headings, money_columns=(), reverse_text):
        from PySide6.QtCore import QSortFilterProxyModel, QTimer
        from PySide6.QtWidgets import QLineEdit

        from morv.ui import icons, tokens
        from morv.ui.widgets import danger_button, document_detail

        self._compact = True
        super().__init__(title, parent)
        self.search = QLineEdit()
        self.search.setPlaceholderText("بحث برقم المستند أو بياناته")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("fa6-magnifying-glass", tokens.ICON_MUTED, 16),
                              QLineEdit.ActionPosition.LeadingPosition)
        self.search_field = field("بحث في المستندات", self.search)
        self.body.addWidget(self.search_field)
        self.note = muted("")
        self.body.addWidget(self.note)
        self.model = _HistoryModel(headings, money_columns)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterRole(Qt.ItemDataRole.UserRole)
        self.proxy.setFilterKeyColumn(0)
        self.proxy.setSortRole(Qt.ItemDataRole.UserRole + 1)
        self.view = self.read_only_table(
            self.proxy, self.body, dict.fromkeys(range(len(headings)), 1))
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.detail = document_detail()
        self.body.addWidget(self.detail)
        self.reverse_btn = danger_button(reverse_text)
        self.reverse_btn.setToolTip("تُراجع صلاحيات العكس وقواعد المستند عند التأكيد")
        self.reverse_btn.setEnabled(False)
        self.reverse_btn.clicked.connect(self.reverse_selected)
        self.close_button = self.add_close_footer()
        self.add_footer_widget(self.reverse_btn)
        self.view.selectionModel().selectionChanged.connect(self._selected)
        self._debounce = QTimer(self, singleShot=True, interval=200)
        self._debounce.timeout.connect(self.apply_search)
        self.search.textChanged.connect(lambda _text: self._debounce.start())
        self.proxy.rowsInserted.connect(self._update_count)
        self.proxy.rowsRemoved.connect(self._update_count)
        self.proxy.modelReset.connect(self._update_count)
        self._empty_text = "لا توجد مستندات."
        self._loading = False
        self._reload_pending = None
        self.set_records([])

    def reverse_selected(self) -> None:
        """Read-only histories never enable the button; a history with reversible records overrides this."""
        raise NotImplementedError

    def _apply_screen_limits(self, screen):
        center = self.frameGeometry().center() if self.isVisible() else None
        super()._apply_screen_limits(screen)
        if self._compact and screen is not None and not hasattr(self, "_statement_tabs"):
            self.setFixedWidth(min(LAYOUT["modal_medium_width"], screen.availableGeometry().width() -
                                   LAYOUT["modal_screen_margin_x"]))
            self.setMinimumHeight(0)
            self.setMaximumHeight(max(1, screen.availableGeometry().height() - LAYOUT["modal_screen_margin_y"]))
            self.adjustSize()
        if center is not None:
            self.move(center - self.rect().center())
            self._clamp_position()

    def attach_statement(self, panel, *, history_title="سجل السندات"):
        from PySide6.QtWidgets import QTabBar

        history = QWidget()
        layout = QVBoxLayout(history)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(self.body.spacing())
        while self.body.count():
            stretch = self.body.stretch(0)
            item = self.body.takeAt(0)
            layout.addWidget(item.widget(), stretch)
        self._statement_tabs = QTabBar()
        self._statement_tabs.setExpanding(False)
        self._statement_tabs.addTab("كشف الحساب")
        self._statement_tabs.addTab(history_title)
        self.body.addWidget(self._statement_tabs)
        self.body.addWidget(panel, 1)
        self.body.addWidget(history, 1)
        self.statement_panel, self.history_panel = panel, history
        self.statement_button = icon_button("معاينة كشف الحساب", "fa6-eye")
        self.statement_button.setToolTip("معاينة الكشف الكامل للفترة المحددة")
        self.statement_button.clicked.connect(panel.open_document)
        self.add_footer_widget(self.statement_button)

        def changed(_index):
            active = self.history_visible()
            history.setVisible(active)
            panel.setVisible(not active)
            self.statement_button.setVisible(not active)
            self.reverse_btn.setVisible(active and not self._compact)
            self._selected()
            if not active:
                panel.reload()

        self._statement_tabs.currentChanged.connect(changed)
        changed(0)
        self._apply_screen_limits(self.screen())

    def history_visible(self):
        return not hasattr(self, "_statement_tabs") or self._statement_tabs.currentIndex() == 1

    def reload_records(self, fetch, con, *, empty_text="لا توجد مستندات."):
        if self._loading:
            self._reload_pending = (fetch, con, empty_text)
            return
        self._loading = True
        self.reverse_btn.setEnabled(False)
        self.notice.show_message("")
        self.note.setText("جارٍ تحميل المستندات…")

        def loaded(records, error):
            self._loading = False
            if error:
                self.notice.show_message("تعذّر تحميل المستندات: " + error)
                self.note.setText("تعذّر تحديث السجل؛ البيانات المعروضة لم تُحدّث.")
            else:
                self.set_records(records, empty_text=empty_text)
            pending, self._reload_pending = self._reload_pending, None
            if pending is not None:
                self.reload_records(pending[0], pending[1], empty_text=pending[2])

        run_async(fetch, loaded, self, con)

    def set_records(self, records, *, empty_text="لا توجد مستندات."):
        selected = self.selected_record()
        key = selected.key if selected else None
        self._empty_text = empty_text
        self.model.reset_rows(records)
        self._compact = not self.model.rowCount()
        for widget in (self.search_field, self.view, self.detail):
            widget.setVisible(not self._compact)
        self.reverse_btn.setVisible(not self._compact and self.history_visible())
        self.view.clearSelection()
        # Restoring a user's existing selection is safe; choosing a first row is not.
        if key is not None:
            for row, record in enumerate(self.model.rows):
                if record.key == key:
                    index = self.proxy.mapFromSource(self.model.index(row, 0))
                    if index.isValid():
                        self.view.selectionModel().select(
                            index, QItemSelectionModel.SelectionFlag.ClearAndSelect |
                            QItemSelectionModel.SelectionFlag.Rows)
                    break
        self._selected()
        self._update_count()
        self.view.columns.schedule()
        self._apply_screen_limits(self.screen())

    def selected_record(self):
        selection = self.view.selectionModel().selectedRows()
        if len(selection) != 1:
            return None
        index = self.proxy.mapToSource(selection[0])
        return self.model.rows[index.row()] if index.isValid() else None

    def _selected(self):
        record = self.selected_record()
        self.reverse_btn.setEnabled(bool(record and record.reversible and not self._loading and self.history_visible()))
        detail = record.details if record else "حدّد مستندًا لاستعراض تفاصيله."
        self.detail.setPlainText(detail)
        self.detail.setToolTip(detail)

    def _update_count(self, *_args):
        total, shown = self.model.rowCount(), self.proxy.rowCount()
        self.note.setText(self._empty_text if not total else
                          f"عدد النتائج: {shown} من {total}" if shown else "لا توجد نتائج مطابقة للبحث.")
        self._selected()

    def reverse_with(self, factory, success_message):
        record = self.selected_record()
        if not record or not record.reversible or self._loading or not self.history_visible():
            return
        dialog = factory(record.key)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.changed = True
                self._fill()
                self.notify(success_message)
        finally:
            dialog.deleteLater()

    def apply_search(self):
        self._debounce.stop()
        self.proxy.setFilterFixedString(norm_ar(self.search.text()))
        self.view.clearSelection()
        self._update_count()
        self.view.columns.schedule()
