"""Manage named personal funding claims through the shared treasury dialogs."""
import uuid

from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QLineEdit

from morv.core.money import MoneyError, fmt, parse_money
from morv.core.text import ltr
from morv.infra import ledger, suppliers, treasury, treasury_view
from morv.ui import guidance_dialog, summary_widgets
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.document_table import HistoryDialog, HistoryRecord
from morv.ui.modal import Modal
from morv.ui.party_search import PartySearch
from morv.ui.widgets import ask, card, form, icon_button, ltr_edit, muted, space_button_icon

LABELS = {"funding": "تمويل فعلي", "repayment": "سداد مستحقات", "supplier_direct": "سداد مباشر لمورد",
          "reversal": "عكس مستند"}


class PersonalCreditorDialog(Modal):
    def __init__(self, session, parent=None):
        super().__init__("تسجيل مسؤول مموّل", parent, size="small")
        self.session, self.saved = session, None
        self.name = QLineEdit()
        fields = form()
        fields.addRow("اسم المسؤول *", self.name)
        self.body.addLayout(fields)
        self.body.addWidget(muted("هوية مستقلة عن الشركاء؛ لا تُنشئ حساب دخول."))
        self.add_footer("تسجيل المسؤول", self.save)

    def save(self):
        try:
            self.saved = treasury.add_personal_creditor(self.session.con, self.session.user, self.name.text())
        except treasury.TreasuryError as error:
            self.notice.show_message(str(error))
            return
        self.accept()


class PersonalRepaymentDialog(Modal):
    def __init__(self, session, creditor_id, name, balance, parent=None):
        super().__init__("سداد مستحقات مسؤول", parent, size="small")
        self.session, self.creditor_id, self.saved = session, creditor_id, None
        self._key = uuid.uuid4().hex
        fields = form()
        fields.addRow("المسؤول", muted(name))
        fields.addRow("المستحق", muted(ltr(fmt(balance) + " ج.م")))
        self.account = QComboBox()
        self.account.addItem("اختر الحساب الدافع")
        names = treasury_view.account_names(session.con, treasury_view.ACCOUNTS)
        for code in treasury_view.ACCOUNTS:
            self.account.addItem(names[code], code)
        self.amount = ltr_edit("0.00")
        self.memo = QLineEdit()
        fields.addRow("يُدفع من *", self.account)
        fields.addRow("المبلغ *", self.amount)
        fields.addRow("البيان *", self.memo)
        self.body.addLayout(fields)
        self.body.addWidget(muted("سجّل فقط المبلغ الذي تم تسليمه فعليًا للمسؤول."))
        self.add_footer("تسجيل السداد", self.save)

    def save(self):
        try:
            self.saved = treasury.repay_personal(
                self.session.con, self.session.user, request_key=self._key, creditor_id=self.creditor_id,
                amount=parse_money(self.amount.text()), money_account=self.account.currentData(), memo=self.memo.text())
        except treasury.FundingRequired as error:
            guidance_dialog.show_guidance(self, error.guidance)
            return
        except (MoneyError, treasury.TreasuryError, ledger.LedgerError) as error:
            self.notice.show_message(str(error))
            return
        self.accept()


