"""Treasury dialogs: record a manual movement and reverse a posted one."""
import uuid
from datetime import date

from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QLabel, QLineEdit, QWidget

from morv.core.money import MoneyError, fmt, parse_money
from morv.core.text import ltr
from morv.infra import cash_closing, ledger, safe_count, treasury, treasury_view
from morv.infra.cash_closing import ClosingError
from morv.infra.treasury import NeedsConfirmation, TreasuryError
from morv.ui import guidance_dialog
from morv.ui.guidance_dialog import confirm_warnings
from morv.ui.funding_dialog import post_with_funding
from morv.ui.modal import Modal
from morv.ui.widgets import DateEdit, ask, danger_button, form, ltr_edit, muted, set_financial_difference

# kind -> (label of the money account row, label of the counterpart row or None)
_ROWS = {
    "transfer": ("من حساب", "إلى حساب"),
    "expense": ("يُدفع من", "بند المصروف"),
    "partner_withdrawal": ("يُدفع من", None),
    "partner_deposit": ("يُستلم في", None),
    "partner_capital": ("يُستلم في", None),
    "supplier_payment": ("يُدفع من", None),
    "vat_settlement": ("", None),
    "vat_payment": ("يُدفع من", None),
}


class MovementDialog(Modal):
    def __init__(self, session, parent=None):
        super().__init__("حركة خزينة جديدة", parent)
        self.session, self.saved = session, None
        self._key = uuid.uuid4().hex     # one key per dialog: a double click or a retry cannot post twice
        con = session.con
        self._names = treasury_view.account_names(con, treasury_view.ACCOUNTS)
        # Managing movements is not the right to read balances.
        self._show_balances = session.can("treasury.view")
        self._balances = dict(treasury_view.balances(con)) if self._show_balances else {}
        self._partners = treasury.list_partners(con, active_only=True)
        self._suppliers = treasury.payable_suppliers(con, limit=-1)   # active ones and stopped ones still owed

        f = form()
        self.kind = QComboBox()
        for k in treasury.KINDS + treasury.VAT_KINDS:
            self.kind.addItem(treasury.LABELS[k], k)
        self.date = DateEdit()
        self.date.setText(date.today().isoformat())
        self.vat_period = DateEdit()
        self.vat_period.setText(date.today().isoformat())
        self.vat_info = muted("")
        self.vat_after = muted("")
        self._vat_position = None
        self.money = QComboBox()
        for code in treasury_view.ACCOUNTS:
            balance = f" ({ltr(fmt(self._balances[code]))})" if self._show_balances else ""
            self.money.addItem(self._names[code] + balance, code)
        self.other = QComboBox()
        self.partner = QComboBox()
        for pid, name, _acc, _active, _bal in self._partners:
            self.partner.addItem(name, pid)
        self.supplier = QComboBox()
        for row in self._suppliers:
            self.supplier.addItem(row[1] if row[4] else f"{row[1]} (موقوف)", row[0])
        self.supplier_info = muted("")
        self.partner_info = muted("")
        self.amount = ltr_edit("0.00")
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("سبب الحركة (إلزامي)")
        self.reference = QLineEdit()
        self.reference.setPlaceholderText("رقم إيصال أو عقد (اختياري)")

        self._labels: dict[str, QLabel] = {}
        for key, text, widget in (
            ("kind", "نوع الحركة *", self.kind), ("date", "التاريخ *", self.date),
            ("vat_period", "نهاية الفترة الضريبية *", self.vat_period),
            ("vat_info", "", self.vat_info),
            ("money", "", self.money), ("other", "", self.other),
            ("partner", "الشريك *", self.partner), ("partner_info", "", self.partner_info),
            ("supplier", "المورد *", self.supplier), ("supplier_info", "", self.supplier_info),
            ("amount", "المبلغ *", self.amount), ("vat_after", "", self.vat_after),
            ("memo", "البيان *", self.memo),
            ("reference", "المرجع", self.reference),
        ):
            label = QLabel(text)
            self._labels[key] = label
            f.addRow(label, widget)
        self._widgets = {"other": self.other, "partner": self.partner, "partner_info": self.partner_info,
                         "supplier": self.supplier, "supplier_info": self.supplier_info,
                         "money": self.money, "vat_period": self.vat_period, "vat_info": self.vat_info,
                         "vat_after": self.vat_after}
        self.body.addLayout(f)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.supplier.currentIndexChanged.connect(self._party_info)
        self.partner.currentIndexChanged.connect(self._party_info)
        self.save_btn = self.add_footer("تسجيل الحركة", self.save)
        self.date.textChanged.connect(self._refresh_vat)
        self.vat_period.textChanged.connect(self._refresh_vat)
        self.amount.textChanged.connect(self._vat_state)
        self.reference.textChanged.connect(self._vat_state)
        self._kind_changed()
        self.amount.setFocus()

    def _show(self, key: str, on: bool) -> None:
        self._labels[key].setVisible(on)
        self._widgets[key].setVisible(on)

    def _kind_changed(self) -> None:
        kind = self.kind.currentData()
        money_label, other_label = _ROWS[kind]
        self._labels["money"].setText(money_label)
        self._labels["other"].setText(other_label or "")
        self.other.clear()
        if kind == "transfer":
            for code in treasury_view.ACCOUNTS:
                self.other.addItem(self._names[code], code)
        elif kind == "expense":
            for code, name in treasury.expense_accounts(self.session.con):
                self.other.addItem(name, code)
        self._show("other", other_label is not None)
        partner_kind = kind in treasury.PARTNER_KINDS
        self._show("partner", partner_kind)
        self._show("partner_info", partner_kind)
        self._show("supplier", kind == "supplier_payment")
        self._show("supplier_info", kind == "supplier_payment")
        is_vat = kind in treasury.VAT_KINDS
        settlement = kind == "vat_settlement"
        self._show("money", not settlement)
        for key in ("vat_period", "vat_info", "vat_after"):
            self._show(key, is_vat)
        self.amount.setReadOnly(settlement)
        self._labels["reference"].setText("مرجع السداد *" if kind == "vat_payment" else "المرجع")
        self.reference.setPlaceholderText("رقم إيصال السداد" if kind == "vat_payment" else "رقم إيصال أو عقد (اختياري)")
        self._labels["amount"].setText("مبلغ المقاصة" if settlement else "المبلغ *")
        self.save_btn.setText("تسجيل التسوية" if settlement else "تسجيل السداد" if is_vat else "تسجيل الحركة")
        if is_vat:
            self._refresh_vat()
        else:
            self._vat_position = None
            self.save_btn.setEnabled(True)
        self._party_info()
        self.request_content_fit()

    def _refresh_vat(self, *_args) -> None:
        kind = self.kind.currentData()
        if kind not in treasury.VAT_KINDS:
            return
        self._vat_position = None
        try:
            position = treasury.vat_position(self.session.con, self.vat_period.text(), self.date.text())
        except TreasuryError as e:
            self.vat_info.setText(str(e))
            self.amount.setText("0.00")
        else:
            self._vat_position = position
            if self._show_balances:
                self.vat_info.setText(
                    f"المدخلات: {ltr(fmt(position.input_balance))} · المخرجات: {ltr(fmt(position.output_balance))}\n"
                    f"المقاصة المتاحة: {ltr(fmt(position.offset))} · صافي المستحق: {ltr(fmt(position.payable))}")
            self.amount.setText(fmt(position.offset if kind == "vat_settlement" else position.payable))
        self._vat_state()
        self.request_content_fit()

    def _vat_state(self, *_args) -> None:
        kind = self.kind.currentData()
        if kind not in treasury.VAT_KINDS:
            return
        position = self._vat_position
        reason = ""
        try:
            amount = parse_money(self.amount.text())
        except MoneyError:
            amount = 0
        if position is None:
            reason = "حدد تاريخ الحركة ونهاية الفترة بصورة صحيحة"
        elif min(position.input_balance, position.output_balance, position.current_input, position.current_output) < 0:
            reason = "رصيد غير معتاد؛ راجع دفتر الأستاذ"
        elif kind == "vat_settlement":
            if not position.offset or amount != position.offset:
                reason = "لا يوجد رصيد قابل للمقاصة"
            elif amount > min(position.current_input, position.current_output):
                reason = "الرصيد الحالي لا يغطي المقاصة"
        elif position.offset:
            reason = "سجّل المقاصة أولًا قبل السداد"
        elif not 0 < amount <= min(position.payable, position.current_output):
            reason = "لا يوجد مبلغ مستحق بهذا المقدار"
        elif not self.reference.text().strip():
            reason = "أدخل مرجع السداد"
        if reason:
            self.vat_after.setText(reason)
        elif not self._show_balances:
            self.vat_after.setText("لا حركة نقدية" if kind == "vat_settlement" else "")
        else:
            i = position.input_balance - amount if kind == "vat_settlement" else position.input_balance
            o = position.output_balance - amount
            self.vat_after.setText(f"بعد الحركة: المدخلات {ltr(fmt(i))} · المخرجات {ltr(fmt(o))}\n"
                                   + ("لا حركة نقدية" if kind == "vat_settlement" else
                                      f"المتبقي المستحق: {ltr(fmt(max(0, o - i)))}"))
        self.save_btn.setEnabled(not reason)
        self.request_content_fit()

    def _party_info(self) -> None:
        con = self.session.con
        if self.supplier.currentData() is not None and self._show_balances:
            owed = treasury.supplier_owed(con, self.supplier.currentData())
            self.supplier_info.setText(f"المستحق للمورد الآن: {ltr(fmt(owed))}" if owed >= 0
                                       else f"دفعة مقدمة للمورد: {ltr(fmt(-owed))}")
        if self.partner.currentData() is not None and self._show_balances:
            bal = treasury.partner_balance(con, self.partner.currentData())
            self.partner_info.setText(f"رصيد جاري الشريك: {ltr(fmt(bal))}" + ("" if bal >= 0 else " (مدين للشركة)"))

    def save(self) -> None:
        kind = self.kind.currentData()
        if kind in treasury.VAT_KINDS and not self.save_btn.isEnabled():
            self.notice.show_message(self.vat_after.text())
            return
        if kind in treasury.PARTNER_KINDS and self.partner.currentData() is None:
            self.notice.show_message("أضف المالك أو الشركاء أولًا من الإعدادات")
            return
        try:
            amount = parse_money(self.amount.text())
        except MoneyError as e:
            self.notice.show_message(f"المبلغ: {e}")
            return
        args = dict(request_key=self._key, kind=kind, amount=amount, memo=self.memo.text(),
                    money_account=self.money.currentData(), other_account=self.other.currentData(),
                    partner_id=self.partner.currentData(), supplier_id=self.supplier.currentData(),
                    movement_date=self.date.text().strip(), reference=self.reference.text())
        post = treasury.post_movement
        if kind in treasury.VAT_KINDS:
            post = treasury.post_vat_movement
            args = dict(request_key=self._key, kind=kind, amount=amount, memo=self.memo.text(),
                        expected=self._vat_position, reference=self.reference.text(),
                        money_account=None if kind == "vat_settlement" else self.money.currentData())
        try:
            self.saved = post_with_funding(
                self, self.session, lambda **extra: post(self.session.con, self.session.user, **args, **extra),
                lambda e: confirm_warnings(self, e, "تأكيد حركة الخزينة", ask))
            if self.saved is None:
                return
        except treasury.FundingRequired as e:
            guidance_dialog.show_guidance(self, e.guidance)
            return
        except (TreasuryError, ledger.LedgerError) as e:
            if kind in treasury.VAT_KINDS:
                current = self._vat_position
                self._refresh_vat()
                if self._vat_position == current and kind == "vat_payment":
                    self.amount.setText(fmt(amount))
            self.notice.show_message(str(e))
            return
        self.accept()


