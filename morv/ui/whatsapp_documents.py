"""Preview authorized documents and hand off messages and PDFs for manual WhatsApp sending."""
from contextlib import contextmanager
from datetime import datetime
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QDate, QIODevice, QSaveFile, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QPlainTextEdit

from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError, chat_url
from morv.infra import whatsapp_receipts, whatsapp_returns
from morv.infra.reports import CODE, MONEY, TEXT, Table
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.infra.whatsapp_documents import (prepare_rfq_preview, prepare_sale_preview, rfq_recipients,
                                            sale_recipient, prepare_statement_preview, statement_recipient)
from morv.ui import print_doc, printing, report_export, tokens
from morv.ui.modal import Modal
from morv.ui.whatsapp_history import handoff
from morv.ui.widgets import DateEdit, field, icon_button, info, muted, space_button_icon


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
        raise WhatsAppError("تعذر فتح مسار حفظ المستند")
    try:
        with source.open("rb") as stream:
            while chunk := stream.read(65536):
                if target.write(chunk) != len(chunk):
                    raise WhatsAppError("تعذر حفظ المستند كاملًا")
        if not target.commit():
            raise WhatsAppError("تعذر حفظ ملف المستند")
    except OSError as error:
        raise WhatsAppError("تعذر قراءة ملف المستند المؤقت") from error
    finally:
        if target.isOpen():
            target.cancelWriting()


class _AttachmentWhatsAppPreview(Modal):
    def __init__(self, session, recipient, title, document_label, parent=None):
        super().__init__(title, parent)
        self.session, self.recipient, self.document_label = session, recipient, document_label
        self.prepared = None
        self.phone = QComboBox()
        self.phone.addItem("اختر رقم المستلم", None)
        if self.recipient is not None:
            for number in self.recipient.phones:
                self.phone.addItem(ltr(number), number)
            self.body.addWidget(muted(self.recipient.name))
        self._extra_fields()
        self.body.addWidget(field("رقم واتساب", self.phone))
        self.message = QPlainTextEdit()
        self.message.setReadOnly(True)
        self.message.setMinimumHeight(tokens.LAYOUT["print_policy_min_height"])
        option = self.message.document().defaultTextOption()
        option.setTextDirection(Qt.LayoutDirection.RightToLeft)
        option.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
        self.message.document().setDefaultTextOption(option)
        self.body.addWidget(field("معاينة نص الرسالة", self.message))
        self.invoice_button = icon_button(f"معاينة {document_label} A4", "fa6-eye")
        self.body.addWidget(self.invoice_button)
        self.body.addWidget(muted("فتح واتساب ينقل الرقم ونص الرسالة إلى الخدمة. "
                                  "احفظ المستند وأرفقه يدويًا؛ الإرسال من واتساب فقط."))
        self.save_button = icon_button("حفظ PDF", "fa6-download")
        self.open_button = icon_button("فتح واتساب", "fa6-whatsapp")
        extra_actions = self._extra_attachment_actions()
        self._actions = (self.invoice_button, self.save_button, self.open_button, *extra_actions)
        for action in self._actions:
            action.setEnabled(False)
            action.setAutoDefault(False)
            space_button_icon(action)
        self.add_footer_widget(self.save_button)
        for action in extra_actions:
            self.add_footer_widget(action)
        self.add_footer_widget(self.open_button)
        self.add_close_footer()
        self.phone.currentIndexChanged.connect(self.refresh_preview)
        self.invoice_button.clicked.connect(self.preview_invoice)
        self.save_button.clicked.connect(self.save_invoice)
        self.open_button.clicked.connect(self.open_whatsapp)

    def _extra_fields(self):
        pass

    def _extra_attachment_actions(self):
        return ()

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
            self.prepared = self._prepare(selected)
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
        self._render_preview(data).exec()

    def open_whatsapp(self):
        data = self._reviewed_preview(self.prepared)
        if data is None:
            return
        try:
            url = QUrl.fromEncoded(chat_url(data.phone, data.message).encode("ascii"))
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            return
        handoff(self.session, data, lambda: QDesktopServices.openUrl(url), self.notice,
                "تم طلب فتح المحادثة. أرفق المستند وأرسل الرسالة يدويًا.")

    def save_invoice(self):
        self._save_document(".pdf", self._write_pdf_attachment)

    def _save_document(self, suffix, writer):
        data = self._reviewed_preview(self.prepared)
        if data is None:
            return
        label = suffix[1:].upper()
        destination, _ = QFileDialog.getSaveFileName(
            self, f"حفظ {label} للإرفاق اليدوي", self._filename(data) + suffix, f"{label} (*{suffix})")
        if not destination:
            return
        if Path(destination).suffix.lower() != suffix:
            self.notice.show_message(f"اختر اسم ملف ينتهي بـ {suffix}")
            return
        # A native file picker may run a nested event loop while the grant or document changes.
        if self._reviewed_preview(data) is None:
            return
        try:
            if not writer(data, destination):
                return
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            return
        self.notice.show_message(f"تم حفظ {label}. أرفقه يدويًا في محادثة واتساب الصحيحة.", "success")

    def _write_pdf_attachment(self, data, destination):
        with self._attachment(data) as (prepared, path):
            if prepared != data or self._reviewed_preview(data) is None:
                self.notice.show_message("تغيرت بيانات المعاينة؛ راجع الرسالة ثم أعد المحاولة")
                return False
            _save_pdf(path, destination)
        return True


