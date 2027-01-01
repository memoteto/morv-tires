"""Defective stock dialogs: classify, value change, repair, sale, supplier return and history."""
import uuid
from datetime import date

from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit

from morv.core.money import MoneyError, fmt, parse_money
from morv.core.sales_rules import Payment
from morv.core.text import ltr
from morv.infra import defective_disposals as dd
from morv.infra import defective_view, ledger, purchase_returns, sales, settings, users
from morv.infra.purchase_returns import PurchaseReturnError, ReturnLine
from morv.infra.sales import SaleError, SaleLineIn
from morv.ui.document_table import DocumentDraftDialog, HistoryDialog, HistoryRecord
from morv.ui.modal import Modal
from morv.ui.table_model import TupleModel
from morv.ui.widgets import int_edit, whole_number, DateEdit, field, ltr_edit, muted

ENGINE_ERRORS = (dd.DefectiveError, ledger.LedgerError, SaleError, PurchaseReturnError)
REVERSIBLE = ("classify", "impair", "recover", "scrap_loss", "repair")


def _today_edit() -> DateEdit:
    edit = DateEdit()
    edit.setText(date.today().isoformat())
    return edit


def _qty(dialog, edit, error_target=None) -> int | None:
    try:
        return int(edit.text().strip())
    except ValueError:
        edit.parentWidget().set_error("الكمية عدد صحيح")
        return None


def _money(edit, message: str) -> int | None:
    edit.parentWidget().set_error("")
    try:
        return parse_money(edit.text())
    except MoneyError as e:
        edit.parentWidget().set_error(str(e) or message)
        return None


class _SegmentForm(Modal):
    """Common shell: one segment, a key per dialog so a double click or retry cannot post twice."""

    def __init__(self, title: str, session, segment_id: int, parent=None, size="medium"):
        super().__init__(title, parent, size=size)
        self.session, self.segment_id, self.saved = session, segment_id, None
        self.info = defective_view.origin(session.con, segment_id)
        self._key = uuid.uuid4().hex
        header = (f"{self.info['item']} · DOT {ltr(self.info['dot'] or '—')} · المتبقي "
                  f"{ltr(str(self.info['qty_left']))}")
        if session.can_see_cost():
            header += f" · القيمة الدفترية {ltr(fmt(self.info['carried']))}"
        self.body.addWidget(muted(header))
        self.date = _today_edit()
        self.reference = QLineEdit()
        self.reference.setPlaceholderText("مرجع الفحص أو المستند (إلزامي)")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("السبب (إلزامي)")

    def common_fields(self) -> None:
        self.body.addWidget(field("التاريخ *", self.date))
        self.body.addWidget(field("المرجع *", self.reference))
        self.body.addWidget(field("السبب *", self.reason))

    def run(self, action) -> None:
        try:
            self.saved = action()
        except ENGINE_ERRORS as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class ClassifyDialog(_SegmentForm):
    def __init__(self, session, segment_id: int, parent=None):
        super().__init__("تصنيف القطعة", session, segment_id, parent, size="small")
        self.status = QComboBox()
        for key in dd.TARGETS:
            if key != self.info["status"]:
                self.status.addItem(defective_view.STATUS_TEXT[key], key)
        self.body.addWidget(muted(f"الحالة الحالية: {defective_view.STATUS_TEXT[self.info['status']]}. "
                                  "التصنيف يسجل نتيجة الفحص الفني ولا ينشئ قيدًا محاسبيًا."))
        self.body.addWidget(field("التصنيف الجديد *", self.status))
        self.common_fields()
        self.add_footer("اعتماد التصنيف", self.save)

    def save(self) -> None:
        self.run(lambda: dd.classify(
            self.session.con, self.session.user, request_key=self._key, segment_ids=[self.segment_id],
            status=self.status.currentData(), disposal_date=self.date.text().strip(), reason=self.reason.text(),
            reference=self.reference.text()))


