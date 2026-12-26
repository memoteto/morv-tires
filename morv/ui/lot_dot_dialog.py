"""Dialog where a manager corrects the DOT code of one tyre lot, with a reason and a confirmation."""
from PySide6.QtWidgets import QLineEdit

from morv.core import dot as dot_rules
from morv.core.text import ltr
from morv.infra import lot_dot
from morv.ui.modal import Modal, ask
from morv.ui.widgets import field, ltr_edit, muted


class LotDotDialog(Modal):
    def __init__(self, session, lot_id: int, item_name: str, lot_ref: str, current_dot: str, parent=None):
        super().__init__("تصحيح DOT", parent, size="small")
        self.session, self.lot_id, self.current_dot = session, lot_id, current_dot
        self.body.addWidget(muted("يتغير رمز الدفعة فقط؛ لا تتغير الكمية ولا التكلفة ولا الفواتير السابقة، "
                                  "ولا تنعكس الأرقام تلقائيًا فاكتب الرمز الصحيح كما هو على الإطار.", plain=True))
        for title, value, edit in (("الصنف", item_name, QLineEdit()), ("الدفعة", lot_ref, ltr_edit()),
                                   ("الرمز الحالي", current_dot, ltr_edit())):
            edit.setText(value)
            edit.setReadOnly(True)
            self.body.addWidget(field(title, edit))
        self.new_dot = ltr_edit("مثال: 2324")
        self.new_dot.setMaxLength(4)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("مثال: أُدخل الرمز مقلوبًا عند الاستلام")
        self.body.addWidget(field("الرمز الصحيح *", self.new_dot))
        self.body.addWidget(field("سبب التصحيح *", self.reason))
        self.save_btn = self.add_footer("حفظ التصحيح", self.save, "إلغاء")

    def save(self) -> None:
        try:
            fixed = dot_rules.parse_dot(self.new_dot.text())
        except dot_rules.DotError as e:
            self.notice.show_message(str(e))
            return
        if not self.reason.text().strip():
            self.notice.show_message("اكتب سبب التصحيح")
            return
        if not ask(self, "تأكيد تصحيح DOT", f"سيتغير رمز الدفعة من {ltr(self.current_dot)} إلى {ltr(fixed)}. متابعة؟"):
            return
        try:
            lot_dot.correct(self.session.con, self.session.user, self.lot_id, self.new_dot.text(),
                            self.reason.text(), expected_dot=self.current_dot)
        except lot_dot.LotDotError as e:
            self.notice.show_message(str(e))
            return
        self.accept()
