"""Review the contract account and posted receipts with the shared account controls."""
from contextlib import nullcontext

from PySide6.QtCore import QDate, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QTabBar, QSizePolicy

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import installment_view, reports, shared_documents, shop, users
from morv.infra.db.connection import DatabaseFailure, read_snapshot
from morv.infra.email_documents import Ref
from morv.ui import print_doc, printing, theme, tokens
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.document_table import AccountFiltersMixin, PagedDocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.table_sort import DateHeaderOrder
from morv.ui.widgets import field, muted
from morv.ui.workers import run_async


class _StatementModel(TupleModel):
    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and index.column() == 5 and role == Qt.ItemDataRole.ForegroundRole:
            key = {"ok": "success", "danger": "danger", "warn": "warn"}.get(self.rows[index.row()].tone)
            if key:
                return QBrush(QColor(theme.current_colors()[key]))
        return super().data(index, role)


class InstallmentReceiptsDialog(AccountFiltersMixin, printing.AccountReportActionsMixin,
                                PagedDocumentTableDialog):
    release_on_close = True

    def __init__(self, session, contract_id, parent=None):
        super().__init__("كشف حساب العقد", parent)
        self.session, self.contract_id, self.offset = session, contract_id, 0
        self._data, self._params = None, None
        self._loading, self._pending = False, False
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.phone_label = muted("")
        self.phone_label.setWordWrap(False)
        self.header.layout().insertWidget(1, self.phone_label)
        self.phone_label.hide()
        self.metrics = self.add_document_metrics(
            [(caption, "—") for caption in ("إجمالي الأقساط", "المحصّل", "المتبقي")],
            columns=3, adaptive=True)
        for label in self.metrics.values():
            label.parentWidget().setToolTip("إجمالي العقد الحالي لا يتغير بتصفية السجلات")
        self.tabs = QTabBar()
        self.tabs.addTab("الأقساط وحالة السداد")
        self.tabs.addTab("التحصيلات")
        self.tabs.setExpanding(False)
        self.body.addWidget(self.tabs)
        self.init_account_filters(allow_future=True)
        self._due_date_maximum = self.date_from.maximumDate()
        self.body.addWidget(AdaptiveFields([
            field("البحث", self.search), field("الفترة الزمنية", self.period_filter),
        ], max_columns=2, column_weights=(4, 2),
            minimum_width=tokens.LAYOUT["filter_min"], fit_individual_columns=True))
        self.body.addWidget(self.dates)
        self.count = muted("")
        self.body.addWidget(self.count)
        self.model = TupleModel([
            ("التاريخ والوقت", self.receipt_date),
            ("رقم الإيصال", lambda doc: ltr(doc.number)),
            ("طريقة الدفع", lambda doc: installment_view.METHOD_LABELS[doc.method]),
            ("المبلغ المحصّل", lambda doc: ltr(fmt(doc.amount))),
        ])
        self.view = self.read_only_table(self.model, self.body, {0: 2, 1: 2, 2: 2, 3: 2},
                                         multiline_rows=True)
        self.statement_model = _StatementModel([
            ("القسط", lambda row: ltr(str(row.no))),
            ("الاستحقاق", lambda row: ltr(row.due_date)),
            ("المبلغ", lambda row: ltr(fmt(row.amount))),
            ("المسدّد", lambda row: ltr(fmt(row.paid))),
            ("المتبقي", lambda row: ltr(fmt(row.remaining))),
            ("الحالة", lambda row: row.status),
        ])
        self.statement_view = self.read_only_table(self.statement_model, self.body,
                                                   {0: 1, 1: 2, 2: 2, 3: 2, 4: 2, 5: 2})
        self.date_order = DateHeaderOrder(self.view, (0,), self.reset_filter)
        self.statement_order = DateHeaderOrder(self.statement_view, (1,), self.reset_filter)
        self.init_account_actions()
        self.add_page_footer(self.print_button, extra_actions=(self.download_button,),
                             compact=True, close_primary=False, grow_only=True)
        self.search_timer = QTimer(self, singleShot=True, interval=200)
        self.search_timer.timeout.connect(self.reset_filter)
        self.search.textChanged.connect(self._search_changed)
        self.period_filter.currentIndexChanged.connect(self.reset_filter)
        self.date_from.textChanged.connect(self.reset_filter)
        self.date_to.textChanged.connect(self.reset_filter)
        self.tabs.currentChanged.connect(self.change_tab)
        self.view.doubleClicked.connect(lambda _index: self.print_selected())
        self.change_tab(0)

    @staticmethod
    def receipt_date(doc):
        day = ltr(doc.day)
        if not doc.at:
            return day
        if doc.at[:10] == doc.day:
            return day + " " + ltr(doc.at[11:])
        return day + "\n" + "سُجل: " + ltr(doc.at)

    def _history_table(self):
        return self.view if self.tabs.currentIndex() == 1 else self.statement_view

    def change_tab(self, index):
        receipts = index == 1
        today = QDate.currentDate()
        # Never silently apply a future due-date range to posted receipts.
        with QSignalBlocker(self.period_filter), QSignalBlocker(self.date_from), QSignalBlocker(self.date_to):
            if receipts and any(edit.date() > today for edit in (self.date_from, self.date_to)):
                self.period_filter.setCurrentIndex(self.period_filter.findData("all"))
                for edit in (self.date_from, self.date_to):
                    if edit.date() > today:
                        edit.setText(today.toString(Qt.DateFormat.ISODate))
            maximum = today if receipts else self._due_date_maximum
            for edit in (self.date_from, self.date_to):
                edit.setMaximumDate(maximum)
        self.view.setVisible(receipts)
        self.statement_view.setVisible(not receipts)
        self.search.setToolTip("رقم الإيصال أو تاريخه أو طريقة الدفع" if receipts else
                               "رقم القسط أو تاريخ الاستحقاق أو حالة السداد")
        self.reset_filter()
        if self.isVisible():
            self._history_fit_timer.start(0)

    def _search_changed(self, *_args):
        self.search_timer.start()
        self._history_table().clearSelection()
        self._enable_statement_actions(False)

    def reset_filter(self, *_args):
        self.search_timer.stop()
        self.offset = 0
        self.dates.setVisible(self.period_filter.currentData() == "custom")
        self.reload()

    def _selection_scope(self):
        start, end = self._period()
        receipts = self.tabs.currentIndex() == 1
        order = self.date_order if receipts else self.statement_order
        return receipts, shared_documents.AccountScope(
            start=start, end=end, query=self.search.text(), oldest=order.oldest), self.offset

    def _receipt_page(self, con, scope, offset, *, limit=100):
        return installment_view.payment_receipts(con, self.session.user, self.contract_id,
            offset=offset, limit=limit, oldest=scope.oldest, start=scope.start,
            end=scope.end, query=scope.query)

    def _fetch_register(self, con, params):
        receipts, scope, offset = params
        with nullcontext() if con.in_transaction else read_snapshot(con):
            users.require(con, self.session.user, "installments.manage", ValueError)
            view = installment_view.collection_view(con, self.contract_id)
            if receipts:
                rows = self._receipt_page(con, scope, offset)
                more = len(rows) == self.PAGE_SIZE and bool(
                    self._receipt_page(con, scope, offset + self.PAGE_SIZE, limit=1))
            else:
                rows = shared_documents.installment_statement_rows(view, scope)
                more = False
            return view, rows, more

    def reload(self):
        self._data = None
        self.view.clearSelection()
        self.statement_view.clearSelection()
        self.model.reset_rows([])
        self.statement_model.reset_rows([])
        self._enable_statement_actions(False)
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        if self._loading:
            self._pending = True
            return
        self._loading = True
        self.notice.show_message("")
        self.count.setText("جارٍ تحميل العمليات…")
        params = self._selection_scope()

        def fetch(con):
            return self._fetch_register(con, params)

        def loaded(data, error):
            self._loading = False
            if self._pending:
                self._pending = False
                self.reload()
                return
            if error:
                for label in self.metrics.values():
                    label.setText("—")
                self.notice.show_message("تعذّر تحميل الحساب: " + error)
                self.count.setText("تعذّر تحميل العمليات")
                self.previous.hide()
                self.next.hide()
                return
            view, rows, more = data
            title = "كشف حساب العقد — " + view.customer_name + " · " + ltr(view.number)
            self.title_label.setText(title)
            self.title_label.setToolTip(title)
            self.phone_label.setText(ltr(view.customer_mobile))
            self.phone_label.setVisible(bool(view.customer_mobile))
            for label, value in zip(self.metrics.values(), (
                    sum(r.amount for r in view.rows), view.paid_total, view.remaining_total), strict=True):
                text = ltr(fmt(value))
                label.setText(text)
                label.setWordWrap(False)
                label.setToolTip(text)
            self._data, self._params = data, params
            if params[0]:
                self.set_page_records(rows, "لا توجد إيصالات متاحة")
                self.next.setEnabled(more)
                multiple = self.offset > 0 or more
                self.previous.setVisible(multiple)
                self.next.setVisible(multiple)
            else:
                self.statement_model.reset_rows(rows)
                self.statement_view.columns.schedule()
                self.count.setText(f"{len(rows)} قسط" if rows else "لا توجد أقساط مطابقة")
                self.previous.hide()
                self.next.hide()
            if not self.search_timer.isActive():
                self._refresh_sharing()
            self.update_selection()
            if self.isVisible():
                self._history_fit_timer.start(0)

        run_async(fetch, loaded, self, self.session.con)

    def update_selection(self, *_args):
        self._enable_statement_actions(self._data is not None and not self._loading
                                       and not self.search_timer.isActive())

    def _statement_context(self):
        data, params = self._data, self._params
        if data is None or self._loading or self.search_timer.isActive():
            raise ValueError("حدّث الحساب أولًا")
        receipts, scope, _offset = params
        ref = None if receipts else Ref("installment_schedule", self.contract_id, account_scope=scope)

        def load():
            if self._data is not data or self._selection_scope() != params or self._loading:
                raise ValueError("تغير اختيار الكشف؛ أعد تنفيذ الإجراء")
            with read_snapshot(self.session.con):
                current = self._fetch_register(self.session.con, params)
                if current != data:
                    raise ValueError("تغير الحساب؛ حدّث البيانات ثم أعد تنفيذ الإجراء")
                view = current[0]
                if receipts:
                    records, offset = [], 0
                    while True:
                        page = self._receipt_page(self.session.con, scope, offset)
                        records.extend(page)
                        if len(page) < self.PAGE_SIZE:
                            break
                        offset += self.PAGE_SIZE
                    rows = tuple(("line", (self.receipt_date(r), r.number,
                        installment_view.METHOD_LABELS[r.method], r.amount)) for r in records)
                    rows += (("grand", ("", "", "إجمالي التحصيلات المعروضة", sum(r.amount for r in records))),)
                    table = reports.Table("installment_receipts", "سجل تحصيلات العقد " + view.number,
                        f"{view.customer_name} · {scope.start or 'بداية المدة'} — {scope.end or 'نهاية المدة'}",
                        ("التاريخ والوقت", "رقم الإيصال", "طريقة الدفع", "المبلغ المحصّل"),
                        (reports.TEXT, reports.CODE, reports.TEXT, reports.MONEY), rows, stretch=0)
                else:
                    table = shared_documents.installment_statement_table(view, scope)
                return table, print_doc.a4_identity(shop.load(self.session.con))

        return load, ref

    def print_selected(self):
        record = self.selected()
        if (record is None or self.tabs.currentIndex() != 1 or self._data is None or self._loading
                or self.search_timer.isActive()):
            return
        data, params = self._data, self._params

        def load():
            with read_snapshot(self.session.con):
                if (self._data is not data or self._selection_scope() != params
                        or self._fetch_register(self.session.con, params) != data):
                    raise ValueError("تغير الحساب؛ حدّث البيانات")
                try:
                    fresh = installment_view.payment_receipt(self.session.con, self.session.user, record.id)
                except installment_view.ReceiptError as error:
                    raise ValueError(str(error)) from error
                if fresh != record:
                    raise ValueError("تغير الإيصال؛ حدّث البيانات")
                return printing.receipt_document(fresh), print_doc.receipt_identity(shop.load(self.session.con))

        try:
            printing.open_reviewed_document(self, self.session, load,
                email_ref=Ref(record.kind, record.id), whatsapp_ref=(record.kind, record.id, record.customer_id))
        except (ValueError, LookupError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
