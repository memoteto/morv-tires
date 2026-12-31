"""Manager dialog to correct a posted sale line's quantity directly, or by linking a count shortage."""
import uuid
from dataclasses import replace

from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QSpinBox, QWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import inventory, lot_prices, quantity_corrections as corrections
from morv.ui import dot_pick_dialog
from morv.ui.modal import Modal, ask
from morv.ui.posting_day import (needs_posting_day as _needs_posting_day, period_confirm_text,
                                 set_posting_range as _set_posting_range)
from morv.ui.widgets import DateEdit, field, muted, ro_field


class SaleQuantityCorrectionDialog(Modal):
    def __init__(self, session, sale, parent=None):
        super().__init__("تصحيح كمية بيع", parent, size="medium")
        self.session, self.sale = session, sale
        self.request_key = f"sqc-{uuid.uuid4().hex}"
        self._preview = None
        self._dates = {}
        self.body.addWidget(muted(f"فاتورة {ltr(sale.number)} · {ltr(sale.sale_date)}", plain=True))
        self.line = QComboBox()
        kinds = corrections.sale_line_kinds(session.con, sale.id)
        for ln in sale.lines:
            if kinds.get(ln.sale_line_id) in corrections.SUPPORTED_KINDS:
                self.line.addItem(f"{ln.line_no}. {ln.item_name}", ln.sale_line_id)
        self.current = ro_field("الكمية الحالية", "", True)
        self._row(field("الصنف", self.line), self.current)
        self.qty = QSpinBox()
        self.qty.setRange(1, 999999)
        self.direction = ro_field("الاتجاه", "", True)
        self._row(field("الكمية الصحيحة", self.qty), self.direction)
        self.impact = ro_field("أثر التكلفة (تكلفة المبيعات)", "", True)
        self.body.addWidget(self.impact)
        self.warning = muted("لا يغيّر الإيراد أو الضريبة أو الدفعات أو العقد.", plain=True)
        self.body.addWidget(self.warning)
        self.advanced = QCheckBox("تفاصيل متقدمة")
        self.body.addWidget(self.advanced)
        self.adjustment = QComboBox()
        self.adjustment_row = field("ربط بتسوية جرد سابقة (اختياري؛ بدلًا من تصحيح مباشر)", self.adjustment)
        self.adjustment_row.setVisible(False)
        self.body.addWidget(self.adjustment_row)
        # Shown only for a direct increase: picks a non-oldest DOT lot when needed, tied to this dialog's own
        # request_key the same way an ordinary sale row is (post_direct_correction folds it into the digest).
        self._pick_lot_id: int | None = None
        self._pick_reason: str | None = None
        self._dot_code: str | None = None
        self.dot_label = muted("الدفعة: تلقائي (الأقدم)", plain=True)
        self.dot_btn = dot_pick_dialog.opener_button("اختيار دفعة DOT")
        self.dot_btn.clicked.connect(self._pick_dot)
        self.dot_widget = QWidget()
        dot_row = QHBoxLayout(self.dot_widget)
        dot_row.setContentsMargins(0, 0, 0, 0)
        dot_row.addWidget(self.dot_label, 2)
        dot_row.addWidget(self.dot_btn, 1)
        self.dot_widget.setVisible(False)
        self.body.addWidget(self.dot_widget)
        self.show_entry = QCheckBox("عرض القيد المحاسبي")
        self.show_entry.setVisible(False)
        self.entry = muted("", plain=True)
        self.entry.setVisible(False)
        self.show_entry.toggled.connect(self.entry.setVisible)
        self.advanced.toggled.connect(self.show_entry.setVisible)
        self.body.addWidget(self.show_entry)
        self.body.addWidget(self.entry)
        self.posting = DateEdit()
        self.posting_field = field("تاريخ ترحيل القيد (داخل فترة مفتوحة)", self.posting)
        self.posting_field.setVisible(False)
        self.body.addWidget(self.posting_field)
        self.posting.textChanged.connect(lambda _t: self.refresh(keep_day=True))
        self.confirm = QCheckBox("")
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
        self.qty.valueChanged.connect(lambda _v: self.refresh(keep_day=True))
        self.adjustment.currentIndexChanged.connect(lambda _i: self.refresh())
        self.advanced.toggled.connect(self._toggle_advanced)
        self.load_candidates()

    def _row(self, *widgets, stretch=(1, 1)) -> None:
        row = QHBoxLayout()
        for w, share in zip(widgets, stretch, strict=True):
            row.addWidget(w, share)
        self.body.addLayout(row)

    def _show(self, widget, text: str) -> None:
        widget.findChild(QLineEdit).setText(text)

    def line_id(self) -> int:
        return self.line.currentData()

    def linked(self) -> bool:
        return self.adjustment.currentData() is not None

    def _toggle_advanced(self, shown: bool) -> None:
        self.adjustment_row.setVisible(shown and self.adjustment.count() > 0)
        self.refresh(keep_day=True)

    def load_candidates(self) -> None:
        line_id = self.line_id()
        self._pick_lot_id, self._pick_reason, self._dot_code = None, None, None  # not carried across lines
        self._show_dot_label()
        self.qty.blockSignals(True)
        if line_id:
            current = corrections.effective_sale_qty(self.session.con, line_id)
            self.qty.setValue(current)
            self._show(self.current, ltr(str(current)))
        self.qty.blockSignals(False)
        self.adjustment.blockSignals(True)
        self.adjustment.clear()
        self._dates = {}
        cands = corrections.candidates(self.session.con, line_id) if line_id else []
        if cands:
            self.adjustment.addItem("بدون ربط (تصحيح مباشر)", None)
        for c in cands:
            self._dates[c.adjustment_line_id] = c.adjust_date
            self.adjustment.addItem(f"{ltr(c.number)} · {ltr(c.adjust_date)} · الكمية {ltr(str(c.qty))}",
                                   c.adjustment_line_id)
        self.adjustment.blockSignals(False)
        self.adjustment_row.setVisible(self.advanced.isChecked() and bool(cands))
        self.refresh()

    def posting_day(self) -> str | None:
        return self.posting.text() if not self.posting_field.isHidden() else None

    def refresh(self, keep_day: bool = False) -> None:
        """Re-reads the preview and drops the manager's earlier confirmation: it applied to other figures."""
        self.confirm.setChecked(False)
        self.period_confirm.setChecked(False)
        self.period_confirm.setVisible(False)
        self._show(self.impact, "")
        self._show(self.direction, "")
        self.dot_widget.setVisible(False)
        self.entry.setText("")
        self._preview = None
        self.save_btn.setEnabled(False)
        posted = next((ln for ln in self.sale.lines if ln.sale_line_id == self.line_id()), None)
        if posted is None:
            self.notice.show_message("لا أصناف مخزّنة قابلة للتصحيح في هذه الفاتورة")
            return
        self._show(self.current, ltr(str(corrections.effective_sale_qty(self.session.con, self.line_id()))))
        self.qty.setEnabled(not self.linked())
        if self.linked():
            self._refresh_linked(keep_day)
        else:
            self._refresh_direct(keep_day)

    def _refresh_direct(self, keep_day: bool) -> None:
        """target_qty is the manager's whole corrected quantity; preview_direct derives direction and the
        delta from a fresh read of the line's current state, so a concurrent change is never compounded."""
        target_qty = self.qty.value()
        if not keep_day:
            need = _needs_posting_day(self.sale.sale_date)
            self.posting_field.setVisible(need)
            if need:
                _set_posting_range(self.posting, self.sale.sale_date)
        try:
            p = corrections.preview_direct(self.session.con, self.line_id(), target_qty, self.posting_day())
            self.dot_widget.setVisible(self.advanced.isChecked() and p.direction == "increase" and p.item_kind == "tire")
            # The pick covers the whole delta, known only once the fresh preview above resolves it; a second,
            # pick-aware preview both validates the pick and carries its cost (unaffected) into what is shown.
            if p.direction == "increase" and self._pick_lot_id is not None:
                p = corrections.preview_direct(self.session.con, self.line_id(), target_qty, self.posting_day(),
                                               {self._pick_lot_id: p.qty})
        except corrections.CorrectionError as e:
            self.notice.show_message(str(e))
            return
        self.notice.show_message("", "success")
        self._preview = p
        self._show(self.direction, "زيادة" if p.direction == "increase" else "نقص")
        self._show(self.impact, ltr(fmt(p.net_cogs)))
        self._show_entry(p.entry_lines, p.posting_date)
        self.period_confirm.setVisible(p.period_differs)
        if p.period_differs:
            self.period_confirm.setText(period_confirm_text(p.posting_date, p.sale_date))
        self.confirm.setText(f"أؤكد أن الكمية الصحيحة لهذا الصنف {ltr(str(p.effective_after))}")
        self.save_btn.setEnabled(True)

    def _show_entry(self, lines, day) -> None:
        parts = [f"{ltr(account)} · {'مدين' if debit else 'دائن'} {ltr(fmt(debit or credit))}"
                 for account, debit, credit in lines]
        self.entry.setText("؛ ".join(parts) + f" · بتاريخ ترحيل {ltr(day)}.")

    def _show_dot_label(self) -> None:
        self.dot_label.setText("الدفعة: تلقائي (الأقدم)" if self._pick_lot_id is None
                               else f"الدفعة: DOT {ltr(self._dot_code or '—')}")

    def _pick_dot(self) -> None:
        item_id = corrections.sale_line_item(self.session.con, self.line_id())
        lots = inventory.available_lots(self.session.con, item_id)
        free = {lot[0]: lot[4] for lot in lots}
        auto = next((lot[0] for lot in lots if lot[4] > 0), None)
        chosen = dot_pick_dialog.pick_lot(
            self.session, item_id, free, self._pick_lot_id, auto,
            lambda lot: lot_prices.tier_price(self.session.con, item_id, lot, "retail"), self._pick_reason, self)
        if chosen is None:
            return
        self._pick_lot_id, self._pick_reason = chosen
        self._dot_code = next((lot[2] for lot in lots if lot[0] == self._pick_lot_id), None)
        self._show_dot_label()
        self.refresh(keep_day=True)

    def _refresh_linked(self, keep_day: bool) -> None:
        self.dot_widget.setVisible(False)       # adjustment_link is always an increase but never a lot pick
        adj_date = self._dates.get(self.adjustment.currentData())
        if adj_date and not keep_day:
            floor = max(self.sale.sale_date, adj_date)
            need = _needs_posting_day(self.sale.sale_date, adj_date)
            self.posting_field.setVisible(need)
            if need:
                _set_posting_range(self.posting, floor)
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
        unit = replace(next(ln for ln in self.sale.lines if ln.sale_line_id == self.line_id()),
                      added_qty=p.effective_after - next(
                          ln.qty for ln in self.sale.lines if ln.sale_line_id == self.line_id())).corrected_unit_price
        self.qty.blockSignals(True)
        self.qty.setValue(p.effective_after)
        self.qty.blockSignals(False)
        self._show(self.direction, "زيادة (ربط تسوية)")
        self._show(self.impact, ltr(fmt(p.amount)))
        self._show_entry(p.entry_lines, p.posting_date)
        self.entry.setText(self.entry.text() + f" لا حركة مخزون. التسوية {ltr(p.adjustment_number)} · "
                           f"{ltr(p.adjustment_date)} · {p.adjustment_reason}.")
        self.period_confirm.setVisible(p.period_differs)
        if p.period_differs:
            self.period_confirm.setText(period_confirm_text(p.posting_date, p.sale_date, p.adjustment_date))
        self.confirm.setText("أؤكد أن تسوية الجرد المختارة تخص هذا البيع نفسه")
        self.save_btn.setEnabled(True)
        _ = unit  # kept for a future unit-price display; not shown in the simplified summary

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
            self.show_missing(self.period_confirm, "أكّد أثر القيد على الفترة المحاسبية")
            return
        if self.linked():
            effect = f"ربط التسوية {ltr(p.adjustment_number)} دون حركة مخزون جديدة"
        elif p.direction == "increase":
            effect = f"صرف {ltr(str(p.qty))} من المخزون"
        else:
            effect = f"إعادة {ltr(str(p.qty))} إلى المخزون"
        if not ask(self, "تأكيد تصحيح الكمية",
                   f"{effect}. "
                  f"أثر تكلفة المبيعات {ltr(fmt(p.amount if self.linked() else p.net_cogs))}. "
                  "لا يمكن تعديل المستند بعد ترحيله (يُعكس بمستند عكسي). متابعة؟"):
            return
        self.save_btn.setEnabled(False)
        try:
            if self.linked():
                corrections.post_correction(
                    self.session.con, self.session.user, request_key=self.request_key, sale_line_id=self.line_id(),
                    adjustment_line_id=self.adjustment.currentData(), reason=self.reason.text(),
                    reference=self.reference.text(), confirmed_same_sale=True, expected_amount=p.amount,
                    expected_qty=p.qty, expected_effective_before=p.recorded_qty + p.corrected_before,
                    posting_date=self.posting_day(), period_effect_confirmed=self.period_confirm.isChecked())
            else:
                picks = ({self._pick_lot_id: p.qty} if p.direction == "increase" and self._pick_lot_id is not None
                        else None)
                corrections.post_direct_correction(
                    self.session.con, self.session.user, request_key=self.request_key, sale_line_id=self.line_id(),
                    target_qty=p.effective_after, reason=self.reason.text(), reference=self.reference.text(),
                    expected_amount=p.amount, expected_direction=p.direction,
                    expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines, picks=picks,
                    pick_reason=self._pick_reason, posting_date=self.posting_day(),
                    period_effect_confirmed=self.period_confirm.isChecked())
        except (corrections.CorrectionError, *corrections.STORAGE_ERRORS) as e:
            self.refresh(keep_day=True)
            self.notice.show_message(str(e))
            return
        self.accept()


