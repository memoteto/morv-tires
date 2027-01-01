"""Stock adjustment dialogs: build lines, review the entry, approve; and a history with reversal."""
import uuid
from datetime import date

from PySide6.QtWidgets import QComboBox, QLineEdit

from morv.core.guidance import UNEXPECTED_POST_FAILURE
from morv.core.money import MoneyError, fmt, parse_money
from morv.infra import ledger, stock_adjustments, users
from morv.infra.db.connection import DatabaseFailure
from morv.infra.logs import log
from morv.infra.stock_adjustments import AdjustLine, StockAdjustError
from morv.ui.document_table import DocumentDraftDialog, HistoryDialog, HistoryRecord
from morv.ui.table_model import TupleModel
from morv.ui.modal import Modal
from morv.ui.widgets import int_edit, whole_number, DateEdit, field, ltr_edit, muted

ACCOUNT_TEXT = {"5270": "5270 فروق الجرد", "1490": "1490 مخصص انخفاض قيمة المخزون", "1410": "1410 المخزون",
                "4220": "4220 زيادة الجرد"}
SOURCE_TEXT = {"source_lot": "تكلفة الدفعة المصدر", "last_purchase": "آخر تكلفة شراء", "manual": "تكلفة يدوية",
               "fifo": "تكلفة FIFO"}


