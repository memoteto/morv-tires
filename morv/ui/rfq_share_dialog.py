"""Reuse the shared WhatsApp attachment preview for supplier-facing RFQ documents."""
from contextlib import contextmanager
from datetime import datetime

from morv.core.whatsapp import WhatsAppError
from morv.infra import rfq_communication as communication
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.ui import printing, report_export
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
        dialog = printing.ReportPreview(self, data.table, data.shop, datetime.now().strftime("%Y-%m-%d %H:%M"),
                                        self.session.user.display_name)
        dialog.release_on_close = True
        return dialog

    def _filename(self, data):
        return f"{data.kind}-{data.identity}-R{data.revision}"

    @contextmanager
    def _attachment(self, data):
        fresh = self._prepare(data.phone)
        with temporary_pdf(self._filename(fresh), lambda path: report_export.export_pdf(
                fresh.table, path, shop=fresh.shop, operator=self.session.user.display_name)) as path:
            yield fresh, path

    def _extra_attachment_actions(self):
        button = icon_button("حفظ صورة", "fa6-download")
        button.clicked.connect(lambda: self._save_document(".png", self._write_image_attachment))
        return (button,)

    def _write_image_attachment(self, data, destination):
        if self._reviewed_preview(data) is None:
            return False
        try:
            printing.export_report_image(data.table, destination, shop=data.shop,
                                         operator=self.session.user.display_name)
        except (printing.PrintError, OSError) as error:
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
