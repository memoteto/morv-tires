"""Explicit selection of a posted installment payment before manual WhatsApp preview."""
from morv.core.money import fmt
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import whatsapp_receipts
from morv.ui.document_table import DocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.whatsapp_documents import open_receipt_whatsapp
from morv.ui.widgets import icon_button, muted, space_button_icon


class InstallmentReceiptsDialog(DocumentTableDialog):
    def __init__(self, session, contract_id, parent=None):
        super().__init__("إيصالات تحصيل العقد", parent)
        self.session, self.contract_id, self.offset = session, contract_id, 0
        self.body.addWidget(muted("اختر إيصالًا مرحّلًا لمعاينته وإرفاقه يدويًا عبر واتساب."))
        self.count = muted("")
        self.body.addWidget(self.count)
        self.model = TupleModel([
            ("رقم الإيصال", lambda doc: ltr(doc.number)), ("التاريخ", lambda doc: ltr(doc.day)),
            ("المبلغ المحصّل", lambda doc: ltr(fmt(doc.amount))),
            ("طريقة الدفع", lambda doc: whatsapp_receipts.METHOD_LABELS[doc.method]),
        ])
        self.view = self.read_only_table(self.model, self.body, {0: 2, 1: 2, 2: 2, 3: 1})
        self.preview_button = icon_button("معاينة واتساب", "fa6-whatsapp")
        self.preview_button.setAutoDefault(False)
        space_button_icon(self.preview_button)
        self.preview_button.clicked.connect(self.preview_selected)
        self.previous = icon_button("السابق", "fa6-chevron-right")
        self.next = icon_button("التالي", "fa6-chevron-left")
        self.previous.clicked.connect(lambda: self.move_page(-100))
        self.next.clicked.connect(lambda: self.move_page(100))
        self.add_footer_widget(self.preview_button)
        self.add_footer_widget(self.previous)
        self.add_footer_widget(self.next)
        self.add_close_footer()
        self.view.selectionModel().selectionChanged.connect(self.update_selection)
        self.reload()

    def selected(self):
        rows = self.view.selectionModel().selectedRows()
        return self.model.rows[rows[0].row()] if len(rows) == 1 else None

    def update_selection(self, *_args):
        self.preview_button.setEnabled(self.selected() is not None)

    def reload(self):
        self.view.clearSelection()
        self.model.reset_rows([])
        self.notice.show_message("")
        try:
            records = whatsapp_receipts.installment_receipts(
                self.session.con, self.session.user, self.contract_id, offset=self.offset)
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            records = ()
        self.model.reset_rows(records)
        self.count.setText(f"النتائج {self.offset + 1} — {self.offset + len(records)}" if records
                           else "لا توجد إيصالات متاحة")
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(len(records) == 100)
        self.update_selection()
        self.view.columns.schedule()

    def move_page(self, delta):
        self.offset = max(0, self.offset + delta)
        self.reload()

    def preview_selected(self):
        record = self.selected()
        if record is None or not self.preview_button.isEnabled():
            return
        open_receipt_whatsapp(self, self.session, record.kind, record.id, record.customer_id)
