"""Customer deposit dialog and the customer documents list with receipt and deposit reversal."""
import uuid
from datetime import date

from PySide6.QtWidgets import QComboBox, QLineEdit

from morv.core.money import MoneyError, fmt, parse_money
from morv.infra import customer_deposits, customer_receipts, ledger, users
from morv.infra.customer_deposits import DepositError
from morv.ui.modal import Modal
from morv.ui.document_table import HistoryDialog, HistoryRecord
from morv.ui.receipt_dialogs import METHOD_LABELS, ReverseReceiptDialog
from morv.core.text import ltr
from morv.ui import summary_widgets
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.widgets import DateEdit, field, ltr_edit, muted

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
        self.method_field = field("طريقة الدفع *", self.method)
        self.amount_field = field("المبلغ *", self.amount)
        self.body.addWidget(AdaptiveFields([
            field("العملية *", self.kind), self.method_field,
            field("التاريخ *", self.date), self.amount_field,
        ]))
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


class CustomerDocumentsDialog(HistoryDialog):
    """Receipts and deposit documents of one customer, newest first; the selected one can be reversed."""

    def __init__(self, session, customer_id: int, customer_name: str, parent=None):
        super().__init__(f"مستندات العميل {customer_name}", parent, headings=("الرقم", "التاريخ", "النوع", "المبلغ", "وسيلة الدفع", "الحالة"),
                         money_columns=(3,), reverse_text="عكس المستند المحدد")
        self.session, self.customer_id, self.changed = session, customer_id, False
        self._fill()

    def _fill(self) -> None:
        self.reload_records(self._records, self.session.con, empty_text="لا توجد مستندات لهذا العميل.")

    def _records(self, con):
        records = []
        allowed = users.has_permission(con, self.session.user, customer_receipts.PERMISSION)
        for source, rows in (
                ("receipt", customer_receipts.history(con, self.customer_id)),
                ("deposit", customer_deposits.history(con, self.customer_id))):
            for doc_id, number, kind, day, method, amount, notes, reversed_ in rows:
                label = (("سند قبض" if kind == "receipt" else "عكس سند قبض") if source == "receipt"
                         else customer_deposits.LABELS[kind])
                reversible = allowed and not reversed_ and kind not in ("reversal", "reversal_receipt")
                if source == "receipt":
                    reversible = allowed and kind == "receipt" and not reversed_
                state = "معكوس" if reversed_ else "قابل للعكس" if reversible else "لا يُعكس"
                records.append(HistoryRecord((source, doc_id),
                    (number, day, label, amount, METHOD_LABELS[method] if method else "—", state),
                    reversible, notes or ""))
        records.sort(key=lambda record: (record.cells[1], record.key[1]), reverse=True)
        return records

    def reverse_selected(self) -> None:
        self.reverse_with(lambda key: (ReverseReceiptDialog(self.session, key[1], self) if key[0] == "receipt"
                                      else ReverseDepositDialog(self.session, key[1], self)),
                          "تم عكس المستند بنجاح")
