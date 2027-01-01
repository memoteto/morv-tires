"""Purchase-owned RFQ workbench using the central list and record action paths."""
import uuid
from datetime import date

from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtWidgets import QComboBox, QFileDialog, QLineEdit, QStackedWidget, QWidget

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
from morv.ui import printing, report_export
from morv.ui.rfq_compare_dialog import METHOD_LABELS as METHODS, CompareDialog
from morv.ui.rfq_dialogs import QuoteDialog
from morv.ui.rfq_fields import PRICE_MODES
from morv.ui.rfq_documents_dialog import SupplierDocumentsDialog
from morv.ui.rfq_price_dialog import PRICE_HISTORY_TITLE, PriceHistoryPanel
from morv.ui.rfq_receive_dialog import ReceiveDialog
from morv.ui.rfq_workspace import RfqWorkspace
from morv.ui.whatsapp_documents import RfqWhatsAppPreview
from morv.ui.widgets import field, muted, space_button_icon, suggest_completer
from morv.ui.workers import run_async


# Badge shown beside each suggestion, and the narrowing each kind applies to the offers list.
SUGGESTION_KINDS = {'supplier': 'مورد', 'item': 'صنف', 'code': 'كود', 'size': 'مقاس', 'ah': 'أمبير',
                    'offer': 'رقم عرض', 'reference': 'مرجع المورد'}


ITEM_KINDS = ('item', 'code')


def suggestion_target(kind, key, label) -> dict:
    return {'supplier': {'supplier_id': key}, 'item': {'item_id': key}, 'code': {'item_id': key, 'code': label},
            'size': {'size': label}, 'ah': {'ah': label}, 'reference': {'reference': label},
            'offer': {'offer_id': key}}[kind]


