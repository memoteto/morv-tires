"""Select one posted sale return before opening its authorized WhatsApp preview."""
from morv.core.money import fmt
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import whatsapp_returns
from morv.ui.document_table import PagedDocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.whatsapp_documents import open_return_whatsapp
from morv.ui.widgets import icon_button, muted, space_button_icon


class SaleReturnsWhatsAppDialog(PagedDocumentTableDialog):
    def __init__(self, session, sale_id, parent=None):
        super().__init__("مرتجعات الفاتورة", parent)
        self.session, self.sale_id, self.offset = session, sale_id, 0
        self.body.addWidget(muted("اختر مرتجعًا مرحّلًا لمعاينته وإرفاقه يدويًا عبر واتساب."))
        self.count = muted("")
        self.body.addWidget(self.count)
        self.model = TupleModel([
            ("رقم المرتجع", lambda doc: ltr(doc.number)), ("التاريخ", lambda doc: ltr(doc.day)),
            ("إجمالي المرتجع", lambda doc: ltr(fmt(doc.amount))),
        ])
        self.view = self.read_only_table(self.model, self.body, {0: 2, 1: 2, 2: 2})
        self.preview_button = icon_button("معاينة واتساب", "fa6-whatsapp")
        self.preview_button.setAutoDefault(False)
        space_button_icon(self.preview_button)
        self.preview_button.clicked.connect(self.preview_selected)
        self.add_page_footer(self.preview_button)
        self.reload()

    def update_selection(self, *_args):
        self.preview_button.setEnabled(self.selected() is not None)

    def reload(self):
        self.view.clearSelection()
        self.model.reset_rows([])
        self.notice.show_message("")
        try:
            records = whatsapp_returns.sale_return_documents(
                self.session.con, self.session.user, self.sale_id, offset=self.offset)
        except WhatsAppError as error:
            self.notice.show_message(str(error))
            records = ()
        self.set_page_records(records, "لا توجد مرتجعات متاحة")

    def preview_selected(self):
        record = self.selected()
        if record is not None and self.preview_button.isEnabled():
            open_return_whatsapp(self, self.session, record.kind, record.id, record.party_id)