class SaleWhatsAppPreview(_AttachmentWhatsAppPreview):
    def __init__(self, session, sale_id, parent=None):
        self.sale_id = sale_id
        recipient = sale_recipient(session.con, session.user, sale_id)
        super().__init__(session, recipient, "معاينة واتساب — فاتورة بيع", "فاتورة", parent)

    def _prepare(self, selected):
        return prepare_sale_preview(self.session.con, self.session.user, self.sale_id,
                                    self.recipient.customer_id, selected)

    def _render_preview(self, data):
        dlg = printing.PrintPreview(self, replace(data.shop, paper="a4"),
                                    printing.sale_document(data.sale, data.shop))
        dlg.print_btn.hide()
        return dlg

    def _filename(self, data):
        return data.sale.number

    @contextmanager
    def _attachment(self, data):
        with sale_attachment(self.session.con, self.session.user, self.sale_id,
                             data.customer_id, data.phone) as (prepared, _doc, path):
            yield prepared, path


class ReceiptWhatsAppPreview(_AttachmentWhatsAppPreview):
    def __init__(self, session, kind, document_id, customer_id, parent=None):
        self.kind, self.document_id = kind, document_id
        recipient = whatsapp_receipts.receipt_recipient(session.con, session.user, kind, document_id)
        if recipient.customer_id != customer_id:
            raise WhatsAppError("الإيصال لا يخص العميل المحدد")
        label = "سند القبض" if kind == "customer_receipt" else "إيصال التحصيل"
        super().__init__(session, recipient, f"معاينة واتساب — {label}", label, parent)

    def _prepare(self, selected):
        return whatsapp_receipts.prepare_receipt_preview(
            self.session.con, self.session.user, self.kind, self.document_id, self.recipient.customer_id, selected)

    def _render_preview(self, data):
        dlg = printing.PrintPreview(self, replace(data.shop, paper="a4", show_policy=False),
                                    printing.receipt_document(data.document))
        dlg.print_btn.hide()
        return dlg

    def _filename(self, data):
        return data.document.number

    @contextmanager
    def _attachment(self, data):
        prepared = self._prepare(data.phone)
        doc = printing.receipt_document(prepared.document)
        with temporary_pdf(doc.number, lambda path: print_doc.write_pdf(
                replace(prepared.shop, show_policy=False), doc, path, "a4")) as path:
            yield prepared, path


def open_receipt_whatsapp(parent, session, kind, document_id, customer_id):
    if session.readonly:
        return
    try:
        dlg = ReceiptWhatsAppPreview(session, kind, document_id, customer_id, parent)
    except WhatsAppError as error:
        info(parent, "واتساب", str(error), error=True)
        return
    try:
        dlg.exec()
    finally:
        dlg.deleteLater()


