"""One permission-scoped account register for customers and suppliers."""
from datetime import date

from PySide6.QtCore import QSignalBlocker, QTimer, Qt
from PySide6.QtWidgets import QComboBox, QDialog, QLineEdit, QSizePolicy

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import party_account, party_ledger, shared_documents, shop
from morv.infra.db.connection import DatabaseFailure, read_snapshot
from morv.infra.email_documents import Ref
from morv.ui import icons, print_doc, printing, tokens
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.customer_statement_dialog import PartyStatementPanel
from morv.ui.document_table import PagedDocumentTableDialog
from morv.ui.modal import Modal
from morv.ui.party_account_documents import open_record
from morv.ui.sales_presentation import PAYMENT_LABELS
from morv.ui.table_model import TupleModel
from morv.ui.table_sort import DateHeaderOrder
from morv.ui.widgets import (DateEdit, danger_button, field, icon_button, menu_button, muted,
                             primary_button)
from morv.ui.workers import run_async


def _operation(row):
    if not row.method or row.kind == "installment_contract":
        return row.label
    methods = " + ".join(PAYMENT_LABELS.get(method, method) for method in row.method.split(","))
    return f"{row.label} · {methods}"


def _amount(value, *, supplier=False):
    if value is None:
        return "غير متاح"
    if value < 0:
        return ltr(fmt(-value)) + (" مدين" if supplier else " للعميل")
    if value and supplier:
        return ltr(fmt(value)) + " للمورد"
    return ltr(fmt(value))


class PartyStatementDialog(Modal):
    release_on_close = True

    def __init__(self, session, party, party_id, name, parent=None, *, mobile=""):
        super().__init__("كشف حساب الآجل" if party == "customer" else "كشف حساب المورد", parent, size="table")
        self.statement_panel = PartyStatementPanel(session, party, party_id, name, self.notice, mobile=mobile)
        self.body.addWidget(self.statement_panel, 1)
        self.statement_button = icon_button("معاينة كشف الحساب", "fa6-eye")
        self.statement_button.clicked.connect(self.statement_panel.open_document)
        self.add_footer_widget(self.statement_button)
        self.add_close_footer()