class PersonalSupplierPaymentDialog(Modal):
    def __init__(self, session, creditor_id, name, parent=None):
        super().__init__("سداد مباشر لمورد", parent, size="small")
        self.session, self.creditor_id, self.saved = session, creditor_id, None
        self._key = uuid.uuid4().hex
        self.supplier_id = None
        self.supplier = PartySearch(self, label="المورد",
                                    lookup=lambda q, limit: suppliers.search(session.con, q, limit=limit),
                                    pick=self.pick_supplier, new=None, can_new=lambda: False)
        self.amount = ltr_edit("0.00")
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("مرجع السداد أو البيان")
        self.actual = QCheckBox("تم السداد للمورد فعليًا من مال المسؤول")
        fields = form()
        fields.addRow("المسؤول", muted(name))
        fields.addRow("المورد *", self.supplier)
        fields.addRow("المبلغ *", self.amount)
        fields.addRow("البيان *", self.memo)
        self.body.addLayout(fields)
        self.body.addWidget(self.actual)
        self.body.addWidget(muted("ينخفض دين المورد ويزيد مستحق المسؤول دون حركة خزينة."))
        self.add_footer("تسجيل السداد", self.save)

    def pick_supplier(self, row):
        self.supplier_id = row[0]
        self.supplier.commit_text(row[1])

    def save(self):
        try:
            if self.supplier_id is None or self.supplier.pending:
                raise treasury.TreasuryError("اختر موردًا مسجلًا")
            if not self.actual.isChecked():
                raise treasury.TreasuryError("أكّد السداد الفعلي أولًا")
            args = dict(request_key=self._key, creditor_id=self.creditor_id, supplier_id=self.supplier_id,
                        amount=parse_money(self.amount.text()), memo=self.memo.text())
            try:
                self.saved = treasury.pay_supplier_personal(self.session.con, self.session.user, **args)
            except treasury.NeedsConfirmation as error:
                if not ask(self, "تأكيد السداد", str(error), danger=True):
                    return
                self.saved = treasury.pay_supplier_personal(self.session.con, self.session.user,
                                                            **args, confirmed=True)
        except (MoneyError, treasury.TreasuryError, ledger.LedgerError) as error:
            self.notice.show_message(str(error))
            return
        self.accept()


class ReversePersonalDialog(Modal):
    def __init__(self, session, document_id, parent=None):
        super().__init__("عكس مستند مستحقات", parent, size="small")
        self.session, self.document_id, self.saved = session, document_id, None
        self._key = uuid.uuid4().hex
        self.reason = QLineEdit()
        fields = form()
        fields.addRow("سبب العكس *", self.reason)
        self.body.addLayout(fields)
        self.body.addWidget(muted("يبقى المستند الأصلي محفوظًا؛ لا تستخدم العكس بدل السداد الفعلي."))
        self.add_footer("عكس المستند", self.save, danger=True)

    def save(self):
        try:
            self.saved = treasury.reverse_personal(self.session.con, self.session.user, request_key=self._key,
                                                   document_id=self.document_id, memo=self.reason.text())
        except treasury.FundingRequired as error:
            guidance_dialog.show_guidance(self, error.guidance)
            return
        except (treasury.TreasuryError, ledger.LedgerError) as error:
            self.notice.show_message(str(error))
            return
        self.accept()


class PersonalHistoryDialog(HistoryDialog):
    def __init__(self, session, creditor_id, name, parent=None):
        super().__init__(f"كشف مستحقات {name}", parent, headings=("المستند", "التاريخ", "النوع", "زيادة", "سداد", "الحالة"),
                         money_columns=(3, 4), reverse_text="عكس المستند المحدد")
        self.session, self.creditor_id, self.changed = session, creditor_id, False
        self._fill()

    def _records(self, con):
        allowed = self.session.can("treasury.manage", con) and self.session.can("treasury.view", con)
        records = []
        for doc, number, kind, day, _amount, effect, account, memo, reverses, reversed_by in treasury.personal_history(
                con, self.session.user, self.creditor_id):
            state = "معكوس" if reversed_by else "عكسي" if reverses else "مرحل"
            records.append(HistoryRecord(doc, (number, day, LABELS[kind], max(effect, 0), max(-effect, 0), state),
                                         allowed and not reverses and not reversed_by, f"{account} · {memo}"))
        return records

    def _fill(self):
        self.reload_records(self._records, self.session.con, empty_text="لا توجد مستندات لهذا المسؤول.")

    def reverse_selected(self):
        self.reverse_with(lambda key: ReversePersonalDialog(self.session, key, self), "تم عكس المستند بنجاح")


