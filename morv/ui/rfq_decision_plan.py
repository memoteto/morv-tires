"""Plan details, savings, approval and rejection of the decision dialog."""
import uuid

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import rfq_comparison, rfq_purchase
from morv.infra.db.connection import DatabaseFailure
from morv.infra.rfq_prices import BASIS
from morv.ui.modal import ask
from morv.ui.tokens import LAYOUT


class PlanMixin:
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

    def show_plan_details(self, shown):
        self.plan_view.setVisible(shown)
        self.table.set_summary_visible(not self.search_button.isChecked() and
            (not shown or self.height()>=LAYOUT['document_dialog_height']))

    def fit_plan_details(self):
        limit = LAYOUT['document_detail_rows'] if self.height()>=LAYOUT['document_dialog_height'] else 1
        rows = min(max(1,self.plan_model.rowCount()),limit)
        self.plan_view.setMaximumHeight(max(LAYOUT['document_table_min'],self.plan_view.horizontalHeader().height()+
            self.plan_view.verticalHeader().defaultSectionSize()*rows+2*self.plan_view.frameWidth()))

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
                               rows, self.plan.economic, self.plan.payable, self, advisory=self.advisory,
                               payable_only=self.data.payable_only).exec()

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
