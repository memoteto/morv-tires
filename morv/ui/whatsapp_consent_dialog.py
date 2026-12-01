"""Manage WhatsApp consent for one saved recipient, with explicit phone and purpose selection."""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QLabel

from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import whatsapp_consents
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.modal import Modal
from morv.ui.whatsapp_labels import KINDS
from morv.ui.widgets import action_row, ask, field, icon_button, muted, section_card

_REASONS = {
    "withdrawn": "سحب الموافقة",
    "party_changed": "تغيير الهاتف أو إيقاف المستلم",
    "reminder_disabled": "إلغاء السماح بتذكيرات الأقساط",
}


def _date(value):
    return ltr(value[:19].replace("T", " ")) + " (UTC)"


class WhatsAppConsentDialog(Modal):
    def __init__(self, session, kind, party_id, parent=None):
        super().__init__("موافقات واتساب", parent, size="medium")
        self.session, self.kind, self.party_id = session, kind, party_id
        self._recipient = None
        self._key = None
        self._expected = None

        self.recipient = QLabel()
        self.recipient.setTextFormat(Qt.TextFormat.PlainText)
        self.recipient.setWordWrap(True)
        self.body.addWidget(self.recipient)
        self.body.addWidget(muted("سجل موافقة المستلم على رقم وغرض محددين. "
                                  "هذه النافذة لا تفعّل الإرسال ولا ترسل رسائل."))
        self.phone = QComboBox()
        self.purpose = QComboBox()
        self.body.addWidget(AdaptiveFields([field("رقم الهاتف", self.phone),
                                            field("غرض التواصل", self.purpose)]))
        card, inner, _ = section_card("حالة الموافقة", "fa6-shield-halved", compact=True)
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.history = muted("")
        self.history.setTextFormat(Qt.TextFormat.PlainText)
        inner.addWidget(self.state)
        inner.addWidget(self.history)
        self.body.addWidget(card)
        self.hint = muted("")
        self.body.addWidget(self.hint)
        self.reload_btn = icon_button("إعادة تحميل", "fa6-clock")
        self.body.addLayout(action_row(self.reload_btn))
        self.apply_btn = self.add_footer("تسجيل الموافقة", self.apply, "إغلاق")
        self.reload_btn.clicked.connect(self.reload)
        self.phone.currentIndexChanged.connect(self.refresh)
        self.purpose.currentIndexChanged.connect(self.refresh)
        self.reload()

    def _disable(self):
        self._key = None
        self._expected = None
        self.apply_btn.setText("تسجيل الموافقة")
        self.apply_btn.setEnabled(False)
        self.history.clear()
        self.history.hide()

    def reload(self):
        self._disable()
        self._recipient = None
        self.recipient.clear()
        self.state.setText("اختر رقم الهاتف وغرض التواصل")
        self.hint.clear()
        self.hint.hide()
        self.notice.show_message("")
        with QSignalBlocker(self.phone), QSignalBlocker(self.purpose):
            self.phone.clear()
            self.purpose.clear()
            self.phone.addItem("اختر الرقم", None)
            self.purpose.addItem("اختر الغرض", None)
            try:
                recipient = whatsapp_consents.recipient_options(
                    self.session.con, self.session.user, self.kind, self.party_id)
            except WhatsAppError as e:
                self.notice.show_message(str(e))
                self.phone.setEnabled(False)
                self.purpose.setEnabled(False)
                return
            self._recipient = recipient
            self.recipient.setText(recipient.name)
            for phone in recipient.phones:
                self.phone.addItem(ltr(phone), phone)
            for purpose in recipient.purposes:
                self.purpose.addItem(KINDS[purpose], purpose)
            self.phone.setEnabled(bool(recipient.phones))
            self.purpose.setEnabled(bool(recipient.phones))
            if not recipient.phones:
                self.notice.show_message("لا يوجد رقم واتساب صالح في بطاقة المستلم.", "warn")

    def refresh(self):
        self._disable()
        self.notice.show_message("")
        self.state.setText("اختر رقم الهاتف وغرض التواصل")
        purpose, phone = self.purpose.currentData(), self.phone.currentData()
        self.hint.setText("تذكيرات الأقساط تتطلب أيضًا السماح في بطاقة العميل والعقد."
                          if purpose == "installment_reminder" else "")
        self.hint.setVisible(purpose == "installment_reminder")
        if self._recipient is None or phone is None or purpose is None:
            return
        key = self.kind, self.party_id, purpose, phone
        try:
            record = whatsapp_consents.status(
                self.session.con, self.session.user, *key, expected_recipient=self._recipient)
        except WhatsAppError as e:
            self.state.setText("تعذر التحقق من الموافقة")
            self.notice.show_message(str(e))
            return
        self._key, self._expected = key, record
        active = record is not None and record.active
        self.state.setText("موافقة مسجلة" if active else
                           "موافقة مسحوبة أو ملغاة" if record is not None else "لم تسجل موافقة")
        if record is not None:
            text = "تاريخ التسجيل: " + _date(record.granted_at)
            if not active:
                text += "\nتاريخ الإلغاء: " + _date(record.revoked_at)
                text += "\nالسبب: " + _REASONS[record.reason]
            self.history.setText(text)
            self.history.show()
        self.apply_btn.setText("سحب الموافقة" if active else "تسجيل الموافقة")
        self.apply_btn.setEnabled(True)
        self.request_content_fit()

    def apply(self):
        if self._key is None or not self.apply_btn.isEnabled():
            return
        key, expected, recipient = self._key, self._expected, self._recipient
        active = expected is not None and expected.active
        title = "سحب الموافقة" if active else "تأكيد موافقة المستلم"
        question = ("هل تريد تسجيل سحب الموافقة؟" if active else
                    "هل وافق المستلم صراحةً على التواصل لهذا الغرض وعلى هذا الرقم؟")
        if not ask(self, title, f"{question}\n{KINDS[key[2]]} — {ltr(key[3])}", danger=active):
            return
        if self._key != key or self._expected != expected or self._recipient != recipient:
            self._disable()
            self.notice.show_message("تغير الاختيار؛ أعد تحميل بيانات المستلم.")
            return
        try:
            args = self.session.con, self.session.user, *key
            if active:
                whatsapp_consents.revoke(*args, expected=expected, expected_recipient=recipient)
            else:
                whatsapp_consents.grant(*args, confirmed=True, expected=expected, expected_recipient=recipient)
        except WhatsAppError as e:
            self._disable()
            self.state.setText("تعذر تسجيل العملية؛ أعد تحميل الحالة")
            self.notice.show_message(str(e))
            return
        self.refresh()
        if self._key is not None:
            self.notice.show_message("تم سحب الموافقة." if active else "تم تسجيل الموافقة.", "success")


def open_consent_dialog(session, kind, party_id, parent):
    dialog = WhatsAppConsentDialog(session, kind, party_id, parent)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
