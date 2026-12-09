"""Chooser for the documents prepared for an RFQ supplier: PDF, Excel template or WhatsApp text."""
from morv.ui.modal import Modal
from morv.ui.widgets import icon_button, muted

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox, QFileDialog

from morv.infra import rfq_documents, shop
from morv.infra.db.connection import DatabaseFailure
from morv.infra.whatsapp_attachments import temporary_pdf
from morv.ui import print_doc, printing, report_export, rfq_print_document
from morv.ui.whatsapp_documents import _save_pdf


class SupplierDocumentsDialog(Modal):
    def __init__(self, whatsapp_ready: bool, parent=None, *, email_ready=False):
        super().__init__("مستندات المورد", parent)
        self.choice = None
        pdf = icon_button("تصدير PDF للمورد", "fa6-calendar")
        template = icon_button("قالب Excel لعرض السعر", "fa6-boxes-stacked")
        text = icon_button("نص واتساب للمورد", "chat")
        text.setEnabled(whatsapp_ready)
        pdf.clicked.connect(lambda: self.pick("pdf"))
        template.clicked.connect(lambda: self.pick("template"))
        text.clicked.connect(lambda: self.pick("whatsapp"))
        for button in (pdf, template, text):
            self.body.addWidget(button)
        if email_ready:
            email = icon_button("إرسال طلب العرض بالبريد", "fa6-envelope")
            email.clicked.connect(lambda: self.pick("email"))
            self.body.addWidget(email)
        if not whatsapp_ready:
            self.body.addWidget(muted("نص واتساب يتطلب تفعيل النوع وموافقة سارية لرقم مورد مدعو."))
        self.add_close_footer()

    def pick(self, choice):
        self.choice = choice
        self.accept()


