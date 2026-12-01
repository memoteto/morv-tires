"""Build local WhatsApp previews through the existing central print renderer."""
from contextlib import contextmanager
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QPlainTextEdit

from morv.core.whatsapp import WhatsAppError

from morv.infra.whatsapp_attachments import temporary_pdf
from morv.infra.whatsapp_documents import prepare_sale_preview, sale_recipient
from morv.ui import print_doc, printing, tokens
from morv.ui.modal import Modal
from morv.ui.widgets import field, icon_button, muted


@contextmanager
def sale_attachment(con, by, sale_id: int, customer_id: int, selected_phone: str):
    preview = prepare_sale_preview(con, by, sale_id, customer_id, selected_phone)
    doc = printing.sale_document(preview.sale, preview.shop)
    with temporary_pdf(doc.number, lambda path: print_doc.write_pdf(preview.shop, doc, path, "a4")) as path:
        yield preview, doc, path


class SaleWhatsAppPreview(Modal):
    def __init__(self, session, sale_id, parent=None):
        self.recipient = sale_recipient(session.con, session.user, sale_id)
        super().__init__("معاينة واتساب — فاتورة بيع", parent)
        self.session, self.sale_id = session, sale_id
        self.prepared = None
        self.phone = QComboBox()
        self.phone.addItem("اختر رقم المستلم", None)
        for number in self.recipient.phones:
            self.phone.addItem(number, number)
        self.body.addWidget(muted(self.recipient.name))
        self.body.addWidget(field("رقم واتساب", self.phone))
        self.message = QPlainTextEdit()
        self.message.setReadOnly(True)
        self.message.setMinimumHeight(tokens.LAYOUT["print_policy_min_height"])
        option = self.message.document().defaultTextOption()
        option.setTextDirection(Qt.LayoutDirection.RightToLeft)
        option.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
        self.message.document().setDefaultTextOption(option)
        self.body.addWidget(field("معاينة نص الرسالة", self.message))
        self.invoice_button = icon_button("معاينة فاتورة A4", "fa6-file-pdf")
        self.invoice_button.setEnabled(False)
        self.body.addWidget(self.invoice_button)
        self.body.addWidget(muted("معاينة محلية فقط؛ فتح واتساب وإرفاق الملف غير متاحين بعد."))
        self.add_close_footer()
        self.phone.currentIndexChanged.connect(self.refresh_preview)
        self.invoice_button.clicked.connect(self.preview_invoice)

    def refresh_preview(self, *_args):
        self.prepared = None
        self.message.clear()
        self.invoice_button.setEnabled(False)
        self.notice.show_message("")
        selected = self.phone.currentData()
        if not selected:
            return
        try:
            self.prepared = prepare_sale_preview(
                self.session.con, self.session.user, self.sale_id, self.recipient.customer_id, selected)
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            return
        self.message.setPlainText(self.prepared.message)
        self.invoice_button.setEnabled(True)

    def preview_invoice(self):
        previous = self.prepared
        self.refresh_preview()
        if self.prepared is None:
            return
        if previous != self.prepared:
            self.notice.show_message("تغيرت بيانات المعاينة؛ راجع الرسالة ثم افتح الفاتورة مجددًا")
            return
        data = self.prepared
        dlg = printing.PrintPreview(self, replace(data.shop, paper="a4"),
                                    printing.sale_document(data.sale, data.shop))
        dlg.print_btn.hide()
        dlg.exec()
