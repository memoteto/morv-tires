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
from morv.ui.widgets import DateEdit, field, icon_button, ltr_edit, muted, space_button_icon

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
        self.save_btn = self.add_footer("إيداع العربون", self.save)
        self._kind_changed()
        self.amount.setFocus()

    def _kind_changed(self) -> None:
        kind = self.kind.currentData()
        self.save_btn.setText({
            "deposit": "إيداع العربون", "refund": "رد العربون", "apply": "اعتماد التسوية",
        }[kind])
        money = kind != "apply"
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
        self.reason.setPlaceholderText("اكتب السبب")
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.add_footer("عكس مستند العربون", self.save, danger=True)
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

    def __init__(self, session, customer_id: int, customer_name: str, parent=None, *, with_statement=False):
        super().__init__(f"مستندات العميل {customer_name}", parent, headings=("الرقم", "التاريخ", "النوع", "المبلغ", "وسيلة الدفع", "الحالة"),
                         money_columns=(3,), reverse_text="عكس المستند المحدد")
        self.session, self.customer_id, self.changed = session, customer_id, False
        self.document_button = None
        if with_statement:
            from morv.ui.customer_statement_dialog import PartyStatementPanel
            self.attach_statement(PartyStatementPanel(session, "customer", customer_id, customer_name, self.notice))
        self._fill()

    def _fill(self) -> None:
        if self.document_button is not None:
            self.document_button.setEnabled(False)
            self.document_button.hide()
        self.reload_records(self._records, self.session.con, empty_text="لا توجد مستندات لهذا العميل.")

    def _local_selection(self):
        record = self.selected_record()
        if (self._loading or not self.history_visible() or record is None
                or not self.session.can_read(customer_receipts.PERMISSION)):
            return None
        return record

    def _selected(self):
        super()._selected()
        if not hasattr(self, "document_button"):
            return
        record = self._local_selection()
        visible = record is not None or (hasattr(self, "_statement_tabs") and self.history_visible()
                                        and self.session.can_read(customer_receipts.PERMISSION))
        if visible and self.document_button is None:
            self.document_button = icon_button("معاينة المستند", "fa6-eye")
            self.document_button.setAutoDefault(False)
            space_button_icon(self.document_button)
            self.document_button.clicked.connect(self.preview_receipt)
            self.add_footer_widget(self.document_button)
        if self.document_button is not None:
            self.document_button.setEnabled(record is not None)
            self.document_button.setVisible(visible)

    def preview_receipt(self):
        from morv.infra import customers, shop
        from morv.infra.db.connection import read_snapshot
        from morv.infra.email_documents import Ref
        from morv.infra.installment_view import ReceiptDocument
        from morv.ui import print_doc, printing

        record = self._local_selection()
        if record is None:
            self._selected()
            return
        source, document_id = record.key

        def load():
            with read_snapshot(self.session.con):
                if not self.session.can_read(customer_receipts.PERMISSION):
                    raise ValueError("لا تملك صلاحية معاينة سندات العملاء")
                history = customer_receipts.history if source == "receipt" else customer_deposits.history
                rows = history(self.session.con, self.customer_id, document_id=document_id)
                if len(rows) != 1:
                    raise ValueError("المستند غير موجود لهذا العميل")
                rid, number, kind, day, method, amount, notes, reversed_ = rows[0]
                try:
                    name = customers.get(self.session.con, self.customer_id).name
                except customers.CustomerError as error:
                    raise ValueError(str(error)) from error
                if source == "receipt" and kind == "receipt":
                    doc = printing.receipt_document(ReceiptDocument(
                        "customer_receipt", rid, number, self.customer_id, name, day, method, amount))
                elif source == "deposit":
                    from morv.infra.shared_documents import DepositDocument
                    doc = printing.shared_document("customer_deposit",
                        DepositDocument(number, name, kind, day, method, amount, notes))
                else:
                    title = "عكس سند قبض"
                    doc = print_doc.Document(title, number, day,
                        info=[("العميل", name), ("طريقة الدفع", METHOD_LABELS[method] if method else "—")],
                        totals=[("المبلغ", f"{fmt(amount)} ج.م")],
                        note="بيان مستند مرحّل، وليس فاتورة ضريبية.", contact_in_header=True)
                if reversed_:
                    doc.info.append(("الحالة", "معكوس"))
                elif kind == "reversal":
                    doc.info.append(("الحالة", "مستند عكس"))
                doc.remarks = notes or ""
                return doc, print_doc.receipt_identity(shop.load(self.session.con))

        share_kind = "customer_receipt" if source == "receipt" else "customer_deposit"
        printing.open_reviewed_document(self, self.session, load,
            email_ref=Ref(share_kind, document_id),
            whatsapp_ref=(share_kind, document_id, self.customer_id))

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
                state = "معكوس" if reversed_ else "غير معكوس" if reversible else "لا يُعكس"
                records.append(HistoryRecord((source, doc_id),
                    (number, day, label, amount, METHOD_LABELS[method] if method else "—", state),
                    reversible, notes or ""))
        records.sort(key=lambda record: (record.cells[1], record.key[1]), reverse=True)
        return records

    def reverse_selected(self) -> None:
        self.reverse_with(lambda key: (ReverseReceiptDialog(self.session, key[1], self) if key[0] == "receipt"
                                      else ReverseDepositDialog(self.session, key[1], self)),
                          "تم عكس المستند بنجاح")