class SavedDocumentsDialog(printing._PagedPreview):
    release_on_close = True

    def __init__(self, session, parent=None, *, offer_id=None, revision_id=None, award_id=None,
                 internal=False, source_offer_id=None):
        self.session = session
        self.offer_id, self.revision_id, self.award_id = offer_id, revision_id, award_id
        self.internal = internal
        sources = ()
        if award_id is not None:
            sources = rfq_documents.award_sources(session.con, session.user, award_id)
            if not sources:
                raise ValueError("لا توجد عروض ضمن الاعتماد")
            if revision_id is None:
                preferred = next((row for row in sources if row[2] == source_offer_id), None)
                self.revision_id = (preferred or sources[0])[0]
            if self.revision_id not in {row[0] for row in sources}:
                raise ValueError("العرض ليس ضمن الاعتماد")
        self.preview_table = self.table()
        self.identity = shop.load(session.con)
        self.printed_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        pages, render, self.document, self.image = self._presentation(self.preview_table, self.identity)
        super().__init__(parent, self.preview_table.title, pages, render)
        self._set_title()
        self.source = None
        if sources:
            self.source = QComboBox(self)
            self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.source.setMinimumContentsLength(12)
            for qid, supplier, offer, revision, reference in sources:
                self.source.addItem(f"{supplier} · عرض {offer} · {reference} · إصدار {revision}", qid)
            self.source.setCurrentIndex(self.source.findData(self.revision_id))
            self.source.setToolTip(self.source.currentText())
            self.source.currentTextChanged.connect(self.source.setToolTip)
            self.source.currentIndexChanged.connect(self._source_changed)
            self.body.insertWidget(0, self.source)

        self.image_button = icon_button("حفظ صورة", "fa6-image")
        self.image_button.clicked.connect(lambda: self.export("png"))
        self.add_footer_widget(self.image_button)
        pdf = icon_button("PDF", "fa6-file-pdf")
        pdf.clicked.connect(lambda: self.export("pdf"))
        self.add_footer_widget(pdf)
        self.email_button = None
        if internal:
            excel = icon_button("Excel", "fa6-file-excel")
            excel.clicked.connect(lambda: self.export("xlsx"))
            self.add_footer_widget(excel)
        else:
            if session.can("whatsapp.communicate"):
                wa = icon_button("واتساب", "fa6-whatsapp")
                wa.clicked.connect(self.whatsapp)
                self.add_footer_widget(wa)
            if session.can("email.communicate"):
                self.email_button = icon_button("البريد", "fa6-envelope")
                self.email_button.clicked.connect(self.email)
                self.add_footer_widget(self.email_button)
            local = icon_button("نسخة داخلية", "fa6-eye")
            local.clicked.connect(self.open_internal)
            self.add_footer_widget(local)
        self._sync_actions()

    def _set_title(self):
        title = "عرض سعر المورد" if self.award_id is None else "بيان الاعتماد"
        self.title_label.setText(title + " — نسخة داخلية" if self.internal else title)

    def _scope(self):
        if self.award_id is None:
            return "supplier_offer", self.offer_id
        return "supplier_award", self.award_id

    def _presentation(self, table, branding):
        if self.internal:
            pages, render = printing.ReportPreview._report_spec(
                table, branding, self.printed_at, self.session.user.display_name)
            return pages, render, None, None
        doc = rfq_print_document.document(table)
        identity = rfq_print_document.identity(branding)
        image = printing.compact_document_image(identity, doc)
        pages, render = printing.document_preview_spec(identity, doc, image)
        return pages, render, doc, image

    def _sync_actions(self):
        image_supported = self.page_count == 1 if self.internal else self.image is not None
        self.image_button.setEnabled(image_supported)
        self.image_button.setToolTip("" if image_supported else "المستند طويل؛ احفظ PDF")
        if self.email_button is not None:
            from morv.infra import email_documents
            kind, identity = self._scope()
            try:
                choices = email_documents.choices(self.session.con, self.session.user, kind, identity)
                allowed = any(ref.revision == self.revision_id for ref, _ in choices)
            except (ValueError, LookupError, DatabaseFailure):
                allowed = False
            self.email_button.setVisible(allowed)

    def _source_changed(self, _index):
        revision = self.source.currentData()
        if revision is None or revision == self.revision_id:
            return
        previous = self.revision_id
        self.revision_id = revision
        try:
            table, identity = self.table(), shop.load(self.session.con)
            pages, render, document, image = self._presentation(table, identity)
            self.replace_pages(pages, render)
        except (ValueError, DatabaseFailure, OSError, printing.PrintError) as error:
            self.revision_id = previous
            with QSignalBlocker(self.source):
                self.source.setCurrentIndex(self.source.findData(previous))
            self.source.setToolTip(self.source.currentText())
            self.notice.show_message(str(error))
            return
        self.preview_table, self.identity = table, identity
        self.document, self.image = document, image
        self._set_title()
        self._sync_actions()

    def table(self):
        con, by = self.session.con, self.session.user
        if self.award_id is not None:
            if self.internal:
                return rfq_documents.award_table(con, by, award_id=self.award_id, quote_id=self.revision_id)
            return rfq_documents.external_award(con, by, self.award_id, self.revision_id)[2]
        if self.internal:
            return rfq_documents.offer_table(con, by, self.offer_id, revision_id=self.revision_id)
        return rfq_documents.external_offer(con, by, self.offer_id, self.revision_id)[2]

    def _review(self):
        if self.table() != self.preview_table or shop.load(self.session.con) != self.identity:
            raise ValueError("تغير المستند أو بيانات المحل؛ أعد فتح المعاينة")

    def open_internal(self):
        try:
            self._review()
            dialog = SavedDocumentsDialog(self.session, self, offer_id=self.offer_id,
                revision_id=self.revision_id, award_id=self.award_id, internal=True)
            dialog.exec()
        except (ValueError, DatabaseFailure, OSError, printing.PrintError) as error:
            self.notice.show_message(str(error))

    def whatsapp(self):
        from morv.ui.rfq_share_dialog import open_whatsapp
        if self.internal:
            return
        try:
            self._review()
        except (ValueError, DatabaseFailure, OSError, printing.PrintError) as error:
            self.notice.show_message(str(error))
            return
        kind, identity = self._scope()
        open_whatsapp(self, self.session, kind, identity, self.revision_id)

    def email(self):
        from morv.ui.email_documents import open_documents
        if self.internal:
            return
        try:
            self._review()
        except (ValueError, DatabaseFailure, OSError, printing.PrintError) as error:
            self.notice.show_message(str(error))
            return
        kind, identity = self._scope()
        open_documents(self, self.session, kind, identity, revision=self.revision_id)

    def export(self, kind):
        if kind == "xlsx" and not self.internal:
            return
        try:
            self._review()
            prefix = "نسخة داخلية" if self.internal else "عرض المورد" if self.award_id is None else "بيان الاعتماد"
            path, _ = QFileDialog.getSaveFileName(self, "حفظ المستند", f"{prefix}.{kind}",
                {"pdf": "PDF (*.pdf)", "png": "PNG (*.png)", "xlsx": "Excel (*.xlsx)"}[kind])
            if not path:
                return
            self._review()
            if Path(path).suffix.lower() != "." + kind:
                raise printing.PrintError("اختر امتداد الملف الصحيح")
            if self.internal:
                writer = {"pdf": report_export.export_pdf, "png": printing.export_report_image,
                          "xlsx": report_export.export_xlsx}[kind]
                writer(self.preview_table, path, shop=self.identity, operator=self.session.user.display_name)
            elif kind == "png":
                if self.image is None:
                    raise printing.PrintError("المستند طويل؛ احفظ PDF")
                printing.write_document_image(self.image, path)
            else:
                identity = rfq_print_document.identity(self.identity)
                with temporary_pdf(self.document.number, lambda file: print_doc.write_pdf(
                        identity, self.document, file, "a4")) as file:
                    _save_pdf(file, path)
            self.notice.show_message("تم حفظ المستند.", "success")
        except (ValueError, DatabaseFailure, OSError, printing.PrintError) as error:
            self.notice.show_message(str(error))
