"""Reports screen: a report picker, period and account controls, and CSV or PDF export."""
from datetime import date
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QPalette
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QVBoxLayout, QWidget)

from morv.core.money import fmt
from morv.core.text import ltr, norm_ar
from morv.infra import income_statement, internal_documents, ledger, reports, shop, users
from morv.infra.db.connection import ClosedDatabase, DatabaseFailure
from morv.infra.reports import CODE, DATE, MONEY, ReportError
from morv.ui import print_doc, printing, report_export, tokens
from morv.ui.guidance_dialog import refuse
from morv.ui.listpage import ListPage
from morv.ui.report_picker import ReportPicker
from morv.ui.table_model import TupleModel
from morv.ui.widgets import DateEdit, Notice, muted, space_button_icon
from morv.ui.workers import run_async

_INDENT = {"head": "", "line": "    ", "total": "", "grand": ""}
WIDE_REPORT_COLUMNS, WIDE_REPORT_MIN_SECTION = 10, 60
WIDE_REPORT_NAME_WIDTH, WRAPPED_HEADER_HEIGHT = 170, 52
CUSTOM = "custom"
COMPARABLE = ("income", "sales_profit", "purchases")


class _Rows(list):
    table = None
    error = ""
    period = None
    scope = None


def _cell_text(value, kind: str) -> str:
    if kind == MONEY and type(value) is int:
        return ltr(fmt(value))
    text = "" if value is None else str(value)
    return ltr(text) if kind in (CODE, DATE) and text else text


def _searchable(text: str) -> str:
    """Letters and digits folded like every other search, and no thousands commas."""
    return norm_ar(text).replace(",", "")


class ReportModel(TupleModel):
    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        kind = self.rows[index.row()][1]
        if kind in tokens.REPORT_ROW_BACKGROUND:
            if role == Qt.ItemDataRole.FontRole:
                font = QFont(QApplication.font())
                font.setBold(True)
                return font
            if role in (Qt.ItemDataRole.BackgroundRole, Qt.ItemDataRole.ForegroundRole):
                palette = QApplication.palette()
                dark = palette.color(QPalette.ColorRole.Base) == QColor(tokens.DARK["surface"])
                colors = tokens.DARK if dark else tokens.LIGHT
                if role == Qt.ItemDataRole.BackgroundRole:
                    return QBrush(QColor(colors[tokens.REPORT_ROW_BACKGROUND[kind]]))
                if kind == "grand":
                    cells = self.rows[index.row()][2]
                    if (len(cells) >= 3 and cells[1] == "صافي النتيجة" and index.column() == 2
                            and type(cells[2]) is int and cells[2]):
                        return QBrush(QColor(colors["success" if cells[2] > 0 else "danger"]))
                    return QBrush(QColor(colors["total_text"]))
        return super().data(index, role)


