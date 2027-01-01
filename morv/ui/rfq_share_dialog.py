"""Reuse the shared WhatsApp attachment preview for supplier-facing RFQ documents."""
from contextlib import contextmanager

from morv.core.whatsapp import WhatsAppError
from morv.infra import rfq_communication as communication
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.ui import print_doc, printing, rfq_print_document
from morv.ui.whatsapp_documents import _AttachmentWhatsAppPreview
from morv.ui.widgets import icon_button, info


class SupplierShareDialog(_AttachmentWhatsAppPreview):
    def __init__(self, session, kind, identity, revision, recipient, parent=None):
        self.kind, self.identity, self.revision = kind, identity, revision
        label = "تأكيد عرض المورد" if kind == "supplier_offer" else "بيان اعتماد مورد"
        super().__init__(session, recipient, "معاينة واتساب — " + label, label, parent)

    def _prepare(self, selected):
        return communication.prepare(self.session.con, self.session.user, self.kind,
                                     self.identity, self.revision, self.recipient.supplier_id, selected)

    def _render_preview(self, data):
        dialog = printing.PrintPreview(self, rfq_print_document.identity(data.shop),
                                       rfq_print_document.document(data.table))
        dialog.print_btn.hide()
        dialog.release_on_close = True
        return dialog

    def _filename(self, data):
        return f"{data.kind}-{data.identity}-R{data.revision}"

    @contextmanager
    def _attachment(self, data):
        fresh = self._prepare(data.phone)
        try:
            doc = rfq_print_document.document(fresh.table)
            identity = rfq_print_document.identity(fresh.shop)
            with temporary_pdf(self._filename(fresh), lambda path: print_doc.write_pdf(
                    identity, doc, path, "a4")) as path:
                yield fresh, path
        except (printing.PrintError, OSError, ValueError) as error:
            raise WhatsAppError(str(error)) from error

    def _extra_attachment_actions(self):
        self.image_button = icon_button("حفظ صورة", "fa6-image")
        self.image_button.clicked.connect(lambda: self._save_document(".png", self._write_image_attachment))
        return (self.image_button,)

    def refresh_preview(self, *_args):
        super().refresh_preview(*_args)
        if self.prepared is not None:
            try:
                image = printing.compact_document_image(rfq_print_document.identity(self.prepared.shop),
                    rfq_print_document.document(self.prepared.table))
                self.image_button.setEnabled(image is not None)
                self.image_button.setToolTip("" if image is not None else "المستند طويل؛ احفظ PDF")
            except (ValueError, printing.PrintError, OSError) as error:
                self.image_button.setEnabled(False)
                self.notice.show_message(str(error))

    def _write_image_attachment(self, data, destination):
        if self._reviewed_preview(data) is None:
            return False
        try:
            image = printing.compact_document_image(rfq_print_document.identity(data.shop),
                rfq_print_document.document(data.table))
            if image is None:
                raise printing.PrintError("المستند طويل؛ احفظ PDF")
            printing.write_document_image(image, destination)
        except (printing.PrintError, OSError, ValueError) as error:
            raise WhatsAppError(str(error)) from error
        return True


def open_whatsapp(parent, session, kind, identity, revision):
    if not session.can("whatsapp.communicate"):
        return
    try:
        recipient = communication.recipient(session.con, session.user, kind, identity, revision)
        dialog = SupplierShareDialog(session, kind, identity, revision, recipient, parent)
    except WhatsAppError as error:
        info(parent, "واتساب", str(error), error=True)
        return
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
