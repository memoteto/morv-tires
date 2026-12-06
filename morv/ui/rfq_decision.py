"""Independent need entry and supplier decision matrix with centrally priced purchase plans."""
import uuid
from dataclasses import replace

from PySide6.QtCore import QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from morv.core.money import fmt
from morv.core.rfq_compare import Pick, build_plan, compare_offers, dot_notes, line_issues, offer_issues, search
from morv.core.text import ltr
from morv.infra import rfq_comparison, rfq_purchase
from morv.infra.db.connection import DatabaseFailure
from morv.infra.rfq_pricing import price_basket
from morv.infra.rfq_prices import BASIS
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.document_table import DocumentTableDialog
from morv.ui.frozen_table import FrozenDocumentTable
from morv.ui.item_search import ItemSearch
from morv.ui.modal import ask
from morv.ui.rfq_decision_models import DecisionEditor, DecisionMatrix
from morv.ui.rfq_references import RfqReferences
from morv.ui.summary_widgets import aligned_amount_rows, read_only_table
from morv.ui.table_model import TupleModel
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import field, icon_button, menu_button, muted, space_button_icon
from morv.ui.workers import run_async


class DecisionDialog(DocumentTableDialog):
    release_on_close = True

    def __init__(self, session, selection, parent=None, *, advisory=False):
        selection = tuple(sorted(selection))
        self.advisory = advisory
        super().__init__('حساب عرض المورد' if advisory and len(selection)==1 else
                         'شراء من عرض مورد' if len(selection)==1 else 'مقارنة عروض الموردين',parent)
        self.single_offer = len(selection)==1
        self.session, self.selection, self.saved = session, selection, None
        self.data, self.entries, self.picks, self.matches = None, [], {}, {}
        self.raw_cells = {}
        self.cells, self.eligible_cells, self.ranking = {}, {}, {}
        self.plan, self.method, self.operation = None, 'manual', 'manual'
        self.serial, self.ready_serial, self.running = 0, -1, False
        self._closed, self._key = False, None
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
        options = [('اختيار الدفعات والكميات',
            lambda:self.open_lots(self.table.view.currentIndex()),True),
            ('ربط الأصناف والبدائل',self.edit_matches,True),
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
            options = [options[i] for i in (3,5)]
            options.extend([('آخر شراء والمخزون',self.show_item_history,True),
                            ('الأصناف المشتركة والمطلوبة',lambda:self.prepare_items(common=True),True),
                            ('كل الأصناف المعروضة',lambda:self.prepare_items(common=False),True),
                            ('تحديث المقارنة',lambda:self.invalidate('suggestion'),True),
                            ('بحث / إضافة صنف',lambda:self.search_button.setChecked(not self.search_button.isChecked()),True),
                            ('اختيار الدفعات والكميات',lambda:self.open_lots(self.table.view.currentIndex()),True),
                            ('ربط البدائل',self.edit_matches,True),
                            ('اشتراطات الصنف المحدد',self.edit_selected_need,True),
                            ('تفاصيل التنبيهات',self.show_feedback,True)])
        self.options_button = menu_button('خيارات المقارنة' if advisory else 'خيارات',options,'fa6-users')
        if advisory:
            self.advisory_actions = {action.text():action for action in self.options_button.menu().actions()}
            self.advisory_alert = False
            self.options_button.menu().aboutToShow.connect(self.update_advisory_options)
        self.reload_button = icon_button('تحديث','fa6-clock')
        for button in (self.search_button,self.best_button,self.suggest_button,self.details_button,
                       self.financial_button,self.options_button,self.reload_button):
            row.addWidget(button)
        row.addStretch(1)
        self.body.addLayout(row)
        if self.single_offer:
            self.suggest_button.hide()
        if advisory:
            self.search_button.hide()
            self.reload_button.hide()
            self.details_button.hide()
            self.best_button.hide()
            self.suggest_button.hide()
            self.financial_button.setText('أفضل الأسعار')
            self.financial_button.setToolTip('عرض الموردين والكميات والأسعار المختارة والشروط المالية')
        self.item_search = ItemSearch(self,lambda:('tire','battery'),on_pick=self.add_need)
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
                  max(fm.horizontalAdvance('آخر شراء'),fm.horizontalAdvance('المخزون'))+48)
        self.table = FrozenDocumentTable(self.proxy,self.totals,widths,self,
            summary_caption='تكلفة الكميات المطلوبة' if advisory else 'إجمالي المطلوب من كل مورد',
            hidden_prefix_columns=(2,) if advisory else ())
        self.editor = DecisionEditor(self.table.view,self)
        self.table.view.setItemDelegate(self.editor)
        self.need_editor = DecisionEditor(self.table.fixed,self)
        self.table.fixed.setItemDelegateForColumn(1,self.need_editor)
        triggers = (QAbstractItemView.EditTrigger.CurrentChanged | QAbstractItemView.EditTrigger.SelectedClicked |
                    QAbstractItemView.EditTrigger.EditKeyPressed | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.table.fixed.setEditTriggers(triggers)
        self.table.view.setEditTriggers(triggers)
        self.body.addWidget(self.table,1)
        self.references = RfqReferences(self)
        self.matrix.references = self.references
        self.table.view.doubleClicked.connect(self.open_lots)
        self.table.fixed.doubleClicked.connect(self.edit_need)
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
        self.best_button.clicked.connect(lambda:self.invalidate('best_complete'))
        self.suggest_button.clicked.connect(lambda:self.invalidate('suggestion'))
        self.reload_button.clicked.connect(lambda:self.invalidate('manual'))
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

    def build_advisory_result(self):
        self.result_card = QWidget(self)
        row = QHBoxLayout(self.result_card)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(LAYOUT['document_metric_gap'])
        amounts = QWidget(self.result_card)
        body = QVBoxLayout(amounts)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(LAYOUT['document_summary_spacing'])
        group, rows, headers = aligned_amount_rows([
            ('الشراء من مورد واحد', False),
            ('الشراء حسب المقارنة', True),
            ('التوفير', False),
        ], headings=('', 'المبلغ المتوقع', 'بعد خصم الضريبة'))
        self.result_currency, self.payable_heading, self.economic_heading = headers
        (self.single_label, self.single_total, self.single_economic), (
            self.distributed_label, self.distributed_total, self.distributed_economic), (
            self.saving_label, self.saving_total, self.saving_economic) = rows
        for value in (self.saving_total, self.saving_economic):
            value.setObjectName("changeLabel")
        self.result_amounts = group
        for widget in (self.result_currency, self.payable_heading, self.economic_heading, self.single_economic,
                       self.distributed_economic, self.saving_economic):
            widget.hide()
        body.addWidget(group)
        row.addStretch(1)
        row.addWidget(amounts)
        self.body.addWidget(self.result_card)
        self.result_card.hide()
        self.advisory_proven = False

    def fit_advisory_table(self, *_):
        if not self.advisory or not hasattr(self, 'result_card'):
            return
        view = self.table.view
        rows = max(view.verticalHeader().length(), view.verticalHeader().defaultSectionSize())
        summary = self.table.summary.height() + self.table.layout().spacing()
        # Reserve scrollbar height before the deferred column-fit runs.
        height = (view.horizontalHeader().height() + rows + summary
                  + view.horizontalScrollBar().sizeHint().height() + 2 * view.frameWidth())
        self.table.setMaximumHeight(height)

    def alternative_source_ids(self):
        if not self.data or self.ready_serial != self.serial or not self.wanted():
            return set()
        wanted = {item_id for item_id, *_ in self.wanted()}
        linked = dict(self.data.matches)
        candidates = set(self.matches)
        for lid, source in self.data.sources.items():
            item_id = source['item']['id']
            confirmed = source['line'].conformity == 'match'
            if lid not in linked and (item_id in wanted or confirmed):
                candidates.add(lid)
            elif (not self.plan or not self.plan.complete) and confirmed and wanted - {item_id}:
                candidates.add(lid)
        return candidates

    def update_advisory_options(self):
        if not self.advisory:
            return
        ready = self.data is not None and self.ready_serial == self.serial
        index = self.table.view.currentIndex()
        supplier_cell = ready and index.isValid() and index.column() >= 3
        appearances = {}
        if ready:
            for source in self.data.sources.values():
                appearances.setdefault(source['item']['id'], set()).add(source['revision_id'])
        current = {entry['item_id'] for entry in self.entries}
        common = {item for item, offers in appearances.items() if len(offers) == len(self.data.offers)}
        visibility = {
            'الأصناف المشتركة والمطلوبة': any(entry['item_id'] not in common and not (
                entry['qty'] or entry['year'] or entry.get('notes') or entry.get('source_line'))
                for entry in self.entries),
            'كل الأصناف المعروضة': bool(appearances.keys() - current),
            'اختيار الدفعات والكميات': bool(supplier_cell and self.matrix.lines(self.proxy.mapToSource(index))),
            'ربط البدائل': bool(self.alternative_source_ids()),
            'اشتراطات الصنف المحدد': ready and self.table.fixed.currentIndex().isValid(),
            'تفاصيل التنبيهات': self.advisory_alert,
        }
        for label, visible in visibility.items():
            self.advisory_actions[label].setVisible(visible)

    def show_item_history(self):
        index = self.table.fixed.currentIndex()
        if index.isValid():
            self.references.open_history(index.siblingAtColumn(2))
        else:
            self.notice.show_message('حدد الصنف لعرض تاريخ أسعاره')

    @staticmethod
    def advisory_amount(plan, proven=True):
        if not plan:
            return '—'
        return ltr(fmt(plan.payable)) + ('' if proven else ' · تقديري')

    def show_advisory_amounts(self, single, current, single_proven, current_proven):
        tax_columns = any(plan and plan.economic != plan.payable for plan in (single, current))
        self.payable_heading.setVisible(tax_columns)
        self.economic_heading.setVisible(tax_columns)
        self.single_total.setText(self.advisory_amount(single, single_proven) if single else 'لا يوجد عرض كامل مؤهل')
        self.distributed_total.setText(self.advisory_amount(current, current_proven)
                                       if current else 'لا توجد نتيجة كاملة مؤهلة')
        for value, plan, visible in ((self.single_economic, single, True),
                                     (self.distributed_economic, current, not self.single_offer)):
            value.setText(ltr(fmt(plan.economic)) if plan else '—')
            value.setVisible(tax_columns and visible)
        self.saving_label.setText('التوفير في التكلفة' if tax_columns else 'التوفير')
        return tax_columns

    def show_advisory_result(self, found):
        if not self.advisory:
            return
        self.result_card.setVisible(bool(self.data.needs))
        self.saving_label.hide()
        self.saving_total.hide()
        self.saving_economic.hide()
        self.saving_total.clear()
        self.saving_economic.clear()
        candidates = [r for r in self.ranking.values() if r.plan and r.plan.complete]
        best = min(candidates, key=lambda r: (bool(r.plan.warnings), r.plan.economic, r.plan.payable), default=None)
        proven_single = bool(best and not best.plan.warnings and all(r.proven for r in self.ranking.values()))
        plan = self.plan
        complete = plan if plan and plan.complete and not any(
            self.data.offers[index].terms.unmodeled_conditions.strip() for index, _ in plan.baskets) else None
        self.advisory_proven = bool(complete and not complete.warnings and found and found.proven
                                    and found.plan == complete)
        self.financial_button.setText('أفضل الأسعار' if self.advisory_proven else 'الأسعار المختارة')
        self.distributed_label.setText('الشراء بأفضل الأسعار' if self.advisory_proven else 'الشراء حسب المقارنة')
        single = best.plan if best else None
        if self.single_offer and complete:
            single, proven_single = complete, self.advisory_proven
        tax_columns = self.show_advisory_amounts(single, complete, proven_single, self.advisory_proven)
        if not single and any(not r.proven for r in self.ranking.values()):
            self.single_total.setText('لم يُعثر على عرض كامل')
        if not complete and found and not found.proven:
            self.distributed_total.setText('البحث المحدود لم يجد تغطية')
        self.single_total.setToolTip(self.data.offers[best.offer_index].name if best else '')
        self.distributed_total.setToolTip('\n'.join(complete.warnings) if complete else '')
        self.distributed_label.setVisible(not self.single_offer)
        self.distributed_total.setVisible(not self.single_offer)
        if proven_single and self.advisory_proven and not self.single_offer:
            delta = best.plan.economic - complete.economic
            if delta > 0:
                saving = self.saving_economic if tax_columns else self.saving_total
                saving.setText(ltr(fmt(delta)))
                saving.setToolTip('فرق التكلفة بعد خصم الضريبة لنفس الكميات المطلوبة')
                self.saving_label.show()
                saving.show()
        self.fit_advisory_table()

    def finish_editors(self):
        self.need_editor.finish()
        self.editor.finish()

    def wanted(self):
        return tuple((r['item_id'],r['qty'],r['year'],r.get('notes','')) for r in self.entries if r['qty'])

    def need_origins(self):
        return tuple((i,r['source_line']) for i,r in enumerate((e for e in self.entries if e['qty']),1)
                     if r.get('source_line'))

    def add_need(self, item_id, _kind, name):
        self.finish_editors()
        if self.advisory and any(entry['item_id'] == item_id and not entry['year'] and not entry.get('notes')
                                 for entry in self.entries):
            self.notice.show_message('الصنف موجود بالفعل؛ عدّل كميته المطلوبة في الجدول')
            return
        self.matrix.beginResetModel()
        self.entries.append(dict(item_id=item_id,item=dict(id=item_id,name=name),qty=0,year=None))
        self.matrix.endResetModel()
        self.search_button.setChecked(False)
        self.invalidate('suggestion' if self.advisory else 'manual')

    def change_need(self, row, *, qty=None, year=None, set_year=False, notes=None, remove=False):
        active = [entry for entry in self.entries if entry['qty']]
        target = self.entries[row]
        if not remove and (qty is None or qty==target['qty']) and (not set_year or year==target['year']) and (notes is None or notes==target.get('notes','')):
            return
        previous_key = next((i for i,entry in enumerate(active,1) if entry is target),None)
        removed = remove or qty==0
        if removed and previous_key and self.data:
            for offer in self.data.offers:
                for li,line in enumerate(offer.lines):
                    if line.request_line_id==previous_key:
                        self.picks.pop(offer.line_ids[li],None)
        binding = {lid:id(active[key-1]) for lid,key in self.matches.items() if key<=len(active)}
        if remove:
            self.matrix.beginResetModel()
        if remove:
            self.entries.pop(row)
        else:
            if qty is not None:
                target['qty'] = qty
            if set_year:
                target['year'] = year
            if notes is not None:
                target['notes'] = notes
        positions = {id(entry):i for i,entry in enumerate((e for e in self.entries if e['qty']),1)}
        self.matches = {lid:positions[key] for lid,key in binding.items() if key in positions}
        if remove:
            self.matrix.endResetModel()
        elif self.matrix.columnCount():
            self.matrix.dataChanged.emit(self.matrix.index(row,0),self.matrix.index(row,self.matrix.columnCount()-1),[])
        self.invalidate('suggestion' if self.advisory else 'manual')

    def invalidate(self, operation):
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
            self.advisory_proven = False
            self.advisory_alert = False
            self.financial_button.setText('أفضل الأسعار')
            self.status.show()
            self.update_advisory_options()
            self.totals.beginResetModel()
            self.totals.endResetModel()
            if self.matrix.rowCount():
                self.matrix.dataChanged.emit(self.matrix.index(0,0),
                    self.matrix.index(self.matrix.rowCount()-1,self.matrix.columnCount()-1),[])
        self.legend.setText('الأخضر ✓: الاختيار المقترح.' if self.advisory else 'الأخضر ✓: مختار للشراء.')
        self.legend.setToolTip('')
        self.status.setText('جار التحقق من الاحتياج ومصادر المقارنة…')
        self.timer.start()

    def refresh(self):
        if self.running or self._closed:
            return
        self.running = True
        serial, wanted, matches = self.serial, self.wanted(), tuple(sorted(self.matches.items()))
        operation, picks = self.operation, dict(self.picks)
        selection, user = self.selection, self.session.user
        origins = self.need_origins()
        cancelled = lambda:self._closed or self.serial!=serial
        for button in (self.best_button,self.suggest_button,self.reload_button):
            button.setEnabled(False)

        def load(con):
            data = rfq_comparison.load(con,user,selection,wanted,matches,source_needs=origins,advisory=self.advisory)
            ranking, plan, note, method = {}, None, '', 'manual'
            found = None
            cells, eligible = {}, {}
            by_need = {n.request_line_id:n for n in data.needs}
            for oi,offer in enumerate(data.offers):
                issues = offer_issues(offer,data.today)
                for li,line in enumerate(offer.lines):
                    key = (line.request_line_id,oi)
                    cells.setdefault(key,[]).append((li,line))
                    need = by_need[line.request_line_id]
                    if not issues and not line_issues(need,line,offer.terms) and line.available_qty>=need.qty:
                        eligible.setdefault(key,[]).append(line)
            if data.needs:
                ranked = compare_offers(data.needs,data.offers,price_basket,data.today,cancelled=cancelled,
                                        prefer_warning_free=self.advisory)
                ranking = {r.offer_index:r for r in ranked}
                if self.advisory or operation=='suggestion':
                    found = search(data.needs,data.offers,price_basket,data.today,cancelled=cancelled,
                                   prefer_warning_free=self.advisory)
                    if self.advisory and not found.proven:
                        # A bounded distribution must not discard a known feasible single-supplier plan.
                        baseline = next((r.plan for r in ranked if r.plan and r.plan.complete), None)
                        def plan_key(candidate):
                            return bool(candidate.warnings), candidate.economic, candidate.payable
                        if baseline and (not found.plan or plan_key(baseline) < plan_key(found.plan)):
                            found = replace(found, plan=baseline)
                if operation=='best_complete':
                    full = [r for r in ranked if r.plan and r.plan.complete]
                    if full:
                        proven = all(r.proven for r in ranked)
                        plan, method = full[0].plan, 'best_complete' if proven and len(selection)>1 else 'manual'
                        if len(selection)==1:
                            note = ('النتيجة التقديرية للعرض المحدد' if self.advisory else
                                    'كميات الشراء محسوبة من العرض المحدد؛ راجعها واكتب سبب الاعتماد.')
                        else:
                            note = ('أفضل مورد واحد بالتكلفة الاقتصادية' if proven else
                                    'عرض كامل عُثر عليه دون إثبات الأمثلية' if self.advisory else
                                    'عرض كامل عُثر عليه دون إثبات الأمثلية؛ يلزم اعتماد يدوي مع سبب')
                    else:
                        note = 'لا يوجد عرض كامل متحقق آليًا؛ راجع الاشتراطات أو اختر يدويًا.'
                elif operation=='suggestion':
                    plan, method = found.plan, 'suggestion'
                    note = (('أقل تكلفة محسوبة بين الموردين' if self.advisory else 'أفضل توزيع للشراء') if found.proven else
                            'اقتراح محدود؛ لم تثبت الأمثلية') if plan else (
                                'لا توجد تغطية كاملة مؤهلة' if found.proven else
                                'لم يعثر البحث المحدود على تغطية كاملة؛ لا يعني ذلك تعذرها')
                    if not plan and found.reasons:
                        note += ': '+' · '.join(found.reasons)
                    if self.advisory and plan and plan.warnings:
                        note = 'نتيجة تقديرية تحتاج مراجعة التنبيهات'
                elif any(picks.values()):
                    chosen = [Pick(oi,li,picks[lid]) for oi,o in enumerate(data.offers)
                              for li,lid in enumerate(o.line_ids) if picks.get(lid)]
                    where = {lid for offer in data.offers for lid in offer.line_ids}
                    if any(qty and lid not in where for lid,qty in picks.items()):
                        note = 'بعض الدفعات المختارة لم تعد مربوطة بالاحتياج؛ راجع الربط أو صفّر كميات الشراء.'
                    else:
                        try:
                            plan = build_plan(data.needs,data.offers,chosen,price_basket,data.today)
                        except ValueError as error:
                            note = str(error)
            if not wanted:
                note = 'أدخل الكميات المطلوبة؛ المتاح ليس هو الاحتياج.'
            return data, ranking, plan, note, method, cells, eligible, found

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
                self.advisory_alert = True
                self.update_advisory_options()
            return
        data, self.ranking, plan, note, self.method, self.cells, self.eligible_cells, found = result
        self.matrix.beginResetModel()
        self.totals.beginResetModel()
        self.data, self.plan = data, plan
        self.raw_cells = {}
        for source in data.sources.values():
            self.raw_cells.setdefault((source['revision_id'],source['item']['id']),[]).append(source)
        if not self.entries:
            catalog = {v['item']['id']:v['item'] for v in data.sources.values()}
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
        self.best_button.setChecked(bool(plan) and self.operation=='best_complete')
        self.suggest_button.setChecked(bool(plan) and self.operation=='suggestion')
        if self.advisory:
            self.references.clear()
        self.references.ensure([r['item_id'] for r in self.entries])
        message = note or ('اختيار يدوي محسوب؛ راجع الشروط قبل الاعتماد.' if plan else
                           'حدد كميات الشراء أو اضغط حساب المطلوب.' if self.single_offer else
                           'اختر عرضًا كاملًا أو اقتراحًا أو أدخل كميات الشراء يدويًا.')
        if self.advisory:
            message = note or ('اختيار يدوي تقديري' if plan else 'أدخل الكميات المطلوبة لحساب المقارنة.')
            if plan and not plan.complete:
                message += ' · لا يغطي الاحتياج كاملًا'
        dot_hints = dot_notes(data.needs, data.offers, plan, data.today) if plan and data.needs else ()
        self.set_feedback(message+('\nتنبيهات:\n'+'\n'.join(plan.warnings) if plan and plan.warnings else '')
                          +('\nملاحظة DOT:\n'+'\n'.join(dot_hints) if dot_hints else ''))
        self.reason_field.setVisible(bool(plan) and (self.method=='manual' or bool(plan.warnings) or not plan.complete))
        self.shortfall_field.setVisible(bool(plan) and (not plan.complete or bool(plan.warnings)))
        self.shortfall.setText('أعتمد الكميات المختارة رغم النقص والتنبيهات' if plan and not plan.complete else
                               'راجعت التنبيهات وأعتمد الاختيار المبيّن')
        self.conditions.setVisible(not self.advisory and
            (self.reason_field.isVisibleTo(self.conditions) or self.shortfall_field.isVisibleTo(self.conditions)))
        self.shortfall.setChecked(False)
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
        self.financial_button.setEnabled(bool(self.financial_rows()))
        self.update_savings()
        self.show_advisory_result(found)
        if self.advisory:
            self.advisory_alert = bool(self.wanted() and (
                not plan or not plan.complete or plan.warnings or
                (self.operation=='suggestion' and not self.advisory_proven)))
            if self.advisory_proven and self.operation=='suggestion':
                self.status.hide()
            self.update_advisory_options()
        self.fit_plan_details()
        self.update_approval()

    def update_savings(self):
        self.legend.setText('الأخضر ✓: الاختيار المقترح.' if self.advisory else
                            'الأخضر ✓: مختار للشراء.' if not self.single_offer else
                            'حدد المطلوب ثم اختر كميات الشراء أو احسبها من هذا العرض فقط.')
        self.legend.setToolTip('')
        if self.advisory:
            self.legend.setText('الأخضر ✓: الاختيار المقترح' if self.operation=='suggestion' else 'الأخضر ✓: اختيارك الحالي')
            return
        plan = self.plan
        if (self.single_offer or not plan or not plan.complete or plan.warnings
                or self.ready_serial != self.serial or self.running
                or not self.ranking or not all(r.proven for r in self.ranking.values())):
            return
        candidates = [r.plan for r in self.ranking.values()
                      if r.plan and r.plan.complete and not r.plan.warnings]
        if not candidates:
            return
        baseline = min(candidates, key=lambda p:p.economic)
        delta = baseline.economic - plan.economic
        if self.advisory and not delta:
            return
        label = ('توفير اقتصادي' if delta >= 0 else 'زيادة في التكلفة الاقتصادية')
        prefix = 'الأخضر ✓: الاختيار المقترح.' if self.advisory else 'الأخضر ✓: مختار للشراء.'
        self.legend.setText(f'{prefix} · {label}: {ltr(fmt(abs(delta)))} ج.م '
                            'مقارنة بأقل تكلفة محسوبة لمورد واحد')
        self.legend.setToolTip(f'المرجع الاقتصادي: {ltr(fmt(baseline.economic))} ج.م؛ '
                               'المقارنة لنفس الاحتياج الكامل، ولا تعني فرق النقد المستحق.')

    def update_approval(self, *_args):
        if self.advisory:
            self.approve_button.setEnabled(False)
            return
        plan = self.plan
        reason_required = plan and (self.method=='manual' or plan.warnings or not plan.complete)
        allowed = bool(plan) and self.ready_serial==self.serial and not self.running
        allowed = allowed and ((plan.complete and not plan.warnings) or self.shortfall.isChecked())
        allowed = allowed and (not reason_required or len(self.reason.text().strip())>=3)
        if plan and any(self.data.offers[index].terms.unmodeled_conditions.strip() for index,_ in plan.baskets):
            allowed = False
        permitted = self.session.can('purchases.rfq.approve')
        self.approve_button.setEnabled(bool(allowed) and permitted)
        if not permitted:
            hint = 'لا تملك صلاحية اعتماد الشراء'
        elif self.ready_serial!=self.serial or self.running:
            hint = 'انتظر اكتمال الحساب أو حدّث المقارنة'
        elif not plan:
            hint = 'حدد الاحتياج وكميات الشراء واحسب خطة صالحة'
        elif any(self.data.offers[index].terms.unmodeled_conditions.strip() for index,_ in plan.baskets):
            hint = 'راجع شروط العرض غير الممثلة حسابيًا'
        elif (not plan.complete or plan.warnings) and not self.shortfall.isChecked():
            hint = 'راجع النقص والتنبيهات وأكد الاختيار'
        elif reason_required and len(self.reason.text().strip())<3:
            hint = 'اكتب سبب القرار'
        else:
            hint = 'اعتماد الكميات المختارة فقط؛ لا يرحّل فاتورة أو حركة مخزون'
        self.approve_button.setToolTip(hint)

    def prepare_items(self, *, common):
        if not self.data:
            return
        appearances, catalog = {}, {}
        for source in self.data.sources.values():
            item_id = source['item']['id']
            appearances.setdefault(item_id,set()).add(source['revision_id'])
            catalog[item_id] = source['item']
        wanted = {i for i,offers in appearances.items() if not common or len(offers)==len(self.data.offers)}
        self.finish_editors()
        self.matrix.beginResetModel()
        self.entries = [r for r in self.entries if r['item_id'] in wanted or r['qty'] or r['year']
                        or r.get('notes') or r.get('source_line')]
        existing = {r['item_id'] for r in self.entries}
        self.entries.extend(dict(item_id=i,item=catalog[i],qty=0,year=None) for i in sorted(wanted-existing))
        self.matrix.endResetModel()
        self.references.ensure([r['item_id'] for r in self.entries])

    def import_needs(self):
        self.finish_editors()
        from morv.ui.rfq_decision_options import import_needs
        import_needs(self)

    def clear_picks(self):
        self.finish_editors()
        self.picks.clear()
        self.invalidate('manual')

    def show_offer_terms(self):
        index = self.table.view.currentIndex()
        if self.data and index.isValid() and index.column()>=3:
            self.finish_editors()
            from morv.ui.rfq_decision_options import show_offer_terms
            show_offer_terms(self,index.column()-3)
        else:
            self.notice.show_message('حدد خلية في عرض المورد أولًا')

    def edit_supplier_offer(self):
        self.finish_editors()
        index = self.table.view.currentIndex()
        if not self.data or self.ready_serial!=self.serial or not index.isValid() or index.column()<3:
            self.notice.show_message('حدد خلية عرض مورد بعد اكتمال تحديث المقارنة')
            return
        if not self.session.can('purchases.rfq.quotes'):
            self.notice.show_message('لا تملك صلاحية تعديل عروض الموردين')
            return
        from morv.infra import supplier_offers
        from morv.ui.rfq_dialogs import QuoteDialog
        offer = self.data.offers[index.column()-3]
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
        self.status.setToolTip(text)
        lines = text.splitlines()
        headline = lines[0][:120] if lines else ''
        suffix = f' · {max(0,len(lines)-2)} تنبيه — الخيارات: تفاصيل التنبيهات' if len(lines)>1 else ''
        if self.advisory and not text.startswith('تعذر'):
            if not self.wanted():
                headline = 'اكتب الكمية المطلوبة في الجدول؛ تُحسب النتيجة تلقائيًا.'
        self.status.setText(headline+suffix)
        self.status.show()

    def fit_plan_details(self):
        limit = LAYOUT['document_detail_rows'] if self.height()>=LAYOUT['document_dialog_height'] else 1
        rows = min(max(1,self.plan_model.rowCount()),limit)
        self.plan_view.setMaximumHeight(max(LAYOUT['document_table_min'],self.plan_view.horizontalHeader().height()+
            self.plan_view.verticalHeader().defaultSectionSize()*rows+2*self.plan_view.frameWidth()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self,'plan_view'):
            self.fit_plan_details()
            self.fit_advisory_table()
            self.show_plan_details(self.details_button.isChecked())

    def show_search(self, shown):
        self.search_field.setVisible(shown)
        if shown:
            self.details_button.setChecked(False)
            self.item_search.setFocus()
        self.table.set_summary_visible(not shown and (not self.details_button.isChecked()
                                      or self.height()>=LAYOUT['document_dialog_height']))

    def edit_selected_need(self):
        index = self.table.fixed.currentIndex()
        if index.isValid():
            self.edit_need(index.siblingAtColumn(0))
        else:
            self.notice.show_message('حدد الصنف المطلوب أولًا')

    def show_plan_details(self, shown):
        self.plan_view.setVisible(shown)
        self.table.set_summary_visible(not self.search_button.isChecked() and
            (not shown or self.height()>=LAYOUT['document_dialog_height']))

    def financial_rows(self):
        if not self.plan or self.ready_serial != self.serial or self.running:
            return ()
        if any(self.data.offers[index].terms.unmodeled_conditions.strip() for index, _ in self.plan.baskets):
            return ()
        rows = []
        for index, price in self.plan.baskets:
            offer = self.data.offers[index]
            chosen = [p for p in self.plan.picks if p.offer_index == index]
            for line in price.financial_lines:
                source = self.data.sources[offer.line_ids[chosen[line.owner].line_index]]
                rows.append((offer.name, source['item']['name'], BASIS[offer.terms.price_mode], line))
        return tuple(rows)

    def show_financial_details(self, *_):
        from morv.ui.rfq_financial_details import FinancialDetailsDialog
        self.finish_editors()
        if not self.session.can('purchases.rfq.view'):
            self.notice.show_message('لا تملك صلاحية عرض التفاصيل المالية')
            return
        rows = self.financial_rows()
        if not rows:
            self.notice.show_message('احسب خطة شراء محدثة أولًا وراجع شروطها')
            return
        title = ('أفضل الأسعار' if self.advisory_proven else 'الأسعار المختارة') if self.advisory else 'التفاصيل المالية لخطة الشراء'
        FinancialDetailsDialog(title,
                               rows, self.plan.economic, self.plan.payable, self, advisory=self.advisory).exec()

    def edit_need(self, index):
        if index.isValid() and index.column()==0:
            from morv.ui.rfq_decision_options import edit_need
            edit_need(self,self.proxy.mapToSource(index).row())

    def open_lots(self, index):
        if not index.isValid() or index.column()<3 or not self.data:
            return
        from morv.ui.rfq_decision_options import choose_lots
        self.finish_editors()
        choose_lots(self,self.proxy.mapToSource(index))

    def edit_matches(self):
        if self.data:
            from morv.ui.rfq_decision_options import edit_matches
            self.finish_editors()
            edit_matches(self)

    def approve(self):
        if self.advisory:
            return
        self.finish_editors()
        self.update_approval()
        if not self.approve_button.isEnabled():
            self.notice.show_message('أكمل الاحتياج والاختيار والحساب وسبب القرار قبل الاعتماد')
            return
        blockers = []
        for index, price in self.plan.baskets:
            offer = self.data.offers[index]
            try:
                rfq_purchase.check_receipt_terms(self.session.con,offer.terms,price)
            except ValueError as error:
                blockers.append(f'{offer.name}: {error}')
        if blockers and not ask(self,'تنبيه قبل اعتماد الشراء',
                'لن تتمكن من تحويل بعض العروض إلى فاتورة بالإعدادات الحالية.\n' +
                '\n'.join(blockers) + '\nهل تريد اعتماد الشراء فقط والاستلام لاحقًا؟'):
            return
        signature = (self.data.token,self.method,tuple(sorted(self.picks.items())),self.reason.text())
        if self._key is None or self._key[0]!=signature:
            self._key = signature, uuid.uuid4().hex
        try:
            self.saved = rfq_comparison.approve(self.session.con,self.session.user,selection=self.selection,
                needs=self.wanted(),matches=tuple(sorted(self.matches.items())),source_needs=self.need_origins(),
                expected_token=self.data.token,
                request_key=self._key[1],method=self.method,picks=tuple((lid,q) for lid,q in self.picks.items() if q),
                reason=self.reason.text())
        except (ValueError, DatabaseFailure) as error:
            self.plan = None
            self.ready_serial = -1
            self.approve_button.setEnabled(False)
            self.notice.show_message(str(error))
            return
        self.accept()

    def reject(self):
        self._closed = True
        self.serial += 1
        super().reject()

    def closeEvent(self, event):
        self._closed = True
        self.serial += 1
        super().closeEvent(event)