class ValueDialog(_SegmentForm):
    """Impairment lowers the carried value; recovery gives back part of an earlier impairment."""

    def __init__(self, session, segment_id: int, mode: str, parent=None):
        super().__init__("تخفيض القيمة الدفترية" if mode == "impair" else "استرداد انخفاض القيمة", session, segment_id,
                         parent)
        self.mode = mode
        limit = self.info["impairable"] if mode == "impair" else self.info["recoverable"]
        self.limit = limit
        self.amount = ltr_edit("0.00")
        self.after = muted("")
        self.show_cost = session.can_see_cost()
        if self.show_cost:
            self.body.addWidget(muted(("الحد الأقصى للتخفيض: " if mode == "impair" else "الحد الأقصى للاسترداد: ")
                                      + ltr(fmt(limit)) + " جنيه"))
        self.body.addWidget(field("المبلغ *", self.amount))
        self.body.addWidget(self.after)
        self.common_fields()
        self.amount.textChanged.connect(self._update)
        self._update()
        self.add_footer("اعتماد", self.save)

    def _update(self) -> None:
        try:
            value = parse_money(self.amount.text())
        except MoneyError:
            self.after.setText("")
            return
        if not self.show_cost:
            return
        sign = -1 if self.mode == "impair" else 1
        self.after.setText(f"القيمة بعد العملية: {ltr(fmt(self.info['carried'] + sign * value))} جنيه")

    def save(self) -> None:
        value = _money(self.amount, "المبلغ غير صحيح")
        if value is None:
            return
        action = dd.impair if self.mode == "impair" else dd.recover
        self.run(lambda: action(
            self.session.con, self.session.user, request_key=self._key, lines=[dd.SegmentIn(self.segment_id, value)],
            disposal_date=self.date.text().strip(), reason=self.reason.text(), reference=self.reference.text()))


