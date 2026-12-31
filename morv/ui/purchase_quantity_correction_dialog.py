"""Manager dialog to correct a posted purchase line's quantity, re-dividing its own fixed cost total."""
import uuid

from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QSpinBox

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import quantity_corrections as corrections
from morv.ui.modal import Modal, ask
from morv.ui.posting_day import (needs_posting_day as _needs_posting_day, period_confirm_text,
                                 set_posting_range as _set_posting_range)
from morv.ui.widgets import DateEdit, field, muted, ro_field


class PurchaseQuantityCorrectionDialog(Modal):
    def __init__(self, session, invoice, parent=None):
        super().__init__("تصحيح كمية شراء", parent, size="medium")
        self.session, self.invoice = session, invoice
        self.request_key = f"pqc-{uuid.uuid4().hex}"
        self._preview = None
        self.body.addWidget(muted(f"فاتورة {ltr(invoice.number)} · {ltr(invoice.received_date)}", plain=True))
        self.line = QComboBox()
        kinds = corrections.purchase_line_kinds(session.con, invoice.id)
        for ln in invoice.lines:
            if kinds.get(ln.purchase_line_id) in corrections.SUPPORTED_KINDS:
                self.line.addItem(f"{ln.line_no}. {ln.item_name}", ln.purchase_line_id)
        self.current = ro_field("الكمية الحالية", "", True)
        self._row(field("الصنف", self.line), self.current)
        self.qty = QSpinBox()
        self.qty.setRange(1, 999999)
        self.direction = ro_field("الاتجاه", "", True)
        self._row(field("الكمية الصحيحة", self.qty), self.direction)
        self.unit_cost = ro_field("تكلفة الوحدة قبل/بعد التصحيح", "", True)
        self.body.addWidget(self.unit_cost)
        self.warning = muted("لا يغيّر إجمالي تكلفة الفاتورة (ثابت) ولا يُنشئ قيدًا محاسبيًا؛ يُعاد توزيعها على "
                             "الكمية الصحيحة فقط. يُرفض بعد استهلاك أي جزء من الدفعة أو انخفاض قيمتها.", plain=True)
        self.body.addWidget(self.warning)
        self.posting = DateEdit()
        self.posting_field = field("تاريخ ترحيل التصحيح (داخل فترة مفتوحة)", self.posting)
        self.posting_field.setVisible(False)
        self.body.addWidget(self.posting_field)
        self.posting.textChanged.connect(lambda _t: self.refresh(keep_day=True))
        self.confirm = QCheckBox("")
        self.body.addWidget(self.confirm)
        self.period_confirm = QCheckBox("")
        self.period_confirm.setVisible(False)
        self.body.addWidget(self.period_confirm)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("مثال: الكمية الفعلية المستلمة عشرة بحسب إذن الاستلام")
        self.reference = QLineEdit()
        self.reference.setPlaceholderText("اختياري")
        self._row(field("سبب التصحيح *", self.reason), field("مرجع داعم (اختياري)", self.reference), stretch=(2, 1))
        self.save_btn = self.add_footer("اعتماد التصحيح", self.save, "إلغاء")
        self.line.currentIndexChanged.connect(self.load_line)
        self.qty.valueChanged.connect(lambda _v: self.refresh(keep_day=True))
        self.load_line()

    def _row(self, *widgets, stretch=(1, 1)) -> None:
        row = QHBoxLayout()
        for w, share in zip(widgets, stretch, strict=True):
            row.addWidget(w, share)
        self.body.addLayout(row)

    def _show(self, widget, text: str) -> None:
        widget.findChild(QLineEdit).setText(text)

    def line_id(self) -> int:
        return self.line.currentData()

    def load_line(self) -> None:
        line_id = self.line_id()
        posted = next((ln for ln in self.invoice.lines if ln.purchase_line_id == line_id), None)
        self.qty.blockSignals(True)
        if posted is not None:
            current, _cost = corrections.purchase_quantity_cost(self.session.con, line_id)
            self.qty.setValue(current)
            self._show(self.current, ltr(str(current)))
        self.qty.blockSignals(False)
        self.refresh()

    def posting_day(self) -> str | None:
        return self.posting.text() if not self.posting_field.isHidden() else None

    def refresh(self, keep_day: bool = False) -> None:
        """Re-reads the preview and drops the manager's earlier confirmation: it applied to other figures."""
        self.confirm.setChecked(False)
        self.period_confirm.setChecked(False)
        self.period_confirm.setVisible(False)
        self._show(self.direction, "")
        self._show(self.unit_cost, "")
        self._preview = None
        self.save_btn.setEnabled(False)
        posted = next((ln for ln in self.invoice.lines if ln.purchase_line_id == self.line_id()), None)
        if posted is None:
            self.notice.show_message("لا أصناف مخزّنة قابلة للتصحيح في هذه الفاتورة")
            return
        current, cost = corrections.purchase_quantity_cost(self.session.con, self.line_id())
        self._show(self.current, ltr(str(current)))
        self._show(self.unit_cost, ltr(fmt(cost)))
        new_qty = self.qty.value()
        if not keep_day:
            need = _needs_posting_day(self.invoice.received_date)
            self.posting_field.setVisible(need)
            if need:
                _set_posting_range(self.posting, self.invoice.received_date)
        try:
            p = corrections.preview_purchase(self.session.con, self.line_id(), new_qty, self.posting_day())
        except corrections.CorrectionError as e:
            self.notice.show_message(str(e))
            return
        self.notice.show_message("", "success")
        self._preview = p
        self._show(self.direction, "زيادة" if p.direction == "increase" else "نقص")
        self._show(self.unit_cost, f"{ltr(fmt(p.old_unit_cost))} ← {ltr(fmt(p.new_unit_cost))}")
        self.period_confirm.setVisible(p.period_differs)
        if p.period_differs:
            self.period_confirm.setText(period_confirm_text(p.posting_date, p.received_date))
        self.confirm.setText(f"أؤكد أن الكمية الصحيحة المستلمة لهذا الصنف {ltr(str(new_qty))}")
        self.save_btn.setEnabled(True)

    def save(self) -> None:
        if not self.reason.text().strip():
            self.show_missing(self.reason, "اكتب سبب التصحيح")
            return
        if not self.confirm.isChecked():
            self.show_missing(self.confirm, "أكّد الكمية الصحيحة")
            return
        p = self._preview
        if p is None:
            return
        if p.period_differs and not self.period_confirm.isChecked():
            self.show_missing(self.period_confirm, "أكّد أثر التصحيح على الفترة المحاسبية")
            return
        if not ask(self, "تأكيد تصحيح الكمية",
                  "يُعاد توزيع تكلفة الفاتورة الثابتة على الكمية الصحيحة. لا يمكن تعديل المستند بعد ترحيله "
                  "(يُعكس بمستند عكسي). متابعة؟"):
            return
        self.save_btn.setEnabled(False)
        try:
            corrections.post_purchase_correction(
                self.session.con, self.session.user, request_key=self.request_key, purchase_line_id=self.line_id(),
                new_qty=p.new_qty, reason=self.reason.text(), reference=self.reference.text(),
                expected_cost_total=p.cost_total, expected_recorded_qty=p.recorded_qty,
                posting_date=self.posting_day(), period_effect_confirmed=self.period_confirm.isChecked())
        except (corrections.CorrectionError, *corrections.STORAGE_ERRORS) as e:
            self.refresh(keep_day=True)
            self.notice.show_message(str(e))
            return
        self.accept()