def return_table(doc):
    purchase = doc.kind == "purchase_return"
    title = "مرتجع مشتريات" if purchase else "مرتجع بيع"
    party_label = "المورد" if purchase else "العميل"
    details = [f"{party_label}: {doc.party_name}", f"التاريخ: {doc.day}"]
    if doc.invoice:
        details.append(f"فاتورة البيع: {doc.invoice}")
    if doc.contract:
        details.append(f"العقد: {doc.contract}")
    if doc.credit_note:
        details.append(f"مرجع إشعار المورد: {doc.credit_note}")
    details.append("بيان مستند مرحّل، وليس إشعارًا ضريبيًا مستقلًا")
    rows = [("line", (item.name, " / ".join(part for part in (item.invoice, item.dot) if part),
                      str(item.quantity), item.value)) for item in doc.items]
    if not purchase:
        rows.append(("total", ("إجمالي قبل الضريبة", "", "", doc.amount - doc.tax)))
    rows.append(("total", ("ضريبة المرتجع", "", "", doc.tax)))
    for label, amount in whatsapp_returns.settlement_details(doc):
        rows.append(("grand" if label in ("إجمالي مرتجع البيع", "مبلغ تسوية المورد") else "total",
                     (label, "", "", amount)))
    return Table(doc.kind, f"{title} — {doc.number}", " · ".join(details),
                 ("الصنف / البيان", "الفاتورة / DOT", "الكمية", "المبلغ (ج.م)"),
                 (TEXT, CODE, TEXT, MONEY), tuple(rows))


class ReturnWhatsAppPreview(_AttachmentWhatsAppPreview):
    def __init__(self, session, kind, document_id, party_id, parent=None):
        self.kind, self.document_id = kind, document_id
        recipient = whatsapp_returns.return_recipient(session.con, session.user, kind, document_id)
        if recipient.party_id != party_id:
            raise WhatsAppError("المرتجع لا يخص المستلم المحدد")
        label = "مرتجع البيع" if kind == "sale_return" else "مرتجع المشتريات"
        super().__init__(session, recipient, f"معاينة واتساب — {label}", label, parent)

    def _prepare(self, selected):
        return whatsapp_returns.prepare_return_preview(
            self.session.con, self.session.user, self.kind, self.document_id, self.recipient.party_id, selected)

    def _render_preview(self, data):
        return printing.ReportPreview(self, return_table(data.document), data.shop,
                                      datetime.now().strftime("%Y-%m-%d %H:%M"))

    def _filename(self, data):
        return data.document.number

    @contextmanager
    def _attachment(self, data):
        prepared = self._prepare(data.phone)
        with temporary_pdf(self._filename(prepared), lambda path: report_export.export_pdf(
                return_table(prepared.document), path, shop=prepared.shop)) as path:
            yield prepared, path


def open_return_whatsapp(parent, session, kind, document_id, party_id):
    if session.readonly:
        return
    try:
        dlg = ReturnWhatsAppPreview(session, kind, document_id, party_id, parent)
    except WhatsAppError as error:
        info(parent, "واتساب", str(error), error=True)
        return
    try:
        dlg.exec()
    finally:
        dlg.deleteLater()


class StatementWhatsAppPreview(_AttachmentWhatsAppPreview):
    def __init__(self, session, kind, party_id, parent=None):
        recipient = statement_recipient(session.con, session.user, kind, party_id)
        label = "العميل" if kind == "customer" else "المورد"
        super().__init__(session, recipient, f"معاينة واتساب — كشف حساب {label}", "كشف الحساب", parent)
        self.date_from.dateChanged.connect(self.refresh_preview)
        self.date_to.dateChanged.connect(self.refresh_preview)

    def _extra_fields(self):
        today = QDate.currentDate()
        self.date_from, self.date_to = DateEdit(), DateEdit()
        dates = QHBoxLayout()
        for title, control, value in (
                ("من تاريخ", self.date_from, QDate(today.year(), today.month(), 1)),
                ("إلى تاريخ", self.date_to, today)):
            control.setKeyboardTracking(False)
            control.setDate(value)
            dates.addWidget(field(title, control))
        self.body.addLayout(dates)

    def _prepare(self, selected):
        return prepare_statement_preview(
            self.session.con, self.session.user, self.recipient.kind, self.recipient.party_id,
            selected, self.date_from.date().toString("yyyy-MM-dd"), self.date_to.date().toString("yyyy-MM-dd"))

    def _render_preview(self, data):
        return printing.ReportPreview(self, data.table, data.shop,
                                      datetime.now().strftime("%Y-%m-%d %H:%M"),
                                      self.session.user.display_name)

    def _filename(self, data):
        return f"{data.kind}-statement-{data.party_id}-{data.date_from}-{data.date_to}"

    @contextmanager
    def _attachment(self, data):
        prepared = self._prepare(data.phone)
        with temporary_pdf(self._filename(prepared), lambda path: report_export.export_pdf(
                prepared.table, path, shop=prepared.shop, operator=self.session.user.display_name)) as path:
            yield prepared, path


