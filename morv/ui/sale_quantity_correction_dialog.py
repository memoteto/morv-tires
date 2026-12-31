"""Dialog where a manager adds units to a posted sale line by linking a posted count shortage."""
import uuid
from dataclasses import replace

from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLineEdit

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import quantity_corrections as corrections
from morv.ui.modal import Modal, ask
from morv.ui.posting_day import (needs_posting_day as _needs_posting_day, period_confirm_text,
                                 set_posting_range as _set_posting_range)
from morv.ui.widgets import DateEdit, field, muted, ro_field


class SaleQuantityCorrectionDialog(Modal):
    def __init__(self, session, sale, parent=None):
        super().__init__("تصحيح كمية بيع", parent, size="medium")
        self.session, self.sale = session, sale
        self.request_key = f"sqc-{uuid.uuid4().hex}"
        self.body.addWidget(muted(f"فاتورة {ltr(sale.number)} · {ltr(sale.sale_date)}", plain=True))
        self.line = QComboBox()
        for ln in sale.lines:
            self.line.addItem(f"{ln.line_no}. {ln.item_name}", ln.sale_line_id)
        self.adjustment = QComboBox()
        self._row(field("الصنف", self.line), field("تسوية الجرد (عجز مرحّل لنفس الصنف)", self.adjustment))
        self.adjustment_info = muted("", plain=True)
        self.body.addWidget(self.adjustment_info)
        self.qty_change = ro_field("الكمية: من المسجلة إلى المصححة", "", True)
        self.total = ro_field("إجمالي السطر (ثابت)", "", True)
        self.unit = ro_field("سعر الوحدة المصحح", "", True)
        self.cost = ro_field("التكلفة المنقولة من فروق الجرد", "", True)
        self._row(self.qty_change, self.total)
        self._row(self.unit, self.cost)
        self.warning = muted("لا يغيّر الإيراد أو الضريبة أو الدفعات أو العقد ولا يصرف مخزونًا. "
                             "المرتجع من هذا السطر يُوقف بعد التصحيح.", plain=True)
        self.body.addWidget(self.warning)
        self.show_entry = QCheckBox("عرض القيد المحاسبي")
        self.entry = muted("", plain=True)
        self.entry.setVisible(False)
        self.show_entry.toggled.connect(self.entry.setVisible)
        self.body.addWidget(self.show_entry)
        self.body.addWidget(self.entry)
        self.posting = DateEdit()
        self.posting_field = field("تاريخ ترحيل القيد (داخل فترة مفتوحة)", self.posting)
        self.posting_field.setVisible(False)
        self.body.addWidget(self.posting_field)
        self.posting.textChanged.connect(lambda _t: self.refresh(keep_day=True))
        self.confirm = QCheckBox("أؤكد أن تسوية الجرد المختارة تخص هذا البيع نفسه")
        self.body.addWidget(self.confirm)
        self.period_confirm = QCheckBox("")
        self.period_confirm.setVisible(False)
        self.body.addWidget(self.period_confirm)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("مثال: الكمية الفعلية إطاران بحسب أمر التسليم")
        self.reference = QLineEdit()
        self.reference.setPlaceholderText("اختياري")
        self._row(field("سبب التصحيح *", self.reason), field("مرجع داعم (اختياري)", self.reference), stretch=(2, 1))
        self.save_btn = self.add_footer("اعتماد التصحيح", self.save, "إلغاء")
        self.line.currentIndexChanged.connect(self.load_candidates)
        self.adjustment.currentIndexChanged.connect(lambda _i: self.refresh())
        self.load_candidates()

    def _row(self, *widgets, stretch=(1, 1)) -> None:
        row = QHBoxLayout()
        for w, share in zip(widgets, stretch, strict=True):
            row.addWidget(w, share)
        self.body.addLayout(row)

    def line_id(self) -> int:
        return self.line.currentData()

    def load_candidates(self) -> None:
        self.adjustment.blockSignals(True)
        self.adjustment.clear()
        self._dates = {}
        for c in corrections.candidates(self.session.con, self.line_id()):
            self._dates[c.adjustment_line_id] = c.adjust_date
            self.adjustment.addItem(f"{ltr(c.number)} · {ltr(c.adjust_date)} · الكمية {ltr(str(c.qty))}", c.adjustment_line_id)
        self.adjustment.blockSignals(False)
        self.refresh()

    def _show(self, widget, text: str) -> None:
        widget.findChild(QLineEdit).setText(text)

    def posting_day(self) -> str | None:
        return self.posting.text() if not self.posting_field.isHidden() else None

    def refresh(self, keep_day: bool = False) -> None:
        """Re-reads the preview and drops the manager's earlier confirmation: it applied to other figures."""
        self.confirm.setChecked(False)
        self.period_confirm.setChecked(False)
        self.period_confirm.setVisible(False)
        adj_date = self._dates.get(self.adjustment.currentData())
        if adj_date and not keep_day:
            floor = max(self.sale.sale_date, adj_date)
            need = _needs_posting_day(self.sale.sale_date, adj_date)
            self.posting_field.setVisible(need)
            if need:
                _set_posting_range(self.posting, floor)
        for w in (self.qty_change, self.total, self.unit, self.cost):
            self._show(w, "")
        self.adjustment_info.setText("")
        self.entry.setText("")
        self.save_btn.setEnabled(False)
        if self.adjustment.currentData() is None:
            self.notice.show_message("لا توجد تسوية جرد (عجز مرحّل غير معكوس) لهذا الصنف متاحة للربط")
            return
        try:
            p = corrections.preview(self.session.con, self.line_id(), self.adjustment.currentData(), self.posting_day())
        except corrections.CorrectionError as e:
            self.notice.show_message(str(e))
            return
        self.notice.show_message("", "success")
        self._preview = p
        posted_line = next(ln for ln in self.sale.lines if ln.sale_line_id == self.line_id())
        unit = replace(posted_line, added_qty=p.effective_after - posted_line.qty).corrected_unit_price
        self._show(self.qty_change, ltr(f"{p.recorded_qty + p.corrected_before} → {p.effective_after}"))
        self._show(self.total, ltr(fmt(p.line_value)))
        self._show(self.unit, ltr(fmt(unit)))
        self._show(self.cost, ltr(fmt(p.amount)))
        self.adjustment_info.setText(f"التسوية {ltr(p.adjustment_number)} · {ltr(p.adjustment_date)} · "
                                     f"{p.adjustment_reason} · الكمية {ltr(str(p.qty))}")
        self.entry.setText(f"من حساب {ltr(p.cogs_account)} (تكلفة المبيعات) إلى حساب {ltr('5270')} (فروق الجرد) "
                           f"بمبلغ {ltr(fmt(p.amount))}، بتاريخ ترحيل {ltr(p.posting_date)}. لا حركة مخزون.")
        self.period_confirm.setVisible(p.period_differs)
        if p.period_differs:
            self.period_confirm.setText(period_confirm_text(p.posting_date, p.sale_date, p.adjustment_date))
        self.save_btn.setEnabled(True)

    def save(self) -> None:
        if not self.reason.text().strip():
            self.show_missing(self.reason, "اكتب سبب التصحيح")
            return
        if not self.confirm.isChecked():
            self.show_missing(self.confirm, "أكّد أن التسوية تخص هذا البيع")
            return
        p = self._preview
        if p.period_differs and not self.period_confirm.isChecked():
            self.show_missing(self.period_confirm, "أكّد أثر القيد على الفترة المحاسبية")
            return
        if not ask(self, "تأكيد تصحيح الكمية", f"ستُنقل تكلفة {ltr(fmt(p.amount))} إلى تكلفة المبيعات "
                                               "ولا يمكن تعديل المستند بعد ترحيله (يُعكس بمستند عكسي). متابعة؟"):
            return
        self.save_btn.setEnabled(False)
        try:
            corrections.post_correction(
                self.session.con, self.session.user, request_key=self.request_key, sale_line_id=self.line_id(),
                adjustment_line_id=self.adjustment.currentData(), reason=self.reason.text(),
                reference=self.reference.text(), confirmed_same_sale=True, expected_amount=p.amount,
                expected_qty=p.qty, expected_effective_before=p.recorded_qty + p.corrected_before,
                posting_date=self.posting_day(), period_effect_confirmed=self.period_confirm.isChecked())
        except (corrections.CorrectionError, *corrections.STORAGE_ERRORS) as e:
            self.refresh(keep_day=True)
            self.notice.show_message(str(e))
            return
        self.accept()


