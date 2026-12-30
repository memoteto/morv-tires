"""Dialog where a manager adds units to a posted sale line by linking a posted count shortage."""
import uuid
from dataclasses import replace

from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import sale_quantity_corrections as corrections
from morv.ui.modal import Modal, ask
from morv.ui.widgets import field, muted, ro_field


class SaleQuantityCorrectionDialog(Modal):
    def __init__(self, session, sale, parent=None):
        super().__init__("تصحيح كمية بيع", parent, size="medium")
        self.session, self.sale = session, sale
        self.request_key = f"sqc-{uuid.uuid4().hex}"
        self.body.addWidget(muted("يصحّح كمية مسجلة بأقل من الفعلية مع بقاء قيمة الفاتورة صحيحة. لا يغيّر الإيراد ولا "
                                  "الضريبة ولا الدفعات ولا العقد، ولا يصرف مخزونًا جديدًا: ينقل تكلفة عجز جرد مرحّل "
                                  "من حساب فروق الجرد إلى تكلفة المبيعات.", plain=True))
        self.body.addWidget(ro_field("الفاتورة", sale.number, True))
        self.line = QComboBox()
        for ln in sale.lines:
            self.line.addItem(f"{ln.line_no}. {ln.item_name}", ln.sale_line_id)
        self.body.addWidget(field("الصنف", self.line))
        self.adjustment = QComboBox()
        self.body.addWidget(field("تسوية الجرد المرتبطة (عجز مرحّل لنفس الصنف)", self.adjustment))
        self.recorded = ro_field("الكمية المسجلة في الفاتورة", "", True)
        self.after = ro_field("الكمية الفعلية بعد التصحيح (كامل كمية التسوية)", "", True)
        self.value = ro_field("قيمة السطر (لا تتغير) وسعر الوحدة بعد التصحيح", "", True)
        self.adjustment_info = ro_field("التسوية: التاريخ والسبب", "")
        self.cost = ro_field("التكلفة المنقولة من فروق الجرد إلى تكلفة المبيعات", "", True)
        self.effect = muted("", plain=True)
        for w in (self.recorded, self.after, self.value, self.adjustment_info, self.cost, self.effect):
            self.body.addWidget(w)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("مثال: الكمية الفعلية إطاران بحسب أمر التسليم")
        self.reference = QLineEdit()
        self.reference.setPlaceholderText("رقم أمر التسليم أو أي مستند داعم")
        self.body.addWidget(field("سبب التصحيح *", self.reason))
        self.body.addWidget(field("مرجع المستند الداعم", self.reference))
        self.confirm = QCheckBox("أؤكد أن تسوية الجرد المختارة تخص هذا البيع نفسه")
        self.body.addWidget(self.confirm)
        self.save_btn = self.add_footer("اعتماد التصحيح", self.save, "إلغاء")
        self.line.currentIndexChanged.connect(self.load_candidates)
        self.adjustment.currentIndexChanged.connect(self.refresh)
        self.load_candidates()

    def line_id(self) -> int:
        return self.line.currentData()

    def load_candidates(self) -> None:
        self.adjustment.blockSignals(True)
        self.adjustment.clear()
        for c in corrections.candidates(self.session.con, self.line_id()):
            self.adjustment.addItem(f"{c.number} · {c.adjust_date} · الكمية {c.qty}", c.adjustment_line_id)
        self.adjustment.blockSignals(False)
        self.refresh()

    def _show(self, widget, text: str) -> None:
        widget.findChild(QLineEdit).setText(text)

    def refresh(self) -> None:
        self.confirm.setChecked(False)
        for w in (self.recorded, self.after, self.value, self.adjustment_info, self.cost):
            self._show(w, "")
        self.effect.setText("")
        self.save_btn.setEnabled(False)
        if self.adjustment.currentData() is None:
            self.notice.show_message("لا توجد تسوية جرد (عجز مرحّل غير معكوس) لهذا الصنف متاحة للربط")
            return
        try:
            p = corrections.preview(self.session.con, self.line_id(), self.adjustment.currentData())
        except corrections.CorrectionError as e:
            self.notice.show_message(str(e))
            return
        self.notice.show_message("", "success")
        self._preview = p
        posted_line = next(ln for ln in self.sale.lines if ln.sale_line_id == self.line_id())
        unit = replace(posted_line, added_qty=p.effective_after - posted_line.qty).corrected_unit_price
        self._show(self.recorded, ltr(str(p.recorded_qty)))
        self._show(self.after, ltr(f"{p.effective_after}  (الفرق +{p.qty + p.corrected_before})"))
        self._show(self.value, ltr(f"{fmt(p.line_value)}  ·  {fmt(unit)}"))
        self._show(self.adjustment_info, f"{p.adjustment_number} · {p.adjustment_date} · {p.adjustment_reason}")
        self._show(self.cost, ltr(fmt(p.amount)))
        self.effect.setText(f"القيد: من حساب {ltr(p.cogs_account)} (تكلفة المبيعات) إلى حساب {ltr('5270')} "
                            f"(فروق الجرد) بمبلغ {ltr(fmt(p.amount))}. لا حركة مخزون ولا تغيير في الإيراد أو الضريبة "
                            "أو الخزينة أو المديونية أو التقسيط. المرتجع من هذا السطر يُوقف بعد التصحيح.")
        self.save_btn.setEnabled(True)

    def save(self) -> None:
        if not self.reason.text().strip():
            self.notice.show_message("اكتب سبب التصحيح")
            return
        if not self.confirm.isChecked():
            self.notice.show_message("أكّد أن التسوية تخص هذا البيع")
            return
        if not ask(self, "تأكيد تصحيح الكمية", f"ستُنقل تكلفة {ltr(fmt(self._preview.amount))} إلى تكلفة المبيعات "
                                               "ولا يمكن تعديل المستند بعد ترحيله (يُعكس بمستند عكسي). متابعة؟"):
            return
        self.save_btn.setEnabled(False)
        try:
            corrections.post_correction(
                self.session.con, self.session.user, request_key=self.request_key, sale_line_id=self.line_id(),
                adjustment_line_id=self.adjustment.currentData(), reason=self.reason.text(),
                reference=self.reference.text(), confirmed_same_sale=True, expected_amount=self._preview.amount)
        except (corrections.CorrectionError, *corrections.STORAGE_ERRORS) as e:
            self.refresh()
            self.notice.show_message(str(e))
            return
        self.accept()


