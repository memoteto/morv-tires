"""Dialogs for partner profit shares and the distribution of profit of locked periods."""
import uuid
from datetime import date

from PySide6.QtWidgets import QDialog, QLabel, QLineEdit

from morv.core import profit_rules
from morv.core.money import MoneyError, fmt, parse_money
from morv.core.text import ltr
from morv.infra import ledger, profit, treasury
from morv.infra.profit import ProfitError
from morv.ui.modal import Modal
from morv.ui.document_table import DocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import DateEdit, ask, danger_button, form, ltr_edit, muted


class ShareSetDialog(Modal):
    def __init__(self, session, parent=None):
        super().__init__("حصص الشركاء في الأرباح", parent, size="medium")
        self.session, self.saved = session, None
        self._key = uuid.uuid4().hex
        con = session.con
        self._partners = treasury.list_partners(con, active_only=True)
        current = profit.shares_effective(con, date.today().isoformat())
        known = {pid: bp for pid, _, bp in current[2]} if current else {}
        self.body.addWidget(muted("اعتمد نسب الشركاء النشطين؛ المجموع 100%. تسري من التاريخ المحدد على الفترات القادمة فقط."))
        f = form()
        self.edits: dict[int, QLineEdit] = {}
        for pid, name, _acc, _active, _bal in self._partners:
            edit = ltr_edit("0")
            default = known.get(pid) or (profit_rules.TOTAL_BP if len(self._partners) == 1 else 0)
            edit.setText(profit_rules.fmt_percent(default) if default else "")
            edit.textChanged.connect(self._sum)
            self.edits[pid] = edit
            f.addRow(f"{name} %", edit)
        self.date = DateEdit()
        self.date.setText(date.today().isoformat())
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("مرجع الاعتماد (محضر أو عقد)")
        self.total_label = QLabel("")
        f.addRow("المجموع", self.total_label)
        f.addRow("تاريخ السريان", self.date)
        f.addRow("مرجع الاعتماد *", self.memo)
        self.body.addLayout(f)
        self.add_footer("اعتماد الحصص", self.save)
        self._sum()

    def _read(self) -> list[tuple[int, int]]:
        out = []
        for pid, edit in self.edits.items():
            if edit.text().strip():
                out.append((pid, profit_rules.parse_percent(edit.text())))
        return [(p, b) for p, b in out if b]

    def _sum(self) -> None:
        try:
            total = sum(b for _, b in self._read())
        except profit_rules.ShareError:
            self.total_label.setText("—")
            return
        self.total_label.setText(ltr(profit_rules.fmt_percent(total) + "%"))

    def save(self) -> None:
        try:
            shares = self._read()
            self.saved = profit.set_shares(self.session.con, self.session.user, request_key=self._key,
                                           effective_from=self.date.text().strip(), shares=shares,
                                           memo=self.memo.text())
        except (ProfitError, profit_rules.ShareError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()


class DistributionDialog(Modal):
    def __init__(self, session, parent=None):
        super().__init__("توزيع أرباح فترة مقفلة", parent, size="medium")
        self.session, self.saved = session, None
        self._key = uuid.uuid4().hex
        self._preview, self._plan = None, ()
        con = session.con
        locked = ledger.locked_through(con)
        last = profit.latest_distribution(con)
        self.body.addWidget(muted("يُوزَّع الربح القابل للتوزيع فقط، بعد خسائر الفترات السابقة والتوزيعات والاحتياطي. القيد لا يمس النقد."))
        self.body.addWidget(muted("آخر توزيع حتى: " + (ltr(last[2]) if last else "لا يوجد")))
        f = form()
        self.through = DateEdit(optional=True)
        self.through.setText(locked or "")
        self.amount = ltr_edit("0.00")
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("بيان التوزيع (قرار الشركاء)")
        f.addRow("حتى نهاية", self.through)
        self.info = muted("")
        self.info.setWordWrap(True)
        f.addRow("الحساب", self.info)
        f.addRow("المبلغ الموزَّع *", self.amount)
        f.addRow("البيان *", self.memo)
        self.body.addLayout(f)
        self.share_model = TupleModel([("الشريك", lambda row: row[0]), ("الحصة", lambda row: row[1]),
                                       ("المبلغ", lambda row: row[2]), ("المستند", lambda row: row[3])])
        self.share_table = DocumentTableDialog.read_only_table(self.share_model, self.body, {0: 3, 1: 1, 2: 2, 3: 1})
        self.share_table.setMaximumHeight(LAYOUT["summary_table_row_height"] *
                                         (LAYOUT["summary_table_visible_rows"] + 1))
        self.through.textChanged.connect(self._refresh)
        self.reverse_btn = danger_button("عكس آخر توزيع")
        self.reverse_btn.setVisible(last is not None)
        self.reverse_btn.clicked.connect(self.reverse_last)
        self.body.addWidget(self.reverse_btn)
        self._last = last
        self.submit_btn = self.add_footer("اعتماد التوزيع", self.save)
        self.amount.textChanged.connect(self._sync_submit)
        self.memo.textChanged.connect(self._sync_submit)
        self._refresh()

    def _refresh(self) -> None:
        self._preview, self._plan = None, ()
        self.amount.setReadOnly(False)
        self.submit_btn.setEnabled(False)
        self.notice.show_message("")
        self.share_model.reset_rows([])
        self.share_table.hide()
        if not self.through.text().strip():      # nothing chosen yet is a prompt, not an error
            self.info.setText("اختر تاريخ نهاية فترة مقفلة لعرض الربح القابل للتوزيع."
                              if ledger.locked_through(self.session.con) else
                              "لا يُوزَّع ربح فترة غير مقفلة؛ اقفل الفترة أولًا")
            return
        try:
            self._plan = profit.plan(self.session.con, self.through.text().strip())
        except ProfitError as e:
            self.info.setText(str(e))
            return
        p = self._preview = self._plan[-1]
        self.share_table.setVisible(bool(p.shares))
        self.share_table.columns.schedule()
        if len(self._plan) > 1:                 # each document takes all the profit of its days, so nothing to edit
            self.info.setText("تغيّرت الحصص داخل الفترة؛ يُرحَّل مستند مستقل لكل حصص:\n"
                              + "\n".join(self._document_text(n, part) for n, part in enumerate(self._plan, start=1)))
            self.amount.setText(fmt(self._total()).replace(",", ""))
            self.amount.setReadOnly(True)
            self._sync_submit()
            return
        reserve = f"\nالاحتياطي {profit_rules.fmt_percent(p.reserve_bp)}%: {ltr(fmt(p.reserve_amount))}" if p.reserve_bp else ""
        changed = (f"\nالحصص هي السارية من {ltr(p.shares_from)}: لا ربح قابل للتوزيع قبلها"
                   if p.shares_from > p.from_date else "")
        self.info.setText(f"الفترة من {ltr(p.from_date)} إلى {ltr(p.through_date)} · نتيجة الفترة {ltr(fmt(p.period_net))}\n"
                          f"الحد الأقصى القابل للتوزيع {ltr(fmt(p.max_amount))}{reserve}{changed}")
        self.amount.setText(fmt(p.max_amount).replace(",", ""))
        self._sync_submit()

    @staticmethod
    def _document_text(number: int, part) -> str:
        reserve = f" · الاحتياطي {ltr(fmt(part.reserve_amount))}" if part.reserve_amount else ""
        return (f"المستند {number}: من {ltr(part.from_date)} إلى {ltr(part.through_date)} · النتيجة "
                f"{ltr(fmt(part.period_net))} · الموزَّع {ltr(fmt(part.max_amount))}{reserve}")

    def _total(self) -> int:
        return sum(part.max_amount for part in self._plan)

    def _show_shares(self, amount: int | None) -> None:
        """Every partner's part of every document; amount is what the only document distributes."""
        rows = []
        for n, part in enumerate(self._plan, start=1):
            value = part.max_amount if len(self._plan) > 1 else amount
            amounts = dict(profit_rules.split(value, [(pid, bp) for pid, _, bp in part.shares])) if value else {}
            rows += [(name, profit_rules.fmt_percent(bp) + "%", fmt(amounts[pid]) if amounts else "—", str(n))
                     for pid, name, bp in part.shares]
        self.share_model.reset_rows(rows)

    def _sync_submit(self, *_args) -> None:
        p = self._preview
        if p is None:
            self.submit_btn.setEnabled(False)
            return
        amount = None
        if not self.session.can("profit.manage"):
            reason = "لا تملك صلاحية توزيع الأرباح"
        elif self._total() <= 0:
            reason = "لا يوجد ربح قابل للتوزيع"
        else:
            try:
                amount = parse_money(self.amount.text())
            except MoneyError:
                reason = "أدخل مبلغًا صالحًا"
            else:
                if amount <= 0:
                    reason = "المبلغ المطلوب للتوزيع يجب أن يكون موجبًا"
                elif amount > self._total():
                    reason = "المبلغ يتجاوز الربح القابل للتوزيع"
                elif not self.memo.text().strip():
                    reason = "البيان مطلوب"
                else:
                    reason = ""
        self._show_shares(amount if amount and 0 < amount <= self._total() else None)
        self.submit_btn.setEnabled(not reason)
        self.notice.show_message(reason, "warn")

    def save(self) -> None:
        if self._preview is None:
            self.notice.show_message("لا يمكن التوزيع قبل زوال المانع الظاهر في الحساب")
            return
        try:
            amount = parse_money(self.amount.text())
        except MoneyError as e:
            self.notice.show_message(f"المبلغ: {e}")
            return
        documents = len(self._plan)
        text = (f"سيُسجَّل توزيع {fmt(amount)} على الشركاء بنسبهم في حساباتهم الجارية. المتابعة؟" if documents == 1 else
                f"ستُسجَّل {documents} مستندات توزيع مستقلة بمجموع {fmt(amount)}، كلٌّ بحصص أيامه. المتابعة؟"
                if documents > 2 else
                f"سيُسجَّل مستندا توزيع مستقلان بمجموع {fmt(amount)}، كلٌّ بحصص أيامه. المتابعة؟")
        if not ask(self, "تأكيد التوزيع", text, danger=True):
            return
        try:
            if documents > 1:
                self.saved = profit.distribute_plan(self.session.con, self.session.user, request_key=self._key,
                                                    expected=self._plan, memo=self.memo.text())
                self.accept()
                return
            self.saved = profit.distribute(self.session.con, self.session.user, request_key=self._key,
                                           through_date=self._preview.through_date, amount=amount,
                                           memo=self.memo.text())
        except (ProfitError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()

    def reverse_last(self) -> None:
        dlg = ReverseDistributionDialog(self.session, self._last[0], self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.saved = dlg.saved
            self.accept()


class ReverseDistributionDialog(Modal):
    def __init__(self, session, distribution_id: int, parent=None):
        super().__init__("عكس توزيع الأرباح", parent, size="small")
        self.session, self.distribution_id, self.saved = session, distribution_id, None
        self._key = uuid.uuid4().hex
        self.body.addWidget(muted("يُسجَّل قيد عكسي بتاريخ اليوم، ويعود المبلغ قابلًا للتوزيع."))
        f = form()
        self.memo = QLineEdit()
        f.addRow("سبب العكس *", self.memo)
        self.body.addLayout(f)
        self.add_footer("عكس التوزيع", self.save)

    def save(self) -> None:
        try:
            self.saved = profit.reverse_distribution(self.session.con, self.session.user, request_key=self._key,
                                                     distribution_id=self.distribution_id, memo=self.memo.text())
        except (ProfitError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()