class PurchaseQuantityReversalDialog(Modal):
    def _show(self, widget, text: str) -> None:
        widget.findChild(QLineEdit).setText(text)

    def __init__(self, session, invoice, parent=None):
        super().__init__("عكس تصحيح كمية شراء", parent, size="medium")
        self.session, self.invoice = session, invoice
        self.request_key = f"pqr-{uuid.uuid4().hex}"
        self.body.addWidget(muted("يُسجَّل مستند عكسي ولا يُحذف التصحيح الأصلي؛ يُرفض بعد استهلاك الدفعة.",
                                  plain=True))
        self.pick = QComboBox()
        for c in invoice.corrections:
            if c[2] == "correction" and not c[10]:
                delta = ltr(f"{corrections.history_delta(c):+d}")
                self.pick.addItem(f"{ltr(c[1])} · صنف {ltr(str(c[3]))} · {delta}", c[0])
        self.body.addWidget(field("التصحيح", self.pick))
        self.remaining = muted("", plain=True)
        self.body.addWidget(self.remaining)
        self.unit_cost = ro_field("تكلفة الوحدة قبل/بعد العكس", "", True)
        self.body.addWidget(self.unit_cost)
        self.posting = DateEdit()
        self.posting_field = field("تاريخ ترحيل العكس (داخل فترة مفتوحة)", self.posting)
        self.posting_field.setVisible(False)
        self.body.addWidget(self.posting_field)
        self.reason = QLineEdit()
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.confirm = QCheckBox("أؤكد عكس هذا التصحيح")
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
        self.confirm.setChecked(False)
        self.period_confirm.setChecked(False)
        self.period_confirm.setVisible(False)
        self._preview = None
        self.save_btn.setEnabled(False)
        correction_id = self.pick.currentData()
        if correction_id is None:
            self.remaining.setText("")
            self._show(self.unit_cost, "")
            self.notice.show_message("لا تصحيح فعّال لعكسه")
            return
        try:
            if not keep_day:
                first = corrections.purchase_reversal_preview(self.session.con, correction_id)
                self.posting_field.setVisible(_needs_posting_day(first.original_posting_date, first.received_date))
                if not self.posting_field.isHidden():
                    _set_posting_range(self.posting, max(first.original_posting_date, first.received_date))
            p = corrections.purchase_reversal_preview(self.session.con, correction_id, self.posting_day())
        except corrections.CorrectionError as e:
            self.remaining.setText("")
            self._show(self.unit_cost, "")
            self.notice.show_message(str(e))
            return
        self.notice.show_message("", "success")
        self._preview = p
        self.remaining.setText(f"الاتجاه الأصلي: {'زيادة' if p.direction == 'increase' else 'نقص'} "
                               f"{ltr(str(p.qty))}.")
        self._show(self.unit_cost, f"{ltr(fmt(p.current_unit_cost))} ← {ltr(fmt(p.restored_unit_cost))}")
        self.period_confirm.setVisible(p.period_differs)
        if p.period_differs:
            self.period_confirm.setText(period_confirm_text(p.posting_date, p.original_posting_date,
                                                            p.received_date))
        self.save_btn.setEnabled(True)

    def save(self) -> None:
        p = self._preview
        if p is None:
            return
        if not self.reason.text().strip():
            self.show_missing(self.reason, "اكتب سبب العكس")
            return
        if not self.confirm.isChecked():
            self.show_missing(self.confirm, "أكّد عكس التصحيح")
            return
        if p.period_differs and not self.period_confirm.isChecked():
            self.show_missing(self.period_confirm, "أكّد أثر العكس على الفترة المحاسبية")
            return
        if not ask(self, "تأكيد العكس", "سيُسجَّل مستند عكسي ولا يُحذف الأصل. متابعة؟"):
            return
        try:
            corrections.reverse_purchase_correction(
                self.session.con, self.session.user, request_key=self.request_key, correction_id=p.correction_id,
                reason=self.reason.text(), posting_date=self.posting_day(),
                period_effect_confirmed=self.period_confirm.isChecked())
        except (corrections.CorrectionError, *corrections.STORAGE_ERRORS) as e:
            self.refresh(keep_day=True)
            self.notice.show_message(str(e))
            return
        self.accept()