class PartyAccountDialog(PagedDocumentTableDialog):
    release_on_close = True

    def __init__(self, session, party, party_id, name, parent=None):
        super().__init__("حساب العميل" if party == "customer" else "حساب المورد", parent)
        self.session, self.party, self.party_id = session, party, party_id
        self.name, self.mobile = name, ""
        self.offset, self.changed = 0, False
        self._loading, self._pending = False, False
        self._data, self._params, self._types = None, None, {}
        self.account_title = self.title_label.text()
        self.title_label.setText(self.account_title + " — " + name)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.phone_label = muted("")
        self.phone_label.setWordWrap(False)
        self.header.layout().insertWidget(1, self.phone_label)
        self.phone_label.hide()
        self.period_captions = ("رصيد أول المدة", "مدين الفترة", "دائن الفترة", "الرصيد الختامي")
        captions = (("الآجل", "التقسيط", "العربون", "إجمالي المستحق")
                    if party == "customer" else ("رصيد المورد الحالي",))
        entries = [(caption, "—") for caption in captions]
        if party == "supplier":
            entries += [(caption, "—") for caption in self.period_captions]
        metrics = self.add_document_metrics(entries, columns=len(entries), adaptive=True)
        self.metrics = {caption: metrics[caption] for caption in captions}
        for label in self.metrics.values():
            label.parentWidget().setToolTip("الرصيد الحالي لا يتغير بتصفية المستندات")
        self.period_metrics = ({caption: metrics[caption] for caption in self.period_captions}
                               if party == "supplier" else {})
        self.search = QLineEdit()
        self.search.setPlaceholderText("بحث عن مستند…")
        self.search.setToolTip("رقم المستند أو مرجعه أو ملاحظاته")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("fa6-magnifying-glass", tokens.ICON_MUTED, 16),
                              QLineEdit.ActionPosition.LeadingPosition)
        self.mode_filter = QComboBox()
        default_mode = "all" if party == "customer" else "2110"
        self.mode_filter.addItem(party_ledger.MODES[default_mode], default_mode)
        self.kind_filter = QComboBox()
        self.kind_filter.addItem("جميع العمليات", "")
        self.period_filter = QComboBox()
        for key, label in (("all", "جميع التواريخ"), ("today", "اليوم"), ("month", "هذا الشهر"),
                           ("previous", "الشهر السابق"), ("custom", "فترة مخصصة")):
            self.period_filter.addItem(label, key)
        self.body.addWidget(AdaptiveFields([
            field("نوع الحساب", self.mode_filter), field("نوع العملية", self.kind_filter),
            field("البحث", self.search), field("الفترة الزمنية", self.period_filter),
        ], max_columns=4, column_weights=(2, 2, 4, 2),
            minimum_width=tokens.LAYOUT["filter_min"], fit_individual_columns=True))
        self.date_from, self.date_to = DateEdit(), DateEdit()
        self.date_from.setText(date.today().replace(day=1).isoformat())
        self.date_to.setText(date.today().isoformat())
        self.dates = self.fields([("من تاريخ", self.date_from), ("إلى تاريخ", self.date_to)])
        self.body.addWidget(self.dates)
        self.dates.hide()
        if not self.period_metrics:
            self.period_metrics = self.add_document_metrics(
                [(caption, "—") for caption in self.period_captions], columns=4, adaptive=True)
        self.period_summary = next(iter(self.period_metrics.values())).parentWidget()
        self._show_period(None)
        self.count = muted("")
        self.body.addWidget(self.count)
        self.model = TupleModel(self._columns(default_mode), column_alignments=self._alignments(default_mode))
        self.view = self.read_only_table(self.model, self.body, {0: 2, 1: 3, 2: 4, 3: 2, 4: 2, 5: 2},
                                         multiline_rows=True)
        self.date_order = DateHeaderOrder(self.view, (0,), self.reset_filter)
        self.contract_button = menu_button("مستندات العقد", [
            ("العقد", lambda: self.preview_selected(contract_kind="installment_contract"), True),
            ("جدول الأقساط الأصلي", lambda: self.preview_selected(contract_kind="installment_original_schedule"), True),
            ("العقد والجدول", lambda: self.preview_selected(contract_kind="installment_bundle"), True),
            ("كشف حالة السداد", lambda: self.preview_selected(contract_kind="installment_schedule"), True),
        ], "fa6-eye")
        self.print_button = primary_button("طباعة", "fa6-print", readable_disabled_icon=True)
        self.print_button.clicked.connect(self.print_statement)
        self.download_button, self.download_actions = printing.document_menu(
            self, "تحميل", "fa6-download", printing.report_download_entries(self.save_statement, single_page=False))
        self.download_button.menu().aboutToShow.connect(self._refresh_download_options)
        self.send_button, self.send_actions = None, {}
        self.reverse_btn = danger_button("عكس المستند")
        self.reverse_btn.clicked.connect(self.reverse_selected)
        close = self.add_page_footer(self.print_button, extra_actions=(self.download_button,),
                                     compact=True, close_primary=False, grow_only=True)
        self.footer_layout.removeWidget(close)
        self.add_footer_widget(self.contract_button, trailing=True)
        self.add_footer_widget(self.reverse_btn, trailing=True)
        self.add_footer_widget(close, trailing=True)
        self.contract_button.hide()
        self.search_timer = QTimer(self, singleShot=True, interval=200)
        self.search_timer.timeout.connect(self.reset_filter)
        self.search.textChanged.connect(self._search_changed)
        self.mode_filter.currentIndexChanged.connect(self.change_mode)
        self.kind_filter.currentIndexChanged.connect(self.reset_filter)
        self.period_filter.currentIndexChanged.connect(self.reset_filter)
        self.date_from.textChanged.connect(self.reset_filter)
        self.date_to.textChanged.connect(self.reset_filter)
        self.view.doubleClicked.connect(lambda _index: self.preview_selected())
        self.reload()

    def _show_period(self, period):
        values = () if period is None else (period.opening, period.debit_total, period.credit_total, period.closing)
        for i, label in enumerate(self.period_metrics.values()):
            if period is not None:
                value = ltr(fmt(values[i]))
                label.setText(value)
                label.setWordWrap(False)
                label.setToolTip(value)
            label.parentWidget().setVisible(period is not None)
        group = self.period_summary.parentWidget()
        if self.party == "customer":
            group.setVisible(period is not None)

    @staticmethod
    def _alignments(mode):
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter
        center = Qt.AlignmentFlag.AlignCenter
        return (center, center, right, right, center, center) if mode == "all" else (
            center, center, right, right, right, right)

    def _columns(self, mode):
        common = [("التاريخ", lambda row: ltr(row.day)),
                  ("رقم المستند", lambda row: ltr(row.number))]
        if mode == "all":
            return common + [("العملية", _operation), ("قيمة المستند", lambda row: ltr(fmt(row.amount))),
                             ("نوع الحساب", lambda row: self._types.get(row.key, "—")),
                             ("الحالة", lambda row: row.state)]
        return common + [("العملية", lambda row: row.label),
                         ("مدين", lambda row: ltr(fmt(row.debit)) if row.debit else "—"),
                         ("دائن", lambda row: ltr(fmt(row.credit)) if row.credit else "—"),
                         ("الرصيد", lambda row: ltr(fmt(row.balance)))]

    def change_mode(self, *_args):
        with QSignalBlocker(self.kind_filter):
            self.kind_filter.setCurrentIndex(0)
        self.reset_filter()

    def _selected_document(self):
        row = self.selected()
        return row.document if isinstance(row, party_ledger.Movement) else row

    def _search_changed(self, *_args):
        self.search_timer.start()
        self.view.clearSelection()
        self._enable_statement_actions(False)

    def reset_filter(self, *_args):
        self.search_timer.stop()
        self.offset = 0
        self.dates.setVisible(self.period_filter.currentData() == "custom")
        self.reload()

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

    def reload(self):
        self._data = None
        self._show_period(None)
        self.view.clearSelection()
        self.model.reset_rows([])
        self.update_selection()
        if self._loading:
            self._pending = True
            return
        self._loading = True
        self.update_selection()
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.notice.show_message("")
        self.count.setText("جارٍ تحميل العمليات…")
        start, end = self._period()
        mode = self.mode_filter.currentData()
        kind, query, offset = self.kind_filter.currentData() or "", self.search.text(), self.offset
        params = dict(mode=mode, kind=kind, query=query, start=start, end=end, offset=offset,
                      limit=self.PAGE_SIZE, oldest=self.date_order.oldest)
        by = self.session.user

        def fetch(con):
            return party_ledger.page(con, by, self.party, self.party_id, **params)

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
                self.set_page_records([], "تعذّر تحميل العمليات")
                return
            self.name, self.mobile = data.account.name, data.account.mobile
            title = self.account_title + " — " + self.name
            self.title_label.setText(title)
            self.title_label.setToolTip(title)
            self.phone_label.setText(ltr(self.mobile))
            self.phone_label.setVisible(bool(self.mobile))
            with QSignalBlocker(self.mode_filter):
                self.mode_filter.clear()
                for key in data.modes:
                    self.mode_filter.addItem(party_ledger.MODES[key], key)
                self.mode_filter.setCurrentIndex(self.mode_filter.findData(mode))
            with QSignalBlocker(self.kind_filter):
                self.kind_filter.clear()
                self.kind_filter.addItem("جميع العمليات", "")
                for key in data.kinds:
                    self.kind_filter.addItem(party_account.LABELS[key], key)
                if mode != "all":
                    self.kind_filter.addItem("الحركات المدينة", "debit")
                    self.kind_filter.addItem("الحركات الدائنة", "credit")
                self.kind_filter.setCurrentIndex(max(0, self.kind_filter.findData(kind)))
            for i, (label, value) in enumerate(zip(self.metrics.values(), data.account.metrics, strict=True)):
                text = (ltr(fmt(value)) if self.party == "customer" and i == 2 and value is not None
                        else _amount(value, supplier=self.party == "supplier"))
                label.setText(text)
                label.setWordWrap(False)
                label.setToolTip(text)
            self._data, self._params, self._types = data, params, data.types
            self.model.columns = self._columns(mode)
            self.model.column_alignments = self._alignments(mode)
            self.model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(self.model.columns) - 1)
            self._show_period(data.period)
            self.search.setToolTip("رقم المستند أو مرجعه أو ملاحظاته" if mode == "all"
                                   else "رقم المستند أو العملية")
            scope = ("كشف الحساب الكامل للفترة المحددة" if data.period is not None
                     else "كشف العمليات المطابقة للفلاتر عبر جميع الصفحات")
            self.print_button.setToolTip(scope)
            self.download_button.setToolTip(scope)
            if not self.search_timer.isActive():
                self._refresh_sharing()
                if self.send_button is not None:
                    self.send_button.setToolTip(scope)
            self.set_page_records(data.rows, "لا توجد عمليات مطابقة")
            if not self.offset and not data.has_more and data.rows:
                self.count.setText(f"{len(data.rows)} عملية")
            self.next.setEnabled(data.has_more)
            multiple = self.offset > 0 or data.has_more
            self.next.setVisible(multiple)
            self.previous.setVisible(multiple)

        run_async(fetch, loaded, self, self.session.con)

    def update_selection(self, *_args):
        row = self._selected_document()
        self._enable_statement_actions(self._data is not None and not self._loading
                                       and not self.search_timer.isActive())
        enabled = False
        if row is not None and not self._loading:
            try:
                enabled = party_account.can_preview(self.session.con, self.session.user, self.party, row)
            except (ValueError, DatabaseFailure):
                pass
        contract = bool(enabled and row.kind == "installment_contract")
        self.contract_button.setVisible(contract)
        self.contract_button.setEnabled(contract)
        reversible = bool(row and row.kind in ("customer_receipt", "customer_deposit", "purchase_return"))
        self.reverse_btn.setVisible(reversible)
        permission = "purchases.post" if row and row.kind == "purchase_return" else "receipts.post"
        self.reverse_btn.setEnabled(bool(enabled and row.reversible and self.session.can(permission)))

    def preview_selected(self, _checked=False, *, contract_kind="installment_bundle"):
        row = self._selected_document()
        if row is None or self._loading or self.search_timer.isActive():
            return
        try:
            open_record(self, self.session, self.party, self.party_id, row, contract_kind=contract_kind)
        except (ValueError, LookupError, DatabaseFailure) as error:
            self.notice.show_message(str(error))

    def _statement_context(self):
        data = self._data
        if data is None or self._loading or self.search_timer.isActive():
            raise ValueError("حدّث الحساب أولًا")
        params = dict(self._params)
        mode = params["mode"]
        report_params = {k: v for k, v in params.items() if k not in ("limit", "offset")}
        if mode in ("1310", "2110"):
            ref = Ref(f"{self.party}_statement", self.party_id, start=data.period.start, end=data.period.end)
        else:
            kind = shared_documents.account_kind(self.party, mode)
            scope = shared_documents.AccountScope(
                start=params["start"], end=params["end"],
                kind=params["kind"] if mode == "all" else "",
                query=params["query"] if mode == "all" else "",
                oldest=params["oldest"] if mode == "all" else False)
            ref = Ref(kind, self.party_id, account_scope=scope) if kind is not None else None

        def load():
            if self._data is not data or self._params != params or self._loading or self.search_timer.isActive():
                raise ValueError("تغير اختيار الكشف؛ أعد تنفيذ الإجراء")
            with read_snapshot(self.session.con):
                current = party_ledger.page(self.session.con, self.session.user, self.party, self.party_id, **params)
                if current != data:
                    raise ValueError("تغير الحساب؛ حدّث البيانات ثم أعد المعاينة")
                table = party_ledger.report(self.session.con, self.session.user, self.party, self.party_id,
                                            **report_params)
                return table, print_doc.a4_identity(shop.load(self.session.con))

        return load, ref

    def statement_report_actions(self):
        load, _ref = self._statement_context()
        return printing.reviewed_report_actions(self, load, self.session.user.display_name)

    def _enable_statement_actions(self, enabled):
        self.print_button.setEnabled(enabled)
        self.download_button.setEnabled(enabled)
        if self.send_button is not None:
            self.send_button.setEnabled(enabled)

    def _refresh_download_options(self):
        image = self.download_actions["صورة PNG"]
        try:
            single_page = self.statement_report_actions().page_count == 1
        except (ValueError, LookupError, DatabaseFailure, printing.PrintError) as error:
            self.notice.show_message(str(error))
            single_page = False
        image.setEnabled(single_page)
        image.setToolTip("" if single_page else "المستند متعدد الصفحات؛ احفظ PDF")

    def save_statement(self, kind):
        try:
            self.statement_report_actions().save_document(kind)
        except (ValueError, LookupError, DatabaseFailure, printing.PrintError) as error:
            self.notice.show_message(str(error))

    def print_statement(self):
        try:
            if self.statement_report_actions().print_document():
                self.notify("تمت طباعة المستند")
        except (ValueError, LookupError, DatabaseFailure, printing.PrintError) as error:
            self.notice.show_message(str(error))

    def _refresh_sharing(self):
        if self.send_button is not None:
            self.footer_layout.removeWidget(self.send_button)
            self.send_button.hide()
            self.send_button.deleteLater()
        load, ref = self._statement_context()
        entries = printing.reviewed_sharing_entries(self, self.session, load, email_ref=ref)
        self.send_button, self.send_actions = printing.document_menu(self, "إرسال", "fa6-share-nodes", entries)
        if self.send_button is not None:
            self.footer_layout.insertWidget(self.footer_layout.indexOf(self.download_button) + 1, self.send_button)

    def reverse_selected(self):
        row = self._selected_document()
        if row is None or self._loading or self.search_timer.isActive() or not self.reverse_btn.isEnabled():
            return
        try:
            fresh = party_account.record(self.session.con, self.session.user, self.party, self.party_id, row.key)
            permission = "purchases.post" if row.kind == "purchase_return" else "receipts.post"
            if fresh != row or not fresh.reversible or not self.session.can(permission):
                raise ValueError("تغير المستند أو صلاحية عكسه؛ حدّث الحساب")
        except (ValueError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        from morv.ui.deposit_dialogs import ReverseDepositDialog
        from morv.ui.purchase_return_dialogs import ReversePurchaseReturnDialog
        from morv.ui.receipt_dialogs import ReverseReceiptDialog

        factory = {"customer_receipt": ReverseReceiptDialog, "customer_deposit": ReverseDepositDialog,
                   "purchase_return": ReversePurchaseReturnDialog}[row.kind]
        dialog = factory(self.session, row.id, self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.changed = True
                self.reload()
                self.notify("تم عكس المستند بنجاح")
        finally:
            dialog.deleteLater()
