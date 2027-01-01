"""Explicit approval of an internal destination; never pick a customer or supplier."""
from PySide6.QtWidgets import QLineEdit

from morv.infra import internal_recipients
from morv.ui.adaptive_layout import FormBody
from morv.ui.modal import ask
from morv.ui.widgets import field, ltr_edit, muted, section_card


class InternalRecipientSettings(FormBody):
    def __init__(self, session):
        super().__init__()
        self.session = session
        error = None
        try:
            internal_recipients.require_manager(session.con, session.user)
            self.loaded = internal_recipients.load(session.con)
        except ValueError as exc:
            error = str(exc)
            self.loaded = internal_recipients.Recipient()
        card, inner, _ = section_card("المستلم المعتمد للمستندات الداخلية", "fa6-share-nodes")
        self.name = QLineEdit(self.loaded.name)
        self.email = ltr_edit()
        self.email.setText(self.loaded.email)
        self.phone = ltr_edit()
        self.phone.setText(self.loaded.phone)
        hint = muted("للمدير فقط. اعتمد جهة مخولة بالاطلاع على جميع التقارير الداخلية. "
                     "اترك القناة فارغة لإلغاء اعتمادها؛ حذف القناتين يلغي المستلم.")
        hint.setWordWrap(True)
        inner.addWidget(hint)
        inner.addWidget(field("اسم المستلم", self.name))
        inner.addWidget(field("البريد الإلكتروني", self.email))
        inner.addWidget(field("رقم واتساب", self.phone))
        self.body.addWidget(card)
        self.body.addStretch(1)
        if error is not None or not session.can("email.settings"):
            self.save_btn.setEnabled(False)
            self.notice.show_message(error or "لا تملك صلاحية تعديل الاعتماد")

    def save(self):
        if not self.save_btn.isEnabled() or not self.session.can("email.settings"):
            self.notice.show_message("لا تملك صلاحية تعديل الإعدادات")
            return
        if not ask(self, "اعتماد المستلم الداخلي",
                   "هل تؤكد أن هذه الجهة مخولة باستلام جميع المستندات والتقارير الداخلية على القنوات المدخلة؟"):
            return
        try:
            self.loaded = internal_recipients.save(
                self.session.con, self.session.user, self.name.text(), self.email.text(), self.phone.text(),
                expected=self.loaded, confirmed=True)
        except ValueError as error:
            self.notice.show_message(str(error))
            return
        self.name.setText(self.loaded.name)
        self.email.setText(self.loaded.email)
        self.phone.setText(self.loaded.phone)
        self.notify_success("تم حفظ اعتماد المستلم الداخلي")
