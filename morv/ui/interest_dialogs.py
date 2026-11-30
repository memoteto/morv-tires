"""Dialogs that post unrecognised installment interest at month end and reverse a recognised month."""
import uuid

from PySide6.QtWidgets import QComboBox, QLineEdit

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import interest_review as review
from morv.infra import interest_reversal, ledger
from morv.infra.interest_reversal import ReversalError
from morv.ui.modal import Modal
from morv.ui import summary_widgets
from morv.ui.widgets import field, muted, primary_button


class InterestRecognitionDialog(Modal):
    def __init__(self, session, parent=None, through: str | None = None):
        super().__init__("اعتراف بفوائد الأشهر المنتهية", parent, size="large")
        self.session, self.saved = session, None
        self.through = through or review.default_through()
        self.items = review.review(session.con, self.through)
        ready = [i for i in self.items if i.status == review.READY]
        blocked = [i for i in self.items if i.status == review.BLOCKED]
        self.body.addWidget(muted(f"أشهر منتهية حتى {ltr(self.through)}. يُرحَّل كل شهر بتاريخ نهايته."))
        self.body.addWidget(summary_widgets.metrics([
            ("الأشهر الجاهزة للاعتراف", str(len(ready))),
            ("إجمالي الفوائد الجاهزة", ltr(fmt(sum(it.amount for it in ready)))),
            ("خارج نطاق الاعتراف الآلي", str(len(blocked))),
        ]))
        rows = [(it.number, it.period, fmt(it.amount) if it.amount is not None else "—",
                 "جاهز" if it.status == review.READY else it.reason) for it in ready + blocked]
        if rows:
            summary_widgets.add_table(self.body, ["العقد", "الشهر", "المبلغ", "الحالة"], rows,
                                      multiline_rows=True)
        else:
            self.body.addWidget(muted("لا توجد أشهر جاهزة للاعتراف أو خارج نطاق الاعتراف الآلي."))
        self.body.addWidget(summary_widgets.note(
            "تنبيه: سيتغيّر دخل الأشهر الماضية في قائمة الدخل. العقود غير الجاهزة لا تُرحَّل."))
        if ready:
            self.add_footer("اعتراف بالأشهر الجاهزة", self.save)
        else:
            close = primary_button("إغلاق")
            close.clicked.connect(self.reject)
            self.add_footer_widget(close)

    def save(self) -> None:
        result = review.post_ready(self.session.con, self.session.user, self.items)
        self.saved = result
        if result.failed:
            self.notice.show_message(f"رُحِّل {result.posted} شهر؛ تعذّر: " + "؛ ".join(result.failed))
            return
        self.accept()


class ReverseInterestDialog(Modal):
    """Reverses the latest recognised month of a contract so it can be posted again."""

    def __init__(self, session, parent=None):
        super().__init__("عكس اعتراف بفائدة", parent)
        self.session, self.saved = session, None
        self._key = uuid.uuid4().hex     # one key per dialog: a double click or a retry cannot post twice
        self.body.addWidget(muted("يُعكس أحدث شهر معترف به لكل عقد؛ يُسجَّل قيد عكسي بتاريخ اليوم ثم يظهر الشهر جاهزًا للاعتراف من جديد."))
        self.choice = QComboBox()
        for rec_id, number, period, amount, entry_date in interest_reversal.reversible(session.con):
            self.choice.addItem(f"{number} · {period} · {fmt(amount)} · مرحّل بتاريخ {entry_date}", rec_id)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("سبب العكس (إلزامي)")
        if self.choice.count():
            self.body.addWidget(field("الشهر المعترف به *", self.choice))
            self.body.addWidget(field("سبب العكس *", self.reason))
            self.add_footer("عكس الاعتراف", self.save, danger=True)
        else:
            self.choice.setParent(self)
            self.reason.setParent(self)
            self.choice.hide()
            self.reason.hide()
            self.body.addWidget(muted("لا توجد أشهر معترف بها يمكن عكسها."))
            close = primary_button("إغلاق")
            close.clicked.connect(self.reject)
            self.add_footer_widget(close)

    def save(self) -> None:
        try:
            self.saved = interest_reversal.reverse(
                self.session.con, self.session.user, request_key=self._key,
                recognition_id=self.choice.currentData(), reason=self.reason.text())
        except (ReversalError, ledger.LedgerError) as e:
            self.notice.show_message(str(e))
            return
        self.accept()
