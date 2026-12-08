"""Contextual need requirements, lot quantities and explicit source-to-need matching."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox

from morv.core.rfq import integer
from morv.core.rfq_compare import line_issues, offer_issues
from morv.ui.document_table import DocumentTableDialog, HistoryDialog
from morv.ui.modal import Modal
from morv.ui.rfq_compare_dialog import CompareModel, QuantityEditor, Row
from morv.ui.table_model import TupleModel
from morv.ui.widgets import field, icon_button, ltr_edit, muted


def edit_need(window, row):
    entry = window.entries[row]
    dialog = Modal('اشتراطات الاحتياج',window)
    dialog.release_on_close = True
    editor = ltr_edit('فارغ = دون اشتراط سنة تصنيع')
    editor.setText(str(entry['year']) if entry['year'] else '')
    dialog.body.addWidget(muted(entry['item']['name']))
    dialog.body.addWidget(field('أقدم سنة تصنيع مقبولة — DOT',editor))
    from morv.ui.widgets import document_detail
    notes = document_detail()
    notes.setReadOnly(False)
    notes.setPlainText(entry.get('notes',''))
    dialog.body.addWidget(field('اشتراطات نصية — تتطلب مراجعة يدوية',notes))
    result = {}

    def apply():
        try:
            result['year'] = integer(int(editor.text()),'سنة التصنيع',2000,2099) if editor.text().strip() else None
            result['notes'] = notes.toPlainText()
        except ValueError as error:
            dialog.notice.show_message(str(error))
            return
        dialog.accept()

    def remove():
        result['remove'] = True
        dialog.accept()

    dialog.add_footer('تطبيق',apply)
    button = icon_button('إزالة الصنف من الاحتياج','fa6-trash-can')
    button.clicked.connect(remove)
    dialog.add_footer_widget(button)
    if dialog.exec():
        window.change_need(row,year=result.get('year'),set_year=True,notes=result.get('notes'),remove=result.get('remove',False))


class ChoiceQuantityEditor(QuantityEditor):
    def __init__(self, parent):
        super().__init__(parent,consume_return=True)


def choose_lots(window, index):
    need = window.matrix.need(index.row())
    if need is None:
        window.notice.show_message('حدد الكمية المطلوبة أولًا')
        return
    oi = index.column()-3
    offer = window.data.offers[oi]
    lines = window.matrix.lines(index)
    dialog = DocumentTableDialog('دفعات العرض وكميات الشراء',window)
    dialog.release_on_close = True
    dialog.body.addWidget(muted(f'{offer.name} · المطلوب {need.qty} · لا يغير الاختيار سعر العرض أو كمياته'))
    rows = []
    for li,line in lines:
        issues = [*offer_issues(offer,window.data.today),*line_issues(need,line,offer.terms)]
        rows.append(Row(oi,li,offer.name,window.entries[index.row()]['item']['name'],line.available_qty,
            line.unit_price,f'DOT {line.dot or "غير محدد"} · '+ ' · '.join(i.reason for i in issues),
            any(i.hard for i in issues)))
    model = CompareModel(rows)
    model.quantities = [window.picks.get(offer.line_ids[li],0) for li,_ in lines]
    view = dialog.add_document_table(model,ChoiceQuantityEditor,stretch_column=CompareModel.ITEM)
    from morv.core.money import fmt
    from morv.ui.widgets import document_detail
    details = document_detail()
    dialog.body.addWidget(details)

    def selected(current, previous=None):
        row = current.row()
        if not 0 <= row < len(lines):
            details.clear()
            return
        _,line = lines[row]
        source = window.data.sources[offer.line_ids[lines[row][0]]]
        technical = [] if window.advisory else [
            f'هوية الدفعة: {source["lot"]} · مجموعة الإتاحة: {source["group"]} · مفتاح المورد: {line.lot_key}']
        details.setPlainText('\n'.join(technical + [
            f'المطابقة: {dict(match="مطابق",different="مختلف",unknown="غير مؤكد")[line.conformity]}',
            f'الخصم: {fmt(line.discount.value)} {"%" if line.discount.kind=="percent" else "ج.م"}',
            'معدل الضريبة: '+('غير محدد' if line.tax_rate_bp is None else fmt(line.tax_rate_bp)+'%'),
            'خصم الضريبة: '+{None:'غير محدد',True:'قابلة للخصم',False:'غير قابلة للخصم'}[source['line'].deductible],
            'نصيب الشحن اليدوي: '+('وفق شروط العرض' if line.freight_share is None else fmt(line.freight_share)+' ج.م'),
            'شرائح السعر: '+('لكل الوحدات' if line.tier_mode=='all_units' else 'تدريجية')+' · '+
                '، '.join(f'من {tier.minimum}: {fmt(tier.unit_price)} ج.م' for tier in line.tiers),
            'الملاحظات: '+(line.notes or 'لا توجد')]))

    view.selectionModel().currentRowChanged.connect(selected)
    if rows:
        view.setCurrentIndex(model.index(0,0))

    if not rows:
        dialog.body.addWidget(muted('لا توجد دفعات مربوطة؛ استخدم ربط الأصناف والبدائل عند الحاجة.'))
    result = {}

    def apply():
        dialog.editor.finish()
        result['picks'] = {offer.line_ids[p.line_index]:p.qty for p in model.picks()}
        dialog.accept()

    dialog.add_footer('تطبيق',apply)
    if dialog.exec():
        current = {offer.line_ids[li]:window.picks[offer.line_ids[li]] for li,_ in lines
                   if window.picks.get(offer.line_ids[li])}
        if current==result['picks']:
            return
        for li,_ in lines:
            window.picks.pop(offer.line_ids[li],None)
        window.picks.update(result['picks'])
        window.invalidate('manual')


class MatchModel(TupleModel):
    def __init__(self, window):
        self.w = window
        self.pending = dict(window.matches)
        self.labels = {i:f'{i} · {e["item"]["name"]} · مطلوب {e["qty"]} · DOT {e["year"] or "دون شرط"}'
                       for i,e in enumerate((r for r in window.entries if r['qty']),1)}
        linked = dict(window.data.matches)
        super().__init__([('العرض',lambda r:r[1]),('الصنف المعروض',lambda r:r[2]),
            ('DOT',lambda r:r[3]),('الاحتياج المطابق',lambda r:self.labels.get(self.pending.get(r[0]),
                'تلقائي بالصنف' if not window.advisory or r[0] in linked else 'غير مرتبط'))])
        names = {o.quote_id:o.name for o in window.data.offers}
        candidates = window.alternative_source_ids() if window.advisory else window.data.sources
        self.reset_rows([(lid,names[s['revision_id']],s['item']['name'],s['line'].dot or 'غير محدد')
                         for lid,s in window.data.sources.items() if lid in candidates])

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemFlag.ItemIsEditable if index.isValid() and index.column()==3 else flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and index.column()==3 and role==Qt.ItemDataRole.EditRole:
            return self.pending.get(self.rows[index.row()][0])
        return super().data(index,role)

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role!=Qt.ItemDataRole.EditRole or index.column()!=3 or value not in (None,*self.labels):
            return False
        lid = self.rows[index.row()][0]
        if value is None:
            self.pending.pop(lid,None)
        else:
            self.pending[lid] = value
        self.dataChanged.emit(index,index,[])
        return True


class MatchEditor(QuantityEditor):
    def __init__(self, parent):
        super().__init__(parent,consume_return=True)

    def createEditor(self, parent, option, index):
        self.active_editor = QComboBox(parent)
        self.active_editor.addItem('تلقائي بالصنف',None)
        for key,label in index.model().labels.items():
            self.active_editor.addItem(label,key)
        return self.active_editor

    def setEditorData(self, editor, index):
        editor.setCurrentIndex(editor.findData(index.data(Qt.ItemDataRole.EditRole)))

    def setModelData(self, editor, model, index):
        model.setData(index,editor.currentData())


def edit_matches(window):
    if not window.wanted():
        window.notice.show_message('أدخل الاحتياج الفعلي أولًا')
        return
    if window.advisory and not window.alternative_source_ids():
        return
    dialog = DocumentTableDialog('ربط البدائل' if window.advisory else 'ربط الأصناف والبدائل بالاحتياج',window)
    dialog.release_on_close = True
    dialog.body.addWidget(muted('اختر الصنف المطلوب لكل بديل.' if window.advisory else
        'كل دفعة تخص احتياجًا واحدًا فقط؛ البديل يتطلب عرضًا مؤكد المطابقة. تغيير الربط يصفر كميات الشراء لإعادة الاختيار؛ لا يغير العرض.'))
    model = MatchModel(window)
    dialog.add_document_table(model,MatchEditor,stretch_column=1)
    result = {}

    def apply():
        dialog.editor.finish()
        needs = window.wanted()
        for lid,target in model.pending.items():
            source = window.data.sources[lid]
            if source['item']['id']!=needs[target-1][0] and source['line'].conformity!='match':
                dialog.notice.show_message('البديل يحتاج تأكيد المطابقة في إصدار العرض أولًا')
                return
        result['matches'] = dict(model.pending)
        dialog.accept()

    dialog.add_footer('تطبيق',apply)
    if dialog.exec():
        if result['matches']==window.matches:
            return
        window.matches = result['matches']
        window.picks.clear()
        window.invalidate('suggestion' if window.advisory else 'manual')


def advisory_term_details(offer, metadata):
    return commercial_term_details(offer.terms, metadata)


def commercial_term_details(terms, metadata=None):
    from morv.core.money import fmt
    from morv.core.text import ltr
    from morv.ui.rfq_fields import BASES, CHOICES, PRICE_MODES

    def amount(value):
        return ltr(fmt(value)) + ' ج.م'

    def discount(value):
        return ltr(fmt(value.value) + '%') if value.kind == 'percent' else amount(value.value)

    def choice(key):
        return dict(CHOICES[key])[getattr(terms, key)]

    rows = []
    if metadata is not None:
        if metadata['reference']:
            rows.append(('رقم عرض المورد', ltr(metadata['reference'])))
        rows.extend([('تاريخ العرض', ltr(metadata['issued'])),
                     ('صالح حتى', ltr(metadata['expires']))])
    rows.append(('الضريبة', dict(PRICE_MODES)[terms.price_mode]))
    if terms.invoice_discount.value:
        rows.extend([('خصم العرض', discount(terms.invoice_discount)),
                     ('أساس الخصم', choice('discount_basis'))])
    if terms.freight_amount:
        rows.extend([('الشحن', amount(terms.freight_amount)),
                     ('توزيع الشحن', choice('freight_basis'))])
        if terms.price_mode in ('inclusive', 'exclusive'):
            rows.append(('ضريبة الشحن', choice('freight_taxable')))
    if terms.freight_scope == 'per_delivery':
        rows.append(('نطاق الشحن', choice('freight_scope')))
    if terms.free_freight_at is not None:
        rows.extend([('شحن مجاني من', amount(terms.free_freight_at)),
                     ('أساس حد الشحن', choice('freight_threshold_basis'))])
    if terms.minimum_order:
        rows.extend([('الحد الأدنى للطلب', amount(terms.minimum_order)),
                     ('أساس الحد الأدنى', choice('minimum_order_basis'))])
    if terms.payment_method.strip():
        rows.append(('طريقة الدفع', terms.payment_method))
    if terms.payment_days:
        rows.append(('مدة الأجل', f'{ltr(str(terms.payment_days))} يوم · {choice("payment_from")}'))
    if terms.lead_days is not None:
        rows.append(('مدة التوريد', f'{ltr(str(terms.lead_days))} يوم'))
    for caption, value in (('الضمان', terms.warranty), ('الملاحظات', terms.notes),
                           ('شروط تحتاج مراجعة', terms.unmodeled_conditions)):
        if value.strip():
            rows.append((caption, value))
    if terms.order_tiers:
        rows.append(('أساس شرائح الخصم', dict(BASES)[terms.tier_basis]))
        rows.extend(('شريحة خصم', f'من {ltr(str(tier.minimum_qty))} وحدة و{amount(tier.minimum_value)}: '
                    f'{discount(tier.discount)}') for tier in terms.order_tiers)
    return rows


def show_offer_terms(window, offer_index):
    from PySide6.QtWidgets import QComboBox
    from morv.core.money import fmt
    from morv.ui.adaptive_layout import AdaptiveFields
    from morv.ui.rfq_fields import BASES, PRICE_MODES, combo, term_fields
    from morv.ui.widgets import document_detail
    offer = window.data.offers[offer_index]
    metadata = window.data.metadata[offer.quote_id]
    if window.advisory:
        from morv.ui.summary_widgets import details
        dialog = Modal('شروط عرض المورد',window)
        dialog.release_on_close = True
        dialog.body.addWidget(muted(offer.name))
        dialog.body.addWidget(details(advisory_term_details(offer, metadata)))
        dialog.add_close_footer()
        dialog.exec()
        return
    dialog = Modal('شروط العرض المحفوظ — للقراءة',window,size='large')
    dialog.release_on_close = True
    dialog.body.addWidget(muted(f'{offer.name}\nمرجع المورد: {metadata["reference"] or "غير محدد"} · '
        f'تاريخ العرض: {metadata["issued"]} · الصلاحية: {metadata["expires"]}\n'
        f'دليل استقلال الإتاحة: {metadata["independence"] or "بديل تجاري لعروض المورد الأخرى"}'))
    _, entries = term_fields(offer.terms)
    mode = combo(PRICE_MODES)
    mode.setCurrentIndex(mode.findData(offer.terms.price_mode))
    entries.insert(0,('أساس الضريبة',mode))
    for _, editor in entries:
        if isinstance(editor,QComboBox):
            editor.setEnabled(False)
        else:
            editor.setReadOnly(True)
    dialog.body.addWidget(AdaptiveFields([field(caption,editor) for caption,editor in entries],max_columns=2))
    if offer.terms.order_tiers:
        tiers = document_detail()
        tiers.setPlainText('أساس الشرائح: '+dict(BASES).get(offer.terms.tier_basis,offer.terms.tier_basis)+'\n'+
            '\n'.join(f'من {tier.minimum_qty} وحدة وإجمالي {fmt(tier.minimum_value)} ج.م: '
            f'خصم {fmt(tier.discount.value)} {"%" if tier.discount.kind=="percent" else "ج.م"}'
            for tier in offer.terms.order_tiers))
        dialog.body.addWidget(tiers)
    dialog.add_close_footer()
    dialog.exec()


def show_feedback(window, text):
    from morv.ui.widgets import document_detail
    dialog = Modal('تنبيهات المقارنة' if window.advisory else 'تفاصيل التحقق والتنبيهات',
                   window,size='medium' if window.advisory else 'large')
    dialog.release_on_close = True
    if window.advisory:
        dialog.body.addWidget(muted(text))
    else:
        content = document_detail()
        content.setPlainText(text)
        dialog.body.addWidget(content)
    dialog.add_close_footer()
    dialog.exec()


class RequestNeedsDialog(HistoryDialog):
    def __init__(self, session, parent=None):
        super().__init__('استيراد احتياج مرجعي من طلب RFQ',parent,
            headings=['الطلب','التاريخ','الأصناف'],reverse_text='غير متاح')
        self.session, self.selected_request = session, None
        self.close_button.setText('استخدام الطلب المحدد')
        self.reverse_btn.hide()
        self._fill()

    def _fill(self):
        from morv.infra import rfq
        from morv.ui.document_table import HistoryRecord
        user, query = self.session.user, self.search.text()
        self.reload_records(lambda con:[HistoryRecord((r[0],r[2]),[r[1],r[4],str(r[7])],False,
            f'الطلب {r[1]} · إصدار {r[3]} · الصلاحية {r[5]}') for r in
            rfq.list_requests(con,user,query=query,limit=500)],self.session.con,
            empty_text='لا توجد طلبات مفتوحة مطابقة.')

    def apply_search(self):
        self._debounce.stop()
        self._fill()

    def set_records(self, records, **kwargs):
        focused = self.search.hasFocus()
        super().set_records(records,**kwargs)
        self.search_field.show()
        self.reverse_btn.hide()
        if focused:
            self.search.setFocus()

    def reverse_selected(self):
        return

    def accept(self):
        record = self.selected_record()
        if record is None:
            self.notice.show_message('حدد الطلب المراد استخدامه أولًا')
            return
        self.selected_request = record.key
        super().accept()


def import_needs(window):
    from morv.infra import rfq
    from morv.ui.modal import ask
    from morv.ui.workers import run_async
    dialog = RequestNeedsDialog(window.session,window)
    if not dialog.exec():
        return
    request_id, revision_id = dialog.selected_request
    if window.wanted() and not ask(window,'استبدال الاحتياج',
        'سيستبدل الاحتياج الحالي بالطلب المختار وتصفّر كميات الشراء والربط للمراجعة. هل تتابع؟'):
        return
    window.serial += 1
    serial, user = window.serial, window.session.user
    window.ready_serial = -1
    window.approve_button.setEnabled(False)

    def loaded(request, error):
        if serial!=window.serial:
            return
        if error:
            window.set_feedback('تعذر استيراد الاحتياج: '+error)
            return
        window.matrix.beginResetModel()
        window.entries = [dict(item_id=line['item_id'],item=line['item_snapshot'],qty=line['qty'],
            year=line['minimum_year'],notes='\n'.join(t for t in (request['notes'],line['notes']) if t),
            source_line=line['id']) for line in request['lines']]
        window.matrix.endResetModel()
        window.picks.clear()
        window.matches.clear()
        window.invalidate('manual')

    run_async(lambda con:rfq.get_request(con,user,request_id,revision_id=revision_id),loaded,window,window.session.con)
