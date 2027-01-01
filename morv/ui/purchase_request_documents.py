"""Share the same quantity-only purchase request through existing document services."""
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtWidgets import QComboBox, QFileDialog

from morv.core.whatsapp import WhatsAppError
from morv.infra import purchase_request_communication as communication, purchase_requests as requests, shop
from morv.infra.db.connection import DatabaseFailure
from morv.infra.reports import CODE, TEXT, Table
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.ui import print_doc, printing, report_export
from morv.ui.modal import Modal
from morv.ui.whatsapp_documents import _AttachmentWhatsAppPreview, _save_pdf
from morv.ui.widgets import field, icon_button, info


def request_document(request):
    details = [("المورد", request.supplier_name)] if request.supplier_name else []
    lines = [print_doc.Line(line.name, line.code, str(line.qty)) for line in request.lines]
    return print_doc.Document("طلب شراء", request.number, request.day, info=details, lines=lines,
                              remarks=request.notes, contact_in_header=True, quantity_only=True)


def request_table(request):
    details = [request.day]
    if request.supplier_name:
        details.append("المورد: " + request.supplier_name)
    if request.notes:
        details.append("ملاحظات: " + request.notes)
    return Table("purchase_request", "طلب شراء — " + request.number, " · ".join(details),
                 ("الصنف", "الكود", "الكمية المطلوبة"), (TEXT, CODE, CODE),
                 tuple(("line", (line.name, line.code, line.qty)) for line in request.lines))


def identity(con):
    return print_doc.a4_identity(shop.load(con))


def _review(session, request, expected_shop):
    current = requests.get(session.con, session.user, request.id)
    if current != request or identity(session.con) != expected_shop:
        raise requests.RequestError("تغير الطلب أو بيانات المحل؛ أعد فتح المستند")


