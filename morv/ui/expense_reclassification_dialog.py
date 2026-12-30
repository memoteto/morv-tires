"""Dialogs where a manager moves a posted expense to the right expense account, or undoes that move."""
import uuid

from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLineEdit

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import expense_reclassification as reclass
from morv.ui.modal import Modal, ask
from morv.ui.posting_day import needs_posting_day, set_posting_range
from morv.ui.widgets import DateEdit, field, muted, ro_field


def _row(layout, *widgets) -> None:
    row = QHBoxLayout()
    for w in widgets:
        row.addWidget(w, 1)
    layout.addLayout(row)


class ExpenseReclassifyDialog(Modal):
    def __init__(self, session, movement_id: int, parent=None):
        super().__init__("إعادة تصنيف مصروف", parent, size="medium")
        self.session, self.movement_id = session, movement_id
        self.request_key = f"erc-{uuid.uuid4().hex}"
        con = session.con
        self.body.addWidget(muted("ينقل المصروف إلى حساب المصروف الصحيح بقيد مستقل. لا دفع جديد ولا تغيير في "
                                  "الصندوق أو إجمالي المصروفات أو صافي الربح.", plain=True))
        self.target = QComboBox()
        for code, name in reclass.targets(con, movement_id):
            self.target.addItem(f"{ltr(code)} {name}", code)
        self.info = muted("", plain=True)
        self.body.addWidget(self.info)
        self.before = ro_field("قبل: الحساب والمبلغ", "")
        self.after = ro_field("بعد: الحساب والمبلغ", "")
        _row(self.body, field("الحساب الصحيح", self.target))
        _row(self.body, self.before, self.after)
        self.posting = DateEdit()
        self.posting_field = field("تاريخ ترحيل القيد (داخل فترة مفتوحة)", self.posting)
        self.posting_field.setVisible(False)
        self.body.addWidget(self.posting_field)
        self.posting.textChanged.connect(lambda _t: self.refresh(keep_day=True))
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("مثال: مصروف نجارة سُجّل في الإيجار")
        self.body.addWidget(field("سبب إعادة التصنيف *", self.reason))
        self.confirm = QCheckBox("أؤكد الحساب والمبلغ بعد المعاينة")
        self.body.addWidget(self.confirm)
        self.period_confirm = QCheckBox("")
        self.period_confirm.setVisible(False)
        self.body.addWidget(self.period_confirm)
        self.save_btn = self.add_footer("اعتماد إعادة التصنيف", self.save, "إلغاء")
        self.target.currentIndexChanged.connect(lambda _i: self.refresh())
        self._floor = None
        self.refresh()

    def posting_day(self) -> str | None:
        return self.posting.text() if not self.posting_field.isHidden() else None

    def refresh(self, keep_day: bool = False) -> None:
        """Re-reads the preview and drops the confirmation: it applied to other figures."""
        self.confirm.setChecked(False)
        self.period_confirm.setChecked(False)
        self.period_confirm.setVisible(False)
        for w in (self.before, self.after):
            w.findChild(QLineEdit).setText("")
        self.save_btn.setEnabled(False)
        why = reclass.refusal(self.session.con, self.movement_id)
        if why:
            self.notice.show_message(why)
            return
        if not keep_day:
            movement_date = reclass.movement_day(self.session.con, self.movement_id)
            need = needs_posting_day(movement_date)
            self.posting_field.setVisible(need)
            if need:
                set_posting_range(self.posting, movement_date)
        try:
            p = reclass.preview(self.session.con, self.movement_id, self.target.currentData(), self.posting_day())
        except reclass.ReclassError as e:
            self.notice.show_message(str(e))
            return
        self.notice.show_message("", "success")
        self._preview = p
        self.info.setText(f"{ltr(p.movement_number)} · {ltr(p.movement_date)} · {p.memo}")
        self.before.findChild(QLineEdit).setText(f"{p.from_account} {p.from_name} · {fmt(p.amount)}")
        self.after.findChild(QLineEdit).setText(f"{p.to_account} {p.to_name} · {fmt(p.amount)}")
        self.period_confirm.setVisible(p.period_differs)
        if p.period_differs:
            self.period_confirm.setText(f"أؤكد أن القيد يقع في فترة {ltr(p.posting_date[:7])} المختلفة عن فترة "
                                        f"المصروف {ltr(p.movement_date[:7])}")
        self.save_btn.setEnabled(True)

    def save(self) -> None:
        if not self.reason.text().strip():
            self.notice.show_message("اكتب سبب إعادة التصنيف")
            return
        if not self.confirm.isChecked():
            self.notice.show_message("أكّد الحساب والمبلغ")
            return
        p = self._preview
        if p.period_differs and not self.period_confirm.isChecked():
            self.notice.show_message("أكّد أثر القيد على الفترة المحاسبية")
            return
        if not ask(self, "تأكيد إعادة التصنيف", f"سيُنقل {ltr(fmt(p.amount))} من {p.from_name} إلى {p.to_name} "
                                                "بقيد مستقل، ولا يُعدَّل المستند الأصلي. متابعة؟"):
            return
        self.save_btn.setEnabled(False)
        try:
            reclass.post_reclassification(
                self.session.con, self.session.user, request_key=self.request_key, movement_id=self.movement_id,
                to_account=p.to_account, reason=self.reason.text(), expected_from=p.from_account,
                expected_amount=p.amount, confirmed=True, posting_date=self.posting_day(),
                period_effect_confirmed=self.period_confirm.isChecked())
        except (reclass.ReclassError, *reclass.STORAGE_ERRORS) as e:
            self.refresh()
            self.notice.show_message(str(e))
            return
        self.accept()