class ReportsPage(ListPage):
    cache_column_widths = True
    cache_sampled_column_widths = True
    model_class = ReportModel
    title = "التقارير"
    add_label = None               # reading and exporting only; the financial actions live in the treasury
    search_placeholder = "بحث في البنود (F2)"
    empty_message = "لا توجد قيود في هذه الفترة"
    filters_as_dropdown = True
    filters = list(income_statement.PERIODS) + [(CUSTOM, "فترة مخصصة")]
    columns = [("البند", lambda r: ""), ("المبلغ", lambda r: "")]

    def __init__(self, session):
        super().__init__(session)
        self._sync_controls()
        self._access_timer = QTimer(self, interval=500)
        self._access_timer.timeout.connect(self._check_access)

    def showEvent(self, event):
        self._check_access()
        super().showEvent(event)
        self._access_timer.start()

    def hideEvent(self, event):
        self._access_timer.stop()
        super().hideEvent(event)

    def extra_actions(self):
        self.print_report_btn = self.header_feature_action("report.document.print", "طباعة", self.print_report, "fa6-print", enabled=False)
        self.share_report_btn = self.header_feature_action("report.document.share", "إرسال", self.share_report, "fa6-share-nodes", enabled=False)
        self.export_csv_btn = self.header_feature_action("report.document.xlsx", "تصدير Excel", self.export_csv,
                                                         "fa6-file-excel", enabled=False)
        self.export_pdf_btn = self.header_feature_action("report.document.pdf", "تحميل PDF", self.export_pdf,
                                                         "fa6-file-pdf", enabled=False)
        actions = [self.export_csv_btn, self.export_pdf_btn, self.print_report_btn, self.share_report_btn]
        for button in actions:
            space_button_icon(button)
        return actions

    def extra_header(self) -> QWidget:
        self.table = None
        self._column_schema = None
        self._loaded_period = None
        self._loaded_scope = None
        self._exporting = False
        self._params = ("income", "", "", "", False)
        host = QWidget()
        self._controls_layout = QVBoxLayout(host)
        self._controls_layout.setContentsMargins(0, 0, 0, 0)
        self._controls_layout.setSpacing(0)
        row = self._report_controls = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self._controls_layout.addLayout(row)
        self._period_fallback = QHBoxLayout()
        self._period_fallback.setContentsMargins(0, 0, 0, 0)
        self._period_fallback.setSpacing(8)
        self._period_fallback.addStretch(1)
        self._controls_layout.addLayout(self._period_fallback)
        self._period_in_header = True
        self._period_timer = QTimer(self, interval=0, singleShot=True)
        self._period_timer.timeout.connect(self._arrange_report_period)
        self.report_combo = ReportPicker(self.session)
        self._fill_report_combo()
        self.account_combo = QComboBox()
        self._filled_for = None
        self.from_edit, self.to_edit = (DateEdit(optional=True, allow_future=True),
                                        DateEdit(optional=True, allow_future=True))
        self.range_labels = (muted("من"), muted("إلى"))
        self.compare_box = QCheckBox("مقارنة بالفترة السابقة")
        row.addWidget(muted("التقرير"))
        row.addWidget(self.report_combo)
        row.addWidget(self.account_combo)
        row.addWidget(self.range_labels[0])
        row.addWidget(self.from_edit)
        row.addWidget(self.range_labels[1])
        row.addWidget(self.to_edit)
        row.addWidget(self.compare_box)
        row.addStretch(1)
        self.notice = Notice()
        self.layout().addWidget(self.notice)
        self.report_combo.currentIndexChanged.connect(lambda _i: self._controls_changed())
        self.account_combo.currentIndexChanged.connect(lambda _i: self.reload())
        self.compare_box.toggled.connect(lambda _on: self.reload())
        self.from_edit.editingFinished.connect(self.reload)
        self.to_edit.editingFinished.connect(self.reload)
        return host

    def _fill_report_combo(self) -> None:
        """Group headers carry no data and cannot be picked, so currentData() is always a real report."""
        for group, keys in reports.GROUPS:
            self.report_combo.addItem(group)
            head = self.report_combo.model().item(self.report_combo.count() - 1)
            head.setEnabled(False)
            head.setData(QFont(self.report_combo.font().family(), weight=QFont.Weight.Bold),
                         Qt.ItemDataRole.FontRole)
            for key in keys:
                self.report_combo.addItem("   " + reports.TITLES[key], key)
        self.report_combo.setCurrentIndex(1)          # index 0 is the first group's header

    def _key(self) -> str:
        return self.report_combo.currentData()

    def _fill_params(self, key: str) -> None:
        """Accounts for the statement, partners for the partner statement; refilled only when the kind changes."""
        kind = reports.NEEDS_PARAM[key]
        if kind == self._filled_for:
            return
        choices = reports.param_choices(self.session.con, key)
        default = {"account": "1110", "group": "item", "purchase_group": "supplier", "bank": "all", "days": str(reports.DEFAULT_IDLE_DAYS)}.get(kind)
        with QSignalBlocker(self.account_combo):
            self.account_combo.clear()
            for value, label in choices:
                self.account_combo.addItem(label, value)
            self.account_combo.setCurrentIndex(max(0, self.account_combo.findData(default)))
        self._filled_for = kind

    def _clear_params(self):
        self._filled_for = None
        with QSignalBlocker(self.account_combo):
            self.account_combo.clear()
        self.account_combo.hide()

    def _sync_params(self, key):
        if key not in reports.NEEDS_PARAM:
            self.account_combo.hide()
            return
        try:
            if key in reports.available_keys(self.session.con, self.session.user):
                self._fill_params(key)
                self.account_combo.show()
                return
        except DatabaseFailure:
            pass
        self._clear_params()

    def _sync_controls(self) -> None:
        key = self._key()
        self._sync_params(key)
        self.compare_box.setVisible(key in COMPARABLE)
        custom = self.filter_key == CUSTOM
        for w in (self.from_edit, self.to_edit, *self.range_labels):
            w.setVisible(custom)
        if getattr(self, "filter_combo", None) is not None:
            self.filter_combo.setVisible(key != "suspended")
            if hasattr(self, "current_id"):
                self._update_responsive_layout()

    def place_filter_combo(self, combo) -> None:
        self._report_controls.insertWidget(2, combo)

    def _arrange_filters(self, available: int) -> None:
        # Defer layout mutations until Qt finishes the current resize or visibility change.
        self._period_timer.start()

    def _arrange_report_period(self) -> None:
        row, combo = self._report_controls, self.filter_combo
        widgets = [row.itemAt(i).widget() for i in range(row.count())]
        widgets = [w for w in widgets if w is not None and w is not combo and not w.isHidden()]
        widths = sum(w.sizeHint().expandedTo(w.minimumSizeHint()).width() for w in widgets)
        needed = widths + combo.sizeHint().expandedTo(combo.minimumSizeHint()).width() + row.spacing() * len(widgets)
        room = max(0, self.width() - 2 * tokens.LAYOUT["page_margin"])
        visible = not combo.isHidden()
        joined = not visible or needed <= room
        if joined != self._period_in_header:
            self._period_in_header = joined
            # Both layouts own the same header widget; no live widget reparenting.
            source, target = (self._period_fallback, row) if joined else (row, self._period_fallback)
            source.removeWidget(combo)
            target.insertWidget(2 if joined else 0, combo)
        spacing = 0 if joined else row.spacing()
        if self._controls_layout.spacing() != spacing:
            self._controls_layout.setSpacing(spacing)

    def open_due_report(self, key):
        if key not in ("credit_aging", "supplier_aging"):
            raise ValueError("تقرير الاستحقاق غير معروف")
        with QSignalBlocker(self.report_combo):
            self.report_combo.setCurrentIndex(self.report_combo.findData(key))
        self._sync_controls()
        with QSignalBlocker(self.account_combo), QSignalBlocker(self.from_edit), QSignalBlocker(self.to_edit):
            self.account_combo.setCurrentIndex(self.account_combo.findData("due"))
            today = date.today().isoformat()
            self.from_edit.setText(today)
            self.to_edit.setText(today)
        self.open_filter(CUSTOM)

    def _controls_changed(self) -> None:
        self._sync_controls()
        self.reload()

    def set_filter(self, key) -> None:
        self.filter_key = key
        self._sync_controls()
        super().set_filter(key)

    def reload(self, keep_id: int | None = None) -> None:
        self._check_access()
        # Read the controls on the UI thread: fetch runs on a worker.
        self._params = (self._key(), self.account_combo.currentData() or "", self.from_edit.text(), self.to_edit.text(),
                        self.compare_box.isChecked() and self._key() in COMPARABLE)
        self._loaded_scope = None
        self.notice.show_message("")
        self._sync_document_buttons()
        super().reload(keep_id)

    def can_edit(self) -> bool:
        """False, so a double click or Ctrl+N on a report line cannot open a financial dialog."""
        return False

    def can_view(self, con=None) -> bool:
        return self.session.can("reports.view", con)

    def _range(self, filter_key: str, from_text: str, to_text: str) -> tuple[str, str]:
        if filter_key == CUSTOM:
            return from_text, to_text
        return income_statement.period_range(filter_key)

    def _covers(self, table) -> bool:
        if table is None:
            return False
        try:
            reports.require_table(self.session.con, self.session.user, table)
        except (ReportError, ClosedDatabase):
            return False
        return True

    def _drop_table(self, message):
        self.table = None
        self._column_schema = None
        self._loaded_period = None
        self._loaded_scope = None
        self._sync_document_buttons()
        self.model.beginResetModel()
        self.model.columns = self.columns[:]
        self.model.rows = []
        self.model.endResetModel()
        self._configure_column_sizing(0)
        self.hide_preview()
        for layout in (self.preview_layout, self.preview_footer_layout):
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().hide()
                    item.widget().deleteLater()
        self._action_groups.clear()
        self.preview_title.setText("المعاينة")
        self.preview_subtitle.clear()
        self.preview_subtitle.hide()
        self.preview_footer.hide()
        self.more_btn.hide()
        self.export_csv_btn.setEnabled(False)
        self.export_pdf_btn.setEnabled(False)
        self.count_label.setText(message)
        self.empty_label.setText(message)
        self.empty_label.show()

    def _check_access(self):
        self.report_combo.refresh_access()
        self._sync_params(self._key())
        if self.table is not None and not self._covers(self.table):
            self._drop_table("لم تعد تملك صلاحية عرض هذا التقرير")
        elif self._loaded_scope is not None:
            self._sync_document_buttons()

    def _guarded(self, table) -> bool:
        if self._covers(table):
            return True
        self._check_access()
        refuse(self, "لم تعد تملك صلاحية عرض هذا التقرير أو تصديره.", "التقارير")
        return False

    def fetch(self, con, query, filter_key, offset):
        rows = _Rows()
        if offset:
            return rows
        if not self.can_view(con):
            rows.error = "لا تملك صلاحية الاطلاع على التقارير"
            return rows
        key, account, from_text, to_text, compare = self._params
        try:
            start, end = self._range(filter_key, from_text, to_text)
            table = reports.build_for(con, self.session.user, key, start, end, account, compare)
        except ReportError as e:
            rows.error = str(e)
            return rows
        text = _searchable(query or "")
        data = [(i, kind, cells) for i, (kind, cells) in enumerate(table.rows, start=1)]
        if text:
            # The search sees what the screen shows: 12,345.67 and not the stored piasters.
            data = [r for r in data if r[1] != "line"
                    or any(text in _searchable(_cell_text(r[2][i], k)) for i, k in enumerate(table.kinds))]
        rows.extend(data)
        rows.table = table
        rows.period = (start, end)
        rows.scope = internal_documents.ReportScope(key, start, end, account if key in reports.NEEDS_PARAM else "", compare)
        return rows

    def _apply_columns(self, table) -> None:
        indent = table.key == "income"
        schema = (table.key, table.headers, table.kinds, table.stretch, indent)
        if self.cache_column_widths and schema == self._column_schema:
            return
        cols = []
        wide = len(table.headers) > WIDE_REPORT_COLUMNS
        for i, (header, kind) in enumerate(zip(table.headers, table.kinds, strict=True)):
            pad = i == table.stretch and indent
            if wide and len(header.split()) >= 3:       # a long heading wraps so its narrow figures keep their room
                head, _, last = header.rpartition(" ")
                header = f"{head}\n{last}"
            cols.append((header, lambda r, i=i, k=kind, pad=pad: (_INDENT[r[1]] if pad else "") + _cell_text(r[2][i], k)))
        self.model.beginResetModel()
        self.model.columns = cols
        self.model.rows = []
        self.model.endResetModel()
        self._column_schema = schema
        header = self.view.horizontalHeader()
        self._default_min_section = getattr(self, "_default_min_section", header.minimumSectionSize())
        # Qt's default 90 px floor would squeeze the stretch column of a wide report below its content.
        header.setMinimumSectionSize(WIDE_REPORT_MIN_SECTION if len(table.headers) > WIDE_REPORT_COLUMNS
                                     else self._default_min_section)
        header.setMinimumHeight(WRAPPED_HEADER_HEIGHT if any("\n" in c[0] for c in cols) else 0)
        self._configure_column_sizing(table.stretch)

    def _fit_columns(self) -> None:
        super()._fit_columns()
        if self.table is None or len(self.table.headers) <= WIDE_REPORT_COLUMNS or not self.view.isVisible():
            return
        # A stretched name column is squeezed to the floor once the figures overflow; keep it readable and scroll.
        header, name = self.view.horizontalHeader(), self.table.stretch
        others = sum(header.sectionSize(i) for i in range(header.count()) if i != name)
        if self.view.viewport().width() - others < WIDE_REPORT_NAME_WIDTH:
            header.setSectionResizeMode(name, QHeaderView.ResizeMode.Fixed)
            header.resizeSection(name, WIDE_REPORT_NAME_WIDTH)
        else:
            header.setSectionResizeMode(name, QHeaderView.ResizeMode.Stretch)

    def _on_fetch_done(self, rows, err, keep_id, gen) -> None:
        if gen != self._fetch_gen:
            return
        if rows is None or err or rows.table is None:
            self._drop_table((rows.error if rows is not None else "") or "تعذّر تحميل البيانات")
            return
        if not self._covers(rows.table):
            self._drop_table("لم تعد تملك صلاحية عرض هذا التقرير")
            return
        if self.table is not None and self.table.key != rows.table.key:
            self.hide_preview()
            keep_id = None
        self.table = rows.table
        self._loaded_period = rows.period
        self._loaded_scope = rows.scope
        self._apply_columns(self.table)
        super()._on_fetch_done(rows, err, keep_id, gen)
        self.export_csv_btn.setEnabled(self.table is not None and not self._exporting)
        self.export_pdf_btn.setEnabled(self.table is not None and not self._exporting)
        self._sync_document_buttons()

    def total(self) -> str:
        if not self.can_view():
            return "لا تملك صلاحية الاطلاع على التقارير"
        locked = ledger.locked_through(self.session.con)
        parts = [self.table.title, reports.headline(self.table)] if self.table else []
        if locked:
            parts.append(f"الفترة مقفلة حتى {ltr(locked)}")
        # Search hides lines only; the section and total rows keep the amounts of the whole report.
        searching = " · الإجماليات للتقرير كاملًا لا لنتائج البحث" if self.search.text().strip() else ""
        return " · ".join(p for p in parts if p) + searching

    def show_preview_id(self, row_id: int) -> None:
        if not self._covers(self.table):
            self._check_access()
            return
        super().show_preview_id(row_id)
        self._check_access()

    def build_preview(self, row_id: int) -> None:
        if not self._covers(self.table):
            return
        row = next((r for r in self.model.rows if r[0] == row_id), None)
        if row is None or self.table is None:
            return
        cells = row[2]
        name = next((c for c, k in zip(cells, self.table.kinds, strict=True) if k == "text" and c), "")
        self.heading(str(name) or self.table.title, ltr(str(cells[0])) if cells and cells[0] else "")
        self.summary_section("التفاصيل", "cash")
        self.summary_details([(h, _cell_text(v, k)) for h, v, k in zip(self.table.headers, cells, self.table.kinds,
                                                                       strict=True)])

    def _run_export(self, work, on_ok=None) -> None:
        """Run work(reader) off the UI thread; failures show on the count label instead of escaping the slot."""
        if self._exporting:
            return
        self._set_exporting(True)

        def done(result, err):
            try:
                self._check_access()
                if not err and on_ok is not None:
                    on_ok(result)
            except Exception as e:
                err = str(e) or type(e).__name__
            finally:
                self._set_exporting(False)
            if err:
                self.count_label.setText(f"تعذّر التصدير: {err}")

        run_async(work, done, self, self.session.con)

    def _set_exporting(self, busy: bool) -> None:
        self._exporting = busy
        self.export_csv_btn.setEnabled(not busy and self.table is not None)
        self.export_pdf_btn.setEnabled(not busy and self.table is not None)
        self._sync_document_buttons()

    def _sync_document_buttons(self):
        ready = self._loaded_scope is not None and self.table is not None and not self._exporting
        self.print_report_btn.setEnabled(ready)
        channels, reason = printing.internal_sharing_status(self.session) if ready else ((), "التقرير غير جاهز")
        self.share_report_btn.setEnabled(ready and bool(channels))
        tip = "إرسال عبر " + " أو ".join(channels) if channels else reason
        self.share_report_btn.setToolTip(tip)
        self.share_report_btn.setAccessibleDescription(tip)

    def _document_action(self, share):
        from morv.infra.email_documents import Ref

        scope, displayed = self._loaded_scope, self.table
        if scope is None or self._exporting or not self._guarded(displayed):
            return
        self.notice.show_message("")
        if share and not users.is_active_manager(self.session.con, self.session.user):
            self.notice.show_message("مشاركة التقارير الداخلية للمدير فقط")
            return
        if self.search.text().strip():
            self.notice.show_message("امسح البحث أولًا: المستند يشمل التقرير الكامل للفترة، لا نتائج البحث فقط")
            return
        if share:
            channels, reason = printing.internal_sharing_status(self.session)
            if not channels:
                self._sync_document_buttons()
                self.notice.show_message(reason, "warn")
                return
        gen = self._fetch_gen
        actor = self.session.user

        def use(table):
            def load():
                if (gen != self._fetch_gen or scope != self._loaded_scope or self.search.text().strip()):
                    raise ValueError("تغير نطاق التقرير؛ أعد تحديد الإجراء")
                fresh = internal_documents.report_table(self.session.con, actor, scope)
                if fresh != table:
                    raise ValueError("تغيرت بيانات التقرير؛ حدّث التقرير")
                return fresh, print_doc.a4_identity(shop.load(self.session.con))

            try:
                if scope.key != "journal" and table != displayed:
                    raise ValueError("تغيرت بيانات التقرير؛ حدّث التقرير")
                if share:
                    _, _, review = printing.reviewed_snapshot(load)
                    ref = Ref("internal_report", 1, report_scope=scope)
                    entries = printing.reviewed_sharing_entries(self, self.session, review, email_ref=ref)
                    if entries:
                        printing.popup_document_entries(self.share_report_btn, entries)
                    else:
                        self._sync_document_buttons()
                        self.notice.show_message("تعذّر تجهيز قناة إرسال لهذا التقرير؛ راجع الإعدادات والصلاحيات", "warn")
                else:
                    printing.reviewed_report_actions(self, load, actor.display_name).print_document()
            except (ValueError, LookupError, ClosedDatabase, printing.PrintError) as error:
                self.notice.show_message(str(error))

        if scope.key == "journal":
            self._run_export(lambda con: internal_documents.report_table(con, actor, scope), use)
        else:
            use(displayed)

    def print_report(self):
        self._document_action(False)

    def share_report(self):
        self._document_action(True)

    def _export_with(self, path, render) -> None:
        if self._exporting or not self._guarded(self.table):
            return
        actor = self.session.user

        def publish(table):
            try:
                reports.export_for(self.session.con, actor, table, path, render)
            except ReportError as exc:
                self._check_access()
                refuse(self, str(exc), "التقارير")
            except printing.PrintError as exc:
                self.notice.show_message(str(exc))

        if self.table.key != "journal":
            publish(self.table)
            return
        start, end = self._loaded_period
        self._run_export(lambda con: reports.build_for(con, actor, "journal", start, end, full=True), publish)

    def export_csv_to(self, path: str) -> None:
        if not self._guarded(self.table):
            return
        if self.table.key != "journal":
            self._export_with(path, reports.to_csv)
            return
        start, end = self._loaded_period
        actor = self.session.user
        self._run_export(lambda con: reports.journal_csv_for(con, actor, start, end, path))

    def export_pdf_to(self, path: str) -> None:
        def render(table, target):
            identity = shop.load(self.session.con)
            operator = self.session.user.display_name
            printing.render_report(self, table, lambda: report_export.export_pdf(
                table, target, shop=identity, operator=operator))

        self._export_with(path, render)

    def export_xlsx_to(self, path: str) -> None:
        self._export_with(path, lambda table, target: report_export.export_xlsx(
            table, target, shop=shop.load(self.session.con), operator=self.session.user.display_name))

    def export_csv(self) -> None:
        if not self._guarded(self.table):
            return
        path, selected = QFileDialog.getSaveFileName(self, "تصدير التقرير", f"{self.table.title}.xlsx",
                                                      "Excel (*.xlsx);;CSV (*.csv)")
        if not path:
            return
        suffix = Path(path).suffix.lower()
        if suffix not in (".xlsx", ".csv"):
            suffix = ".csv" if selected == "CSV (*.csv)" else ".xlsx"
            path += suffix
        if suffix == ".csv":
            self.export_csv_to(path)
        else:
            self.export_xlsx_to(path)

    def export_pdf(self) -> None:
        if not self._guarded(self.table):
            return
        path, _ = QFileDialog.getSaveFileName(self, "حفظ التقرير", f"{self.table.title}.pdf", "PDF (*.pdf)")
        if path:
            self.export_pdf_to(path)