class RequestPrintPreview(printing.PrintPreview):
    def __init__(self, session, request, parent=None):
        self.session, self.request = session, request
        super().__init__(parent, identity(session.con), request_document(request))
        self.add_document_menu("تحميل", "fa6-download", [
            ("PDF", lambda: self._download("pdf"), True, "fa6-file-pdf"),
            ("Excel", lambda: self._download("xlsx"), True, "fa6-file-excel"),
            ("صورة PNG", lambda: self._download("png"), True, "fa6-image"),
        ])
        sharing = []
        if session.can("whatsapp.communicate"):
            sharing.append(("واتساب", self._whatsapp, True, "fa6-whatsapp"))
        if session.can("email.communicate"):
            sharing.append(("البريد", self._email, True, "fa6-envelope"))
        self.add_document_menu("إرسال", "fa6-share-nodes", sharing)

    def _download(self, kind):
        try:
            _review(self.session, self.request, self.shop)
            download(self, self.session, self.request, kind)
        except (requests.RequestError, DatabaseFailure, printing.PrintError, WhatsAppError, OSError) as error:
            self.notice.show_message(str(error))

    def _whatsapp(self):
        try:
            _review(self.session, self.request, self.shop)
        except (requests.RequestError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        if self.session.can("whatsapp.communicate"):
            open_whatsapp(self, self.session, self.request)

    def _email(self):
        from morv.ui.email_documents import open_documents

        try:
            _review(self.session, self.request, self.shop)
        except (requests.RequestError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        if self.session.can("email.communicate"):
            open_documents(self, self.session, "purchase_request", self.request.id,
                           revision=self.request.revision_id)

    def _print(self):
        try:
            _review(self.session, self.request, self.shop)
        except (requests.RequestError, DatabaseFailure) as error:
            self.notice.show_message(str(error))
            return
        super()._print()


def open_print(parent, session, request):
    _review(session, request, identity(session.con))
    dialog = RequestPrintPreview(session, request, parent)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()


def download(parent, session, request, kind):
    if kind not in ("pdf", "xlsx", "png"):
        raise requests.RequestError("صيغة الملف غير مدعومة")
    branding = identity(session.con)
    _review(session, request, branding)
    doc = request_document(request)
    image = printing.compact_document_image(branding, doc) if kind == "png" else None
    if kind == "png" and image is None:
        raise printing.PrintError("الطلب طويل؛ احفظ PDF بدلًا من الصورة.")
    path, _ = QFileDialog.getSaveFileName(parent, "حفظ طلب الشراء", f"{request.number}.{kind}",
                                         f"{kind.upper()} (*.{kind})")
    if not path:
        return
    if Path(path).suffix.lower() != "." + kind:
        raise requests.RequestError("اختر امتداد الملف الصحيح")
    _review(session, request, branding)
    if kind == "xlsx":
        report_export.export_xlsx(request_table(request), path, shop=branding)
    elif kind == "png":
        printing.write_document_image(image, path)
    else:
        with temporary_pdf(doc.number, lambda file: print_doc.write_pdf(branding, doc, file, "a4")) as file:
            _save_pdf(file, path)


class _RecipientPicker(Modal):
    def __init__(self, recipients, parent=None):
        super().__init__("اختر المورد للإرسال", parent, size="small")
        self.selected = None
        self.combo = QComboBox()
        self.combo.addItem("اختر المورد", None)
        for recipient in recipients:
            self.combo.addItem(recipient.name, recipient)
        self.body.addWidget(field("المورد", self.combo))
        button = self.add_footer("متابعة إلى المعاينة", self.choose)
        button.setEnabled(False)
        self.combo.currentIndexChanged.connect(lambda: button.setEnabled(self.combo.currentData() is not None))

    def choose(self):
        self.selected = self.combo.currentData()
        if self.selected is not None:
            self.accept()


class RequestShareDialog(_AttachmentWhatsAppPreview):
    def __init__(self, session, request, recipient, parent=None):
        self.request = request
        self.identity = identity(session.con)
        self.image_supported = printing.compact_document_image(self.identity, request_document(request)) is not None
        super().__init__(session, recipient, "معاينة واتساب — طلب شراء", "طلب الشراء", parent)

    def _prepare(self, selected):
        preview = communication.prepare(self.session.con, self.session.user, self.request.id,
                                        self.request.revision_id, self.recipient.supplier_id, selected)
        if preview.request != self.request or print_doc.a4_identity(preview.shop) != self.identity:
            raise WhatsAppError("تغير الطلب أو بيانات المحل؛ أعد فتح المعاينة")
        return preview

    def _render_preview(self, data):
        dialog = printing.PrintPreview(self, self.identity, request_document(data.request))
        dialog.print_btn.hide()
        return dialog

    def _filename(self, data):
        return data.request.number

    @contextmanager
    def _attachment(self, data):
        prepared = self._prepare(data.phone)
        doc = request_document(prepared.request)
        try:
            with temporary_pdf(doc.number, lambda path: print_doc.write_pdf(self.identity, doc, path, "a4")) as path:
                yield prepared, path
        except (printing.PrintError, OSError) as error:
            raise WhatsAppError(str(error)) from error

    def _extra_attachment_actions(self):
        if not self.image_supported:
            return ()
        button = icon_button("حفظ صورة", "fa6-download")
        button.clicked.connect(lambda: self._save_document(".png", self._write_image_attachment))
        return (button,)

    def _write_image_attachment(self, data, destination):
        try:
            image = printing.compact_document_image(self.identity, request_document(data.request))
            if image is None:
                raise WhatsAppError("الطلب طويل؛ احفظ PDF بدلًا من الصورة.")
            if self._reviewed_preview(data) is None:
                return False
            printing.write_document_image(image, destination)
        except (printing.PrintError, OSError) as error:
            raise WhatsAppError(str(error)) from error
        return True


def open_whatsapp(parent, session, request):
    try:
        recipients = communication.recipients(session.con, session.user, request.id, request.revision_id)
        if len(recipients) == 1:
            selected = recipients[0]
        else:
            picker = _RecipientPicker(recipients, parent)
            try:
                picker.exec()
                selected = picker.selected
            finally:
                picker.deleteLater()
            if selected is None:
                return
        dialog = RequestShareDialog(session, request, selected, parent)
    except (WhatsAppError, printing.PrintError) as error:
        info(parent, "واتساب", str(error), error=True)
        return
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