class SaleQuantityReversalDialog(Modal):
    def __init__(self, session, sale, parent=None):
        super().__init__("عكس تصحيح كمية بيع", parent, size="small")
        self.session = session
        self.request_key = f"sqr-{uuid.uuid4().hex}"
        self.body.addWidget(muted("للارتباط الخاطئ المثبت فقط: يُسجَّل قيد عكسي يعيد التكلفة إلى فروق الجرد وتعود كمية الفاتورة "
                                  "إلى المسجلة. لا يُستعمل لتجاوز حجب المرتجع، ولا يُحذف التصحيح الأصلي.", plain=True))
        self.pick = QComboBox()
        for c in sale.corrections:
            if c[2] == "correction" and not c[9]:
                self.pick.addItem(f"{c[1]} · السطر {c[3]} · +{c[4]}", c[0])
        self.body.addWidget(field("التصحيح", self.pick))
        self.reason = QLineEdit()
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.confirm = QCheckBox("أؤكد أن الارتباط كان خاطئًا وأن الكمية الفعلية تساوي المسجلة في الفاتورة")
        self.body.addWidget(self.confirm)
        self.add_footer("عكس التصحيح", self.save, "إلغاء")

    def save(self) -> None:
        if not self.reason.text().strip():
            self.notice.show_message("اكتب سبب العكس")
            return
        if not self.confirm.isChecked():
            self.notice.show_message("أكّد أن الارتباط كان خاطئًا")
            return
        if not ask(self, "تأكيد العكس", "سيُسجَّل قيد عكسي ولا يُحذف الأصل. متابعة؟"):
            return
        try:
            corrections.reverse_correction(self.session.con, self.session.user, request_key=self.request_key,
                                           correction_id=self.pick.currentData(), reason=self.reason.text(),
                                           confirmed_wrong_link=True)
        except (corrections.CorrectionError, *corrections.STORAGE_ERRORS) as e:
            self.notice.show_message(str(e))
            return
        self.accept()
