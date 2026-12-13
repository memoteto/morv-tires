"""One permission-scoped account register for customers and suppliers."""
from datetime import date

from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtWidgets import QComboBox, QDialog, QLineEdit

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import party_account
from morv.infra.db.connection import DatabaseFailure
from morv.ui import icons, tokens
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.customer_statement_dialog import PartyStatementPanel
from morv.ui.document_table import PagedDocumentTableDialog
from morv.ui.modal import Modal
from morv.ui.party_account_documents import open_record
from morv.ui.sales_presentation import PAYMENT_LABELS
from morv.ui.table_model import TupleModel
from morv.ui.widgets import DateEdit, danger_button, document_detail, field, icon_button, menu_button, muted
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
        return ltr(fmt(-value)) + (" للمحل" if supplier else " للعميل")
    if value:
        return ltr(fmt(value)) + (" للمورد" if supplier else " للمحل")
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
        self.identity = muted(name)
        self.body.addWidget(self.identity)
        self.body.addWidget(muted("الأرصدة الحالية (ج.م) · لا تتغير بتصفية المستندات"))
        captions = (("مديونية الآجل", "مديونية التقسيط", "العربون المحتفظ به", "إجمالي المستحق")
                    if party == "customer" else ("رصيد المورد",))
        self.metrics = self.add_document_metrics([(caption, "—") for caption in captions], columns=2)
        self.search = QLineEdit()
        self.search.setPlaceholderText("رقم المستند أو مرجعه أو ملاحظاته")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icons.icon("fa6-magnifying-glass", tokens.ICON_MUTED, 16),
                              QLineEdit.ActionPosition.LeadingPosition)
        self.kind_filter = QComboBox()
        self.kind_filter.addItem("جميع العمليات", "")
        self.period_filter = QComboBox()
        for key, label in (("all", "جميع التواريخ"), ("today", "اليوم"), ("month", "هذا الشهر"),
                           ("custom", "فترة مخصصة")):
            self.period_filter.addItem(label, key)
        self.body.addWidget(AdaptiveFields([field("البحث", self.search), field("نوع العملية", self.kind_filter),
                                           field("الفترة الزمنية", self.period_filter)], max_columns=3))
        self.date_from, self.date_to = DateEdit(), DateEdit()
        self.date_from.setText(date.today().replace(day=1).isoformat())
        self.date_to.setText(date.today().isoformat())
        self.dates = self.fields([("من تاريخ", self.date_from), ("إلى تاريخ", self.date_to)])
        self.body.addWidget(self.dates)
        self.dates.hide()
        self.count = muted("")
        self.body.addWidget(self.count)
        self.model = TupleModel([
            ("التاريخ", lambda row: ltr(row.day)), ("رقم المستند", lambda row: ltr(row.number)),
            ("العملية", _operation), ("قيمة المستند", lambda row: ltr(fmt(row.amount))),
            ("الحالة", lambda row: row.state),
        ])
        self.view = self.read_only_table(self.model, self.body, {0: 2, 1: 3, 2: 4, 3: 2, 4: 2},
                                         multiline_rows=True)
        self.reference = document_detail()
        self.body.addWidget(self.reference)
        self.reference.hide()
        self.preview_button = icon_button("معاينة المستند", "fa6-eye")
        self.preview_button.clicked.connect(self.preview_selected)
        self.contract_button = menu_button("مستندات العقد", [
            ("العقد", lambda: self.preview_selected(contract_kind="installment_contract"), True),
            ("جدول الأقساط الأصلي", lambda: self.preview_selected(contract_kind="installment_original_schedule"), True),
            ("العقد والجدول", lambda: self.preview_selected(contract_kind="installment_bundle"), True),
            ("كشف حالة السداد", lambda: self.preview_selected(contract_kind="installment_schedule"), True),
        ], "fa6-eye")
        self.statement_button = icon_button("كشف حساب الآجل" if party == "customer" else "كشف الحساب المحاسبي",
                                           "fa6-file-lines")
        self.statement_button.clicked.connect(self.open_statement)
        self.reverse_btn = danger_button("عكس المستند")
        self.reverse_btn.clicked.connect(self.reverse_selected)
        self.add_page_footer(self.preview_button,
                             extra_actions=(self.contract_button, self.statement_button, self.reverse_btn),
                             compact=True)
        self.search_timer = QTimer(self, singleShot=True, interval=200)
        self.search_timer.timeout.connect(self.reset_filter)
        self.search.textChanged.connect(self._search_changed)
        self.kind_filter.currentIndexChanged.connect(self.reset_filter)
        self.period_filter.currentIndexChanged.connect(self.reset_filter)
        self.date_from.textChanged.connect(self.reset_filter)
        self.date_to.textChanged.connect(self.reset_filter)
        self.view.doubleClicked.connect(lambda _index: self.preview_selected())
        self.reload()

    def _search_changed(self, *_args):
        self.view.clearSelection()
        self.search_timer.start()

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
        if period == "custom":
            return self.date_from.text(), self.date_to.text()
        return "", ""

    def reload(self):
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
        kind, query, offset = self.kind_filter.currentData(), self.search.text(), self.offset
        by = self.session.user

        def fetch(con):
            return party_account.page(con, by, self.party, self.party_id, kind=kind or "",
                                      query=query, start=start, end=end, offset=offset, limit=self.PAGE_SIZE)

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
            self.name, self.mobile = data.name, data.mobile
            self.identity.setText(data.name + (" · " + ltr(data.mobile) if data.mobile else ""))
            with QSignalBlocker(self.kind_filter):
                self.kind_filter.clear()
                self.kind_filter.addItem("جميع العمليات", "")
                for key in data.kinds:
                    self.kind_filter.addItem(party_account.LABELS[key], key)
                self.kind_filter.setCurrentIndex(max(0, self.kind_filter.findData(kind)))
            for i, (label, value) in enumerate(zip(self.metrics.values(), data.metrics, strict=True)):
                text = (ltr(fmt(value)) if self.party == "customer" and i == 2 and value is not None
                        else _amount(value, supplier=self.party == "supplier"))
                label.setText(text)
                label.setToolTip(text)
            self.set_page_records(data.records, "لا توجد عمليات مطابقة")
            self.next.setEnabled(data.has_more)
            multiple = self.offset > 0 or data.has_more
            self.next.setVisible(multiple)
            self.previous.setVisible(multiple)

        run_async(fetch, loaded, self, self.session.con)

    def update_selection(self, *_args):
        row = self.selected()
        enabled = False
        if row is not None and not self._loading:
            try:
                enabled = party_account.can_preview(self.session.con, self.session.user, self.party, row)
            except (ValueError, DatabaseFailure):
                pass
        contract = bool(enabled and row.kind == "installment_contract")
        self.contract_button.setVisible(contract)
        self.contract_button.setEnabled(contract)
        self.preview_button.setVisible(not contract)
        self.preview_button.setEnabled(enabled)
        reversible = bool(row and row.kind in ("customer_receipt", "customer_deposit", "purchase_return"))
        self.reverse_btn.setVisible(reversible)
        permission = "purchases.post" if row and row.kind == "purchase_return" else "receipts.post"
        self.reverse_btn.setEnabled(bool(enabled and row.reversible and self.session.can(permission)))
        details = (("\n".join(part for part in (
            "المرجع: " + ltr(row.reference) if row.reference else "", row.details) if part)) if row else "")
        self.reference.setPlainText(details)
        self.reference.setVisible(bool(details))

    def preview_selected(self, _checked=False, *, contract_kind="installment_bundle"):
        row = self.selected()
        if row is None or self._loading or self.search_timer.isActive():
            return
        try:
            open_record(self, self.session, self.party, self.party_id, row, contract_kind=contract_kind)
        except (ValueError, LookupError, DatabaseFailure) as error:
            self.notice.show_message(str(error))

    def open_statement(self):
        if self.party == "supplier" and not self.session.can("reports.view"):
            self.notice.show_message("لا تملك صلاحية عرض كشف الحساب")
            return
        dialog = PartyStatementDialog(self.session, self.party, self.party_id, self.name, self, mobile=self.mobile)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def reverse_selected(self):
        row = self.selected()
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
