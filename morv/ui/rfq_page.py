"""Purchase-owned RFQ workbench using the central list and record action paths."""
import uuid
from datetime import date

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox, QFileDialog, QLineEdit, QPushButton

from morv.core.money import fmt
from morv.core.rfq import RfqError
from morv.core.text import ltr
from morv.core.whatsapp import WhatsAppError
from morv.infra import rfq, rfq_awards, rfq_documents, rfq_excel, rfq_purchase, shop, supplier_offers
from morv.infra.db.connection import DatabaseFailure
from morv.infra.whatsapp_documents import rfq_recipients
from morv.ui.listpage import ListPage, PAGE
from morv.ui.modal import Confirm, Modal, info
from morv.ui.notifications import notify
from morv.ui import report_export
from morv.ui.rfq_compare_dialog import METHOD_LABELS as METHODS, CompareDialog
from morv.ui.rfq_dialogs import QuoteDialog
from morv.ui.rfq_fields import PRICE_MODES
from morv.ui.rfq_documents_dialog import SupplierDocumentsDialog
from morv.ui.rfq_price_dialog import PriceHistoryDialog
from morv.ui.rfq_receive_dialog import ReceiveDialog
from morv.ui.rfq_workspace import RfqWorkspace
from morv.ui.whatsapp_documents import RfqWhatsAppPreview
from morv.ui.widgets import field, muted, space_button_icon


