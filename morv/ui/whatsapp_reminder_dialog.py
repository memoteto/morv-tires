"""Preview one consented installment reminder and open its chat only after a fresh check."""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QPlainTextEdit, QPushButton

from morv.core.money import fmt
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError, chat_url
from morv.infra.whatsapp_reminders import prepare_reminder_preview, reminder_recipient
from morv.ui import tokens
from morv.ui.modal import Modal
from morv.ui.whatsapp_history import handoff, last_reminder_text
from morv.ui.widgets import field, muted, primary_button, space_button_icon


def _row_label(row):
    return f"{ltr(str(row.no))} · {ltr(row.due_date)} · {ltr(fmt(row.remaining))} جنيه"


class ReminderWhatsAppPreview(Modal):
    def __init__(self, session, contract_id, parent=None):
        recipient = reminder_recipient(session.con, session.user, contract_id)
        super().__init__("معاينة تذكير القسط", parent)
        self.session, self.recipient, self.prepared = session, recipient, None
        self.body.addWidget(muted(f"{recipient.name} · {ltr(recipient.contract_number)}"))
        self.row = QComboBox()
        self.row.addItem("اختر القسط", None)
        for row in recipient.rows:
            self.row.addItem(_row_label(row), row.no)
        self.body.addWidget(field("القسط · الاستحقاق · المتبقي", self.row))
        self.phone = QComboBox()
        self.phone.addItem("اختر رقم المستلم", None)
        for number in recipient.phones:
            self.phone.addItem(ltr(number), number)
        self.body.addWidget(field("رقم واتساب", self.phone))
        self.last_contact = muted("آخر تواصل: اختر القسط والرقم")
        self.body.addWidget(self.last_contact)
        self.message = QPlainTextEdit()
        self.message.setReadOnly(True)
        self.message.setMinimumHeight(tokens.LAYOUT["print_policy_min_height"])
        option = self.message.document().defaultTextOption()
        option.setTextDirection(Qt.LayoutDirection.RightToLeft)
        option.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
        self.message.document().setDefaultTextOption(option)
        self.body.addWidget(field("معاينة نص الرسالة", self.message))
        self.body.addWidget(muted("فتح واتساب ينقل الرقم ونص الرسالة إلى الخدمة. الإرسال يدوي فقط."))
        self.open_button = primary_button("فتح واتساب", "fa6-whatsapp")
        self.open_button.setEnabled(False)
        self.open_button.setAutoDefault(False)
        space_button_icon(self.open_button)
        self.add_footer_widget(self.open_button)
        self.close_button = QPushButton("إغلاق")
        self.close_button.clicked.connect(self.accept)
        self.add_footer_widget(self.close_button)
        self.row.currentIndexChanged.connect(self.refresh_preview)
        self.phone.currentIndexChanged.connect(self.refresh_preview)
        self.open_button.clicked.connect(self.open_whatsapp)

    def refresh_preview(self, *_args):
        self.prepared = None
        self.message.clear()
        self.last_contact.setText("آخر تواصل: اختر القسط والرقم")
        self.open_button.setEnabled(False)
        self.notice.show_message("")
        no, phone = self.row.currentData(), self.phone.currentData()
        if no is None or not phone:
            return
        try:
            data = prepare_reminder_preview(self.session.con, self.session.user, self.recipient.contract_id,
                                            self.recipient.customer_id, no, phone)
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            return
        self.prepared = data
        self.row.setItemText(self.row.currentIndex(), _row_label(data.row))
        self.message.setPlainText(data.message)
        self.last_contact.setText(last_reminder_text(self.session, data))
        self.open_button.setEnabled(True)

    def open_whatsapp(self):
        expected = self.prepared
        self.refresh_preview()
        data = self.prepared
        if data is None:
            return
        if expected != data:
            self.notice.show_message("تغيرت بيانات المعاينة؛ راجع الرسالة ثم أعد المحاولة")
            return
        try:
            url = QUrl.fromEncoded(chat_url(data.phone, data.message).encode("ascii"))
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            return
        handoff(self.session, data, lambda: QDesktopServices.openUrl(url), self.notice,
                "تم طلب فتح المحادثة. أرسل الرسالة يدويًا من واتساب.")
        self.last_contact.setText(last_reminder_text(self.session, data))