class SaleQuantityReversalDialog(Modal):
    def __init__(self, session, sale, parent=None):
        super().__init__("عكس تصحيح كمية بيع", parent, size="medium")
        self.session, self.sale = session, sale
        self.request_key = f"sqr-{uuid.uuid4().hex}"
        self.body.addWidget(muted("للارتباط الخاطئ المثبت فقط، ولا يُستعمل لتجاوز حجب المرتجع. يُسجَّل قيد عكسي "
                                  "ولا يُحذف التصحيح الأصلي.", plain=True))
        self.pick = QComboBox()
        for c in sale.corrections:
            if c[2] == "correction" and not c[10]:                   # c[10]: already reversed (not c.reason, c[9])
                self.pick.addItem(f"{ltr(c[1])} · السطر {ltr(str(c[3]))} · {ltr('+' + str(c[4]))}", c[0])
        self.body.addWidget(field("التصحيح", self.pick))
        self.remaining = muted("", plain=True)
        self.body.addWidget(self.remaining)
        self.posting = DateEdit()
        self.posting_field = field("تاريخ ترحيل القيد العكسي (داخل فترة مفتوحة)", self.posting)
        self.posting_field.setVisible(False)
        self.body.addWidget(self.posting_field)
        self.reason = QLineEdit()
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.confirm = QCheckBox("")
        self.body.addWidget(self.confirm)
        self.period_confirm = QCheckBox("")
        self.period_confirm.setVisible(False)
        self.body.addWidget(self.period_confirm)
        self.save_btn = self.add_footer("عكس التصحيح", self.save, "إلغاء")
        self._preview = None
        self.pick.currentIndexChanged.connect(lambda _i: self.refresh())
        self.posting.textChanged.connect(lambda _t: self.refresh(keep_day=True))
        self.refresh()

    def posting_day(self) -> str | None:
        return self.posting.text() if not self.posting_field.isHidden() else None

    def refresh(self, keep_day: bool = False) -> None:
        """Re-reads the line from the books; any change of document, date or figures clears the confirmations."""
        self.confirm.setChecked(False)
        self.period_confirm.setChecked(False)
        self.period_confirm.setVisible(False)
        self._preview = None
        self.save_btn.setEnabled(False)
        self.confirm.setText("أؤكد أن الارتباط كان خاطئًا")
        if self.pick.currentData() is None:
            self.remaining.setText("")
            self.notice.show_message("لا تصحيح فعّال لعكسه")
            return
        try:
            if not keep_day:
                first = corrections.reversal_preview(self.session.con, self.pick.currentData())
                self.posting_field.setVisible(_needs_posting_day(first.original_posting_date, first.sale_date,
                                                                 first.adjustment_date))
                if not self.posting_field.isHidden():
                    _set_posting_range(self.posting, max(first.original_posting_date, first.sale_date,
                                                         first.adjustment_date))
            p = corrections.reversal_preview(self.session.con, self.pick.currentData(), self.posting_day())
        except corrections.CorrectionError as e:
            self.remaining.setText("")
            self.notice.show_message(str(e))
            return
        self.notice.show_message("", "success")
        self._preview = p
        self.remaining.setText(f"الكمية الفعلية للسطر الآن {ltr(str(p.effective_now))}؛ بعد العكس "
                               f"{ltr(str(p.effective_after))} (المسجلة {ltr(str(p.recorded_qty))}).")
        self.confirm.setText(f"أؤكد أن الارتباط كان خاطئًا وأن الكمية الفعلية الصحيحة للسطر {ltr(str(p.effective_after))}")
        self.period_confirm.setVisible(p.period_differs)
        if p.period_differs:
            self.period_confirm.setText(period_confirm_text(p.posting_date, p.original_posting_date, p.sale_date,
                                                            p.adjustment_date))
        self.save_btn.setEnabled(True)

    def save(self) -> None:
        p = self._preview
        if p is None:
            return
        if not self.reason.text().strip():
            self.show_missing(self.reason, "اكتب سبب العكس")
            return
        if not self.confirm.isChecked():
            self.show_missing(self.confirm, "أكّد أن الارتباط كان خاطئًا والكمية المتبقية")
            return
        if p.period_differs and not self.period_confirm.isChecked():
            self.show_missing(self.period_confirm, "أكّد أثر القيد على الفترة المحاسبية")
            return
        if not ask(self, "تأكيد العكس", "سيُسجَّل قيد عكسي ولا يُحذف الأصل. متابعة؟"):
            return
        try:
            corrections.reverse_correction(
                self.session.con, self.session.user, request_key=self.request_key, correction_id=p.correction_id,
                reason=self.reason.text(), confirmed_wrong_link=True, expected_effective_after=p.effective_after,
                posting_date=self.posting_day(), period_effect_confirmed=self.period_confirm.isChecked())
        except (corrections.CorrectionError, *corrections.STORAGE_ERRORS) as e:
            self.refresh(keep_day=True)
            self.notice.show_message(str(e))
            return
        self.accept()