class ReverseDialog(Modal):
    def __init__(self, session, movement_id: int, parent=None):
        super().__init__("عكس حركة خزينة", parent, size="small")
        self.session, self.movement_id, self.saved = session, movement_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("تُسجَّل حركة عكسية بتاريخ اليوم وتبقى الحركة الأصلية كما هي في السجل."))
        f = form()
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("اكتب السبب")
        f.addRow("سبب العكس *", self.memo)
        self.body.addLayout(f)
        self.add_footer("عكس الحركة", self.save)
        self.memo.setFocus()

    def save(self) -> None:
        try:
            self.saved = treasury.reverse_movement(self.session.con, self.session.user, request_key=self._key,
                                                   movement_id=self.movement_id, memo=self.memo.text())
        except treasury.FundingRequired as e:
            guidance_dialog.show_guidance(self, e.guidance)
            return
        except (TreasuryError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class CloseDialog(Modal):
    def __init__(self, session, parent=None):
        super().__init__("إقفال الصندوق اليومي", parent, size="medium")
        self.session, self.saved = session, None
        self._key = uuid.uuid4().hex
        con = session.con
        _, self._book = cash_closing.book_snapshot(con)
        last = cash_closing.newest_closing(con)
        self._last = last
        self.body.addWidget(muted("عُدّ النقد في الدُّرج وأدخل المجموع. الفرق يحتاج سببًا، والبيع بعد الإقفال يدخل الدورة التالية."))
        self.body.addWidget(muted("آخر إقفال: " + (f"{ltr(last[1])} · {ltr(last[2])} · {ltr(last[3])}" if last else "لا يوجد")))
        f = form()
        self.date = DateEdit()
        self.date.setText(date.today().isoformat())
        self.book_label = QLabel(ltr(fmt(self._book)))
        self.counted = ltr_edit("0.00")
        self.diff_label = QLabel("—")
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("سبب الفرق (إلزامي إن وُجد فرق)")
        f.addRow("تاريخ الإقفال", self.date)
        f.addRow("رصيد الصندوق الدفتري", self.book_label)
        f.addRow("العد الفعلي *", self.counted)
        f.addRow("الفرق", self.diff_label)
        f.addRow("سبب الفرق", self.memo)
        self.body.addLayout(f)
        self.hand_check = QCheckBox("تسليم الفائض بعد الإقفال")
        self.body.addWidget(self.hand_check)
        hf = form()
        self.hand_to = QComboBox()
        names = treasury_view.account_names(con, treasury_view.ACCOUNTS)
        for code in treasury_view.ACCOUNTS[1:]:
            self.hand_to.addItem(f"تحويل إلى: {names[code]}", f"bank:{code}")
        for pid, name, _acc, _active, _bal in treasury.list_partners(con, active_only=True):
            self.hand_to.addItem(f"سحب شريك: {name}", f"partner:{pid}")
        self.keep = ltr_edit("0.00")
        self.keep.setText("0.00")
        hf.addRow("الوجهة", self.hand_to)
        hf.addRow("يبقى في الدُّرج", self.keep)
        self.hand_box = QWidget()
        self.hand_box.setLayout(hf)
        self.hand_box.setVisible(False)
        self.body.addWidget(self.hand_box)
        self.hand_check.toggled.connect(self.hand_box.setVisible)
        self.counted.textChanged.connect(self._diff)
        self.cancel_btn = danger_button("إلغاء آخر إقفال")
        self.cancel_btn.setVisible(last is not None)
        self.cancel_btn.clicked.connect(self.cancel_last)
        self.body.addWidget(self.cancel_btn)
        self.add_footer("إقفال الصندوق", self.save)
        self._diff()
        self.counted.setFocus()

    def _diff(self) -> None:
        try:
            diff = parse_money(self.counted.text()) - self._book
        except MoneyError:
            set_financial_difference(self.diff_label, None, "—")
            return
        text = ltr(fmt(diff)) + (" (عجز)" if diff < 0 else " (زيادة)" if diff > 0 else " (مطابق)")
        set_financial_difference(self.diff_label, diff, text)

    def save(self) -> None:
        try:
            counted = parse_money(self.counted.text())
        except MoneyError as e:
            self.notice.show_message(f"العد الفعلي: {e}")
            return
        diff = counted - self._book
        refusal = cash_closing.belated_difference_refusal(self.session.con, self.date.text().strip(), diff)
        if refusal:
            self.notice.show_message(refusal)
            return
        if diff and not ask(self, "تأكيد الفرق", f"الفرق {ltr(fmt(diff))} سيُرحَّل على حساب "
                            + ("عجز الصندوق" if diff < 0 else "زيادة الصندوق قيد التحقيق") + ". المتابعة؟", danger=True):
            return
        try:
            handover = self._handover(counted)
        except MoneyError as e:
            self.notice.show_message(f"المبلغ المتروك: {e}")
            return
        args = dict(request_key=self._key, closing_date=self.date.text().strip(), counted=counted,
                    expected_book=self._book, memo=self.memo.text())
        try:
            if handover is None:
                self.saved = cash_closing.close_day(self.session.con, self.session.user, **args)
            else:
                self.saved = self._close_and_hand_over(args, handover)
        except treasury.FundingRequired as e:
            guidance_dialog.show_guidance(self, e.guidance)
            return
        except (ClosingError, TreasuryError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        if self.saved is not None:
            self.accept()

    def _handover(self, counted: int):
        """(amount, destination) or None when no handover was asked for or nothing is left to hand over."""
        if not self.hand_check.isChecked():
            return None
        amount = counted - parse_money(self.keep.text())
        return (amount, self.hand_to.currentData()) if amount > 0 else None

    def _close_and_hand_over(self, args: dict, handover: tuple):
        amount, destination = handover
        kind, target = destination.split(":")
        extra = dict(handover=amount, partner_id=int(target) if kind == "partner" else None,
                     bank_account=target if kind == "bank" else None)
        try:
            return treasury.close_and_hand_over(self.session.con, self.session.user, **args, **extra)
        except NeedsConfirmation as e:
            if not confirm_warnings(self, e, "تأكيد التسليم", ask):
                return None
            return treasury.close_and_hand_over(self.session.con, self.session.user, confirmed=True, **args, **extra)

    def cancel_last(self) -> None:
        if self._last is None:
            return
        dlg = CancelClosingDialog(self.session, self._last[0], self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.saved = dlg.saved
            self.accept()


class CancelClosingDialog(Modal):
    def __init__(self, session, closing_id: int, parent=None):
        super().__init__("إلغاء إقفال", parent, size="small")
        self.session, self.closing_id, self.saved = session, closing_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("يُسجَّل مستند إلغاء ويُعكس قيد الفرق إن وُجد، ثم يمكن إقفال التاريخ من جديد."))
        f = form()
        self.memo = QLineEdit()
        f.addRow("سبب الإلغاء *", self.memo)
        self.body.addLayout(f)
        self.add_footer("إلغاء الإقفال", self.save)

    def save(self) -> None:
        try:
            self.saved = cash_closing.cancel_closing(self.session.con, self.session.user, request_key=self._key,
                                                     closing_id=self.closing_id, memo=self.memo.text())
        except (ClosingError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class SafeCountDialog(Modal):
    def __init__(self, session, parent=None):
        super().__init__("جرد الخزنة", parent, size="medium")
        self.session, self.saved = session, None
        self._key = uuid.uuid4().hex
        con = session.con
        _, self._book = cash_closing.book_snapshot(con, safe_count.SAFE)
        self._last = last = safe_count.latest_count(con)
        self.body.addWidget(muted("عُدّ النقد في الخزنة وأدخل المجموع. الفرق يحتاج سببًا ويُرحَّل على حساب عجز الخزنة أو زيادتها."))
        self.body.addWidget(muted("آخر جرد: " + (f"{ltr(last[1])} · {ltr(last[2])} · {ltr(last[3])}" if last else "لا يوجد")))
        f = form()
        self.date = DateEdit()
        self.date.setText(date.today().isoformat())
        self.counted = ltr_edit("0.00")
        self.diff_label = QLabel("—")
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("سبب الفرق (إلزامي إن وُجد فرق)")
        f.addRow("تاريخ الجرد", self.date)
        f.addRow("رصيد الخزنة الدفتري", QLabel(ltr(fmt(self._book))))
        f.addRow("العد الفعلي *", self.counted)
        f.addRow("الفرق", self.diff_label)
        f.addRow("سبب الفرق", self.memo)
        self.body.addLayout(f)
        self.counted.textChanged.connect(self._diff)
        self.cancel_btn = danger_button("إلغاء آخر جرد")
        self.cancel_btn.setVisible(last is not None)
        self.cancel_btn.clicked.connect(self.cancel_last)
        self.body.addWidget(self.cancel_btn)
        self.add_footer("حفظ الجرد", self.save)
        self._diff()
        self.counted.setFocus()

    def _diff(self) -> None:
        try:
            diff = parse_money(self.counted.text()) - self._book
        except MoneyError:
            set_financial_difference(self.diff_label, None, "—")
            return
        text = ltr(fmt(diff)) + (" (عجز)" if diff < 0 else " (زيادة)" if diff > 0 else " (مطابق)")
        set_financial_difference(self.diff_label, diff, text)

    def save(self) -> None:
        try:
            counted = parse_money(self.counted.text())
        except MoneyError as e:
            self.notice.show_message(f"العد الفعلي: {e}")
            return
        diff = counted - self._book
        if diff and not ask(self, "تأكيد الفرق", f"الفرق {ltr(fmt(diff))} سيُرحَّل على حساب "
                            + ("عجز الخزنة" if diff < 0 else "زيادة الخزنة قيد التحقيق") + ". المتابعة؟", danger=True):
            return
        try:
            self.saved = safe_count.count_safe(self.session.con, self.session.user, request_key=self._key,
                                               count_date=self.date.text().strip(), counted=counted,
                                               expected_book=self._book, memo=self.memo.text())
        except (ClosingError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()

    def cancel_last(self) -> None:
        dlg = CancelSafeCountDialog(self.session, self._last[0], self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.saved = dlg.saved
            self.accept()


class CancelSafeCountDialog(Modal):
    def __init__(self, session, count_id: int, parent=None):
        super().__init__("إلغاء جرد الخزنة", parent, size="small")
        self.session, self.count_id, self.saved = session, count_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("يُسجَّل مستند إلغاء ويُعكس قيد الفرق إن وُجد، ثم يمكن جرد التاريخ من جديد."))
        f = form()
        self.memo = QLineEdit()
        f.addRow("سبب الإلغاء *", self.memo)
        self.body.addLayout(f)
        self.add_footer("إلغاء الجرد", self.save)

    def save(self) -> None:
        try:
            self.saved = safe_count.cancel_count(self.session.con, self.session.user, request_key=self._key,
                                                 count_id=self.count_id, memo=self.memo.text())
        except (ClosingError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()
