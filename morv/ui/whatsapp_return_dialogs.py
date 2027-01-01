"""Select a posted sale return for local review and authorized sharing."""
from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import shop, whatsapp_returns
from morv.infra.db.connection import read_snapshot
from morv.infra.email_documents import Ref
from morv.ui import print_doc, printing
from morv.ui.document_table import PagedDocumentTableDialog
from morv.ui.table_model import TupleModel
from morv.ui.whatsapp_documents import return_table
from morv.ui.widgets import icon_button, muted, space_button_icon


class SaleReturnsWhatsAppDialog(PagedDocumentTableDialog):
    def __init__(self, session, sale_id, parent=None):
        super().__init__("مرتجعات الفاتورة", parent)
        self.session, self.sale_id, self.offset = session, sale_id, 0
        self.body.addWidget(muted("اختر مرتجعًا مرحّلًا لمعاينته أو تحميله أو إرساله."))
        self.count = muted("")
        self.body.addWidget(self.count)
        self.model = TupleModel([
            ("رقم المرتجع", lambda doc: ltr(doc.number)), ("التاريخ", lambda doc: ltr(doc.day)),
            ("إجمالي المرتجع", lambda doc: ltr(fmt(doc.amount))),
        ])
        self.view = self.read_only_table(self.model, self.body, {0: 2, 1: 2, 2: 2})
        self.preview_button = icon_button("معاينة المستند", "fa6-eye")
        self.preview_button.setAutoDefault(False)
        space_button_icon(self.preview_button)
        self.preview_button.clicked.connect(self.preview_selected)
        self.add_page_footer(self.preview_button)
        self.reload()

    def update_selection(self, *_args):
        self.preview_button.setEnabled(self.selected() is not None and self.session.can_read("sales.return"))

    def reload(self):
        self.view.clearSelection()
        self.model.reset_rows([])
        self.notice.show_message("")
        try:
            records = whatsapp_returns.local_sale_returns(
                self.session.con, self.session.user, self.sale_id, offset=self.offset)
        except ValueError as error:
            self.notice.show_message(str(error))
            records = ()
        self.set_page_records(records, "لا توجد مرتجعات متاحة")

    def preview_selected(self):
        record = self.selected()
        if record is None or not self.preview_button.isEnabled():
            return

        def load():
            with read_snapshot(self.session.con):
                doc = whatsapp_returns.local_document(
                    self.session.con, self.session.user, "sale_return", record.id, sale_id=self.sale_id)
                return return_table(doc), print_doc.a4_identity(shop.load(self.session.con))

        printing.open_reviewed_document(self, self.session, load,
            email_ref=Ref("sale_return", record.id) if record.party_id else None,
            whatsapp_ref=("sale_return", record.id, record.party_id) if record.party_id else None)
