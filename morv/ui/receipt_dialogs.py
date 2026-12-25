"""Customer receipt dialogs: collect a credit debt and reverse a posted receipt."""
import uuid
from datetime import date

from PySide6.QtWidgets import QComboBox, QLineEdit

from morv.core.money import MoneyError, fmt, parse_money
from morv.infra import customer_receipts, installments, ledger
from morv.infra.customer_receipts import ReceiptError
from morv.infra.installments import ContractError
from morv.ui.modal import Modal
from morv.ui import summary_widgets
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.widgets import DateEdit, field, ltr_edit, muted
from morv.core.text import ltr

METHOD_LABELS = {"cash": "نقدًا", "card": "بطاقة", "transfer": "تحويل", "wallet": "محفظة إلكترونية"}


class ReceiptDialog(Modal):
    def __init__(self, session, customer_id: int, customer_name: str, parent=None):
        super().__init__("سند قبض", parent)
        self.session, self.customer_id, self.saved = session, customer_id, None
        self._key = uuid.uuid4().hex     # one key per dialog: a double click or a retry cannot post twice
        owed = customer_receipts.customer_balance(session.con, customer_id)
        self.body.addWidget(summary_widgets.details([("العميل", customer_name)]))
        self.body.addWidget(summary_widgets.metrics([("الدين الآجل المتبقي", ltr(fmt(owed)))]))
        self.method = QComboBox()
        for key in customer_receipts.METHODS:
            self.method.addItem(METHOD_LABELS[key], key)
        self.date = DateEdit()
        self.date.setText(date.today().isoformat())
        self.amount = ltr_edit("0.00")
        if owed > 0:
            self.amount.setText(fmt(owed).replace(",", ""))
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("ملاحظات (اختياري)")
        self.body.addWidget(AdaptiveFields([field("طريقة القبض *", self.method), field("التاريخ *", self.date)]))
        self.amount_field = field("المبلغ *", self.amount)
        self.body.addWidget(self.amount_field)
        self.body.addWidget(field("ملاحظات", self.notes))
        self.amount.textChanged.connect(lambda _text: self.amount_field.set_error())
        self.add_footer("تسجيل السند", self.save)
        self.amount.setFocus()

    def save(self) -> None:
        try:
            amount = parse_money(self.amount.text())
        except MoneyError as e:
            self.amount_field.set_error(str(e))
            return
        try:
            self.saved = customer_receipts.post_receipt(
                self.session.con, self.session.user, request_key=self._key, customer_id=self.customer_id,
                amount=amount, method=self.method.currentData(), receipt_date=self.date.text().strip(),
                notes=self.notes.text())
        except (ReceiptError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class ReverseReceiptDialog(Modal):
    def __init__(self, session, receipt_id: int, parent=None):
        super().__init__("عكس سند قبض", parent, size="small")
        self.session, self.receipt_id, self.saved = session, receipt_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("يُسجَّل سند عكسي بتاريخ اليوم ويبقى السند الأصلي كما هو في السجل."))
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("اكتب السبب")
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.add_footer("عكس السند", self.save, danger=True)
        self.reason.setFocus()

    def save(self) -> None:
        try:
            self.saved = customer_receipts.reverse_receipt(
                self.session.con, self.session.user, request_key=self._key, receipt_id=self.receipt_id,
                reason=self.reason.text())
        except (ReceiptError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class ReverseInstallmentReceiptDialog(Modal):
    def __init__(self, session, payment_id: int, parent=None):
        super().__init__("عكس تحصيل قسط", parent, size="small")
        self.session, self.payment_id, self.saved = session, payment_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("يُسجَّل مستند عكس بتاريخ اليوم ويعود القسط مستحقًا، ويبقى الإيصال الأصلي كما هو."))
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("اكتب السبب")
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.add_footer("عكس التحصيل", self.save, danger=True)
        self.reason.setFocus()

    def save(self) -> None:
        try:
            self.saved = installments.reverse_payment(
                self.session.con, self.session.user, request_key=self._key, payment_id=self.payment_id,
                reason=self.reason.text())
        except (ContractError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()