class PersonalClaimsDialog(Modal):
    def __init__(self, session, parent=None):
        super().__init__("مستحقات المسؤولين", parent)
        self.session, self.changed = session, False
        self.rows = {}
        fields = form()
        self.person = QComboBox()
        self.add_btn = icon_button("تسجيل مسؤول", "fa6-plus")
        self.repay_btn = icon_button("سداد المستحقات", "fa6-cash-register")
        self.direct_btn = icon_button("سداد مباشر لمورد", "fa6-truck")
        self.history_btn = icon_button("كشف الحساب", "fa6-clock-rotate-left")
        picker = AdaptiveFields((self.person, self.add_btn), minimum_width=0,
                                fit_individual_columns=True, column_weights=(3, 1))
        fields.addRow("المسؤول", picker)
        self.body.addLayout(fields)
        balance_card, balance_body = card(compact=True)
        self.balance = summary_widgets.amount_row(balance_body, "المستحق للمسؤول", strong=True)
        self.body.addWidget(balance_card)
        self.body.addWidget(summary_widgets.note("مستحقات مستقلة عن حسابات الشركاء ورأس المال."))
        self.body.addWidget(AdaptiveFields((self.repay_btn, self.direct_btn), minimum_width=0,
                                           fit_individual_columns=True))
        for button, action in ((self.add_btn, self.add_person), (self.direct_btn, self.direct_payment),
                               (self.repay_btn, self.repay), (self.history_btn, self.history)):
            space_button_icon(button)
            button.clicked.connect(action)
        self.add_footer_widget(self.history_btn)
        close = self.add_close_footer(primary=False)
        self.footer_layout.removeWidget(close)
        self.add_footer_widget(close, trailing=True)
        self.person.currentIndexChanged.connect(self._state)
        self.reload()

    def reload(self, keep=None):
        if keep is None:
            keep = self.person.currentData()
        self.rows = {cid: (name, balance) for cid, name, balance in treasury.personal_claims(
            self.session.con, self.session.user)}
        self.person.blockSignals(True)
        self.person.clear()
        self.person.addItem("اختر المسؤول")
        for cid, (name, _balance) in self.rows.items():
            self.person.addItem(name, cid)
        self.person.setCurrentIndex(max(0, self.person.findData(keep)))
        self.person.blockSignals(False)
        self._state()

    def _state(self, *_args):
        cid = self.person.currentData()
        row = self.rows.get(cid)
        self.balance.setText(ltr(fmt(row[1]) + " ج.م") if row else "—")
        editable = self.session.can("treasury.manage") and self.session.can("treasury.view")
        self.add_btn.setEnabled(editable)
        self.direct_btn.setEnabled(bool(editable and row))
        self.repay_btn.setEnabled(bool(editable and row and row[1] > 0))
        self.history_btn.setEnabled(bool(row and self.session.can("treasury.view")))

    def add_person(self):
        if not self.add_btn.isEnabled():
            return
        dialog = PersonalCreditorDialog(self.session, self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.changed = True
                self.reload(dialog.saved)
        finally:
            dialog.deleteLater()

    def direct_payment(self):
        if not self.direct_btn.isEnabled():
            return
        cid = self.person.currentData()
        dialog = PersonalSupplierPaymentDialog(self.session, cid, self.rows[cid][0], self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.changed = True
                self.reload(cid)
        finally:
            dialog.deleteLater()

    def repay(self):
        if not self.repay_btn.isEnabled():
            return
        cid = self.person.currentData()
        name, balance = self.rows[cid]
        dialog = PersonalRepaymentDialog(self.session, cid, name, balance, self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.changed = True
                self.reload(cid)
        finally:
            dialog.deleteLater()

    def history(self):
        if not self.history_btn.isEnabled():
            return
        cid = self.person.currentData()
        dialog = PersonalHistoryDialog(self.session, cid, self.rows[cid][0], self)
        dialog.exec()
        self.changed = True
        self.reload(cid)
