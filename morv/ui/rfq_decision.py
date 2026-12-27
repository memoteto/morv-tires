"""Independent need entry and supplier decision matrix with centrally priced purchase plans."""

from dataclasses import replace

from PySide6.QtCore import QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QHBoxLayout, QLineEdit

from morv.core import item_kinds
from morv.core.money import fmt
from morv.core.rfq_compare import dot_notes
from morv.core.rfq_decide import decide
from morv.core.text import ltr
from morv.infra import rfq_comparison
from morv.infra.db.connection import DatabaseFailure
from morv.infra.rfq_pricing import price_basket
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.document_table import DocumentTableDialog
from morv.ui.frozen_table import FrozenDocumentTable
from morv.ui.item_search import ItemSearch
from morv.ui.rfq_decision_advisory import AdvisoryMixin
from morv.ui.rfq_decision_models import DecisionEditor, DecisionMatrix
from morv.ui.rfq_decision_needs import NeedsMixin
from morv.ui.rfq_decision_plan import PlanMixin
from morv.ui.rfq_decision_timing import TimingMixin
from morv.ui.rfq_references import RfqReferences
from morv.ui.summary_widgets import read_only_table
from morv.ui.table_model import TupleModel
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import field, icon_button, menu_button, muted, space_button_icon
from morv.ui.workers import run_async