class RfqPage(ListPage):
    cache_column_widths = True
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
        if requests:
            self.cache_column_widths = False
        self.advisory = not requests
        self._history_open = False
        self.price_panel = None
        self.selected_quotes = {}
        self._target = {}
        if not requests:
            self.columns,self.filters = self.offer_columns,self.offer_filters
            self.add_label = 'عرض سعر جديد'
            self.search_placeholder = 'المورد أو رقم العرض أو الصنف أو الكود'
        super().__init__(session)
        self._prepare_price_stack()
        if not requests:
            suggest_completer(self.search, self._suggestions, self._pick_suggestion)
            self.search.textChanged.connect(self._text_changed)
        self.model.checked_ids = None if requests else set()
        self.model.checkedChanged.connect(self.check_offer)
        if self.add_btn is not None:
            space_button_icon(self.add_btn)

    def _prepare_price_stack(self):
        root = self.layout()
        body = root.takeAt(root.count() - 1).layout()
        body.setParent(None)
        self.offers_panel = QWidget(self)
        self.offers_panel.setLayout(body)
        self.price_stack = QStackedWidget(self)
        self.price_stack.addWidget(self.offers_panel)
        root.addWidget(self.price_stack, 1)

    def toggle_prices(self):
        if not self.session.can('purchases.rfq.view'):
            self.price_button.setChecked(self._history_open)
            return
        self._history_open = not self._history_open
        if self._history_open:
            self.hide_preview()
            if self.price_panel is None:
                self.price_panel = PriceHistoryPanel(self.session, self.price_stack)
                self.price_stack.addWidget(self.price_panel)
            else:
                self.price_panel.load(0)
            self.price_stack.setCurrentWidget(self.price_panel)
        else:
            self.price_stack.setCurrentWidget(self.offers_panel)
        self.price_button.setChecked(self._history_open)
        self.price_button.setText('العروض المحفوظة' if self._history_open else PRICE_HISTORY_TITLE)
        self.add_btn.setVisible(not self._history_open)
        self.count_label.setText(self.total())
        self.sync_selection()

    def refresh(self):
        if self._history_open:
            self.price_panel.load(0)
        else:
            super().refresh()

    def extra_actions(self):
        if not self.session.can('purchases.rfq.view'):
            return []
        self.price_button = self.header_feature_action('purchase.rfq.prices', PRICE_HISTORY_TITLE,
                                                      self.toggle_prices, 'fa6-clock-rotate-left')
        self.price_button.setCheckable(True)
        self.price_button.setObjectName('choice')
        self.clear_hidden_button = self.header_feature_action('purchase.offers.clear','إلغاء تحديد المخفية',
                                                              self.clear_hidden,'fa6-trash-can')
        self.compare_button = self.header_feature_action('purchase.offers.compare','مقارنة المحدد (0)',
            self.compare_selected,'fa6-eye')
        self.sync_selection()
        for b in (self.price_button, self.clear_hidden_button, self.compare_button):space_button_icon(b)
        return [self.price_button, self.clear_hidden_button, self.compare_button]

    def sync_selection(self):
        if hasattr(self,'compare_button'):
            count = len(self.selected_quotes)
            direct = count==1
            self.compare_button.setText('حساب العرض (1)' if direct else f'مقارنة العروض ({count})')
            self.compare_button.setVisible(not self.requests_mode and not self._history_open)
            self.compare_button.setEnabled(not self.requests_mode and not self._history_open and count>0 and
                self.session.can('purchases.rfq.view'))
            self.compare_button.setToolTip('حدد عرضًا للحساب أو عدة عروض للمقارنة؛ دون اعتماد أو حجز')
            space_button_icon(self.compare_button)
            hidden = self.hidden_selected()
            self.clear_hidden_button.setVisible(not self.requests_mode and not self._history_open and bool(hidden))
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
        if self.requests_mode or self._history_open or not self.selected_quotes:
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
        return self.session.can('purchases.rfq.manage' if self.requests_mode else 'purchases.rfq.quotes')

    def fetch(self, con, query, filter_key, offset):
        if self.requests_mode:
            return rfq.list_requests(con, self.session.user, query=query, state=filter_key, limit=PAGE, offset=offset)
        # A chosen suggestion is the filter; the box only shows its label.
        return supplier_offers.list_offers(con, self.session.user, query='' if self._target else query,
                                           state=filter_key, limit=PAGE, offset=offset, words=True, **self._target)

    def _suggestions(self, text, offset, limit, deliver):
        state = self.filter_key      # suggestions follow the state filter the user chose

        def read(con):
            return supplier_offers.suggest_values(con, self.session.user, text, state=state, limit=limit, offset=offset)

        def done(found, error):
            deliver([] if error or not found else
                    [(SUGGESTION_KINDS[s.kind], (s.kind, s.key), s.label,
                      ' · '.join(part for part in (s.detail, f"{s.offers} عرضًا") if part)) for s in found])

        run_async(read, done, self, getattr(self.session, 'con', None))

    def _pick_suggestion(self, payload, label, _badge):
        kind, key = payload
        self._target = suggestion_target(kind, key, label)
        self._debounce.stop()
        with QSignalBlocker(self.search):      # the label is shown, not searched again
            self.search.setText(label)
        self.reload(keep_id=key if kind == 'offer' else None)
        if kind in ITEM_KINDS:      # an exact item opens the existing comparison for that item alone
            QTimer.singleShot(0, lambda: self.compare_item(key, label))

    def compare_item(self, item_id, name):
        if self.requests_mode or self._history_open or not self.isVisible():
            return
        try:
            found = supplier_offers.offers_for_item(self.session.con, self.session.user, item_id, state=self.filter_key)
        except (ValueError, DatabaseFailure) as error:
            info(self, 'تعذر جلب عروض الصنف', str(error), error=True)
            return
        if not found:
            info(self, 'لا توجد عروض لهذا الصنف', 'لا يوجد عرض يحتوي هذا الصنف ضمن حالة العروض المختارة.')
            return
        from morv.ui.rfq_decision import DecisionDialog
        dialog = DecisionDialog(self.session, found, self, advisory=True, item=dict(id=item_id, name=name))
        dialog.exec()

    def _text_changed(self, _text):
        self._target = {}      # typing or clearing replaces a chosen suggestion

    def load_more(self):
        super().load_more()
        self.on_loaded(self.model.rows)
        self.count_label.setText(self.total())
        self.sync_selection()

    def total(self):
        if self._history_open:
            return PRICE_HISTORY_TITLE
        if self.requests_mode:
            return f"{len(self.model.rows)} طلبًا"
        hidden = len(self.hidden_selected())
        return (f"{len(self.model.rows)} عرضًا · المحدد {len(self.selected_quotes)}"
                + (f" ({hidden} مخفية)" if hidden else ''))

    def open_dialog(self, row_id):
        if not self.requests_mode:
            quote = supplier_offers.get_offer(self.session.con,self.session.user,row_id) if row_id else None
            if quote and quote['request_id'] is not None:
                self.show_preview_id(row_id)
                return
            from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
            dialog = SupplierQuoteDialog(self.session, quote, self)
            if dialog.exec() and dialog.saved:
                if dialog.saved.offer_id in self.selected_quotes:
                    self.drop_selected({dialog.saved.offer_id})
                    notify(self,'تغير العرض','أعيد إصدار العرض؛ حدده مجددًا للمقارنة.','info')
                self.reload(keep_id=dialog.saved.offer_id)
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
             self.session.can('purchases.rfq.cancel') and request['state']=='open')],
            compact=True, spaced_icons=True)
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
            rows.append((detail['item']['name'],(str(line.available_qty) if line.quantity_known else 'غير محددة'),price,ltr(line.dot or '—')))
        self.summary_records(['الصنف','الكمية','السعر','DOT'],rows)
        from morv.ui.rfq_decision_options import commercial_term_details
        self.summary_details(commercial_term_details(quote['terms']))
        editable=self.session.can('purchases.rfq.quotes') and quote['request_id'] is None
        history = [('purchase.offers.history','الإصدارات السابقة',lambda:self.offer_history(offer_id),
                    True,'fa6-clock-rotate-left')]
        internal = state != 'ساري'
        if progress['approved']:
            history.append(('purchase.offers.awards','الاعتمادات السابقة',lambda:self.offer_awards(offer_id),
                            True,'fa6-check'))
        self.record_feature_actions([
            ('purchase.offers.documents','نسخة داخلية' if internal else 'مشاركة العرض',
             lambda:self.offer_documents(offer_id,quote['id'],internal=internal),
             'fa6-eye' if internal else 'fa6-share-nodes',True),
            ('purchase.offers.edit','تعديل العرض',lambda:self.open_dialog(offer_id),'fa6-eye',editable),
            ('purchase.offers.withdraw','إلغاء العرض',lambda:self.withdraw_offer(offer_id,quote['id']),
             'fa6-lock',editable and quote['state']=='offered')],
            more=('المزيد','fa6-chevron-left',history), compact=True, spaced_icons=True)

    def offer_history(self, offer_id):
        from morv.ui.document_table import HistoryDialog,HistoryRecord
        records=[]
        for row in supplier_offers.history(self.session.con,self.session.user,offer_id):
            details=[f"{name} · {ln.available_qty if ln.quantity_known else 'غير محددة'} · DOT {ln.dot or '—'} · " +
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

    def offer_documents(self, offer_id, revision_id, *, internal=False):
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
        try:
            SavedDocumentsDialog(self.session, self, offer_id=offer_id,
                                 revision_id=revision_id, internal=internal).exec()
        except (ValueError, DatabaseFailure, OSError, printing.PrintError) as error:
            info(self,'المستند',str(error),error=True)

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
            details += [f"{name} · {ln.available_qty if ln.quantity_known else 'غير محددة'} · " +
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
