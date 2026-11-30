"""Customer deposit dialog and the customer documents list with receipt and deposit reversal."""
import uuid
from datetime import date

from PySide6.QtWidgets import QComboBox, QDialog, QLineEdit

from morv.core.money import MoneyError, fmt, parse_money
from morv.infra import customer_deposits, customer_receipts, ledger
from morv.infra.customer_deposits import DepositError
from morv.ui.modal import Modal
from morv.ui.receipt_dialogs import METHOD_LABELS, ReverseReceiptDialog
from morv.core.text import ltr
from morv.ui import summary_widgets
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.widgets import DateEdit, danger_button, field, ltr_edit, muted, primary_button

KIND_LABELS = {"deposit": "إيداع عربون", "refund": "رد عربون", "apply": "تسوية العربون على الدين"}


class DepositDialog(Modal):
    def __init__(self, session, customer_id: int, customer_name: str, parent=None):
        super().__init__("عربون العميل", parent)
        self.session, self.customer_id, self.saved = session, customer_id, None
        self._key = uuid.uuid4().hex     # one key per dialog: a double click or a retry cannot post twice
        con = session.con
        held = customer_receipts.deposit_balance(con, customer_id)
        debt = customer_receipts.customer_balance(con, customer_id)
        self.body.addWidget(summary_widgets.details([("العميل", customer_name)]))
        self.body.addWidget(summary_widgets.metrics([("العربون المتاح", ltr(fmt(held))), ("الدين الآجل", ltr(fmt(debt)))]))
        self.kind = QComboBox()
        for key, label in KIND_LABELS.items():
            self.kind.addItem(label, key)
        self.method = QComboBox()
        for key in customer_receipts.METHODS:
            self.method.addItem(METHOD_LABELS[key], key)
        self.date = DateEdit()
        self.date.setText(date.today().isoformat())
        self.amount = ltr_edit("0.00")
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("ملاحظات (اختياري)")
        self.body.addWidget(field("العملية *", self.kind))
        self.method_field = field("طريقة الدفع *", self.method)
        self.body.addWidget(AdaptiveFields([self.method_field, field("التاريخ *", self.date)]))
        self.amount_field = field("المبلغ *", self.amount)
        self.body.addWidget(self.amount_field)
        self.body.addWidget(field("ملاحظات", self.notes))
        self.amount.textChanged.connect(lambda _text: self.amount_field.set_error())
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.add_footer("تسجيل", self.save)
        self.amount.setFocus()

    def _kind_changed(self) -> None:
        money = self.kind.currentData() != "apply"
        self.method.setVisible(money)
        self.method_field.setVisible(money)

    def save(self) -> None:
        try:
            amount = parse_money(self.amount.text())
        except MoneyError as e:
            self.amount_field.set_error(str(e))
            return
        try:
            self.saved = customer_deposits.post_document(
                self.session.con, self.session.user, request_key=self._key, customer_id=self.customer_id,
                kind=self.kind.currentData(), amount=amount, method=self.method.currentData(),
                doc_date=self.date.text().strip(), notes=self.notes.text())
        except (DepositError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class ReverseDepositDialog(Modal):
    def __init__(self, session, document_id: int, parent=None):
        super().__init__("عكس مستند عربون", parent, size="small")
        self.session, self.document_id, self.saved = session, document_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("يُسجَّل مستند عكسي بتاريخ اليوم ويبقى المستند الأصلي كما هو في السجل."))
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("سبب العكس (إلزامي)")
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.add_footer("عكس المستند", self.save, danger=True)
        self.reason.setFocus()

    def save(self) -> None:
        try:
            self.saved = customer_deposits.reverse_document(
                self.session.con, self.session.user, request_key=self._key, document_id=self.document_id,
                reason=self.reason.text())
        except (DepositError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class CustomerDocumentsDialog(Modal):
    """Receipts and deposit documents of one customer, newest first; the selected one can be reversed."""

    def __init__(self, session, customer_id: int, customer_name: str, parent=None):
        super().__init__(f"مستندات العميل {customer_name}", parent)
        self.session, self.customer_id, self.changed = session, customer_id, False
        self.docs = QComboBox()
        self.docs_field = field("المستند", self.docs)
        self.body.addWidget(self.docs_field)
        self.note = muted("")
        self.body.addWidget(self.note)
        self.reverse_btn = danger_button("عكس المستند المحدد")
        self.reverse_btn.clicked.connect(self.reverse_selected)
        self.body.addWidget(self.reverse_btn)
        self.docs.currentIndexChanged.connect(self._selected)
        close = primary_button("إغلاق")
        close.clicked.connect(self.accept)
        self.add_footer_widget(close)
        self._fill()

    def _fill(self) -> None:
        con = self.session.con
        items = []
        for rid, number, kind, day, method, amount, _notes, reversed_ in customer_receipts.history(con, self.customer_id):
            label = "سند قبض" if kind == "receipt" else "عكس سند قبض"
            items.append((day, rid, "receipt", f"{label} {number} · {day} · {fmt(amount)}"
                          + (f" · {METHOD_LABELS[method]}" if method else ""), kind == "receipt" and not reversed_))
        for did, number, kind, day, method, amount, _notes, reversed_ in customer_deposits.history(con, self.customer_id):
            label = customer_deposits.LABELS[kind]
            items.append((day, did, "deposit", f"{label} {number} · {day} · {fmt(amount)}"
                          + (f" · {METHOD_LABELS[method]}" if method else ""), kind != "reversal" and not reversed_))
        self.docs.blockSignals(True)
        self.docs.clear()
        for _day, doc_id, source, label, reversible in sorted(items, key=lambda x: (x[0], x[1]), reverse=True):
            self.docs.addItem(label + ("" if reversible else " — لا يُعكس"), (source, doc_id, reversible))
        self.docs.blockSignals(False)
        self.note.setText(f"عدد المستندات: {self.docs.count()}" if self.docs.count() else "لا توجد مستندات لهذا العميل.")
        self._selected()

    def _selected(self) -> None:
        data = self.docs.currentData()
        self.docs_field.setVisible(bool(self.docs.count()))
        self.reverse_btn.setVisible(bool(self.docs.count()))
        self.reverse_btn.setEnabled(bool(data and data[2]))

    def reverse_selected(self) -> None:
        data = self.docs.currentData()
        if not data or not data[2]:
            return
        source, doc_id, _ = data
        dlg = (ReverseReceiptDialog(self.session, doc_id, self) if source == "receipt"
               else ReverseDepositDialog(self.session, doc_id, self))
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.changed = True
            self._fill()
            self.notify("تم عكس المستند بنجاح")