class DecisionDialog(AdvisoryMixin, TimingMixin, NeedsMixin, PlanMixin, DocumentTableDialog):
    release_on_close = True

    def __init__(self, session, selection, parent=None, *, advisory=False, item=None, reference_date=None,
                 basket=None, stockout_days=None):
        selection = tuple(sorted(selection))
        self.advisory = advisory
        # One item of the offers, matched by identity; the matrix then holds that single row.
        self.focus_item = item['id'] if item else None
        self.reference_date = reference_date      # one date for the offers' validity and the comparison; None = today
        self.stockout_days = dict(stockout_days or {})    # item id -> days until it runs out; absent = not known
        self.timing_info, self.timing_warnings, self.timing_notes, self.timing_alert = [], [], [], False
        super().__init__('مقارنة صنف بين عروض الموردين' if item else 'مقارنة سلة الشراء' if basket else
                         'حساب عرض المورد' if advisory and len(selection)==1 else
                         'شراء من عرض مورد' if len(selection)==1 else 'مقارنة عروض الموردين',parent)
        self._init_state(session, selection)
        if item and item.get('qty'):              # the quantity a caller already needs; the user can still edit it
            self.entries = [dict(item_id=item['id'], item=dict(id=item['id'], name=item['name']), qty=item['qty'],
                                 year=None)]
        if basket:                                # every ticked line of a purchase list compared as one basket
            self.entries = [dict(item_id=b['id'], item=dict(id=b['id'], name=b['name']), qty=b['qty'], year=None)
                            for b in basket if b.get('qty')]
        self._build_actions(session, advisory)
        self._build_table(advisory)
        self._build_fields()
        self._build_plan_view()
        self._build_footer(advisory)
        self._wire(advisory)

    def _init_state(self, session, selection):
        self.single_offer = len(selection)==1
        self.session, self.selection, self.saved = session, selection, None
        self.data, self.entries, self.picks, self.matches = None, [], {}, {}
        self.raw_cells = {}
        self.dot_warnings = {}
        self.cells, self.eligible_cells, self.ranking = {}, {}, {}
        self.plan, self.method, self.operation = None, 'manual', 'manual'
        self.serial, self.ready_serial, self.running = 0, -1, False
        self._closed, self._key = False, None

    def _build_actions(self, session, advisory):
        self.status = None
        if not advisory:
            self.status = muted('جار تحميل العروض المحددة؛ لا يحجز فتح المقارنة أي كمية.')
            self.status.setWordWrap(True)
            self.body.addWidget(self.status)
        row = QHBoxLayout()
        self.search_button = icon_button('إضافة صنف','fa6-plus')
        self.search_button.setCheckable(True)
        self.best_button = icon_button('حساب المطلوب' if self.single_offer else 'أفضل مورد','fa6-check')
        self.best_button.setToolTip('أفضل خطة كاملة من مورد واحد بالتكلفة الاقتصادية')
        self.suggest_button = icon_button('أفضل توزيع','fa6-truck')
        self.suggest_button.setToolTip('اقتراح توزيع الشراء بين الموردين')
        for button in (self.best_button,self.suggest_button):
            button.setObjectName('choice')
            button.setCheckable(True)
        self.details_button = icon_button('خطة الشراء','fa6-eye')
        self.details_button.setToolTip('إظهار الأصناف والكميات المختارة وإجمالياتها المالية')
        self.financial_button = icon_button('تفاصيل مالية','fa6-eye')
        self.financial_button.setEnabled(False)
        self.financial_button.clicked.connect(self.show_financial_details)
        self.details_button.setCheckable(True)
        self.details_button.setObjectName('choice')
        options = [('ربط الأصناف والبدائل',self.edit_matches,True),
            ('اشتراطات الصنف المحدد',self.edit_selected_need,True),
            ('شروط العرض المحدد',self.show_offer_terms,True),
            ('التفاصيل المالية للخطة',self.show_financial_details,True),
            ('تعديل عرض المورد المحدد',self.edit_supplier_offer,session.can('purchases.rfq.quotes')),
            ('مراجعة كاختيار يدوي',lambda:self.invalidate('manual'),True),
            ('تصفير كميات الشراء',self.clear_picks,True),
            ('تفاصيل التنبيهات',self.show_feedback,True),
            ('الأصناف المشتركة بين العروض',lambda:self.prepare_items(common=True),True),
            ('كل الأصناف المعروضة',lambda:self.prepare_items(common=False),True),
            ('استيراد احتياج من طلب RFQ',self.import_needs,True)]
        if advisory:
            options = [options[i] for i in (2,4)]
            options.extend([('الأصناف المشتركة والمطلوبة',lambda:self.prepare_items(common=True),True),
                            ('كل الأصناف المعروضة',lambda:self.prepare_items(common=False),True),
                            ('إضافة صنف',lambda:self.search_button.setChecked(not self.search_button.isChecked()),True),
                            ('ربط البدائل',self.edit_matches,True),
                            ('اشتراطات الصنف المحدد',self.edit_selected_need,True),
                            ('تفاصيل التنبيهات',self.show_feedback,True)])
        self.options_button = menu_button('خيارات المقارنة' if advisory else 'خيارات',options,'fa6-users')
        if advisory:
            self.advisory_actions = {action.text():action for action in self.options_button.menu().actions()}
            self.advisory_alert = False
            self.options_button.menu().aboutToShow.connect(self.update_advisory_options)
        self.reload_button = icon_button('' if advisory else 'تحديث','fa6-arrows-rotate')
        self.reload_button.setToolTip('تحديث المقارنة')
        self.reload_button.setAccessibleName('تحديث المقارنة')
        for button in (self.search_button,self.best_button,self.suggest_button,self.details_button,
                       self.financial_button,self.options_button,self.reload_button):
            row.addWidget(button)
        row.addStretch(1)
        self.body.addLayout(row)
        if self.single_offer:
            self.suggest_button.hide()
        if advisory:
            self.search_button.hide()
            self.details_button.hide()
            self.best_button.hide()
            self.suggest_button.hide()
            self.financial_button.setText('أفضل الأسعار')
            self.financial_button.setToolTip('عرض الموردين والكميات والأسعار المختارة والشروط المالية')

    def _build_table(self, advisory):
        self.item_search = ItemSearch(self,lambda: item_kinds.STOCKED,on_pick=self.add_need)
        self.search_field = field('بحث الصنف لإضافته إلى الاحتياج',self.item_search)
        self.search_field.hide()
        self.body.addWidget(self.search_field)
        self.search_button.toggled.connect(self.show_search)
        self.matrix = DecisionMatrix(self)
        self.totals = DecisionMatrix(self,summary=True)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.matrix)
        self.proxy.setFilterRole(Qt.ItemDataRole.UserRole)
        fm = self.fontMetrics()
        if advisory:
            font = self.font()
            font.setWeight(QFont.Weight.DemiBold)
            from PySide6.QtGui import QFontMetrics
            fm = QFontMetrics(font)
        widths = (max(180,fm.horizontalAdvance('الصنف والمقاس')+20),
                  max(fm.horizontalAdvance('الكمية'),fm.horizontalAdvance('المطلوبة'))+36 if advisory
                  else fm.horizontalAdvance('المطلوب')+24,
                  max(fm.horizontalAdvance('آخر شراء'),fm.horizontalAdvance('المخزون'),
                      fm.horizontalAdvance('لا يوجد شراء سابق') if advisory else 0)+48)
        self.table = FrozenDocumentTable(self.proxy,self.totals,widths,self,
            summary_caption='تكلفة الكميات المطلوبة' if advisory else 'إجمالي المطلوب من كل مورد',
            hidden_prefix_columns=(1,) if advisory else (),
            fit_all_suppliers=advisory)
        self.editor = DecisionEditor(self.table.view,self)
        self.table.view.setItemDelegate(self.editor)
        self.need_editor = DecisionEditor(self.table.fixed,self)
        self.table.fixed.setItemDelegateForColumn(self.matrix.quantity_column,self.need_editor)
        triggers = (QAbstractItemView.EditTrigger.CurrentChanged | QAbstractItemView.EditTrigger.SelectedClicked |
                    QAbstractItemView.EditTrigger.EditKeyPressed | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.table.fixed.setEditTriggers(triggers)
        self.table.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers if advisory else triggers)
        self.body.addWidget(self.table,1)
        self.references = RfqReferences(self)
        self.matrix.references = self.references
        if advisory:
            self.table.view.clicked.connect(self.choose_cell)
            self.table.view.activated.connect(self.choose_cell)
            self.table.view.horizontalHeader().setSectionsClickable(True)
            self.table.view.horizontalHeader().sectionClicked.connect(self.choose_supplier)
        else:
            self.table.view.doubleClicked.connect(self.choose_cell)
        self.table.fixed.doubleClicked.connect(self.edit_need)

    def _build_fields(self):
        self.reason = QLineEdit()
        self.reason.setPlaceholderText('سبب الاختيار اليدوي أو النقص أو التنبيهات')
        self.reason_field = field('سبب القرار',self.reason)
        self.reason_field.hide()
        self.shortfall = QCheckBox('أعتمد الكميات المختارة فقط رغم نقص التغطية')
        self.shortfall.setToolTip('لا تغطي الخطة الاحتياج كاملًا؛ الموافقة تخص الكميات المختارة فقط مع سبب صريح.')
        self.shortfall_field = field('الإقرار بنقص التغطية',self.shortfall)
        self.shortfall_field.hide()
        self.conditions = AdaptiveFields([self.reason_field,self.shortfall_field])
        self.conditions.hide()
        self.body.addWidget(self.conditions)

    def _build_plan_view(self):
        self.plan_model = TupleModel([('المورد والعرض',lambda r:r[0]),('الصنف',lambda r:r[1]),
            ('الكمية',lambda r:r[2]),('DOT',lambda r:r[3]),
            ('الاقتصادي',lambda r:ltr(fmt(r[4]))),('المستحق',lambda r:ltr(fmt(r[5])))])
        self.plan_view = read_only_table(self.plan_model,self.body,{0:3,1:4,2:1,3:1,4:2,5:2})
        self.body.setStretchFactor(self.plan_view,0)
        self.plan_view.setMaximumHeight(self.plan_view.horizontalHeader().height()+
            self.plan_view.verticalHeader().defaultSectionSize()*LAYOUT['document_detail_rows']+2*self.plan_view.frameWidth())
        self.plan_view.hide()
        self.plan_view.setToolTip('انقر مرتين لعرض التفاصيل المالية للخطة')
        self.plan_view.doubleClicked.connect(self.show_financial_details)
        self.details_button.toggled.connect(self.show_plan_details)

    def _build_footer(self, advisory):
        self.legend = muted('الأخضر ✓: الاختيار المقترح.' if advisory else
                            'الأخضر ✓: مختار للشراء.' if not self.single_offer
                            else 'حدد المطلوب ثم اختر كميات الشراء أو احسبها من هذا العرض فقط.')
        self.legend.setWordWrap(True)
        self.body.addWidget(self.legend)
        if advisory:
            self.legend.hide()
            self.body.addStretch(0)
            self.build_advisory_result()
            self.proxy.modelReset.connect(self.fit_advisory_table)
            self.proxy.rowsInserted.connect(self.fit_advisory_table)
            self.proxy.rowsRemoved.connect(self.fit_advisory_table)
        self.total = muted('أدخل الكميات المطلوبة للمقارنة' if advisory else 'أدخل الاحتياج الفعلي ثم اختر طريقة الشراء.')
        self.total.setWordWrap(True)
        if advisory:
            self.total.setParent(self)
            self.total.hide()
        else:
            self.add_footer_widget(self.total)
        if advisory:
            self.approve_button = icon_button('اعتماد الشراء','fa6-check')
            self.approve_button.setParent(self)
            self.approve_button.hide()
            self.close_button = self.add_close_footer(self.reject)
        else:
            self.approve_button = self.add_footer('اعتماد الشراء',self.approve)
        self.approve_button.setEnabled(False)

    def _wire(self, advisory):
        self.best_button.clicked.connect(lambda:self.invalidate('best_complete'))
        self.suggest_button.clicked.connect(lambda:self.invalidate('suggestion'))
        self.reload_button.clicked.connect(lambda:self.invalidate('suggestion' if advisory else 'manual'))
        self.reason.textChanged.connect(self.update_approval)
        self.shortfall.toggled.connect(self.update_approval)
        self.timer = QTimer(self,singleShot=True,interval=0)
        self.timer.timeout.connect(self.refresh)
        self.invalidate('suggestion' if advisory else 'manual')
        for button in (self.search_button,self.best_button,self.suggest_button,self.options_button,
                       self.reload_button,self.details_button,self.financial_button,self.approve_button):
            space_button_icon(button)
        for button in (self.best_button,self.suggest_button,self.details_button):
            # Match the checked stylesheet's weight in size hints; reserve its extra border pixels.
            font = button.font()
            font.setWeight(QFont.Weight.DemiBold)
            button.setFont(font)
            button.setMinimumWidth(button.sizeHint().width()+2)

    def invalidate(self, operation, *, direct_choice=None):
        self.direct_choice = direct_choice
        self.serial += 1
        self.ready_serial = -1
        self.operation = operation
        self.best_button.setChecked(False)
        self.suggest_button.setChecked(False)
        self.approve_button.setEnabled(False)
        self.financial_button.setEnabled(False)
        self.plan_model.reset_rows([])
        self.total.setText('جار تحديث الحساب…')
        if self.advisory:
            self.result_card.hide()
            self.clear_timing()                  # a refresh never shows the last comparison's lines
            self.feedback = ''
            self.advisory_proven = False
            self.advisory_alert = False
            self.financial_button.setText('أفضل الأسعار')
            if direct_choice is not None or operation=='suggestion':
                self.notice.show_message('')
            self.update_advisory_options()
            self.totals.beginResetModel()
            self.totals.endResetModel()
            if self.matrix.columnCount() > 3:
                self.matrix.headerDataChanged.emit(Qt.Orientation.Horizontal,3,self.matrix.columnCount()-1)
            if self.matrix.rowCount():
                self.matrix.dataChanged.emit(self.matrix.index(0,0),
                    self.matrix.index(self.matrix.rowCount()-1,self.matrix.columnCount()-1),[])
        self.legend.setText('الأخضر ✓: الاختيار المقترح.' if self.advisory else 'الأخضر ✓: مختار للشراء.')
        self.legend.setToolTip('')
        if self.status is not None:
            self.status.setText('جار التحقق من الاحتياج ومصادر المقارنة…')
        self.timer.start()

    def refresh(self):
        if self.running or self._closed:
            return
        self.running = True
        serial, wanted, matches = self.serial, self.wanted(), tuple(sorted(self.matches.items()))
        operation, picks, direct_choice = self.operation, dict(self.picks), self.direct_choice
        selection, user, only_item = self.selection, self.session.user, self.focus_item
        reference = self.reference_date
        origins = self.need_origins()
        cancelled = lambda:self._closed or self.serial!=serial
        for button in (self.best_button,self.suggest_button,self.reload_button):
            button.setEnabled(False)

        def load(con):
            advisory = self.advisory
            data = rfq_comparison.load(con,user,selection,wanted,matches,source_needs=origins,advisory=advisory,
                                       only_item=only_item,today=reference)
            return (data, *decide(data,operation=operation,picks=picks,wanted=wanted,selection=selection,
                                  advisory=advisory,price=price_basket,cancelled=cancelled,direct_choice=direct_choice))

        run_async(load,lambda result,error:self.loaded(serial,result,error),self,self.session.con)

    def loaded(self, serial, result, error):
        self.running = False
        if self._closed:
            return
        if serial!=self.serial:
            self.timer.start()
            return
        for button in (self.best_button,self.suggest_button,self.reload_button):
            button.setEnabled(True)
        if error:
            self._load_failed(error)
            return
        data, self.ranking, plan, note, self.method, self.cells, self.eligible_cells, found = result
        self._adopt(serial,data,plan)
        self.best_button.setChecked(bool(plan) and self.operation=='best_complete')
        self.suggest_button.setChecked(bool(plan) and self.operation=='suggestion')
        if self.advisory:
            self.references.clear()
        self.references.ensure([r['item_id'] for r in self.entries])
        self._show_message(data,plan,note)
        self._show_plan(data,plan)
        self.financial_button.setEnabled(bool(self.financial_rows()))
        self.update_savings()
        self.show_advisory_result(found)
        self._advisory_tail(plan)
        self.fit_plan_details()
        self.update_approval()

    def _load_failed(self, error):
        self.plan = None
        self.ranking.clear()
        self.eligible_cells.clear()
        self.totals.beginResetModel()
        self.totals.endResetModel()
        self.plan_model.reset_rows([])
        self.total.setText('لا يوجد حساب محدث؛ راجع مصادر المقارنة')
        self.approve_button.setEnabled(False)
        self.set_feedback('تعذر تحديث المقارنة: '+error)
        if self.advisory:
            self.result_card.hide()              # nothing from the previous result survives a failed refresh
            self.clear_timing()
            self.advisory_proven = False
            self.advisory_alert = True
            self.update_advisory_options()

    def _adopt(self, serial, data, plan):
        self.matrix.beginResetModel()
        self.totals.beginResetModel()
        self.data, self.plan = data, plan
        self.raw_cells = {}
        self.dot_warnings = {data.offers[p.offer_index].line_ids[p.line_index]:
                             dot_notes(data.needs,data.offers,replace(plan,picks=(p,)),data.today)
                             for p in plan.picks} if self.advisory and plan else {}
        for source in data.sources.values():
            self.raw_cells.setdefault((source['revision_id'],source['item']['id']),[]).append(source)
        if not self.entries:
            catalog = {v['item']['id']:v['item'] for v in data.sources.values()
                       if self.focus_item in (None,v['item']['id'])}
            self.entries = [dict(item_id=i,item=item,qty=0,year=None) for i,item in catalog.items()]
        else:
            key = 0
            for entry in self.entries:
                if entry['qty']:
                    key += 1
                    entry['item'] = data.need_items[key]
                elif entry['item_id'] in data.items and not entry.get('source_line'):
                    entry['item'] = data.items[entry['item_id']]
        if plan:
            self.picks = {data.offers[p.offer_index].line_ids[p.line_index]:p.qty for p in plan.picks}
        elif self.advisory:
            self.picks.clear()
        self.ready_serial = serial
        self.matrix.endResetModel()
        self.totals.endResetModel()
        if self.advisory and self.direct_choice is not None and self.entries:
            need_id, quote_id = self.direct_choice
            column = next((i+3 for i, offer in enumerate(data.offers) if offer.quote_id == quote_id), None)
            if column is not None:
                row = next((i for i in range(len(self.entries))
                            if (need := self.matrix.need(i)) is not None and need.request_line_id == need_id), 0)
                index = self.proxy.mapFromSource(self.matrix.index(row,column))
                if index.isValid():
                    self.table.view.setCurrentIndex(index)

    def _show_message(self, data, plan, note):
        message = note or ('اختيار يدوي محسوب؛ راجع الشروط قبل الاعتماد.' if plan else
                           'حدد كميات الشراء أو اضغط حساب المطلوب.' if self.single_offer else
                           'اختر عرضًا كاملًا أو اقتراحًا أو أدخل كميات الشراء يدويًا.')
        if self.advisory:
            message = note or ('اختيار يدوي تقديري' if plan else 'أدخل الكميات المطلوبة لحساب المقارنة.')
            if plan and not plan.complete:
                message += ' · لا يغطي الاحتياج كاملًا'
        if data.payable_only:
            message = 'المقارنة حسب المبلغ المستحق؛ قابلية خصم الضريبة غير محددة. ' + message.replace(
                'أقل تكلفة محسوبة بين الموردين', 'أقل مبلغ مستحق محسوب بين الموردين')
        dot_hints = dot_notes(data.needs, data.offers, plan, data.today) if plan and data.needs else ()
        self.set_feedback(message+('\nتنبيهات:\n'+'\n'.join(plan.warnings) if plan and plan.warnings else '')
                          +('\nملاحظة DOT:\n'+'\n'.join(dot_hints) if dot_hints else ''))
        if self.advisory and self.direct_choice is not None and not note.startswith('اختيار يدوي'):
            self.notice.show_message(note or 'لم يتأكد الاختيار المطلوب', 'warn')
        self.reason_field.setVisible(bool(plan) and (self.method=='manual' or bool(plan.warnings) or not plan.complete))
        self.shortfall_field.setVisible(bool(plan) and (not plan.complete or bool(plan.warnings)))
        self.shortfall.setText('أعتمد الكميات المختارة رغم النقص والتنبيهات' if plan and not plan.complete else
                               'راجعت التنبيهات وأعتمد الاختيار المبيّن')
        self.conditions.setVisible(not self.advisory and
            (self.reason_field.isVisibleTo(self.conditions) or self.shortfall_field.isVisibleTo(self.conditions)))
        self.shortfall.setChecked(False)

    def _show_plan(self, data, plan):
        rows = []
        if plan:
            for index, price in plan.baskets:
                offer = data.offers[index]
                chosen = [p for p in plan.picks if p.offer_index == index]
                for pick, values in zip(chosen, price.line_values, strict=True):
                    line = offer.lines[pick.line_index]
                    source = data.sources[offer.line_ids[pick.line_index]]
                    rows.append((offer.name,source['item']['name'],str(pick.qty),line.dot or 'غير محدد',
                                 values[0],values[1]))
            if any(data.offers[index].terms.unmodeled_conditions.strip() for index,_ in plan.baskets):
                self.total.setText('الحساب غير مكتمل؛ شروط تحتاج مراجعة')
            else:
                if self.advisory:
                    self.total.setText(f'إجمالي المقارنة: {ltr(fmt(plan.payable))} ج.م' if plan.economic==plan.payable else
                        f'التكلفة الاقتصادية: {ltr(fmt(plan.economic))} ج.م\nالمبلغ المتوقع: {ltr(fmt(plan.payable))} ج.م')
                else:
                    self.total.setText(f'الاقتصادي: {ltr(fmt(plan.economic))} ج.م\nالمستحق: {ltr(fmt(plan.payable))} ج.م')
        else:
            self.total.setText('أدخل الكميات المطلوبة للمقارنة' if self.advisory else 'لم تحدد خطة شراء صالحة بعد.')
        self.plan_model.reset_rows(rows)

    def _advisory_tail(self, plan):
        if self.advisory:
            self.advisory_alert = bool(self.wanted() and (
                self.data.payable_only or not plan or not plan.complete or plan.warnings or self.timing_alert or
                any(self.dot_warnings.values()) or (self.operation=='suggestion' and not self.advisory_proven)))
            self.update_advisory_options()

    def clear_picks(self):
        self.finish_editors()
        self.picks.clear()
        self.invalidate('manual')

    def selected_offer_index(self):
        if not self.data or (self.advisory and self.ready_serial != self.serial):
            return None
        index = self.table.view.currentIndex()
        if index.isValid():
            return index.column()-3 if 3 <= index.column() < self.matrix.columnCount() else None
        if self.advisory and self.direct_choice is not None:
            return next((i for i, offer in enumerate(self.data.offers)
                         if offer.quote_id == self.direct_choice[1]), None)
        return None

    def show_offer_terms(self):
        self.finish_editors()
        selected = self.selected_offer_index()
        if selected is not None:
            from morv.ui.rfq_decision_options import show_offer_terms
            show_offer_terms(self,selected)
        else:
            self.notice.show_message('حدد خلية في عرض المورد أولًا')

    def edit_supplier_offer(self):
        self.finish_editors()
        selected = self.selected_offer_index()
        if self.ready_serial!=self.serial or selected is None:
            self.notice.show_message('حدد خلية عرض مورد بعد اكتمال تحديث المقارنة')
            return
        if not self.session.can('purchases.rfq.quotes'):
            self.notice.show_message('لا تملك صلاحية تعديل عروض الموردين')
            return
        from morv.infra import supplier_offers
        from morv.ui.rfq_dialogs import QuoteDialog
        offer = self.data.offers[selected]
        identity = self.data.metadata[offer.quote_id]['offer_id']
        try:
            quote = supplier_offers.get_offer(self.session.con,self.session.user,identity)
            if quote['id'] != offer.quote_id:
                raise ValueError('تغير إصدار العرض؛ أعد تحديد العروض من القائمة')
            if self.advisory and quote['request_id'] is not None:
                self.notice.show_message('عرض مرتبط بطلب سابق؛ محفوظ للرجوع إليه فقط')
                return
            if self.advisory:
                from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
                dialog = SupplierQuoteDialog(self.session,quote,self)
            else:
                dialog = QuoteDialog(self.session,quote['request_id'],quote['id'],self)
            if dialog.exec() and dialog.saved:
                self.selection = tuple(sorted((oid,dialog.saved.revision_id if oid==identity else revision)
                                              for oid,revision in self.selection))
                self.picks.clear()
                self.matches.clear()
                self.invalidate('suggestion' if self.advisory else 'manual')
                self.notice.show_message('تم تحديث المقارنة حسب الإصدار الجديد' if self.advisory else
                                         'تغير إصدار العرض؛ أعد اختيار كميات الشراء والبدائل')
        except (ValueError,DatabaseFailure) as error:
            self.notice.show_message(str(error))
            self.invalidate('manual')

    def show_feedback(self):
        if self.advisory and not self.advisory_alert:
            return
        from morv.ui.rfq_decision_options import show_feedback
        show_feedback(self,getattr(self,'feedback','لم تظهر تنبيهات بعد.'))

    def set_feedback(self, text):
        self.feedback = text
        if self.advisory:
            if text.startswith('تعذر'):
                self.notice.show_message(text)
            return
        self.status.setToolTip(text)
        lines = text.splitlines()
        headline = lines[0][:120] if lines else ''
        suffix = f' · {max(0,len(lines)-2)} تنبيه — الخيارات: تفاصيل التنبيهات' if len(lines)>1 else ''
        self.status.setText(headline+suffix)
        self.status.show()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self,'plan_view'):
            self.fit_plan_details()
            self.fit_advisory_table()
            self.show_plan_details(self.details_button.isChecked())

    def closeEvent(self, event):
        self._closed = True
        self.serial += 1
        super().closeEvent(event)