class RepairDialog(DocumentDraftDialog):
    """Repair without capitalisation: carried value moves to sellable stock, capped at the stated NRV."""

    def __init__(self, session, segment_id: int, parent=None):
        super().__init__("إصلاح القطعة وإعادتها للمخزون السليم", parent)
        self.session, self.segment_id, self.saved, self.previewed = session, segment_id, None, False
        self.show_cost = session.can_see_cost()
        self.info = defective_view.origin(session.con, segment_id)
        self._key = uuid.uuid4().hex
        self.line: dd.RepairIn | None = None
        self.form.addWidget(muted("تكلفة الإصلاح تبقى مصروفًا ولا تُضاف للقيمة. تعود القطع بالأقل من قيمتها الدفترية "
                                  "وصافي القيمة القابلة للتحقق، والفرق خسارة انخفاض."))
        self.qty = int_edit("1")
        self.qty.setText(str(self.info["qty_left"]))
        self.nrv = ltr_edit("0.00")
        self.nrv.setPlaceholderText("إجمالي صافي القيمة للكمية بعد الإصلاح")
        self.date = _today_edit()
        self.reference = QLineEdit()
        self.reference.setPlaceholderText("مرجع التقييم (إلزامي)")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("السبب (إلزامي)")
        self.draft_fields([("التاريخ *", self.date), ("مرجع التقييم *", self.reference), ("السبب *", self.reason)])
        self.draft_fields([("الكمية *", self.qty), ("صافي القيمة القابلة للتحقق *", self.nrv)])
        self.finish_line_entry()
        self.add_draft_table([("الصنف", lambda r: r[0]), ("DOT", lambda r: r[1]), ("الكمية", lambda r: r[2]),
                              ("القيمة الدفترية", lambda r: r[3])])
        self.add_totals(["تنتقل للمخزون السليم", "خسارة انخفاض القيمة"])
        self.journal_model = TupleModel([("الحساب", lambda r: r[0]), ("مدين", lambda r: r[1]), ("دائن", lambda r: r[2])])
        self.journal_table = self.read_only_table(self.journal_model, self.summary_layout, {0: 3, 1: 2, 2: 2})
        self.post_btn = self.add_footer("اعتماد الإصلاح", self.save)
        self.post_btn.setEnabled(False)
        for edit in (self.qty, self.nrv, self.date):
            edit.textChanged.connect(self._invalidate)

    def _invalidate(self) -> None:
        self.previewed = False
        self.post_btn.setEnabled(False)
        self.totals.hide()
        self.journal_model.reset_rows([])

    def add_line(self) -> None:
        qty, nrv = _qty(self, self.qty), _money(self.nrv, "القيمة غير صحيحة")
        if qty is None or nrv is None:
            return
        self.line = dd.RepairIn(self.segment_id, qty, nrv)
        self.line_model.reset_rows([(self.info["item"], ltr(self.info["dot"] or "—"), ltr(str(qty)), "يُحسب بالمعاينة")])
        self.columns.schedule()
        self.summary.setText("عاين القيد قبل الاعتماد")
        self._invalidate()

    def review(self) -> None:
        self.add_line()
        if self.line is None:
            return
        try:
            carried, _hist, _first, kept = dd.repair_quote(self.session.con, self.line, self.date.text().strip())
        except ENGINE_ERRORS as e:
            self.notice.show_message(str(e))
            return
        cut = carried - kept
        self.line_model.reset_rows([(self.info["item"], ltr(self.info["dot"] or "—"), ltr(str(self.line.qty)),
                                     ltr(fmt(carried)) if self.show_cost else "—")])
        self.columns.schedule()
        if self.show_cost:
            for label, value in zip(self.total_labels, (kept, cut), strict=True):
                label.setText(ltr(fmt(value)))
            self.totals.show()
            rows = [("المخزون السليم", ltr(fmt(kept)), "—")]
            if cut:
                rows.append(("خسارة انخفاض قيمة المخزون", ltr(fmt(cut)), "—"))
            rows.append(("المخزون المعيب", "—", ltr(fmt(carried))))
            self.journal_model.reset_rows(rows)
            self.journal_table.columns.schedule()
        self.summary.setText(f"جاهز للاعتماد · الكمية العائدة للمخزون السليم: {self.line.qty}")
        self.previewed = True
        self.post_btn.setEnabled(True)

    def save(self) -> None:
        if not self.previewed or self.line is None:
            self.notice.show_message("عاين القيد أولًا ثم اعتمد")
            return
        try:
            self.saved = dd.repair(self.session.con, self.session.user, request_key=self._key, lines=[self.line],
                                   disposal_date=self.date.text().strip(), reason=self.reason.text(),
                                   reference=self.reference.text())
        except ENGINE_ERRORS as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class SellDialog(_SegmentForm):
    """Sells units of one segment through the normal sales engine at the entered price."""

    def __init__(self, session, segment_id: int, parent=None):
        super().__init__("بيع قطع معيبة", session, segment_id, parent)
        self.qty = int_edit("1")
        self.qty.setText("1")
        self.price = ltr_edit("0.00")
        self.note = QLineEdit()
        self.total = muted("")
        safety = self.info["status"] == "safety"
        self.declared = QCheckBox(f"أقر بأن القطع {dd.SAFETY_NOTE} وتُباع خردة")
        self.tax_inclusive = QCheckBox("الأسعار شاملة الضريبة")
        self.tax_inclusive.setVisible(settings.get(session.con, "tax.enabled", "0") == "1")
        self.body.addWidget(field("الكمية *", self.qty))
        self.body.addWidget(field("سعر بيع الوحدة *", self.price))
        self.body.addWidget(self.tax_inclusive)
        if safety:
            self.body.addWidget(self.declared)
        else:
            self.declared.hide()
        self.body.addWidget(field("ملاحظات الفاتورة", self.note))
        self.body.addWidget(field("التاريخ *", self.date))
        self.body.addWidget(self.total)
        self.qty.textChanged.connect(self._update)
        self.price.textChanged.connect(self._update)
        self.add_footer("اعتماد البيع نقدًا", self.save)

    def _line(self) -> SaleLineIn | None:
        try:
            qty, price = whole_number(self.qty.text()), parse_money(self.price.text())
        except (ValueError, MoneyError):
            return None
        return SaleLineIn(self.info["item_id"], qty, price, defective=((self.segment_id, qty),),
                          scrap_declared=self.declared.isChecked())

    def _basis(self):
        return self.tax_inclusive.isChecked() if self.tax_inclusive.isVisible() else None

    def _update(self) -> None:
        line = self._line()
        try:
            self.total.setText("" if line is None else
                               f"الإجمالي: {ltr(fmt(sales.compute_sale_totals(self.session.con, [line], 0, prices_tax_inclusive=self._basis()).total))} جنيه")
        except SaleError:
            self.total.setText("")

    def save(self) -> None:
        line = self._line()
        if line is None:
            self.notice.show_message("تحقق من الكمية والسعر")
            return
        notes = (self.note.text().strip() + (f" {dd.SAFETY_NOTE}" if line.scrap_declared else "")).strip() or None

        def post():
            total = sales.compute_sale_totals(self.session.con, [line], 0, prices_tax_inclusive=self._basis())
            return sales.post_sale(
                self.session.con, self.session.user, request_key=self._key, customer_id=None, lines=[line],
                payments=[Payment("cash", total.total, received=total.total)], sale_date=self.date.text().strip(),
                notes=notes, prices_tax_inclusive=self._basis(), expected_totals=total)
        self.run(post)