class StockAdjustmentDialog(DocumentDraftDialog):
    def __init__(self, session, item_id: int | None = None, parent=None):
        super().__init__("تسوية جرد", parent)
        self.session, self.saved, self.previewed, self.shown = session, None, False, None
        self._key = uuid.uuid4().hex     # one key per dialog: a double click or a retry cannot post twice
        self.lines: list[AdjustLine] = []
        self.names: dict[int, str] = {}
        self.form.addWidget(muted("العجز والتلف يُصرفان بتكلفة FIFO على «فروق الجرد»، والزيادة تُدخل دفعة جديدة "
                                  "وتُقيَّد على «زيادة الجرد». راجع القيد قبل الاعتماد."))
        self.item = QComboBox()
        self.item.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.item.setMinimumContentsLength(12)
        for iid, code, name, on_hand in stock_adjustments.stocked_items(session.con):
            self.names[iid] = name
            self.item.addItem(f"{name} · {code} · الرصيد {on_hand}", iid)
        stopped = item_id is not None and self.item.findData(item_id) < 0
        if stopped:
            self.item.clear()       # an item that cannot be listed never turns into the first one left
        elif item_id is not None:
            self.item.setCurrentIndex(self.item.findData(item_id))
        self.direction = QComboBox()
        self.direction.addItem("عجز أو تلف", "loss")
        self.direction.addItem("زيادة", "gain")
        self.qty = int_edit("1")
        self.qty.setText("1")
        self.dot = ltr_edit("DOT للزيادة مثل 2024")
        self.cost = ltr_edit("0.00")
        self.cost.setPlaceholderText("تكلفة الوحدة: تُطلب فقط إن لم يوجد مرجع تكلفة للصنف")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("سبب التسوية (إلزامي)")
        self.date = DateEdit()
        self.date.setText(date.today().isoformat())
        self.draft_fields([("التاريخ *", self.date), ("السبب *", self.reason)])
        self.draft_fields([("الصنف *", self.item), ("النوع *", self.direction), ("الكمية *", self.qty)])
        self.gain_fields = self.draft_fields([("DOT (زيادة)", self.dot),
                                              ("التكلفة اليدوية (زيادة)", self.cost)])
        self.direction.currentIndexChanged.connect(self._direction_changed)
        self._direction_changed()
        self.finish_line_entry()
        self.add_draft_table([
            ("الصنف", lambda r: r[0]), ("النوع / DOT", lambda r: r[1]),
            ("الكمية", lambda r: r[2]), ("القيمة / مصدر التكلفة", lambda r: r[3]),
        ])
        self.add_totals(["إجمالي الزيادة", "إجمالي العجز"])
        self.journal_model = TupleModel([
            ("الحساب", lambda r: r[0]), ("مدين", lambda r: r[1]), ("دائن", lambda r: r[2]),
        ])
        self.journal_table = self.read_only_table(self.journal_model, self.summary_layout, {0: 3, 1: 2, 2: 2})
        self.post_btn = self.add_footer("اعتماد التسوية", self.save)
        self.post_btn.setEnabled(False)
        self.date.textChanged.connect(self._invalidate)
        self.reason.textChanged.connect(self._invalidate)
        if stopped:
            self.notice.show_message("الصنف موقوف؛ فعّله أولًا من الأصناف ثم أعد تسوية جرده")
        elif not self.item.count():
            self.notice.show_message("لا توجد أصناف مخزّنة.")

    def _direction_changed(self):
        self.gain_fields.setVisible(self.direction.currentData() == "gain")

    def _invalidate(self) -> None:
        self.previewed = False
        self.post_btn.setEnabled(False)
        self.totals.hide()
        self.journal_model.reset_rows([])
        self.line_model.reset_rows([
            (self.names[line.item_id], ("زيادة" if line.direction == "gain" else "عجز") +
             (f" · {line.dot}" if line.dot else ""), line.qty,
             f"تكلفة الوحدة اليدوية: {fmt(line.manual_unit_cost)}" if line.manual_unit_cost is not None
             else "يُحدَّد بالمعاينة")
            for line in self.lines])
        self.summary.setText(f"أسطر التسوية: {len(self.lines)}")

    def add_line(self) -> None:
        iid = self.item.currentData()
        if iid is None:
            return
        self.qty.parentWidget().set_error("")
        self.cost.parentWidget().set_error("")
        try:
            qty = whole_number(self.qty.text())
        except ValueError:
            self.field_error(self.qty, "الكمية عدد صحيح")
            return
        kind = self.direction.currentData()
        manual = None
        if kind == "gain" and self.cost.text().strip():
            try:
                manual = parse_money(self.cost.text())
            except MoneyError as e:
                self.field_error(self.cost, str(e))
                return
        if any(x.item_id == iid for x in self.lines):
            self.notice.show_message("الصنف مضاف سابقًا؛ سطر واحد لكل صنف في التسوية الواحدة")
            return
        self.lines.append(AdjustLine(iid, kind, qty, dot=self.dot.text().strip() or None if kind == "gain" else None,
                                     manual_unit_cost=manual if kind == "gain" else None))
        self.summary.setText(f"أسطر التسوية: {len(self.lines)}")
        self._invalidate()

    def review(self) -> None:
        typed = self.item.currentData()
        if self.lines and typed is not None and all(line.item_id != typed for line in self.lines):
            self._invalidate()      # a line that was typed but never added must not be left out unnoticed
            self.notice.show_message(f"الصنف «{self.names[typed]}» مكتوب في الحقول ولم يُضف إلى التسوية؛ "
                                     "اضغط «إضافة السطر» لتضمينه أو أعد اختيار صنف مضاف ثم عاين")
            return
        if not self.lines:
            self.add_line()
        if not self.lines:
            return
        self._invalidate()
        try:
            priced = stock_adjustments.preview(self.session.con, self.session.user, self.lines,
                                               self.date.text().strip())
        except (StockAdjustError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        show_cost = self.session.can_see_cost()
        self.line_model.reset_rows([
            (self.names[p.line.item_id], ("زيادة" if p.line.direction == "gain" else "عجز") +
             (f" · {p.line.dot}" if p.line.dot else ""), p.line.qty,
             (f"{fmt(p.value)} · " if show_cost else "") + SOURCE_TEXT[p.cost_source]) for p in priced])
        self.columns.schedule()
        journal = []
        if show_cost:
            gain = sum(p.value for p in priced if p.line.direction == "gain")
            loss = sum(p.value for p in priced if p.line.direction == "loss")
            for label, value in zip(self.total_labels, (gain, loss), strict=True):
                label.setText(fmt(value))
            self.totals.show()
            journal = [(ACCOUNT_TEXT[code], fmt(debit) if debit else "—", fmt(credit) if credit else "—")
                       for code, debit, credit in stock_adjustments.entry_preview(priced)]
        self.journal_model.reset_rows(journal)
        self.journal_table.columns.schedule()
        self.summary.setText(f"جاهز للاعتماد · أسطر التسوية: {len(self.lines)}")
        self.previewed = True
        self.shown = stock_adjustments.fingerprint(priced)
        self.post_btn.setEnabled(True)

    def save(self) -> None:
        if not self.previewed:
            self.notice.show_message("عاين القيد أولًا ثم اعتمد")
            return
        try:
            self.saved = stock_adjustments.post_adjustment(
                self.session.con, self.session.user, request_key=self._key, adjust_date=self.date.text().strip(),
                reason=self.reason.text(), lines=self.lines, expected=self.shown)
        except (StockAdjustError, ledger.LedgerError) as e:
            figures = isinstance(e, stock_adjustments.StockChanged) and self.session.can_see_cost()
            self.notice.show_message(e.detail if figures else str(e))
            return
        except DatabaseFailure:
            log.exception("Stock adjustment posting failed unexpectedly")
            self.notice.show_message(UNEXPECTED_POST_FAILURE)       # the same key makes a retry safe
            return
        self.accept()


class ReverseAdjustmentDialog(Modal):
    def __init__(self, session, adjustment_id: int, parent=None):
        super().__init__("عكس تسوية جرد", parent, size="small")
        self.session, self.adjustment_id, self.saved = session, adjustment_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("يُسجَّل مستند عكسي بتاريخ اليوم؛ عكس الزيادة لا يُقبل إن بيعت وحداتها."))
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("اكتب السبب")
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.add_footer("عكس التسوية", self.save)

    def save(self) -> None:
        try:
            self.saved = stock_adjustments.reverse_adjustment(
                self.session.con, self.session.user, request_key=self._key, adjustment_id=self.adjustment_id,
                reason=self.reason.text())
        except (StockAdjustError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class AdjustmentsHistoryDialog(HistoryDialog):
    """Adjustments newest first; the selected one can be reversed."""

    def __init__(self, session, parent=None):
        self.show_cost = session.can_see_cost()
        super().__init__("سجل تسويات الجرد", parent, headings=("الرقم", "التاريخ", "النوع", "الزيادة", "العجز", "الحالة"),
                         money_columns=(3, 4) if self.show_cost else (), reverse_text="عكس التسوية المحددة")
        self.session, self.changed = session, False
        self._fill()

    def _fill(self) -> None:
        self.reload_records(self._records, self.session.con, empty_text="لا توجد تسويات.")

    def _records(self, con):
        rows = stock_adjustments.history(con)
        allowed = users.has_permission(con, self.session.user, "stock.adjust")
        records = []
        for aid, number, kind, day, gain, loss, reason, reversed_ in rows:
            label = "تسوية" if kind == "adjustment" else "عكس تسوية"
            reversible = kind == "adjustment" and not reversed_ and allowed
            state = "معكوس" if reversed_ else "غير معكوس" if reversible else "لا يُعكس"
            gain, loss = (gain, loss) if self.show_cost else ("—", "—")
            records.append(HistoryRecord(aid, (number, day, label, gain, loss, state), reversible, reason))
        return records

    def reverse_selected(self) -> None:
        self.reverse_with(lambda key: ReverseAdjustmentDialog(self.session, key, self),
                          "تم عكس تسوية الجرد بنجاح")