class RfqPage(ListPage):
    title = "عروض أسعار الموردين"
    view_object_name = "checkedList"
    add_label = "طلب عرض أسعار جديد"
    search_placeholder = "رقم الطلب أو الملاحظات"
    filters = [('open', 'الطلبات المفتوحة'), ('cancelled', 'الملغاة'), ('all', 'كل الطلبات')]
    columns = [('الطلب', lambda r:r[1]), ('التاريخ', lambda r:r[4]), ('الصلاحية', lambda r:r[5]),
               ('الأسطر', lambda r:str(r[7])), ('الموردون', lambda r:str(r[8]))]

    filters_as_dropdown = True
    offer_filters = [('offered','العروض السارية'),('expired','المنتهية'),('withdrawn','العروض الملغاة'),('all','كل العروض')]
    offer_columns = [('المورد',lambda r:r[1]),('رقم العرض',lambda r:str(r[0])),
                     ('التاريخ',lambda r:r[3]),('عدد الأصناف',lambda r:str(r[11])),
                     ('إجمالي العرض (ج.م)',lambda r:fmt(r[12]) if r[12] is not None else 'غير مكتمل'),
                     ('الحالة',lambda r:'ملغى' if r[5]=='withdrawn' else 'منتهي' if r[4]<date.today().isoformat() else 'ساري')]

    def __init__(self, session, *, requests=False):
        self.requests_mode = requests
        self.advisory = not requests
        self.request_columns = type(self).columns
        self.request_filters = type(self).filters
        self.selected_quotes = {}
        if not requests:
            self.columns,self.filters = self.offer_columns,self.offer_filters
            self.add_label = 'عرض سعر جديد'
            self.search_placeholder = 'المورد أو رقم العرض أو الصنف أو الكود'
        super().__init__(session)
        self.model.checked_ids = None if requests else set()
        self.model.checkedChanged.connect(self.check_offer)
        self.mode.currentIndexChanged.connect(self.change_mode)
        if self.add_btn is not None:
            space_button_icon(self.add_btn)

    def extra_header(self):
        self.mode = QComboBox()
        self.mode.addItem('العروض المحفوظة',False)
        self.mode.addItem('الطلبات السابقة' if self.advisory else 'طلبات عروض الأسعار — اختياري',True)
        self.mode.setCurrentIndex(1 if self.requests_mode else 0)
        if self.advisory:
            self.mode.setParent(self)
            self.mode.hide()
            return None
        return self.mode

    def change_mode(self):
        self.requests_mode = self.mode.currentData()
        self.hide_preview()
        self.columns = self.request_columns if self.requests_mode else self.offer_columns
        self.model.columns = self.columns
        self.model.checked_ids = None if self.requests_mode else set(self.selected_quotes)
        self.model.reset_rows([])
        self.filters = self.request_filters if self.requests_mode else self.offer_filters
        with QSignalBlocker(self.filter_combo),QSignalBlocker(self.search):
            self.filter_combo.clear()
            for key,label in self.filters:self.filter_combo.addItem(label,key)
            self.search.clear()
        self.filter_key = self.filters[0][0]
        self.sync_selection()
        self.search.setPlaceholderText('رقم الطلب أو الملاحظات' if self.requests_mode else 'المورد أو رقم العرض أو الصنف أو الكود')
        self.add_btn.setText('طلب عرض أسعار جديد' if self.requests_mode else 'عرض سعر جديد')
        self.add_btn.setVisible(not (self.advisory and self.requests_mode))
        self.add_btn.setEnabled(self.can_edit())
        if hasattr(self,'history_button'):
            self.history_button.setText('عروض الموردين' if self.requests_mode else 'الطلبات السابقة')
        self.reload()

    def extra_actions(self):
        if not self.session.can('purchases.rfq.view'):
            return []
        button = self.header_feature_action('purchase.rfq.prices', 'تاريخ الأسعار',
                                            lambda: PriceHistoryDialog(self.session, self).exec(), 'fa6-clock')
        self.clear_hidden_button = self.header_feature_action('purchase.offers.clear','إلغاء تحديد المخفية',
                                                              self.clear_hidden,'fa6-trash-can')
        self.compare_button = self.header_feature_action('purchase.offers.compare','مقارنة المحدد (0)',
            self.compare_selected,'fa6-eye')
        self.sync_selection()
        for b in (button,self.clear_hidden_button,self.compare_button):space_button_icon(b)
        if self.advisory:
            self.history_button = self.header_feature_action('purchase.offers.legacy', 'الطلبات السابقة',
                lambda:self.mode.setCurrentIndex(0 if self.requests_mode else 1), 'fa6-clock')
            space_button_icon(self.history_button)
            return [self.history_button,button,self.clear_hidden_button,self.compare_button]
        return [button,self.clear_hidden_button,self.compare_button]

    def sync_selection(self):
        if hasattr(self,'compare_button'):
            count = len(self.selected_quotes)
            direct = count==1
            self.compare_button.setText('حساب العرض (1)' if direct else f'مقارنة العروض ({count})')
            self.compare_button.setVisible(not self.requests_mode)
            self.compare_button.setEnabled(not self.requests_mode and count>0 and
                self.session.can('purchases.rfq.view'))
            self.compare_button.setToolTip('حدد عرضًا للحساب أو عدة عروض للمقارنة؛ دون اعتماد أو حجز')
            space_button_icon(self.compare_button)
            hidden = self.hidden_selected()
            self.clear_hidden_button.setVisible(not self.requests_mode and bool(hidden))
            self.clear_hidden_button.setToolTip(f'إلغاء تحديد {len(hidden)} عروض خارج النتائج الحالية فقط')

    def hidden_selected(self):
        if self.requests_mode or not hasattr(self,'model'):
            return set()
        return set(self.selected_quotes) - {r[0] for r in self.model.rows}

    def clear_hidden(self):
        for identity in self.hidden_selected():
            self.selected_quotes.pop(identity)
            self.model.checked_ids.discard(identity)
        self.count_label.setText(self.total())
        self.sync_selection()

    def compare_selected(self):
        if self.requests_mode or not self.selected_quotes:
            return
        try:
            current = supplier_offers.current_revisions(self.session.con,self.session.user,self.selected_quotes)
        except (ValueError,DatabaseFailure) as error:
            info(self,'تعذر التحقق من العروض',str(error),error=True)
            return
        stale = {identity for identity,revision in self.selected_quotes.items()
                 if current.get(identity) != revision}
        if stale:
            self.drop_selected(stale)
            self.reload()
            numbers = '، '.join(ltr(str(identity)) for identity in sorted(stale))
            info(self,'تغيرت عروض محددة',f'أزيلت العروض التي تغيرت أو اختفت: {numbers}. راجع التحديد ثم اضغط المقارنة مجددًا.',error=True)
            return
        hidden = self.hidden_selected()
        if hidden:
            confirm = Confirm('عروض محددة خارج النتائج',
                f'المقارنة تشمل {len(hidden)} عروض غير ظاهرة في القائمة الحالية. هل تريد المقارنة معها؟',
                self,yes_text='متابعة المقارنة')
            try:
                proceed = bool(confirm.exec())
            finally:
                confirm.deleteLater()
            if not proceed:
                return
        selection = tuple(self.selected_quotes.items())
        from morv.ui.rfq_decision import DecisionDialog
        dialog = DecisionDialog(self.session,selection,self,advisory=True)
        dialog.exec()
        if dict(dialog.selection) != dict(selection):
            self.clear_checked()
            self.reload()

    def after_approval(self, award_id):
        if not self.session.can('purchases.post'):
            notify(self,'تم اعتماد الشراء','يمكن متابعة الاستلام من اعتمادات العرض.','success')
            return
        confirm = Confirm('تم اعتماد الشراء','تم حفظ الاعتماد دون ترحيل فاتورة. هل وصلت البضاعة وتريد تسجيل الاستلام الآن؟',
                          self,yes_text='استلام الآن')
        try:
            receive = bool(confirm.exec())
        finally:
            confirm.deleteLater()
        if receive:
            self.receive_award(award_id)

    def receive_award(self, award_id, *, offer_id=None):
        try:
            dialog = ReceiveDialog(self.session,award_id,self,offer_id=offer_id)
            if dialog.exec() and dialog.saved:
                self.reload(keep_id=offer_id)
        except (ValueError,DatabaseFailure) as error:
            info(self,'تعذر فتح الاستلام',str(error),error=True)

    def drop_selected(self, identities):
        removed = set(identities) & self.selected_quotes.keys()
        if not removed:
            return
        for identity in removed:
            self.selected_quotes.pop(identity)
        if self.model.checked_ids is not None:
            self.model.checked_ids.difference_update(removed)
            self.model.reset_rows(self.model.rows)
        self.count_label.setText(self.total())
        self.sync_selection()

    def clear_checked(self):
        self.selected_quotes.clear()
        if self.model.checked_ids is not None:
            self.model.checked_ids.clear()
            self.model.reset_rows(self.model.rows)
        self.count_label.setText(self.total())
        self.sync_selection()

    def check_offer(self, row, checked):
        if checked:self.selected_quotes[row[0]] = row[6]
        else:self.selected_quotes.pop(row[0],None)
        self.count_label.setText(self.total())
        self.sync_selection()

    def on_loaded(self, rows):
        if self.requests_mode:return
        stale = [r[0] for r in rows if r[0] in self.selected_quotes and self.selected_quotes[r[0]] != r[6]]
        for identity in stale:
            self.selected_quotes.pop(identity)
            self.model.checked_ids.discard(identity)
        self.sync_selection()
        if stale:
            notify(self,'تغير العرض','أزيلت العروض التي تغير إصدارها من التحديد؛ راجعها وحددها مجددًا','info')

    def can_edit(self):
        if self.advisory and self.requests_mode:
            return False
        return self.session.can('purchases.rfq.manage' if self.requests_mode else 'purchases.rfq.quotes')

    def fetch(self, con, query, filter_key, offset):
        source = rfq.list_requests if self.requests_mode else supplier_offers.list_offers
        return source(con, self.session.user, query=query, state=filter_key, limit=PAGE, offset=offset)

    def load_more(self):
        super().load_more()
        self.on_loaded(self.model.rows)
        self.count_label.setText(self.total())
        self.sync_selection()

    def total(self):
        if self.requests_mode:
            return f"{len(self.model.rows)} طلبًا"
        hidden = len(self.hidden_selected())
        return (f"{len(self.model.rows)} عرضًا · المحدد {len(self.selected_quotes)}"
                + (f" ({hidden} مخفية)" if hidden else ''))

    def open_dialog(self, row_id):
        if not self.requests_mode:
            quote = supplier_offers.get_offer(self.session.con,self.session.user,row_id) if row_id else None
            if quote and quote['request_id'] is not None and self.advisory:
                self.show_preview_id(row_id)
                return
            if self.advisory:
                from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
                dialog = SupplierQuoteDialog(self.session, quote, self)
            else:
                dialog = QuoteDialog(self.session,quote['request_id'] if quote else None,quote['id'] if quote else None,self)
            if dialog.exec() and dialog.saved:
                if dialog.saved.offer_id in self.selected_quotes:
                    self.drop_selected({dialog.saved.offer_id})
                    notify(self,'تغير العرض','أعيد إصدار العرض؛ حدده مجددًا للمقارنة.','info')
                self.reload(keep_id=dialog.saved.offer_id)
            return
        if self.advisory:
            if row_id is not None:
                self.show_preview_id(row_id)
            return
        dialog = RfqWorkspace(self.session, row_id, self,
                              editable=self.session.can('purchases.rfq.manage') or self.session.can('purchases.rfq.quotes'))
        dialog.exec()
        if dialog.saved:
            self.reload(keep_id=dialog.saved.request_id)

    def build_preview(self, row_id):
        if not self.requests_mode:
            self.offer_preview(row_id)
            return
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
        if self.advisory:
            self.record_feature_actions([
                ('purchase.rfq.history', 'الإصدارات السابقة', lambda: self.open_history(row_id), 'fa6-clock', True),
                ('purchase.rfq.receive', 'استكمال اعتماد سابق', lambda: self.open_receive(award['id']),
                 'fa6-boxes-stacked', bool(award) and self.session.can('purchases.post'))])
            return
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

    def offer_preview(self, offer_id):
        quote = supplier_offers.get_offer(self.session.con,self.session.user,offer_id)
        state = ('ملغى' if quote['state']=='withdrawn' else
                 'منتهي' if quote['expires']<date.today().isoformat() else 'ساري')
        self.heading(f"{quote['supplier_name']} — عرض {offer_id}",state)
        self.summary_details([(caption,ltr(value)) for caption,value in (
            ('مرجع المورد',quote['reference']),('التاريخ',quote['issued']),
            ('الصلاحية',quote['expires'])) if value])
        self.summary_details([('أساس الضريبة',dict(PRICE_MODES)[quote['terms'].price_mode])])
        total = supplier_offers.offer_total(quote['lines'], quote['terms'])
        count = len({line.offered_item_id for line in quote['lines']})
        amount = ltr(fmt(total))+' ج.م' if total is not None else 'غير مكتمل'
        self.summary_details([('إجمالي العرض',amount),('عدد الأصناف',str(count))])
        progress = supplier_offers.commitment_totals(self.session.con,self.session.user,offer_id)
        if progress['approved']:
            self.summary_section('اعتمادات سابقة')
            self.summary_details([('المعتمد',str(progress['approved'])),('المستلم',str(progress['received'])),
                ('الملغى',str(progress['cancelled'])),('متبقي الاستلام',str(progress['remaining']))])
        self.summary_section('الأصناف')
        rows = []
        for line,detail in zip(quote['lines'],quote['line_details'],strict=True):
            price = 'غير مقدم' if line.unit_price is None else ltr(fmt(line.unit_price))
            rows.append((detail['item']['name'],str(line.available_qty),price,ltr(line.dot or '—')))
        self.summary_records(['الصنف','الكمية','السعر','DOT'],rows)
        terms=quote['terms']
        details = []
        if terms.freight_amount:
            details.append(('الشحن',fmt(terms.freight_amount)+' ج.م'))
        if terms.payment_days:
            details.append(('الأجل',str(terms.payment_days)+' يوم'))
        if terms.warranty:
            details.append(('الضمان',terms.warranty))
        if terms.notes:
            details.append(('الملاحظات',terms.notes))
        self.summary_details(details)
        editable=self.session.can('purchases.rfq.quotes') and quote['request_id'] is None
        history = [('purchase.offers.history','الإصدارات السابقة',lambda:self.offer_history(offer_id),True),
                   ('purchase.offers.documents','مستند العرض المحفوظ',lambda:self.offer_documents(offer_id,quote['id']),True)]
        if progress['approved']:
            history.append(('purchase.offers.awards','الاعتمادات السابقة',lambda:self.offer_awards(offer_id),True))
        self.record_feature_actions([
            ('purchase.offers.edit','تعديل العرض',lambda:self.open_dialog(offer_id),'fa6-eye',editable),
            ('purchase.offers.withdraw','إلغاء العرض',lambda:self.withdraw_offer(offer_id,quote['id']),
             'fa6-lock',editable and quote['state']=='offered')],
            more=('المزيد','fa6-chevron-left',history))

        for button in self.preview_footer.findChildren(QPushButton):
            space_button_icon(button)

    def offer_history(self, offer_id):
        from morv.ui.document_table import HistoryDialog,HistoryRecord
        records=[]
        for row in supplier_offers.history(self.session.con,self.session.user,offer_id):
            details=[f"{name} · {ln.available_qty} · DOT {ln.dot or '—'} · " +
                     (fmt(ln.unit_price) if ln.unit_price is not None else 'غير مقدم') +
                     f" · خصم {fmt(ln.discount.value)} {'%' if ln.discount.kind=='percent' else 'ج.م'} · " +
                     ('ضريبة غير محددة' if ln.tax_rate_bp is None else f'ضريبة {fmt(ln.tax_rate_bp)}%') +
                     (' · خصم الضريبة غير محدد' if ln.deductible is None else ' · الضريبة قابلة للخصم' if ln.deductible else ' · الضريبة غير قابلة للخصم')
                     for name,ln in row[6]]
            terms=row[5]
            details += [f"الشحن {fmt(terms.freight_amount)} ج.م · الخصم {fmt(terms.invoice_discount.value)} {'%' if terms.invoice_discount.kind=='percent' else 'ج.م'}",
                        f"أجل {terms.payment_days} يومًا · التوريد {terms.lead_days if terms.lead_days is not None else 'غير محدد'} · أساس الضريبة {dict(PRICE_MODES)[terms.price_mode]}",
                        terms.notes,terms.warranty,terms.unmodeled_conditions,row[4]]
            records.append(HistoryRecord(row[0],[str(row[1]),row[2],'ملغى' if row[3]=='withdrawn' else 'ساري'],False,'\n'.join(details)))
        dialog=HistoryDialog('آخر 300 إصدار لعرض المورد',self,headings=['الإصدار','التاريخ','الحالة'],reverse_text='غير قابل للعكس')
        dialog.set_records(records)
        dialog.exec()

    def withdraw_offer(self, offer_id, revision_id):
        self.change_state(offer_id,{},revision_id)

    def follow_offer(self, offer_id):
        if self.session.can('purchases.post'):
            try:
                awards = rfq_awards.get_awards(self.session.con,self.session.user,offer_id=offer_id)
                pending = [award['id'] for award in awards if any(b['offer_id']==offer_id for b in
                    rfq_purchase.receivable(self.session.con,self.session.user,award['id']))]
            except (ValueError,DatabaseFailure) as error:
                info(self,'تعذر تحميل الاستلام',str(error),error=True)
                return
            if len(pending)==1:
                self.receive_award(pending[0],offer_id=offer_id)
                return
        self.offer_awards(offer_id)

    def offer_awards(self, offer_id):
        from morv.ui.rfq_award_history import OfferAwardsDialog
        dialog = OfferAwardsDialog(self.session,offer_id,self)
        dialog.exec()
        if dialog.changed:
            self.reload(keep_id=offer_id)

    def offer_documents(self, offer_id, revision_id):
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
        SavedDocumentsDialog(self.session, self, offer_id=offer_id, revision_id=revision_id).exec()

    def offer_availability(self, offer_id, revision_id=None):
        from morv.ui.supplier_availability import AvailabilityDialog
        try:
            dialog=AvailabilityDialog(self.session,offer_id,self,revision_id=revision_id)
            if dialog.exec():self.reload(keep_id=offer_id)
        except ValueError as error:
            notify(self,'تعذر تحديث الكمية',str(error),'warning')

    def open_compare(self, request_id):
        if self.advisory:
            return
        dialog = CompareDialog(self.session, request_id, self)
        if dialog.exec() and dialog.saved:
            self.reload(keep_id=request_id)

    def open_documents(self, request_id, request):
        from morv.ui.email_documents import can_open, open_documents
        dialog = SupplierDocumentsDialog(self.can_whatsapp(request_id, request), self,
                                         email_ready=can_open(self.session, "supplier_rfq", request_id))
        dialog.exec()
        if dialog.choice == "email":
            open_documents(self, self.session, "supplier_rfq", request_id, revision=request["revision_id"])
            return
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
        if self.advisory:
            return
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
        independent = bool(quote_id) and not self.requests_mode
        dialog = Modal('إلغاء العرض' if independent else 'سحب العرض' if quote_id else 'إلغاء طلب العرض', self)
        dialog.release_on_close = True
        if independent:
            quote = supplier_offers.get_offer(self.session.con,self.session.user,request_id)
            total = supplier_offers.offer_total(quote['lines'],quote['terms'])
            amount = fmt(total)+' ج.م' if total is not None else 'غير مكتمل'
            dialog.body.addWidget(muted(f"عرض {request_id} · {quote['supplier_name']} · {amount}"))
            dialog.body.addWidget(muted('سيختفي العرض من العروض القائمة ويظل محفوظًا في العروض الملغاة. '
                                         'لن تتغير اعتمادات الشراء أو الفواتير السابقة.'))
        reason = QLineEdit()
        dialog.body.addWidget(field('السبب — إلزامي', reason))
        key = uuid.uuid4().hex

        def save():
            try:
                if quote_id:
                    if independent and len(reason.text().strip()) < 3:
                        raise RfqError('اكتب سبب إلغاء العرض من ثلاثة أحرف على الأقل')
                    rfq.withdraw_quote(self.session.con, self.session.user, quote_id=quote_id,
                                       request_key=key, reason=reason.text())
                else:
                    rfq.cancel_request(self.session.con, self.session.user, request_id=request_id,
                        expected_revision=request['revision_id'], request_key=key, reason=reason.text())
            except ValueError as error:
                dialog.notice.show_message(str(error))
                return
            dialog.accept()

        button = dialog.add_footer('إلغاء العرض' if independent else 'تأكيد', save,
                                   secondary_text='رجوع' if independent else 'إلغاء',danger=True)
        if independent:
            button.setEnabled(False)
            reason.textChanged.connect(lambda value:button.setEnabled(len(value.strip())>=3))
        if dialog.exec():
            if independent:
                self.drop_selected({request_id})
                if self.filter_key not in ('all','withdrawn'):
                    self.hide_preview()
                    self.reload()
                else:
                    self.reload(keep_id=request_id)
            else:
                self.reload(keep_id=request_id)