class ExpenseReclassifyReverseDialog(Modal):
    def __init__(self, session, movement_id: int, parent=None):
        super().__init__("عكس إعادة تصنيف مصروف", parent, size="small")
        self.session = session
        self.request_key = f"err-{uuid.uuid4().hex}"
        self.body.addWidget(muted("يُسجَّل قيد عكسي يعيد المصروف إلى حسابه الأول، ولا يُحذف المستند الأصلي.", plain=True))
        live = [h for h in reclass.history(session.con, movement_id) if h[2] == "reclassification" and not h[8]]
        self.reclass_id = live[0][0] if live else None
        self.floor = live[0][6] if live else None
        self.body.addWidget(muted(f"{live[0][1]} · {live[0][3]} ← {live[0][4]}" if live else "لا إعادة تصنيف فعّالة",
                                  plain=True))
        self.posting = DateEdit()
        self.posting_field = field("تاريخ ترحيل القيد العكسي (داخل فترة مفتوحة)", self.posting)
        self.movement_date = reclass.movement_day(session.con, movement_id)
        self.posting_field.setVisible(bool(live) and needs_posting_day(self.floor, self.movement_date))
        if not self.posting_field.isHidden():
            set_posting_range(self.posting, max(self.floor, self.movement_date))
        self.body.addWidget(self.posting_field)
        self.posting.textChanged.connect(lambda _t: self.refresh())
        self.reason = QLineEdit()
        self.body.addWidget(field("سبب العكس *", self.reason))
        self.period_confirm = QCheckBox("")
        self.period_confirm.setVisible(False)
        self.body.addWidget(self.period_confirm)
        self.save_btn = self.add_footer("عكس إعادة التصنيف", self.save, "إلغاء")
        self._preview = None
        self.refresh()

    def posting_day(self) -> str | None:
        return self.posting.text() if not self.posting_field.isHidden() else None

    def refresh(self) -> None:
        """Re-reads the day the reversal would post; a changed date drops the period confirmation."""
        self.period_confirm.setChecked(False)
        self.period_confirm.setVisible(False)
        self._preview = None
        self.save_btn.setEnabled(False)
        if self.reclass_id is None:
            self.notice.show_message("لا إعادة تصنيف فعّالة")
            return
        try:
            p = reclass.reversal_preview(self.session.con, self.reclass_id, self.posting_day())
        except reclass.ReclassError as e:
            self.notice.show_message(str(e))
            return
        self.notice.show_message("", "success")
        self._preview = p
        self.period_confirm.setVisible(p.period_differs)
        if p.period_differs:
            self.period_confirm.setText(f"أؤكد أن القيد العكسي يقع في فترة {ltr(p.posting_date[:7])} المختلفة عن فترة "
                                        f"المصروف {ltr(p.movement_date[:7])} أو إعادة التصنيف {ltr(p.original_posting_date[:7])}")
        self.save_btn.setEnabled(True)

    def save(self) -> None:
        p = self._preview
        if p is None:
            return
        if not self.reason.text().strip():
            self.notice.show_message("اكتب سبب العكس")
            return
        if p.period_differs and not self.period_confirm.isChecked():
            self.notice.show_message("أكّد أثر القيد على الفترة المحاسبية")
            return
        try:
            reclass.reverse_reclassification(
                self.session.con, self.session.user, request_key=self.request_key,
                reclassification_id=self.reclass_id, reason=self.reason.text(), posting_date=self.posting_day(),
                period_effect_confirmed=self.period_confirm.isChecked())
        except (reclass.ReclassError, *reclass.STORAGE_ERRORS) as e:
            self.refresh()
            self.notice.show_message(str(e))
            return
        self.accept()
