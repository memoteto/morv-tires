"""Chooser for the documents prepared for an RFQ supplier: PDF, Excel template or WhatsApp text."""
from morv.ui.modal import Modal
from morv.ui.widgets import icon_button, muted

from datetime import datetime

from PySide6.QtWidgets import QComboBox, QFileDialog

from morv.infra import rfq_documents, shop
from morv.infra.db.connection import DatabaseFailure
from morv.ui import printing, report_export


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


class SavedDocumentsDialog(Modal):
    release_on_close = True

    def __init__(self, session, parent=None, *, offer_id=None, revision_id=None, award_id=None):
        super().__init__('مستند العرض المحفوظ' if award_id is None else 'بيان اعتماد مورد', parent)
        self.session = session
        self.offer_id, self.revision_id, self.award_id = offer_id, revision_id, award_id
        self.source = QComboBox(self)
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(12)
        self.source.currentTextChanged.connect(self.source.setToolTip)
        if award_id is not None:
            for qid, supplier, identity, revision, reference in rfq_documents.award_sources(
                    session.con, session.user, award_id):
                self.source.addItem(f'{supplier} · عرض {identity} · {reference} · إصدار {revision}', qid)
            self.body.addWidget(self.source)
        self.body.addWidget(muted('نسخة للقراءة من الإصدار المحفوظ؛ لا تُنشئ فاتورة أو حركة مخزون. '
            'بيان الاعتماد يخص عرض مورد واحد، ولا يتضمن عروض المنافسين.'))
        for label, symbol, action in (('معاينة المستند', 'fa6-eye', self.preview),
                ('حفظ PDF', 'fa6-download', lambda: self.export('pdf')),
                ('حفظ صورة', 'fa6-download', lambda: self.export('png')),
                ('حفظ Excel للقراءة', 'fa6-download', lambda: self.export('xlsx'))):
            button = icon_button(label, symbol)
            button.clicked.connect(action)
            self.body.addWidget(button)
        if session.can("whatsapp.communicate"):
            wa = icon_button("إرسال عبر واتساب", "fa6-whatsapp")
            wa.clicked.connect(self.whatsapp)
            self.body.addWidget(wa)
        from morv.ui.email_documents import can_open
        scope = "supplier_offer" if award_id is None else "supplier_award"
        identity = offer_id if award_id is None else award_id
        if can_open(session, scope, identity):
            email = icon_button("إرسال بيان المورد بالبريد", "fa6-envelope")
            email.clicked.connect(self.email)
            self.body.addWidget(email)
        self.add_close_footer()

    def whatsapp(self):
        from morv.ui.rfq_share_dialog import open_whatsapp
        if self.award_id is not None:
            revision = self.source.currentData()
            if revision is not None:
                open_whatsapp(self, self.session, "supplier_award", self.award_id, revision)
        else:
            open_whatsapp(self, self.session, "supplier_offer", self.offer_id, self.revision_id)

    def email(self):
        from morv.ui.email_documents import open_documents
        if self.award_id is not None:
            if self.source.currentData() is not None:
                open_documents(self, self.session, "supplier_award", self.award_id,
                               revision=self.source.currentData())
        else:
            open_documents(self, self.session, "supplier_offer", self.offer_id, revision=self.revision_id)

    def table(self):
        if self.award_id is not None:
            return rfq_documents.award_table(self.session.con, self.session.user,
                award_id=self.award_id, quote_id=self.source.currentData())
        return rfq_documents.offer_table(self.session.con, self.session.user,
            self.offer_id, revision_id=self.revision_id)

    def preview(self):
        try:
            table = self.table()
            dialog = printing.ReportPreview(self, table, shop.load(self.session.con),
                datetime.now().strftime('%Y-%m-%d %H:%M'), self.session.user.display_name)
            dialog.release_on_close = True
            dialog.exec()
        except (ValueError, DatabaseFailure, OSError) as error:
            self.notice.show_message(str(error))

    def export(self, kind):
        path, _ = QFileDialog.getSaveFileName(self, 'حفظ مستند المورد', f'مستند المورد.{kind}',
            {'pdf': 'PDF (*.pdf)', 'png': 'PNG (*.png)', 'xlsx': 'Excel (*.xlsx)'}[kind])
        if not path:
            return
        try:
            table = self.table()
            writer = {'pdf': report_export.export_pdf, 'png': printing.export_report_image,
                      'xlsx': report_export.export_xlsx}[kind]
            writer(table, path, shop=shop.load(self.session.con), operator=self.session.user.display_name)
            self.notice.show_message('تم حفظ المستند.')
        except (ValueError, DatabaseFailure, OSError, printing.PrintError) as error:
            self.notice.show_message(str(error))
