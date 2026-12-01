"""Preview posted sales and explicitly hand off messages and PDFs for manual WhatsApp sending."""
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QFileDialog, QPlainTextEdit

from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError, chat_url
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.infra.whatsapp_documents import prepare_sale_preview, sale_recipient
from morv.ui import print_doc, printing, tokens
from morv.ui.modal import Modal
from morv.ui.widgets import field, icon_button, muted, space_button_icon


@contextmanager
def sale_attachment(con, by, sale_id: int, customer_id: int, selected_phone: str):
    preview = prepare_sale_preview(con, by, sale_id, customer_id, selected_phone)
    doc = printing.sale_document(preview.sale, preview.shop)
    with temporary_pdf(doc.number, lambda path: print_doc.write_pdf(preview.shop, doc, path, "a4")) as path:
        yield preview, doc, path


def _save_pdf(source: Path, destination: str) -> None:
    """Commit a complete PDF atomically, without falling back to a partial direct write."""
    target = QSaveFile(destination)
    target.setDirectWriteFallback(False)
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise WhatsAppError("تعذر فتح مسار حفظ الفاتورة")
    try:
        with source.open("rb") as stream:
            while chunk := stream.read(65536):
                if target.write(chunk) != len(chunk):
                    raise WhatsAppError("تعذر حفظ الفاتورة كاملة")
        if not target.commit():
            raise WhatsAppError("تعذر حفظ ملف الفاتورة")
    except OSError as error:
        raise WhatsAppError("تعذر قراءة ملف الفاتورة المؤقت") from error
    finally:
        if target.isOpen():
            target.cancelWriting()


class SaleWhatsAppPreview(Modal):
    def __init__(self, session, sale_id, parent=None):
        self.recipient = sale_recipient(session.con, session.user, sale_id)
        super().__init__("معاينة واتساب — فاتورة بيع", parent)
        self.session, self.sale_id = session, sale_id
        self.prepared = None
        self.phone = QComboBox()
        self.phone.addItem("اختر رقم المستلم", None)
        for number in self.recipient.phones:
            self.phone.addItem(ltr(number), number)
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
        self.invoice_button = icon_button("معاينة فاتورة A4", "fa6-eye")
        self.body.addWidget(self.invoice_button)
        self.body.addWidget(muted("فتح واتساب ينقل الرقم ونص الرسالة إلى الخدمة. "
                                  "احفظ الفاتورة وأرفقها يدويًا؛ الإرسال من واتساب فقط."))
        self.save_button = icon_button("حفظ PDF", "fa6-download")
        self.open_button = icon_button("فتح واتساب", "fa6-whatsapp")
        self._actions = (self.invoice_button, self.save_button, self.open_button)
        for action in self._actions:
            action.setEnabled(False)
            action.setAutoDefault(False)
            space_button_icon(action)
        self.add_footer_widget(self.save_button)
        self.add_footer_widget(self.open_button)
        self.add_close_footer()
        self.phone.currentIndexChanged.connect(self.refresh_preview)
        self.invoice_button.clicked.connect(self.preview_invoice)
        self.save_button.clicked.connect(self.save_invoice)
        self.open_button.clicked.connect(self.open_whatsapp)

    def refresh_preview(self, *_args):
        self.prepared = None
        self.message.clear()
        for action in self._actions:
            action.setEnabled(False)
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
        for action in self._actions:
            action.setEnabled(True)

    def _reviewed_preview(self, expected):
        self.refresh_preview()
        if self.prepared is None:
            return None
        if expected != self.prepared:
            self.notice.show_message("تغيرت بيانات المعاينة؛ راجع الرسالة ثم أعد المحاولة")
            return None
        return self.prepared

    def preview_invoice(self):
        data = self._reviewed_preview(self.prepared)
        if data is None:
            return
        dlg = printing.PrintPreview(self, replace(data.shop, paper="a4"),
                                    printing.sale_document(data.sale, data.shop))
        dlg.print_btn.hide()
        dlg.exec()

    def open_whatsapp(self):
        data = self._reviewed_preview(self.prepared)
        if data is None:
            return
        try:
            url = QUrl.fromEncoded(chat_url(data.phone, data.message).encode("ascii"))
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            return
        if not QDesktopServices.openUrl(url):
            self.notice.show_message("تعذر فتح واتساب؛ تحقق من المتصفح أو التطبيق")
            return
        self.notice.show_message("تم طلب فتح المحادثة. أرفق الفاتورة وأرسل الرسالة يدويًا.", "success")

    def save_invoice(self):
        data = self._reviewed_preview(self.prepared)
        if data is None:
            return
        destination, _ = QFileDialog.getSaveFileName(
            self, "حفظ فاتورة PDF للإرفاق اليدوي", f"{data.sale.number}.pdf", "PDF (*.pdf)")
        if not destination:
            return
        if Path(destination).suffix.lower() != ".pdf":
            self.notice.show_message("اختر اسم ملف ينتهي بـ .pdf")
            return
        # A native file picker may run a nested event loop while the grant or document changes.
        if self._reviewed_preview(data) is None:
            return
        try:
            with sale_attachment(self.session.con, self.session.user, self.sale_id,
                                 data.customer_id, data.phone) as (prepared, _doc, path):
                if prepared != data or self._reviewed_preview(data) is None:
                    self.notice.show_message("تغيرت بيانات المعاينة؛ راجع الرسالة ثم أعد المحاولة")
                    return
                _save_pdf(path, destination)
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            return
        self.notice.show_message("تم حفظ PDF. أرفقه يدويًا في محادثة واتساب الصحيحة.", "success")
