"""Purchase-owned RFQ workbench using the central list and record action paths."""
import uuid

from PySide6.QtWidgets import QComboBox, QFileDialog, QLineEdit, QPushButton

from morv.core.money import fmt
from morv.core.rfq import RfqError
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import rfq, rfq_awards, rfq_documents, rfq_excel, shop
from morv.infra.whatsapp_documents import rfq_recipients
from morv.ui.listpage import ListPage, PAGE
from morv.ui.modal import Modal
from morv.ui.notifications import notify
from morv.ui import report_export
from morv.ui.rfq_compare_dialog import METHOD_LABELS as METHODS, CompareDialog
from morv.ui.rfq_dialogs import QuoteDialog
from morv.ui.rfq_documents_dialog import SupplierDocumentsDialog
from morv.ui.rfq_price_dialog import PriceHistoryDialog
from morv.ui.rfq_receive_dialog import ReceiveDialog
from morv.ui.rfq_workspace import RfqWorkspace
from morv.ui.whatsapp_documents import RfqWhatsAppPreview
from morv.ui.widgets import field, muted, space_button_icon


class RfqPage(ListPage):
    title = "عروض أسعار الموردين"
    add_label = "طلب عرض أسعار جديد"
    search_placeholder = "رقم الطلب أو الملاحظات"
    filters = [('open', 'الطلبات المفتوحة'), ('cancelled', 'الملغاة'), ('all', 'كل الطلبات')]
    columns = [('الطلب', lambda r:r[1]), ('التاريخ', lambda r:r[4]), ('الصلاحية', lambda r:r[5]),
               ('الأسطر', lambda r:str(r[7])), ('الموردون', lambda r:str(r[8]))]

    def __init__(self, session):
        super().__init__(session)
        if self.add_btn is not None:
            space_button_icon(self.add_btn)

    def extra_actions(self):
        if not self.session.can('purchases.rfq.view'):
            return []
        button = self.header_feature_action('purchase.rfq.prices', 'تاريخ الأسعار',
                                            lambda: PriceHistoryDialog(self.session, self).exec(), 'fa6-clock')
        space_button_icon(button)
        return [button]

    def can_edit(self):
        return self.session.can('purchases.rfq.manage')

    def fetch(self, con, query, filter_key, offset):
        return rfq.list_requests(con, self.session.user, query=query, state=filter_key, limit=PAGE, offset=offset)

    def total(self):
        return f"{len(self.model.rows)} طلبًا"

    def open_dialog(self, row_id):
        dialog = RfqWorkspace(self.session, row_id, self,
                              editable=self.session.can('purchases.rfq.manage') or self.session.can('purchases.rfq.quotes'))
        dialog.exec()
        if dialog.saved:
            self.reload(keep_id=dialog.saved.request_id)

    def build_preview(self, row_id):
        request = rfq.get_request(self.session.con, self.session.user, row_id)
        status = 'مفتوح' if request['state']=='open' else 'ملغى'
        self.preview_title.setText(f"{ltr(request['number'])} — إصدار {request['revision_no']} — {status}")
        self.preview_layout.addWidget(muted(f"تاريخ الطلب: {ltr(request['issued'])} · الصلاحية: {ltr(request['expires'])}"))
        responses = rfq.invited_responses(self.session.con,self.session.user,request['revision_id'])
        received = sum(row[2] is not None for row in responses)
        active = sum(row[2] is not None and row[3]=='offered' for row in responses)
        self.preview_layout.addWidget(muted(f"الموردون المدعوون: {len(responses)} · العروض المستلمة: {received} · القائمة: {active}"))
        for _sid,name,quote_id,state in responses:
            label = muted(name + ' — ' + ('لم يقدم عرضًا بعد' if quote_id is None else
                                         'سحب عرضه' if state=='withdrawn' else 'قدم عرضًا'))
            if quote_id is None:
                label.setObjectName('cardTitle')
            self.preview_layout.addWidget(label)
        award = next((a for a in rfq_awards.get_awards(self.session.con,self.session.user,row_id) if a['effective']),None)
        if award:
            label = muted(f"اعتماد ساري رقم {award['award_no']} — {METHODS[award['method']]} · المستحق {fmt(award['payable'])}")
            label.setObjectName('cardTitle')
            self.preview_layout.addWidget(label)
        for ln in request['lines']:
            self.preview_layout.addWidget(muted(f"{ln['item_snapshot']['name']} · الكمية {ln['qty']}"))
        quotes = rfq.list_quotes(self.session.con, self.session.user, request['revision_id'])
        self.quote_choice = QComboBox()
        self.quote_choice.addItem('عرض جديد لمورد مدعو', None)
        for q in quotes:
            self.quote_choice.addItem(f"{q[2]} · إصدار {q[3]} · " + ('مسحوب' if q[7]=='withdrawn' else q[4]), q[0])
        self.preview_layout.addWidget(field('عروض الموردين', self.quote_choice))
        open_quotes = self.session.can('purchases.rfq.quotes') and request['state']=='open'
        self.record_feature_actions([
            ('purchase.rfq.edit', 'مساحة الطلب', lambda: self.open_dialog(row_id), 'fa6-eye', self.session.can('purchases.rfq.view')),
            ('purchase.rfq.quote', 'تسجيل / تعديل عرض',
             lambda: self.open_quote(row_id, self.quote_choice.currentData()), 'fa6-truck', open_quotes),
            ('purchase.rfq.compare', 'مقارنة واعتماد', lambda: self.open_compare(row_id),
             'fa6-magnifying-glass', self.session.can('purchases.rfq.view') and request['state']=='open'),
            ('purchase.rfq.receive', 'استلام وتحويل لفاتورة', lambda: self.open_receive(award['id']),
             'fa6-boxes-stacked', bool(award) and self.session.can('purchases.post')),
            ('purchase.rfq.history', 'سجل إصدارات العروض', lambda: self.open_history(row_id), 'fa6-clock', True),
            ('purchase.rfq.documents', 'مستندات المورد', lambda: self.open_documents(row_id, request),
             'fa6-calendar', self.session.can('purchases.rfq.view')),
            ('purchase.rfq.withdraw', 'سحب العرض المحدد',
             lambda: self.change_state(row_id, request, self.quote_choice.currentData()), 'fa6-lock',
             self.session.can('purchases.rfq.quotes') and bool(quotes)),
            ('purchase.rfq.cancel', 'إلغاء الطلب', lambda: self.change_state(row_id, request), 'fa6-lock',
             self.session.can('purchases.rfq.cancel') and request['state']=='open')])
        for button in self.preview_footer.findChildren(QPushButton):
            space_button_icon(button)
        for revision in rfq.request_history(self.session.con, self.session.user, row_id):
            self.preview_layout.addWidget(muted(f"إصدار {revision[1]} · {revision[4]} · {revision[5]}"))

    def open_compare(self, request_id):
        dialog = CompareDialog(self.session, request_id, self)
        if dialog.exec() and dialog.saved:
            self.reload(keep_id=request_id)

    def open_documents(self, request_id, request):
        dialog = SupplierDocumentsDialog(self.can_whatsapp(request_id, request), self)
        dialog.exec()
        {'pdf': self.export_pdf, 'template': lambda rid: self.export_template(rid, request['number']), 'whatsapp': self.open_whatsapp}.get(dialog.choice, lambda _id: None)(request_id)

    def can_whatsapp(self, request_id, request):
        if request['state'] != 'open' or not self.session.can('purchases.rfq.view'):
            return False
        try:
            rfq_recipients(self.session.con, self.session.user, request_id)
        except WhatsAppError:
            return False
        return True

    def open_whatsapp(self, request_id):
        try:
            dialog = RfqWhatsAppPreview(self.session, request_id, self)
        except WhatsAppError as error:
            notify(self, "واتساب", str(error), "error")
            return
        dialog.exec()

    def export_template(self, request_id, number):
        path, _ = QFileDialog.getSaveFileName(self, "حفظ قالب عرض السعر", f"قالب عرض سعر {number}.xlsx",
                                              "Excel (*.xlsx)")
        if not path:
            return
        try:
            rfq_excel.export_template(self.session.con, self.session.user, request_id, path)
        except (RfqError, OSError) as error:
            notify(self, "تعذر حفظ القالب", str(error), "error")
            return
        notify(self, "تم حفظ القالب", path, "success")

    def export_pdf(self, request_id):
        try:
            table = rfq_documents.request_table(self.session.con, self.session.user, request_id)
        except ValueError as error:
            notify(self, "تعذر تجهيز الطلب", str(error), "error")
            return
        path, _ = QFileDialog.getSaveFileName(self, "حفظ طلب عرض الأسعار", f"{table.title}.pdf", "PDF (*.pdf)")
        if not path:
            return
        try:
            report_export.export_pdf(table, path, shop=shop.load(self.session.con),
                                     operator=self.session.user.display_name)
        except OSError as error:
            notify(self, "تعذر حفظ الملف", str(error), "error")
            return
        notify(self, "تم حفظ ملف PDF", path)

    def open_receive(self, award_id):
        dialog = ReceiveDialog(self.session, award_id, self)
        if dialog.exec() and dialog.saved:
            self.reload(keep_id=self.current_id)

    def open_quote(self, request_id, quote_id):
        dialog = QuoteDialog(self.session, request_id, quote_id, self)
        if dialog.exec() and dialog.saved:
            self.reload(keep_id=request_id)

    def open_history(self, request_id):
        from morv.core.money import fmt
        from morv.ui.document_table import HistoryDialog, HistoryRecord
        records = []
        for row in rfq.quote_history(self.session.con, self.session.user, request_id):
            details = [row[7], row[8].notes]
            details += [f"{name} · {ln.available_qty} · " +
                        (fmt(ln.unit_price) if ln.unit_price is not None else 'غير مقدم') +
                        f" · DOT {ln.dot or 'غير محدد'}" for name, ln in row[9]]
            records.append(HistoryRecord(row[0], [row[1],str(row[2]),str(row[3]),row[4],row[6]],
                                         False, '\n'.join(details)))
        dialog = HistoryDialog('آخر 300 إصدار عرض — للقراءة', self,
            headings=['المورد','إصدار الطلب','إصدار العرض','التاريخ','الحالة'], reverse_text='غير قابل للعكس')
        dialog.set_records(records)
        dialog.exec()

    def change_state(self, request_id, request, quote_id=False):
        if quote_id is None:
            return
        dialog = Modal('سحب العرض' if quote_id else 'إلغاء طلب العرض', self)
        reason = QLineEdit()
        dialog.body.addWidget(field('السبب — إلزامي', reason))
        key = uuid.uuid4().hex

        def save():
            try:
                if quote_id:
                    rfq.withdraw_quote(self.session.con, self.session.user, quote_id=quote_id,
                                       request_key=key, reason=reason.text())
                else:
                    rfq.cancel_request(self.session.con, self.session.user, request_id=request_id,
                        expected_revision=request['revision_id'], request_key=key, reason=reason.text())
            except ValueError as error:
                dialog.notice.show_message(str(error))
                return
            dialog.accept()

        dialog.add_footer('تأكيد', save, danger=True)
        if dialog.exec():
            self.reload(keep_id=request_id)
