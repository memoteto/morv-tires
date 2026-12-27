"""Advisory (single-supplier vs distributed) result cards of the decision dialog."""
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.ui.summary_widgets import aligned_amount_rows
from morv.ui.tokens import LAYOUT
from morv.ui.widgets import muted


class AdvisoryMixin:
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
        self.timing_label = muted('')            # advisory delivery-time line; hidden when there is nothing to say
        self.timing_label.setWordWrap(True)
        self.timing_label.setTextFormat(Qt.TextFormat.PlainText)
        self.timing_label.hide()
        self.body.addWidget(self.timing_label)
        self.timing_warning = muted('')          # warnings are kept apart from good news and use the warning tone
        self.timing_warning.setWordWrap(True)
        self.timing_warning.setTextFormat(Qt.TextFormat.PlainText)
        self.timing_warning.setProperty('financialTone', 'warn')
        self.timing_warning.hide()
        self.body.addWidget(self.timing_warning)
        self.advisory_proven = False
        self._comparison_fit_timer = QTimer(self, singleShot=True, interval=0)
        self._comparison_fit_timer.timeout.connect(self.fit_comparison_content)
        self.matrix.dataChanged.connect(self.schedule_comparison_fit)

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
        self.schedule_comparison_fit()

    def schedule_comparison_fit(self, *_):
        if hasattr(self, '_comparison_fit_timer') and not self._comparison_fit_timer.isActive():
            self._comparison_fit_timer.start()

    def fit_comparison_content(self):
        if not self.isVisible() or not self.data or self._closed:
            return
        table = self.table
        metrics = table.view.fontMetrics()
        # Include the displayed values, not an arbitrary fraction of the screen.
        required = 180
        header_font = QFont(table.view.horizontalHeader().font())
        header_font.setWeight(QFont.Weight.DemiBold)
        header_metrics = QFontMetrics(header_font)
        indicator_width, _ = self.matrix.header_check_size()
        for col in range(3,self.matrix.columnCount()):
            heading = self.matrix.headerData(col,Qt.Orientation.Horizontal)
            required = max(required, *(header_metrics.horizontalAdvance(s)+24+indicator_width
                                       for s in heading.splitlines()))
            for row in range(self.matrix.rowCount()):
                text = self.matrix.index(row,col).data() or ''
                required = max(required, *(metrics.horizontalAdvance(s)+24 for s in text.splitlines())) if text else required
        if table.supplier_minimum != required:
            table.supplier_minimum = required
            table._schedule()
        margins = self.body.contentsMargins()
        count = len(self.data.offers)
        fixed = table._fixed_box.width()
        width = max(LAYOUT['document_dialog_width'], fixed+count*required+margins.left()+margins.right()+
                    table.view.verticalScrollBar().sizeHint().width()+2*table.view.frameWidth())
        # Layout hints exclude the stretch; retain the measured table height and visible controls.
        heights = []
        for i in range(self.body.count()):
            item = self.body.itemAt(i)
            widget = item.widget()
            if widget is table:
                heights.append(table.maximumHeight())
            elif widget is not None and widget.isVisibleTo(self):
                hint = widget.sizeHint().height()
                heights.append(max(hint, widget.heightForWidth(widget.width())) if widget.hasHeightForWidth() else hint)
            elif item.layout() is not None:
                heights.append(item.layout().sizeHint().height())
        chrome = self.height()-self.body.parentWidget().height()
        height = (chrome+margins.top()+margins.bottom()+sum(heights)+
                  max(0,len(heights)-1)*self.body.spacing())
        self.set_table_content_size(width, height)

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
        appearances = {}
        if ready:
            for source in self.data.sources.values():
                appearances.setdefault(source['item']['id'], set()).add(source['revision_id'])
        current = {entry['item_id'] for entry in self.entries}
        common = {item for item, offers in appearances.items() if len(offers) == len(self.data.offers)}
        selected = self.selected_offer_index() if ready else None
        visibility = {
            'شروط العرض المحدد': selected is not None,
            'تعديل عرض المورد المحدد': selected is not None and self.session.can('purchases.rfq.quotes'),
            'الأصناف المشتركة والمطلوبة': self.focus_item is None and any(entry['item_id'] not in common and not (
                entry['qty'] or entry['year'] or entry.get('notes') or entry.get('source_line'))
                for entry in self.entries),
            'كل الأصناف المعروضة': self.focus_item is None and bool(appearances.keys() - current),
            'إضافة صنف': self.focus_item is None,
            'ربط البدائل': self.focus_item is None and bool(self.alternative_source_ids()),
            'اشتراطات الصنف المحدد': ready and self.table.fixed.currentIndex().isValid(),
            'تفاصيل التنبيهات': self.advisory_alert,
        }
        for label, visible in visibility.items():
            self.advisory_actions[label].setVisible(visible)

    @staticmethod
    def advisory_amount(plan, proven=True):
        if not plan:
            return '—'
        return ltr(fmt(plan.payable)) + ('' if proven else ' · تقديري')

    def show_advisory_amounts(self, single, current, single_proven, current_proven):
        tax_columns = any(plan and plan.economic != plan.payable for plan in (single, current))
        self.payable_heading.setText('المبلغ المستحق' if self.data.payable_only else 'المبلغ المتوقع')
        self.payable_heading.setVisible(tax_columns or self.data.payable_only)
        self.economic_heading.setVisible(tax_columns)
        self.single_total.setText(self.advisory_amount(single, single_proven) if single else 'لا يوجد عرض كامل مؤهل')
        self.distributed_total.setText(self.advisory_amount(current, current_proven)
                                       if current else 'لا توجد نتيجة كاملة مؤهلة')
        for value, plan, visible in ((self.single_economic, single, True),
                                     (self.distributed_economic, current, not self.single_offer)):
            value.setText(ltr(fmt(plan.economic)) if plan else '—')
            value.setVisible(tax_columns and visible)
        self.saving_label.setText('التوفير في التكلفة' if tax_columns else
                                  'التوفير في المبلغ المستحق' if self.data.payable_only else 'التوفير')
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
        if not complete and self.operation=='manual':
            self.distributed_total.setText('الاختيار لا يغطي المطلوب' if plan else 'لا يوجد اختيار صالح')
        elif not complete and found and not found.proven:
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
                saving.setToolTip('فرق المبلغ المستحق لنفس الكميات المطلوبة' if self.data.payable_only else
                                  'فرق التكلفة بعد خصم الضريبة لنفس الكميات المطلوبة')
                self.saving_label.show()
                saving.show()
        self.show_timing()
        self.fit_advisory_table()
