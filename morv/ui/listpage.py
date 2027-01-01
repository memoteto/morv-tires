"""Shared list-and-preview skeleton for the master-data screens."""
import re

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QSizePolicy, QTableView,
                               QVBoxLayout, QWidget, QStyle, QStyleOptionViewItem)

from morv.core.text import RLM
from morv.infra.db.connection import ClosedDatabase
from morv.ui import icons, placement, tokens
from morv.ui import summary_widgets
from morv.ui.summary_widgets import SummaryAdaptiveTable as SummaryAdaptiveTable
from morv.ui.summary_widgets import SummaryDetailRow as SummaryDetailRow
from morv.ui.table_model import TupleModel as TupleModel
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import (activate_button, danger_button, icon_button, menu_button, muted,
                             primary_button, space_button_icon)
from morv.ui.workers import run_async

PAGE = 300


class ListPage(QWidget):
    model_class = TupleModel
    columns: list = []
    title = ""
    add_label: str | None = "جديد"      # None on a page that creates nothing, so no button is built
    add_icon = "plus"
    add_primary = True
    row_icon = None            # row -> icon name, for the name column
    filters: list = []          # [(key, title)]; empty means no filters
    filters_as_dropdown = False  # a combo box instead of a row of buttons, for long filter lists
    search_placeholder = "بحث"
    view_object_name = None
    cache_column_widths = False
    cache_sampled_column_widths = False
    fit_preview_to_columns = False
    stretch_column = 0   # index of the free-text column (name, statement...) that should absorb remaining width

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.filter_key = self.filters[0][0] if self.filters else None
        self.offset = 0
        self._fetch_gen = 0
        self._opened = 0    # previews opened or closed so far: a late reload tells if the user moved on
        root = QVBoxLayout(self)
        root.setContentsMargins(LAYOUT["page_margin"], 16, LAYOUT["page_margin"], 16)
        root.setSpacing(LAYOUT["pane_gap"])

        head = QHBoxLayout()
        self.count_label = muted("")
        head.addWidget(self.count_label, 1)
        for extra_btn in self.extra_actions():
            head.addWidget(extra_btn)
        # One primary action per page: a page whose header action is administrative shows it as secondary,
        # and a page that creates nothing (add_label None) gets no button at all
        self.add_btn = None
        if self.add_label is not None:
            self.add_btn = (primary_button(self.add_label, self.add_icon) if self.add_primary
                            else icon_button(self.add_label, self.add_icon) if self.add_icon
                            else QPushButton(self.add_label))
            self.add_btn.clicked.connect(lambda: self.open_dialog(None) if self.can_edit() else None)
            self.add_btn.setEnabled(self.can_edit())
            head.addWidget(self.add_btn)
        root.addLayout(head)
        extra = self.extra_header()
        if extra is not None:
            root.addWidget(extra)

        body = QHBoxLayout()
        body.setSpacing(LAYOUT["pane_gap"])
        self.list_panel = QWidget()
        self.list_panel.setMinimumWidth(0)
        left = QVBoxLayout(self.list_panel)
        left.setContentsMargins(0, 0, 0, 0)
        self.tools_layout = QGridLayout()
        self.tools_layout.setHorizontalSpacing(8)
        self.tools_layout.setVerticalSpacing(8)
        self._filter_layout_state = None
        tools = self.tools_layout
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.search_placeholder)
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("search", tokens.ICON_MUTED, 16), QLineEdit.ActionPosition.LeadingPosition)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(200)
        self._debounce.timeout.connect(self._debounced_reload)
        self.search.textChanged.connect(lambda _t: self._debounce.start())
        tools.addWidget(self.search, 0, 0)
        self.filter_buttons = {}
        self.filter_combo = None
        if self.filters_as_dropdown and self.filters:
            self.filter_combo = QComboBox()
            for key, label in self.filters:
                self.filter_combo.addItem(label, key)
            self.filter_combo.currentIndexChanged.connect(
                lambda _i: self.set_filter(self.filter_combo.currentData()))
            self.place_filter_combo(self.filter_combo)
        for key, label in ([] if self.filter_combo else self.filters):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setObjectName("segment")
            b.setChecked(key == self.filter_key)
            b.clicked.connect(lambda _c=False, k=key: self.set_filter(k))
            self.filter_buttons[key] = b
            tools.addWidget(b, 0, len(self.filter_buttons))
        tools.setColumnStretch(0, 1)
        left.addLayout(tools)

        self.model = self.model_class(self.columns, self.row_icon)
        self.view = QTableView()
        if self.view_object_name:
            self.view.setObjectName(self.view_object_name)
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setAlternatingRowColors(True)
        self.view.verticalHeader().setVisible(False)
        # Rows are told apart by alternating colours; vertical grid lines only added noise
        self.view.setShowGrid(False)
        # Titles start where their cell text starts, instead of floating centred over wide columns
        self.view.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter)
        self._configure_column_sizing(self.stretch_column)
        self.view.horizontalHeader().setMinimumSectionSize(90)
        self.view.setIconSize(QSize(18, 18))
        self._check_indicator_click = False
        self._list_viewport = self.view.viewport()
        self._list_viewport.installEventFilter(self)
        self.view.clicked.connect(self._preview_clicked)
        self.view.doubleClicked.connect(self._edit_clicked)
        left.addWidget(self.view, 1)
        self.more_btn = QPushButton("تحميل المزيد")
        self.more_btn.clicked.connect(self.load_more)
        self.more_btn.hide()
        self.empty_label = muted("لا توجد نتائج مطابقة.")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()
        left.addWidget(self.empty_label)
        left.addWidget(self.more_btn, 0, Qt.AlignmentFlag.AlignCenter)
        body.addWidget(self.list_panel, 3)

        # Preview pane, hidden until a row is clicked
        self.preview = QFrame()
        self.preview.setObjectName("card")
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        pv = QVBoxLayout(self.preview)
        pv.setContentsMargins(LAYOUT["preview_padding"], 12, LAYOUT["preview_padding"], 16)
        # Fixed header: identity stays visible while only the details scroll.
        top = QHBoxLayout()
        header_text = QVBoxLayout()
        header_text.setSpacing(4)
        self.preview_title = QLabel("المعاينة")
        self.preview_title.setObjectName("cardTitle")
        self.preview_title.setWordWrap(True)
        self.preview_subtitle = muted("")
        self.preview_subtitle.hide()
        header_text.addWidget(self.preview_title)
        header_text.addWidget(self.preview_subtitle)
        top.addLayout(header_text, 1)
        self.preview_close = QPushButton("إغلاق")
        self.preview_close.clicked.connect(self.hide_preview)
        top.addWidget(self.preview_close, 0, Qt.AlignmentFlag.AlignTop)
        pv.addLayout(top)
        self.preview_scroll = QScrollArea()
        self.preview_scroll.setObjectName("previewScroll")
        self.preview_scroll.setWidgetResizable(True)
        self.preview_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.preview_body = QWidget()
        self.preview_layout = QVBoxLayout(self.preview_body)
        self.preview_layout.setContentsMargins(
            LAYOUT["preview_scroll_gutter"], 0, LAYOUT["preview_scroll_end_gap"], 0)
        self.preview_layout.setSpacing(LAYOUT["field_spacing"])
        self.preview_scroll.setWidget(self.preview_body)
        pv.addWidget(self.preview_scroll, 1)

        # Fixed footer: actions are separate from the scrollable details.
        self.preview_footer = QWidget()
        self.preview_footer_layout = QVBoxLayout(self.preview_footer)
        self.preview_footer_layout.setContentsMargins(0, 8, 0, 0)
        self.preview_footer_layout.setSpacing(8)
        self.preview_footer.hide()
        pv.addWidget(self.preview_footer)
        self.preview.hide()
        body.addWidget(self.preview, 1)
        root.addLayout(body, 1)

        QShortcut(QKeySequence("Ctrl+N"), self, activated=lambda: activate_button(self.add_btn))
        QShortcut(QKeySequence("Esc"), self, activated=self.hide_preview)
        QShortcut(QKeySequence("F2"), self, activated=self.search.setFocus)
        self.current_id = None
        self._action_groups = []
        if self.cache_column_widths:
            self._column_fit_key = None
            self._column_fit_timer = QTimer(self, singleShot=True, interval=0)
            self._column_fit_timer.timeout.connect(self._fit_columns)
            self.model.modelReset.connect(self._schedule_column_fit)
            self.model.rowsInserted.connect(self._schedule_column_fit)
            self.view.installEventFilter(self)
            self.view.horizontalHeader().installEventFilter(self)
            if self.cache_sampled_column_widths:
                self.view.verticalScrollBar().valueChanged.connect(self._schedule_column_fit)
        self.reload()
        self._update_responsive_layout()

    def _configure_column_sizing(self, stretch: int) -> None:
        """Configure a new column schema and invalidate any measured widths."""
        self._stretch_column = stretch
        header = self.view.horizontalHeader()
        header.setSectionResizeMode(
            QHeaderView.ResizeMode.Fixed if self.cache_column_widths else QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
        if getattr(self, "_column_fit_timer", None) is not None:
            self._column_fit_key = None
            self._schedule_column_fit()

    def _schedule_column_fit(self, *_args) -> None:
        self._column_fit_timer.start()

    def _schedule_deferred_column_fit(self) -> None:
        """Call after a resize or a preview toggle only: the view's own width settles on the next
        event loop turn, so the scrollbar reconciliation needs the existing column-fit timer to read
        the real, post-layout size. Not called from __init__ (reload()'s modelReset already schedules
        the first fit there) or from inside _fit_columns itself (that fit just ran; scheduling another
        one immediately after is redundant and, during bulk page construction at app start-up, needlessly
        multiplies in-flight 0ms timers on pages about to be torn down).
        """
        if getattr(self, "_column_fit_timer", None) is not None:
            self._schedule_column_fit()

    def _reconcile_horizontal_scrollbar(self, header) -> None:
        """Qt's own Stretch-section layout can leave a 1-2px residual scrollbar range even when the
        header's own measured length already fits the viewport exactly (a native rounding quirk, not
        a real overflow); narrow that gap to zero so no bar is shown when nothing actually needs it.
        Never touches a genuine overflow: that only ever makes header.length() exceed the viewport.
        """
        bar = self.view.horizontalScrollBar()
        if header.length() <= self.view.viewport().width() and bar.maximum() != 0:
            bar.setRange(0, 0)

    def _column_sizing_key(self) -> tuple:
        header = self.view.horizontalHeader()
        precision = header.resizeContentsPrecision()
        rows = tuple(self.model.rows)
        key = (precision, rows)
        if self.cache_sampled_column_widths and precision >= 0 and len(rows) > precision:
            viewport = self.view.viewport()
            key += (viewport.width(), viewport.height(), self.view.verticalScrollBar().value(),
                    self.view.verticalHeader().defaultSectionSize())
        return key

    def _freeze_sampled_columns(self) -> None:
        # Freeze only a settled native measurement, not an unfinished or invalidated fit.
        key = self._column_sizing_key()
        if len(key) == 2 or key != self._column_fit_key or self._column_fit_timer.isActive():
            return
        header = self.view.horizontalHeader()
        widths = [(i, header.sectionSize(i)) for i in range(header.count()) if i != self._stretch_column]
        for i, width in widths:
            if header.sectionResizeMode(i) == QHeaderView.ResizeMode.ResizeToContents:
                header.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
                if header.sectionSize(i) != width:
                    header.resizeSection(i, width)

    def _fit_columns(self) -> None:
        if not self.view.isVisible():
            return
        header = self.view.horizontalHeader()
        key = self._column_sizing_key()
        if key == self._column_fit_key:
            self._reconcile_horizontal_scrollbar(header)
            return
        precision, rows = key[:2]
        # Changed sampling conditions restore native Qt sizing until the next settled hide.
        automatic = precision >= 0 and len(rows) > precision
        mode = QHeaderView.ResizeMode.ResizeToContents if automatic else QHeaderView.ResizeMode.Fixed
        for column in range(header.count()):
            if column == self._stretch_column:
                continue
            if header.sectionResizeMode(column) != mode:
                header.setSectionResizeMode(column, mode)
            # A changed sample needs a new measurement even if the native mode is unchanged.
            if not automatic or self.cache_sampled_column_widths:
                self.view.resizeColumnToContents(column)
        self._column_fit_key = key
        self._reconcile_horizontal_scrollbar(header)
        if self.fit_preview_to_columns:
            name_width = max(header.minimumSectionSize(), header.sectionSizeHint(self._stretch_column),
                             self.view.sizeHintForColumn(self._stretch_column))
            self._measured_list_min = (name_width + sum(header.sectionSize(i) for i in range(header.count())
                                       if i != self._stretch_column) + 2 * self.view.frameWidth()
                                       + self.view.verticalScrollBar().sizeHint().width())
            self._update_responsive_layout()

    def eventFilter(self, watched, event):
        if getattr(self, "_column_fit_timer", None) is not None and (
                watched is self.view or watched is self.view.horizontalHeader()):
            if event.type() in (QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange,
                                QEvent.Type.StyleChange, QEvent.Type.LayoutDirectionChange):
                self._column_fit_key = None
                self._schedule_column_fit()
            elif event.type() == QEvent.Type.Show:
                self._schedule_column_fit()
            elif (self.cache_sampled_column_widths and watched is self.view
                  and event.type() == QEvent.Type.Hide):
                self._freeze_sampled_columns()
        if (self.cache_sampled_column_widths and getattr(self, "_column_fit_timer", None) is not None
                and watched is self._list_viewport and event.type() == QEvent.Type.Resize):
            self._schedule_column_fit()
        if (event.type() in (QEvent.Type.MouseButtonPress,QEvent.Type.MouseButtonDblClick)
                and watched is getattr(self,'_list_viewport',None)):
            self._check_indicator_click = False
            index = self.view.indexAt(event.position().toPoint())
            if index.isValid() and getattr(self.model,'checked_ids',None) is not None and index.data(Qt.ItemDataRole.CheckStateRole) is not None:
                option=QStyleOptionViewItem()
                option.initFrom(self.view)
                self.view.itemDelegate().initStyleOption(option,index)
                option.rect=self.view.visualRect(index)
                rect=self.view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator,option,self.view)
                self._check_indicator_click=rect.contains(event.position().toPoint())
        return super().eventFilter(watched,event)

    def _preview_clicked(self, index):
        if not self._check_indicator_click:
            self.show_preview(self.model.rows[index.row()])

    def _edit_clicked(self, index):
        if not self._check_indicator_click and self.can_edit():
            self.open_dialog(self.model.rows[index.row()][0])

    # ---------- What a subclass defines ----------
    def can_edit(self) -> bool:
        return True

    def fetch(self, con, query: str, filter_key, offset: int) -> list:
        raise NotImplementedError

    def refresh(self) -> None:
        self.reload(self.current_id)

    def on_loaded(self, rows: list) -> None:
        """Hook for extra widgets that depend on the freshly loaded result, on the UI thread."""

    def total(self) -> str:
        return ""

    def build_preview(self, row_id: int) -> None:
        raise NotImplementedError

    def open_dialog(self, row_id: int | None) -> None:
        raise NotImplementedError

    def extra_actions(self) -> list:
        """Secondary buttons shown in the title row beside the primary add button; none by default."""
        return []

    def extra_header(self) -> QWidget | None:
        """A widget placed between the add-button row and the search/table (e.g. KPI cards). None by default."""
        return None

    def place_filter_combo(self, combo) -> None:
        """Keep the list filter in its owning layout unless the page provides a dedicated host."""
        self.tools_layout.addWidget(combo, 0, 1)

    # ---------- Responsive layout ----------
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "current_id"):
            self._update_responsive_layout()
            self._schedule_deferred_column_fit()

    def _update_responsive_layout(self) -> None:
        available = max(0, self.width() - 2 * LAYOUT["page_margin"])
        list_min = max(LAYOUT["list_min"], getattr(self, "_measured_list_min", 0))
        compact = available < list_min + LAYOUT["preview_min"] + LAYOUT["pane_gap"]
        preview_open = self.current_id is not None and not self.preview.isHidden()
        self.list_panel.setVisible(not (compact and preview_open))
        if compact and preview_open:
            self.preview.setMinimumWidth(0)
            self.preview.setMaximumWidth(16777215)
            preview_width = available
        else:
            preview_width = min(
                LAYOUT["preview_max"],
                max(LAYOUT["preview_min"], available * LAYOUT["preview_share_pct"] // 100),
                max(LAYOUT["preview_min"], available - list_min - LAYOUT["pane_gap"]),
            )
            self.preview.setFixedWidth(preview_width)
        list_width = (available if not preview_open or compact else
                      max(0, available - preview_width - LAYOUT["pane_gap"]))
        self._arrange_filters(list_width)
        self._arrange_actions(max(0, preview_width - 2 * LAYOUT["preview_padding"]))

    def _arrange_filters(self, available: int) -> None:
        buttons = [self.filter_combo] if self.filter_combo else list(self.filter_buttons.values())
        needed = LAYOUT["search_min"] + sum(b.sizeHint().width() for b in buttons) + 8 * len(buttons)
        wrapped = bool(buttons) and available < needed
        cols = (max(1, min(len(buttons), (available + 8) // (LAYOUT["filter_min"] + 8)))
                if wrapped else len(buttons))
        state = (wrapped, cols)
        if state == self._filter_layout_state:
            return
        self._filter_layout_state = state
        for w in (self.search, *buttons):
            self.tools_layout.removeWidget(w)
        if wrapped:
            self.tools_layout.addWidget(self.search, 0, 0, 1, cols)
            for i, b in enumerate(buttons):
                self.tools_layout.addWidget(b, 1 + i // cols, i % cols)
        else:
            self.tools_layout.addWidget(self.search, 0, 0)
            for i, b in enumerate(buttons):
                self.tools_layout.addWidget(b, 0, i + 1)

    def _arrange_actions(self, available: int) -> None:
        for grid, buttons in self._action_groups:
            needed = sum(b.sizeHint().width() for b in buttons) + 8 * (len(buttons) - 1)
            if needed <= available:
                slots = [(0, i, 1, 1) for i in range(len(buttons))]
            elif len(buttons) == 3:
                slots = [(0, 0, 1, 2), (1, 0, 1, 1), (1, 1, 1, 1)]
            else:
                slots = [(i, 0, 1, 1) for i in range(len(buttons))]
            for b, (row, col, height, width) in zip(buttons, slots, strict=True):
                grid.addWidget(b, row, col, height, width)

    # ---------- Behaviour ----------
    def set_filter(self, key, *, keep_id=None, guard=None) -> None:
        self.filter_key = key
        for k, b in self.filter_buttons.items():
            b.setChecked(k == key)
        if self.filter_combo is not None and self.filter_combo.currentData() != key:
            self.filter_combo.blockSignals(True)
            self.filter_combo.setCurrentIndex(max(0, self.filter_combo.findData(key)))
            self.filter_combo.blockSignals(False)
        if guard is None and keep_id is None:
            self.reload()
        else:
            self.reload(keep_id=keep_id, guard=guard)

    def open_filter(self, key) -> None:
        """Open a direct destination without retaining an unrelated search or its pending reload."""
        self._debounce.stop()
        with QSignalBlocker(self.search):
            self.search.clear()
        self.set_filter(key)

    def open_search_record(self, row_id, guard):
        self._debounce.stop()
        self.hide_preview()
        with QSignalBlocker(self.search):
            self.search.clear()
        self.set_filter(self.filters[0][0] if self.filters else None, keep_id=row_id, guard=guard)

    def reload(self, keep_id: int | None = None, *, guard=None) -> None:
        self.offset = 0
        # A newer reload() makes older in-flight results stale; they are dropped on arrival.
        self._fetch_gen += 1
        gen = self._fetch_gen
        query = self.search.text()
        filter_key = self.filter_key
        opened = self._opened

        def fetch_rows(con):
            try:
                return self.fetch(con, query, filter_key, 0)
            except ClosedDatabase as error:
                if "closed" not in str(error):
                    raise    # a wrong binding or thread is a bug, not a shutdown
                return None

        def deliver(rows, err):
            if gen != self._fetch_gen:
                return
            if guard is not None and not guard():
                self.hide_preview()
                self.model.reset_rows([])
                self.more_btn.hide()
                self.count_label.clear()
                self.empty_label.setText("السجل غير متاح أو تغيرت صلاحية الاطلاع.")
                self.empty_label.show()
                return
            # A preview opened or closed while this ran is the user's newer choice, so it beats keep_id.
            self._on_fetch_done(rows, err, keep_id if self._opened == opened else None, gen)

        run_async(fetch_rows, deliver, self, getattr(self.session, "con", None))

    def _on_fetch_done(self, rows: list | None, err: str, keep_id: int | None, gen: int) -> None:
        if gen != self._fetch_gen:
            return
        if rows is None and not err:
            return
        self.offset = 0    # a "load more" pressed while this reload was in flight advanced it
        if err:
            self.empty_label.setText("تعذّر تحميل البيانات")
            self.empty_label.setVisible(True)
            self.model.reset_rows([])
            return
        self.empty_label.setText(getattr(self, "empty_message", "لا توجد نتائج"))
        self.model.reset_rows(rows)
        self.on_loaded(rows)
        self.more_btn.setVisible(len(rows) == PAGE)
        self.empty_label.setVisible(not rows)
        self.count_label.setText(self.total())
        if keep_id is not None:
            self.show_preview_id(keep_id)
        elif self.current_id is not None and not any(r[0] == self.current_id for r in rows):
            self.hide_preview()

    def _debounced_reload(self) -> None:
        try:
            self.reload()
        except ClosedDatabase:
            pass

    def load_more(self) -> None:
        self.offset += PAGE
        rows = self.fetch(self.session.con, self.search.text(), self.filter_key, self.offset)
        self.model.append_rows(rows)
        self.more_btn.setVisible(len(rows) == PAGE)

    def show_preview(self, row: tuple) -> None:
        self.show_preview_id(row[0])

    def show_preview_id(self, row_id: int) -> None:
        self.current_id = row_id
        self._opened += 1
        while self.preview_layout.count():
            item = self.preview_layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.preview_footer.hide()
        self._action_groups.clear()
        while self.preview_footer_layout.count():
            item = self.preview_footer_layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.preview_title.setText("المعاينة")
        self.preview_subtitle.clear()
        self.preview_subtitle.hide()
        self.build_preview(row_id)
        self.preview_layout.addStretch(1)
        self.preview.show()
        self._update_responsive_layout()
        self._schedule_deferred_column_fit()
        self.preview_scroll.verticalScrollBar().setValue(0)

    def hide_preview(self) -> None:
        self.current_id = None
        self._opened += 1
        self.preview.hide()
        self.list_panel.show()
        self._update_responsive_layout()
        self._schedule_deferred_column_fit()
        self.view.clearSelection()

    # ---------- Preview helpers ----------
    def _detail_row(self, key: str, value: str) -> QWidget:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        k = muted(key)
        k.setFixedWidth(LAYOUT["field_label_max"])
        k.setAlignment(Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignTop)
        raw = value or "—"
        v = QLabel(RLM + raw)
        clean = raw.strip("\u2066\u2069\u200f")
        atomic = bool(re.fullmatch(r"[A-Za-z0-9٠-٩][A-Za-z0-9٠-٩ .,:/+%()_×=\-]*", clean))
        v.setWordWrap(not atomic)
        if atomic:
            v.setToolTip(clean)
        v.setMinimumWidth(0)
        v.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        v.setAlignment(Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignTop)
        v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(k)
        row.addWidget(v, 1)
        w = QWidget()
        w.setLayout(row)
        return w

    def kv(self, key: str, value: str) -> None:
        self.preview_layout.addWidget(self._detail_row(key, value))

    def summary_section(self, title: str, icon_name: str | None = None) -> None:
        self.preview_layout.addWidget(summary_widgets.section(title, icon_name))

    def summary_metrics(self, metrics: list[tuple[str, str]]) -> None:
        if metrics:
            self.preview_layout.addWidget(summary_widgets.metrics(metrics))

    def summary_details(self, details: list[tuple[str, str]], *, adaptive=False) -> None:
        if details:
            self.preview_layout.addWidget(summary_widgets.details(details, adaptive=adaptive))

    def _summary_records_widget(self, headers: list[str], rows: list[tuple]) -> QWidget:
        return summary_widgets.records(headers, rows)

    def summary_records(self, headers: list[str], rows: list[tuple]) -> QWidget:
        wrapper = self._summary_records_widget(headers, rows)
        self.preview_layout.addWidget(wrapper)
        return wrapper

    def summary_table(self, headers: list[str], rows: list[tuple], *,
                      column_alignments=None, one_line_dates: bool = False,
                      keep_table: bool = False, multiline_rows: bool = False,
                      flow_rows: bool = False) -> QTableView:
        return summary_widgets.add_table(
            self.preview_layout, headers, rows, column_alignments=column_alignments,
            one_line_dates=one_line_dates, keep_table=keep_table, multiline_rows=multiline_rows,
            flow_rows=flow_rows, records_factory=self._summary_records_widget)

    def summary_note(self, message: str, icon_name: str = "alert") -> None:
        self.preview_layout.addWidget(summary_widgets.note(message, icon_name))

    def heading(self, text: str, sub: str = "") -> None:
        self.preview_title.setText(text)
        self.preview_subtitle.setText(sub)
        self.preview_subtitle.setVisible(bool(sub))

    def _feature_button(self, feature, slot, text, on_click, icon_name, enabled):
        placement.validate_list_action(feature, *placement.list_action_host(type(self)), slot)
        button = icon_button(text, icon_name)
        button.setEnabled(enabled)
        button.clicked.connect(on_click)
        return button

    def header_feature_action(self, feature, text, on_click, icon_name, *, enabled=True):
        """Return a registered secondary header action from extra_actions()."""
        return self._feature_button(feature, "page_actions", text, on_click, icon_name, enabled)

    def record_feature_action(self, feature, text, on_click, icon_name, *, enabled=True, beside=None, spaced_icon=False):
        """Place a registered action, optionally beside the existing primary record action."""
        button = self._feature_button(feature, "record_actions", text, on_click, icon_name, enabled)
        if spaced_icon:
            space_button_icon(button)
        if beside is None:
            self.actions(button)
        else:
            # Different themed borders produce different fixed vertical size hints.
            height = max(max(action.sizeHint().height(), action.minimumHeight()) for action in (beside, button))
            for action in (beside, button):
                action.setMinimumHeight(height)
                policy = action.sizePolicy()
                policy.setVerticalPolicy(QSizePolicy.Policy.Minimum)
                action.setSizePolicy(policy)
            self.actions(beside, button)
        return button

    def record_feature_actions(self, specs, *, more=None, primary=None, spaced_icons=False,
                               compact=False, groups=()) -> None:
        """Place registered actions, optionally selecting one primary and a shared secondary menu.

        Compact secondary entries accept an optional fifth field for the icon name.
        """
        if compact:
            if primary is not None:
                raise ValueError("Compact record actions require registered primary candidates")
            self._compact_record_actions(specs, more=more, spaced_icons=spaced_icons, groups=groups)
            return
        if groups:
            raise ValueError("Grouped actions require a compact record menu")
        buttons = [self._feature_button(f, "record_actions", t, c, i, *rest or (True,))
                   for f, t, c, i, *rest in specs]
        if more is not None:
            title, icon, entries = more
            host = placement.list_action_host(type(self))
            for feature, *_ in entries:
                placement.validate_list_action(feature, *host, "record_actions")
            menu = menu_button(title, [(label, callback, enabled)
                                       for _, label, callback, enabled in entries], icon)
            if primary is not None:
                buttons = [primary, menu, *buttons]
            else:
                buttons.append(menu)
        elif primary is not None:
            buttons.insert(0, primary)
        if spaced_icons:
            for button in buttons:
                space_button_icon(button)
        for start in range(0, len(buttons), 2):
            self.actions(*buttons[start:start + 2])

    def _compact_record_actions(self, specs, *, more, spaced_icons, groups=()):
        host = placement.list_action_host(type(self))
        icon_aliases = {"edit": "fa6-pen", "printer": "fa6-print", "check": "fa6-check"}
        def compact_icon(name):
            # Keep a visible fallback for older four-field secondary registrations.
            return icon_aliases.get(name, name) or "fa6-circle-info"

        candidates = [(f, t, c, compact_icon(i), rest[0] if rest else True)
                      for f, t, c, i, *rest in specs]
        for feature, *_ in candidates:
            placement.validate_list_action(feature, *host, "record_actions")
        primary = next((i for i, spec in enumerate(candidates) if spec[-1]), None)
        buttons = []
        if primary is not None:
            _, title, callback, icon, _ = candidates.pop(primary)
            button = primary_button(title, icon)
            button.clicked.connect(lambda _checked=False, fn=callback: fn())
            buttons.append(button)
        entries = [(f, t, c, enabled, icon) for f, t, c, icon, enabled in candidates]
        if more is not None:
            _, _, secondary = more
            for feature, *_ in secondary:
                placement.validate_list_action(feature, *host, "record_actions")
            entries.extend((f, t, c, enabled, compact_icon(rest[0] if rest else None))
                           for f, t, c, enabled, *rest in secondary)
        for title, icon, children in groups:
            for feature, *_ in children:
                placement.validate_list_action(feature, *host, "record_actions")
            if len(children) == 1:
                feature, label, callback, enabled, name = children[0]
                entries.append((feature, f"{title} — {label}", callback, enabled, compact_icon(name)))
            elif children:
                nested = tuple((label, callback, enabled, compact_icon(name))
                               for _, label, callback, enabled, name in children)
                entries.append((None, title, nested, any(child[2] for child in nested), compact_icon(icon)))
        if entries and (buttons or any(enabled for _, _, _, enabled, _ in entries)):
            if len(entries) == 1 and not isinstance(entries[0][2], tuple):
                feature, title, callback, enabled, icon = entries[0]
                if feature in {"customer.toggle", "supplier.toggle", "inventory.item.toggle"}:
                    button = danger_button(title, icon)
                else:
                    button = icon_button(title, icon) if icon else QPushButton(title)
                button.setEnabled(enabled)
                button.clicked.connect(lambda _checked=False, fn=callback: fn())
                buttons.append(button)
            else:
                from morv.ui.printing import _document_menu_actions

                menu = menu_button("المزيد", [], "fa6-chevron-left", compact_record=True)
                for _, label, callback, enabled, icon in entries:
                    if isinstance(callback, tuple):
                        nested = menu.menu().addMenu(label)
                        nested.setEnabled(enabled)
                        _document_menu_actions(nested, callback)
                        action = nested.menuAction()
                        action.setIcon(icons.icon(icon, tokens.ICON_MUTED, 18))
                        action.setIconVisibleInMenu(True)
                    else:
                        _document_menu_actions(menu.menu(), [(label, callback, enabled, icon)])
                buttons.append(menu)
        if spaced_icons:
            for button in buttons:
                space_button_icon(button, padding=LAYOUT["compact_record_icon_padding"])
        if buttons:
            height = max(max(button.sizeHint().height(), button.minimumHeight()) for button in buttons)
            for button in buttons:
                button.setMinimumHeight(height)
                policy = button.sizePolicy()
                policy.setVerticalPolicy(QSizePolicy.Policy.Minimum)
                button.setSizePolicy(policy)
            self.actions(*buttons)

    def actions(self, *buttons) -> None:
        if not buttons:
            return
        row = QGridLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        w = QWidget()
        w.setLayout(row)
        self._action_groups.append((row, buttons))
        self.preview_footer_layout.addWidget(w)
        self.preview_footer.show()
        self._arrange_actions(max(0, self.preview.width() - 2 * LAYOUT["preview_padding"]))