# path -> (preview fn, reverse fn, reverse kwargs not covered by the shared ones below)
_REVERSE_FNS = {
    "direct": (corrections.direct_reversal_preview, corrections.reverse_direct_correction, {}),
    "adjustment_link": (corrections.reversal_preview, corrections.reverse_correction, {"confirmed_wrong_link": True}),
}


class SaleQuantityReversalDialog(Modal):
    def __init__(self, session, sale, parent=None):
        super().__init__("عكس تصحيح كمية بيع", parent, size="medium")
        self.session, self.sale = session, sale
        self.request_key = f"sqr-{uuid.uuid4().hex}"
        self.body.addWidget(muted("يُسجَّل قيد عكسي ولا يُحذف التصحيح الأصلي.", plain=True))
        self.pick = QComboBox()
        for c in sale.corrections:
            if c[2] == "correction" and not c[10]:                   # c[10]: already reversed (not c.reason, c[9])
                delta = ltr(f"{corrections.history_delta(c):+d}")
                self.pick.addItem(f"{ltr(c[1])} · صنف {ltr(str(c[3]))} · {delta}", (c[0], c[6]))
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

    def _picked(self):
        data = self.pick.currentData()
        return data if data is not None else (None, None)

    def refresh(self, keep_day: bool = False) -> None:
        """Re-reads the line from the books; any change of document, date or figures clears the confirmations."""
        self.confirm.setChecked(False)
        self.period_confirm.setChecked(False)
        self.period_confirm.setVisible(False)
        self._preview = None
        self.save_btn.setEnabled(False)
        correction_id, path = self._picked()
        self.confirm.setText("أؤكد عكس هذا التصحيح" if path == "direct" else "أؤكد أن الارتباط كان خاطئًا")
        if correction_id is None:
            self.remaining.setText("")
            self.notice.show_message("لا تصحيح فعّال لعكسه")
            return
        preview_fn, _reverse_fn, _kwargs = _REVERSE_FNS[path]
        try:
            if not keep_day:
                first = preview_fn(self.session.con, correction_id)
                other_dates = (first.sale_date, getattr(first, "adjustment_date", first.sale_date))
                self.posting_field.setVisible(_needs_posting_day(first.original_posting_date, *other_dates))
                if not self.posting_field.isHidden():
                    _set_posting_range(self.posting, max(first.original_posting_date, *other_dates))
            p = preview_fn(self.session.con, correction_id, self.posting_day())
        except corrections.CorrectionError as e:
            self.remaining.setText("")
            self.notice.show_message(str(e))
            return
        self.notice.show_message("", "success")
        self._preview = p
        self.remaining.setText(f"الكمية الفعلية لهذا الصنف الآن {ltr(str(p.effective_now))}؛ بعد العكس "
                               f"{ltr(str(p.effective_after))}.")
        if path == "direct":
            self.confirm.setText(f"أؤكد عكس هذا التصحيح؛ الكمية الفعلية الصحيحة لهذا الصنف {ltr(str(p.effective_after))}")
        else:
            self.confirm.setText(f"أؤكد أن الارتباط كان خاطئًا وأن الكمية الفعلية الصحيحة لهذا الصنف "
                                 f"{ltr(str(p.effective_after))}")
        self.period_confirm.setVisible(p.period_differs)
        if p.period_differs:
            adj_date = getattr(p, "adjustment_date", None)
            self.period_confirm.setText(period_confirm_text(p.posting_date, p.original_posting_date, p.sale_date)
                                        if adj_date is None else
                                        period_confirm_text(p.posting_date, p.original_posting_date, p.sale_date,
                                                           adj_date))
        self.save_btn.setEnabled(True)

    def save(self) -> None:
        p = self._preview
        if p is None:
            return
        _correction_id, path = self._picked()
        if not self.reason.text().strip():
            self.show_missing(self.reason, "اكتب سبب العكس")
            return
        if not self.confirm.isChecked():
            self.show_missing(self.confirm, "أكّد العكس والكمية المتبقية")
            return
        if p.period_differs and not self.period_confirm.isChecked():
            self.show_missing(self.period_confirm, "أكّد أثر القيد على الفترة المحاسبية")
            return
        if not ask(self, "تأكيد العكس", "سيُسجَّل قيد عكسي ولا يُحذف الأصل. متابعة؟"):
            return
        _preview_fn, reverse_fn, kwargs = _REVERSE_FNS[path]
        try:
            reverse_fn(
                self.session.con, self.session.user, request_key=self.request_key, correction_id=p.correction_id,
                reason=self.reason.text(), expected_effective_after=p.effective_after,
                posting_date=self.posting_day(), period_effect_confirmed=self.period_confirm.isChecked(), **kwargs)
        except (corrections.CorrectionError, *corrections.STORAGE_ERRORS) as e:
            self.refresh(keep_day=True)
            self.notice.show_message(str(e))
            return
        self.accept()