def can_preview_statement(session, kind, party_id):
    if session.readonly:
        return False
    try:
        statement_recipient(session.con, session.user, kind, party_id)
    except WhatsAppError:
        return False
    return True


def open_statement_whatsapp(parent, session, kind, party_id):
    if session.readonly:
        return
    try:
        dlg = StatementWhatsAppPreview(session, kind, party_id, parent)
    except WhatsAppError as error:
        info(parent, "واتساب", str(error), error=True)
        return
    dlg.exec()


class RfqWhatsAppPreview(_AttachmentWhatsAppPreview):
    def __init__(self, session, request_id, parent=None):
        self.recipients = rfq_recipients(session.con, session.user, request_id)
        self.request_id = request_id
        super().__init__(session, None, "معاينة واتساب — طلب عرض سعر", "طلب العرض", parent)
        self.body.addWidget(self.copy_button)
        self.supplier.currentIndexChanged.connect(self.load_phones)
        self.load_phones()

    def _extra_fields(self):
        self.supplier = QComboBox()
        self.supplier.addItem("اختر المورد", None)
        for supplier_id, name, _phones in self.recipients.suppliers:
            self.supplier.addItem(name, supplier_id)
        self.body.addWidget(field("المورد", self.supplier))

    def _extra_attachment_actions(self):
        self.copy_button = icon_button("نسخ النص", "chat")
        self.copy_button.clicked.connect(self.copy_text)
        self.image_button = icon_button("حفظ صورة", "fa6-download")
        self.image_button.clicked.connect(lambda: self._save_document(".png", self._write_image_attachment))
        return self.copy_button, self.image_button

    def load_phones(self, *_args):
        self.phone.blockSignals(True)
        self.phone.clear()
        self.phone.addItem("اختر رقم المستلم", None)
        for supplier_id, _name, phones in self.recipients.suppliers:
            if supplier_id == self.supplier.currentData():
                for number in phones:
                    self.phone.addItem(ltr(number), number)
        self.phone.blockSignals(False)
        self.refresh_preview()

    def _prepare(self, selected):
        return prepare_rfq_preview(self.session.con, self.session.user, self.request_id,
                                   self.recipients.revision_id, self.supplier.currentData(), selected)

    def _render_preview(self, data):
        return printing.ReportPreview(self, data.table, data.shop,
                                      datetime.now().strftime("%Y-%m-%d %H:%M"),
                                      self.session.user.display_name)

    def _filename(self, data):
        return f"{data.number}-r{data.revision_no}"

    @contextmanager
    def _attachment(self, data):
        prepared = self._prepare(data.phone)
        with temporary_pdf(self._filename(prepared), lambda path: report_export.export_pdf(
                prepared.table, path, shop=prepared.shop, operator=self.session.user.display_name)) as path:
            yield prepared, path

    def _write_image_attachment(self, data, destination):
        if self._reviewed_preview(data) is None:
            return False
        try:
            printing.export_report_image(data.table, destination, shop=data.shop,
                                         operator=self.session.user.display_name)
        except (printing.PrintError, OSError) as error:
            raise WhatsAppError(str(error)) from error
        return True

    def copy_text(self):
        data = self._reviewed_preview(self.prepared)
        if data is not None:
            QGuiApplication.clipboard().setText(data.message)
            self.notice.show_message("تم نسخ النص")