class SupplierReturnDialog(_SegmentForm):
    """Returns units of one segment to the supplier of their purchase through the purchase-returns engine."""

    def __init__(self, session, segment_id: int, parent=None):
        super().__init__("إرجاع معيب للمورد", session, segment_id, parent)
        self.qty = int_edit("1")
        self.qty.setText(str(self.info["qty_left"]))
        self.credit_ref = QLineEdit()
        self.credit_ref.setPlaceholderText("مرجع إشعار دائن المورد (اختياري)")
        self.quote = muted("")
        self.body.addWidget(muted(f"المورد: {self.info['supplier'] or '—'}"))
        self.body.addWidget(field("الكمية *", self.qty))
        self.body.addWidget(field("التاريخ *", self.date))
        self.body.addWidget(field("السبب *", self.reason))
        self.body.addWidget(field("مرجع الإشعار الدائن", self.credit_ref))
        self.body.addWidget(self.quote)
        self.qty.textChanged.connect(self._update)
        self.date.textChanged.connect(self._update)
        self._update()
        self.add_footer("اعتماد المرتجع", self.save)

    def _line(self) -> ReturnLine | None:
        try:
            return ReturnLine(self.info["purchase_line_id"], whole_number(self.qty.text()), segment_id=self.segment_id)
        except ValueError:
            return None

    def _update(self) -> None:
        line = self._line()
        self.quote.setText("")
        if line is None or not self.info["supplier_id"]:
            return
        try:
            q = purchase_returns.preview_return(self.session.con, self.info["supplier_id"], [line],
                                                self.date.text().strip())
        except (PurchaseReturnError, ledger.LedgerError) as e:
            self.quote.setText(str(e))
            return
        if self.session.can_see_cost():
            self.quote.setText(f"القيمة الدفترية: {ltr(fmt(q.book_total))} جنيه · التسوية المتوقعة مع المورد: "
                               f"{ltr(fmt(q.default_settlement))} جنيه")

    def save(self) -> None:
        line = self._line()
        if line is None or not self.info["supplier_id"]:
            self.notice.show_message("تحقق من الكمية؛ ولا بد من مورد للقطعة")
            return
        self.run(lambda: purchase_returns.post_return(
            self.session.con, self.session.user, request_key=self._key, supplier_id=self.info["supplier_id"],
            lines=[line], reason=self.reason.text(), return_date=self.date.text().strip(),
            credit_note_ref=self.credit_ref.text().strip() or None))


class ReverseDisposalDialog(Modal):
    def __init__(self, session, disposal_id: int, parent=None):
        super().__init__("عكس مستند معيب", parent, size="small")
        self.session, self.disposal_id, self.saved = session, disposal_id, None
        self._key = uuid.uuid4().hex
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("اكتب السبب")
        self.body.addWidget(muted("يُسجَّل مستند عكسي بتاريخ اليوم يعيد القيد والكميات والقيمة."))
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.add_footer("عكس مستند المعيب", self.save, danger=True)

    def save(self) -> None:
        try:
            self.saved = dd.reverse(self.session.con, self.session.user, request_key=self._key,
                                    disposal_id=self.disposal_id, reverse_date=date.today().isoformat(),
                                    reason=self.reason.text())
        except ENGINE_ERRORS as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class DefectiveHistoryDialog(HistoryDialog):
    """Disposals newest first; the selected one can be reversed where the engine allows it."""

    def __init__(self, session, parent=None):
        self.show_cost = session.can_see_cost()
        super().__init__("سجل تصرفات المخزون المعيب", parent,
                         headings=("الرقم", "التاريخ", "النوع", "الكمية", "قيمة القيد", "المرجع", "الحالة"),
                         money_columns=(4,) if self.show_cost else (), reverse_text="عكس المستند المحدد")
        self.session, self.changed = session, False
        self._fill()

    def _fill(self) -> None:
        self.reload_records(self._records, self.session.con, empty_text="لا توجد تصرفات.")

    def _records(self, con):
        allowed = users.has_permission(con, self.session.user, "inventory.defective.reverse")
        records = []
        for did, number, day, kind, qty, amount, reference, reversed_, is_reversal, entry_id in \
                defective_view.history(con):
            label = defective_view.KIND_TEXT.get(kind, kind) + (" (عكس)" if is_reversal else "")
            reversible = kind in REVERSIBLE and not reversed_ and not is_reversal and allowed
            state = ("معكوس" if reversed_ else "مستند عكسي" if is_reversal else "غير معكوس" if reversible
                     else "يُعكس بمرتجع" if kind in ("sell", "supplier_return") else "لا يُعكس")
            lines = "\n".join(f"{name} · DOT {dot or '—'} · الكمية {q}"
                              + (f" · القيمة الدفترية {fmt(v)}" if self.show_cost else "")
                              for name, dot, q, v in defective_view.disposal_lines(con, did))
            if not entry_id:
                detail = lines + "\nبلا قيد محاسبي"
            else:
                detail = lines + (f"\nمبلغ القيد المحاسبي: {fmt(amount)}" if self.show_cost else "")
            shown = amount if self.show_cost else "—"
            records.append(HistoryRecord(did, (number, day, label, qty, shown, reference, state), reversible, detail))
        return records

    def reverse_selected(self) -> None:
        self.reverse_with(lambda key: ReverseDisposalDialog(self.session, key, self), "تم عكس المستند بنجاح")
