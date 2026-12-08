"""Independent need quantities, read-only supplier prices and guarded comparison approval."""
from dataclasses import replace
import unittest

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until
from tests import test_supplier_offers as fixtures


@require_qt()
class DecisionUiTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import rfq
        from morv.ui import theme
        from morv.ui.session import Session
        self.f = fixtures.SupplierOffersTest('test_standalone_save_replay_multiple_offers_and_no_fake_request_or_posting')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.app = get_app()
        theme.load_bundled_fonts()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.a = rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        self.b = rfq.save_quote(self.f.con,self.f.by,**self.f.args(supplier_id=self.f.f.suppliers[1],reference='B'))
        self.selection = ((self.a.offer_id,self.a.revision_id),(self.b.offer_id,self.b.revision_id))
        self.session = Session(self.f.con,self.f.by)

    def dialog(self):
        from morv.ui.rfq_decision import DecisionDialog
        window = own_widget(self,DecisionDialog(self.session,self.selection))
        window.show()
        self.assertTrue(wait_until(lambda:window.data is not None))
        return window

    def quantity(self, window, value):
        from PySide6.QtCore import Qt
        self.assertTrue(window.matrix.setData(window.matrix.index(0,window.matrix.quantity_column),value,Qt.ItemDataRole.EditRole))
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))

    def test_advisory_dialog_auto_calculates_without_approval_or_receipt(self):
        from morv.ui.rfq_decision import DecisionDialog
        window = own_widget(self,DecisionDialog(self.session,self.selection,advisory=True))
        window.show()
        self.assertTrue(wait_until(lambda:window.data is not None and window.ready_serial==window.serial))
        before = self.f.con.total_changes
        self.quantity(window,4)
        self.assertIsNotNone(window.plan)
        self.assertTrue(window.plan.complete)
        self.assertTrue(window.financial_button.isEnabled())
        self.assertTrue(window.approve_button.isHidden())
        self.assertTrue(window.conditions.isHidden())
        self.assertTrue(window.close_button.isVisibleTo(window))
        window.approve()
        self.assertIsNone(window.saved)
        self.assertEqual(self.f.con.total_changes,before)

    def test_advisory_refresh_and_payable_basis_with_unknown_deduction(self):
        from morv.core.rfq import QuoteLine, QuoteTerms
        from morv.infra import rfq
        from morv.ui.rfq_decision import DecisionDialog
        from morv.ui.rfq_financial_details import FinancialDetailsDialog
        choices = []
        for i, (mode, price, deductible) in enumerate((
                ('exclusive', 10000, True), ('inclusive', 10500, None))):
            saved = rfq.save_quote(self.f.con, self.f.by, **self.f.args(
                supplier_id=self.f.f.suppliers[i], terms=QuoteTerms(price_mode=mode),
                lines=(QuoteLine(None, 'tax-test', 10, price, offered_item_id=self.f.f.items[0],
                                 tax_rate_bp=1400, deductible=deductible),)))
            choices.append((saved.offer_id, saved.revision_id))
        window = own_widget(self, DecisionDialog(self.session, tuple(choices), advisory=True))
        window.show()
        self.assertTrue(wait_until(lambda: window.data is not None and window.ready_serial == window.serial))
        before = self.f.con.total_changes
        self.quantity(window, 4)
        self.assertTrue(window.plan.complete)
        self.assertEqual(window.plan.payable, 42000)
        self.assertIsNone(window.status)
        self.assertIn('المبلغ المستحق', window.feedback)
        self.assertEqual(window.payable_heading.text(), 'المبلغ المستحق')
        window.update_advisory_options()
        self.assertTrue(window.advisory_actions['تفاصيل التنبيهات'].isVisible())
        self.assertTrue(window.economic_heading.isHidden())
        self.assertTrue(window.distributed_economic.isHidden())
        self.assertTrue(window.reload_button.isVisibleTo(window))
        self.assertFalse(window.reload_button.icon().isNull())
        self.assertEqual(window.reload_button.text(), '')
        self.assertNotIn('تحديث المقارنة', window.advisory_actions)
        serial = window.serial
        window.reload_button.click()
        self.assertGreater(window.serial, serial)
        self.assertTrue(wait_until(lambda: window.ready_serial == window.serial))
        self.assertEqual(window.plan.payable, 42000)
        detail = own_widget(self, FinancialDetailsDialog('test', window.financial_rows(),
            window.plan.economic, window.plan.payable, advisory=True, payable_only=True))
        self.assertTrue(detail.values['deductible_tax'][0].isHidden())
        self.assertTrue(detail.values['economic'][0].isHidden())
        self.assertEqual(self.f.con.total_changes, before)

    def test_advisory_automatic_side_by_side_owner_example(self):
        from PySide6.QtCore import Qt
        from morv.core.money import fmt
        from morv.core.text import ltr
        from morv.core.rfq import QuoteLine, QuoteTerms
        from morv.infra import rfq
        from morv.ui.rfq_decision import DecisionDialog
        selection = []
        for i, prices in enumerate(((340000,240000),(290000,330000))):
            result = rfq.save_quote(self.f.con,self.f.by,**self.f.args(
                supplier_id=self.f.f.suppliers[i+2],reference=f'owner-comparison-{i}',
                terms=QuoteTerms(price_mode='none',freight_amount=(i+1)*5000),
                lines=tuple(QuoteLine(None,str(j),qty,price,offered_item_id=self.f.f.items[j],
                                      dot='2324' if j==0 else '2424',conformity='match')
                            for j,(qty,price) in enumerate(zip((10,8),prices,strict=True)))))
            selection.append((result.offer_id,result.revision_id))
        window = own_widget(self,DecisionDialog(self.session,tuple(selection),advisory=True))
        window.show()
        self.assertTrue(wait_until(lambda:window.data is not None and window.ready_serial==window.serial))
        self.assertFalse(window.result_card.isVisible())
        before = self.f.con.total_changes
        for row,entry in enumerate(window.entries):
            value = 10 if entry['item_id']==self.f.f.items[0] else 5
            self.assertTrue(window.matrix.setData(window.matrix.index(row,window.matrix.quantity_column),value,Qt.ItemDataRole.EditRole))
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        self.assertTrue(window.best_button.isHidden())
        self.assertTrue(window.suggest_button.isHidden())
        self.assertTrue(window.table.fixed.isColumnHidden(1))
        self.assertFalse(window.table.fixed.isColumnHidden(2))
        self.assertTrue(window.result_card.isVisible())
        self.assertEqual(window.plan.payable,4115000)
        self.assertEqual(min(r.plan.payable for r in window.ranking.values() if r.plan),4560000)
        self.assertIn('45,600.00',window.single_total.text())
        self.assertIn('41,150.00',window.distributed_total.text())
        self.assertIn('4,450.00',window.saving_total.text())
        self.assertTrue(window.saving_total.isVisible())
        self.assertTrue(window.result_currency.isHidden())
        self.assertEqual(window.result_currency.text(), '')
        window.update_advisory_options()
        self.assertFalse(window.advisory_actions['تفاصيل التنبيهات'].isVisible())
        self.assertFalse(window.advisory_actions['ربط البدائل'].isVisible())
        self.app.processEvents()
        self.assertEqual(window.result_amounts.mapTo(window.result_card,window.result_amounts.rect().topLeft()).x(),0)
        self.assertTrue(window.economic_heading.isHidden())
        self.assertTrue(window.single_economic.isHidden())
        self.assertTrue(window.distributed_economic.isHidden())
        self.assertEqual(window.distributed_label.text(), 'الشراء بأفضل الأسعار')
        self.assertEqual(window.single_total.text(), ltr(fmt(4560000)))
        self.assertEqual(window.distributed_total.text(), ltr(fmt(4115000)))
        self.assertEqual(window.saving_total.text(), ltr(fmt(445000)))
        self.app.processEvents()
        values = (window.single_total, window.distributed_total, window.saving_total)
        labels = (window.single_label, window.distributed_label, window.saving_label)
        self.assertEqual(len({value.geometry().right() for value in values}), 1)
        self.assertEqual(len({label.geometry().right() for label in labels}), 1)
        self.assertEqual(window.financial_button.text(),'أفضل الأسعار')
        self.assertTrue(window.legend.isHidden())
        self.assertIsNone(window.status)
        self.assertEqual(self.f.con.total_changes,before)
        window.invalidate('suggestion')
        self.assertTrue(window.result_card.isHidden())
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))

    def test_advisory_reference_quantity_history_and_warning_preserve_plan(self):
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor
        from morv.core.rfq import QuoteLine, QuoteTerms
        from morv.infra import rfq, rfq_prices
        from morv.ui import theme
        from morv.ui.rfq_decision import DecisionDialog
        from morv.ui.rfq_decision_models import DOT_WARNING_ROLE
        item = self.f.f.items[0]
        selection = []
        for i, (price, dot) in enumerate(((10000,'2324'),(12500,'2325'))):
            saved = rfq.save_quote(self.f.con,self.f.by,**self.f.args(
                supplier_id=self.f.f.suppliers[i],terms=QuoteTerms(price_mode='none'),
                lines=(QuoteLine(None,'lot',10,price,offered_item_id=item,dot=dot,conformity='match'),)))
            selection.append((saved.offer_id,saved.revision_id))
        window = own_widget(self,DecisionDialog(self.session,tuple(selection),advisory=True))
        window.show()
        self.assertTrue(wait_until(lambda:window.data is not None and window.ready_serial==window.serial))
        self.assertTrue(window.table.fixed.isColumnHidden(1))
        self.assertFalse(window.table.fixed.isColumnHidden(2))
        self.assertTrue(window.matrix.flags(window.matrix.index(0,0)) & Qt.ItemFlag.ItemIsEditable)
        self.assertFalse(window.matrix.flags(window.matrix.index(0,2)) & Qt.ItemFlag.ItemIsEditable)
        self.assertFalse(window.matrix.setData(window.matrix.index(0,1),4,Qt.ItemDataRole.EditRole))
        before = self.f.con.total_changes
        self.quantity(window,4)
        self.assertEqual(window.plan.payable,40000)
        self.assertIn('المطلوب: ',window.matrix.index(0,0).data())
        index = window.matrix.index(0,3)
        self.assertTrue(index.data(DOT_WARNING_ROLE))
        self.assertEqual(index.data(Qt.ItemDataRole.BackgroundRole),QColor(theme.current_colors()['warn_soft']))
        self.assertIn('2324',index.data())
        self.assertNotIn('أقدم من دفعة أخرى',index.data())
        self.assertIn('أقدم',index.data(Qt.ItemDataRole.ToolTipRole))
        self.assertIsNone(window.status)
        self.assertIn('أقدم',window.feedback)
        window.update_advisory_options()
        self.assertTrue(window.advisory_actions['تفاصيل التنبيهات'].isVisible())
        with patch('morv.ui.rfq_decision_options.show_feedback') as feedback:
            window.show_feedback()
            feedback.assert_called_once_with(window,window.feedback)
        point = rfq_prices.PricePoint('invoice','2026-01-01','supplier','item',2,20000,
                                      rfq_prices.BASIS['none'],'2324','invoice','REF')
        window.references.set_data({item:rfq_prices.ItemReference(2,(point,),True)})
        self.assertIn('200.00',window.matrix.index(0,2).data())
        self.assertIn('2026-01-01',window.matrix.index(0,2).data())
        self.assertIn('50.00%',index.data())
        self.assertIn('37.50%',window.matrix.index(0,4).data())
        self.assertEqual(window.plan.payable,40000)
        with patch('morv.ui.rfq_references.PriceHistoryDialog') as history:
            window.references.open_history(window.proxy.index(0,2))
            self.assertEqual(history.call_args.kwargs['item_id'],item)
            history.return_value.exec.assert_called_once()
        for points in ((replace(point,basis=rfq_prices.BASIS['inclusive']),),
                       (point,replace(point,unit_price=21000))):
            window.references.set_data({item:rfq_prices.ItemReference(2,points,True)})
            self.assertNotIn('%',index.data())
        window.references.set_data({item:rfq_prices.ItemReference(2,(point,),True)})
        with patch.object(window.session,'can',return_value=False):
            window.references.check_access()
        self.assertNotIn('200.00',window.matrix.index(0,2).data())
        self.assertNotIn('%',index.data())
        self.assertEqual(self.f.con.total_changes,before)

    def test_advisory_selected_price_and_dot_match_actual_plan(self):
        from morv.core.rfq import QuoteLine
        from morv.infra import rfq
        from morv.ui.rfq_decision import DecisionDialog
        quote = rfq.save_quote(self.f.con,self.f.by,**self.f.args(lines=(
            QuoteLine(None,'old',10,100000,offered_item_id=self.f.f.items[0],dot='2324'),
            QuoteLine(None,'new',10,120000,offered_item_id=self.f.f.items[0],dot='2325'))))
        window = own_widget(self,DecisionDialog(self.session,((quote.offer_id,quote.revision_id),),advisory=True))
        window.show()
        self.assertTrue(wait_until(lambda:window.data is not None and window.ready_serial==window.serial))
        self.assertIn('من ',window.matrix.index(0,3).data())
        window.change_need(0,qty=4,year=2025,set_year=True)
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        self.assertEqual(window.plan.payable,480000)
        cell = window.matrix.index(0,3).data()
        self.assertIn('1,200.00',cell)
        self.assertIn('2325',cell)
        self.assertNotIn('1,000.00',cell)
        self.assertIn('✓',cell)

    def test_advisory_duplicate_plain_need_is_not_added(self):
        from morv.ui.rfq_decision import DecisionDialog
        window = own_widget(self,DecisionDialog(self.session,self.selection,advisory=True))
        window.show()
        self.assertTrue(wait_until(lambda:window.data is not None and window.ready_serial==window.serial))
        before = len(window.entries)
        entry = window.entries[0]
        window.add_need(entry['item_id'],'tire',entry['item']['name'])
        self.assertEqual(len(window.entries),before)
        window.change_need(0,year=2025,set_year=True)
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        window.add_need(entry['item_id'],'tire',entry['item']['name'])
        self.assertEqual(len(window.entries),before+1)

    def test_advisory_warning_free_plan_and_estimated_summary(self):
        from morv.core.rfq import QuoteLine, QuoteTerms
        from morv.infra import rfq
        from morv.ui.rfq_decision import DecisionDialog
        from PySide6.QtCore import Qt
        selection = []
        for i, (price, terms) in enumerate((
                (100000, QuoteTerms(price_mode='none',freight_scope='per_delivery',freight_amount=10000)),
                (110000, QuoteTerms(price_mode='none')))):
            quote = rfq.save_quote(self.f.con,self.f.by,**self.f.args(
                supplier_id=self.f.f.suppliers[i],terms=terms,
                lines=(QuoteLine(None,'lot',4,price,offered_item_id=self.f.f.items[0]),)))
            selection.append((quote.offer_id,quote.revision_id))
        window = own_widget(self,DecisionDialog(self.session,tuple(selection),advisory=True))
        window.show()
        self.assertTrue(wait_until(lambda:window.data is not None and window.ready_serial==window.serial))
        self.quantity(window,4)
        self.assertEqual(window.plan.payable,440000)
        self.assertFalse(window.plan.warnings)
        self.assertIn('تقديري',window.totals.index(0,3).data())
        self.assertIn('تسليم',window.totals.index(0,3).data(Qt.ItemDataRole.ToolTipRole))
        self.assertNotIn('تقديري',window.totals.index(0,4).data())
        self.assertIn('4,400.00',window.distributed_total.text())
        self.assertTrue(window.saving_total.isHidden())

    def test_advisory_terms_hide_empty_fields_but_keep_effective_conditions(self):
        from morv.core.rfq import Discount, OrderDiscount, QuoteTerms
        from morv.ui.rfq_decision_options import advisory_term_details
        from types import SimpleNamespace
        metadata = dict(reference='R1',issued='2026-12-01',expires='2026-12-15',
                        independence='historic evidence')
        offer = SimpleNamespace(terms=QuoteTerms(price_mode='none',freight_amount=5000))
        rows = dict(advisory_term_details(offer,metadata))
        self.assertEqual(set(rows), {'رقم عرض المورد','تاريخ العرض','صالح حتى','الضريبة','الشحن','توزيع الشحن'})
        self.assertIn('50.00',rows['الشحن'])
        self.assertNotIn('historic evidence',str(rows))
        offer.terms = QuoteTerms(price_mode='exclusive',invoice_discount=Discount('percent',500),
            freight_amount=5000,freight_taxable=True,freight_scope='per_delivery',
            free_freight_at=100000,minimum_order=10000,payment_days=15,lead_days=0,
            unmodeled_conditions='special condition',order_tiers=(OrderDiscount(1,10000,Discount('amount',500)),))
        rows = dict(advisory_term_details(offer,metadata))
        for label in ('خصم العرض','أساس الخصم','ضريبة الشحن','نطاق الشحن','شحن مجاني من',
                      'أساس حد الشحن','الحد الأدنى للطلب','أساس الحد الأدنى','مدة السداد',
                      'مدة التوريد','شروط تحتاج مراجعة','شريحة خصم'):
            self.assertIn(label,rows)
        self.assertIn('5.00%',rows['خصم العرض'])
        self.assertEqual(rows['شروط تحتاج مراجعة'],'special condition')

    def test_advisory_tax_amounts_use_one_row_per_plan(self):
        from morv.core.money import fmt
        from morv.core.text import ltr
        from morv.ui.rfq_decision import DecisionDialog
        from types import SimpleNamespace
        window = own_widget(self,DecisionDialog(self.session,self.selection,advisory=True))
        window.show()
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial and window.data is not None))
        single = SimpleNamespace(payable=3974610,economic=3486500)
        current = SimpleNamespace(payable=3800000,economic=3300000)
        window.result_card.show()
        self.assertTrue(window.show_advisory_amounts(single,current,True,True))
        self.app.processEvents()
        self.assertTrue(window.economic_heading.isVisible())
        self.assertEqual(window.single_total.text(),ltr(fmt(single.payable)))
        self.assertEqual(window.single_economic.text(),ltr(fmt(single.economic)))
        self.assertEqual(window.distributed_total.text(),ltr(fmt(current.payable)))
        self.assertEqual(window.distributed_economic.text(),ltr(fmt(current.economic)))
        self.assertEqual(window.single_total.geometry().right(),window.distributed_total.geometry().right())
        self.assertEqual(window.single_economic.geometry().right(),window.distributed_economic.geometry().right())
        self.assertTrue(window.show_advisory_amounts(single,single,False,False))
        self.assertIn('تقديري',window.single_total.text())
        plain = SimpleNamespace(payable=4560000,economic=4560000)
        self.assertFalse(window.show_advisory_amounts(plain,plain,True,True))
        self.assertTrue(window.economic_heading.isHidden())

    def test_need_is_not_supplier_availability_and_prices_are_read_only(self):
        from PySide6.QtCore import Qt
        window = self.dialog()
        self.assertEqual([r['qty'] for r in window.entries],[0])
        self.assertFalse(window.approve_button.isEnabled())
        self.quantity(window,4)
        self.assertEqual(window.data.needs[0].qty,4)
        self.assertFalse(window.matrix.setData(window.matrix.index(0,3),'12.00',Qt.ItemDataRole.EditRole))
        self.assertIsNone(window.saved)

    def test_prices_visible_without_need_but_no_ranking_or_editing(self):
        from PySide6.QtCore import Qt
        window = self.dialog()
        index = window.matrix.index(0,3)
        self.assertIn('125.00',index.data())
        self.assertIn('10',index.data())
        self.assertIsNone(index.data(Qt.ItemDataRole.BackgroundRole))
        self.assertFalse(window.matrix.flags(index) & Qt.ItemFlag.ItemIsEditable)
        self.assertEqual(window.picks,{})
        self.assertFalse(window.approve_button.isEnabled())
        self.assertEqual(window.entries[0]['qty'],0)

    def test_single_offer_uses_explicit_need_and_manual_approval(self):
        from morv.ui.rfq_decision import DecisionDialog
        window = own_widget(self,DecisionDialog(self.session,self.selection[:1]))
        window.show()
        self.assertTrue(wait_until(lambda:window.data is not None))
        self.assertEqual(window.entries[0]['qty'],0)
        self.assertTrue(window.suggest_button.isHidden())
        self.assertFalse(window.approve_button.isEnabled())
        self.quantity(window,4)
        window.best_button.click()
        self.assertTrue(wait_until(lambda:window.plan is not None and window.ready_serial==window.serial))
        self.assertEqual(window.method,'manual')
        self.assertEqual(window.plan.payable,50000)
        self.assertFalse(window.approve_button.isEnabled())
        window.reason.setText('شراء مباشر من المورد')
        self.assertTrue(window.approve_button.isEnabled())
        before = self.f.con.execute('SELECT count(*) FROM purchase_invoices').fetchone()[0]
        window.approve()
        self.assertIsNotNone(window.saved)
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM purchase_invoices').fetchone()[0],before)

    def test_edit_supplier_offer_from_comparison_invalidates_old_plan(self):
        from PySide6.QtCore import QTimer
        from unittest.mock import patch
        from morv.ui.rfq_dialogs import QuoteDialog
        window = self.dialog()
        self.quantity(window,4)
        window.best_button.click()
        self.assertTrue(wait_until(lambda:window.approve_button.isEnabled()))
        previous = window.data.token
        window.table.view.setCurrentIndex(window.proxy.index(0,3))
        outcomes = []
        errors = []
        def edit():
            modal = self.app.activeModalWidget()
            try:
                if isinstance(modal,QuoteDialog):
                    outcomes.append(modal.original['id'])
                    self.assertTrue(modal.line_model.setData(modal.line_model.index(0,1),'2'))
                    with patch('morv.ui.rfq_dialogs.ask',return_value=True):
                        modal.save()
                    self.assertIsNotNone(modal.saved)
            except BaseException as error:
                errors.append(error)
            finally:
                from shiboken6 import isValid
                if modal is not None and isValid(modal) and modal.isVisible():
                    modal.reject()
        QTimer.singleShot(0,edit)
        window.edit_supplier_offer()
        if errors:
            raise errors[0]
        self.assertEqual(outcomes,[self.a.revision_id])
        self.assertFalse(window.approve_button.isEnabled())
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        self.assertNotEqual(window.data.token,previous)
        self.assertEqual(window.data.offers[0].lines[0].available_qty,2)
        self.assertEqual(window.picks,{})
        self.assertEqual(window.matches,{})
        self.assertIsNone(window.saved)


    def test_best_plan_has_visible_supplier_item_quantity_and_no_preapproval_posting(self):
        window = self.dialog()
        self.quantity(window,4)
        before = self.f.con.total_changes
        window.best_button.click()
        self.assertTrue(wait_until(lambda:window.plan is not None and window.ready_serial==window.serial))
        self.assertTrue(window.plan.complete)
        self.assertEqual(window.plan.economic,50000)
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor
        from morv.ui import theme
        self.assertTrue(window.best_button.isChecked())
        self.assertFalse(window.suggest_button.isChecked())
        for col in (3,4):
            index = window.matrix.index(0,col)
            chosen = 'شراء: ' in index.data()
            self.assertEqual(index.data(Qt.ItemDataRole.BackgroundRole),
                             QColor(theme.current_colors()['success_soft']) if chosen else None)
        self.assertEqual(sum('شراء: ' in window.matrix.index(0,col).data() for col in (3,4)),1)
        self.assertEqual(window.plan_model.rowCount(),1)
        self.assertIn('Supplier',window.plan_model.rows[0][0])
        self.assertEqual(window.plan_model.rows[0][2],'4')
        self.assertEqual(sum(r[4] for r in window.plan_model.rows), window.plan.economic)
        self.assertEqual(sum(r[5] for r in window.plan_model.rows), window.plan.payable)
        self.assertTrue(window.financial_button.isEnabled())
        self.assertIn('توفير اقتصادي', window.legend.text())
        rows = window.financial_rows()
        self.assertEqual(sum(r[3].qty for r in rows), 4)
        self.assertEqual(sum(r[3].economic for r in rows), window.plan.economic)
        self.assertEqual(sum(r[3].payable for r in rows), window.plan.payable)
        self.assertEqual(self.f.con.total_changes,before)
        self.assertTrue(window.approve_button.isEnabled())
        window.approve()
        self.assertIsNotNone(window.saved)
        self.assertIsNone(self.f.con.execute('SELECT request_id FROM rfq_awards WHERE id=?',(window.saved.award_id,)).fetchone()[0])

    def test_savings_and_financial_details_clear_when_plan_is_invalidated(self):
        window = self.dialog()
        self.quantity(window,4)
        window.best_button.click()
        self.assertTrue(wait_until(lambda:window.plan is not None and window.ready_serial==window.serial))
        self.assertTrue(window.financial_button.isEnabled())
        self.assertIn('توفير اقتصادي', window.legend.text())
        window.invalidate('manual')
        self.assertFalse(window.financial_button.isEnabled())
        self.assertEqual(window.plan_model.rowCount(),0)
        self.assertNotIn('توفير اقتصادي', window.legend.text())
        self.assertEqual(window.financial_rows(), ())

    def test_dot_age_warning_is_relative_and_does_not_change_plan(self):
        from morv.infra import rfq
        quote=rfq.get_quote(self.f.con,self.f.by,self.a.revision_id)
        changed=rfq.save_quote(self.f.con,self.f.by,**self.f.args(
            offer_id=self.a.offer_id,expected_quote=self.a.revision_id,
            reason='older lot',lines=(replace(quote['lines'][0],dot='2323'),)))
        self.selection=((changed.offer_id,changed.revision_id),self.selection[1])
        window=self.dialog()
        self.assertIn('أقدم',window.matrix.index(0,3).data())
        self.assertNotIn('أقدم',window.matrix.index(0,4).data())
        self.assertIsNone(window.plan)

    def test_pending_need_edit_and_external_revision_prevent_approval(self):
        from PySide6.QtCore import Qt
        from morv.infra import rfq
        window = self.dialog()
        self.quantity(window,4)
        window.best_button.click()
        self.assertTrue(wait_until(lambda:window.approve_button.isEnabled()))
        window.matrix.setData(window.matrix.index(0,1),3,Qt.ItemDataRole.EditRole)
        self.assertFalse(window.approve_button.isEnabled())
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        window.best_button.click()
        self.assertTrue(wait_until(lambda:window.approve_button.isEnabled()))
        original = rfq.get_quote(self.f.con,self.f.by,self.a.revision_id)
        rfq.save_quote(self.f.con,self.f.by,**self.f.args(offer_id=self.a.offer_id,expected_quote=self.a.revision_id,
            reason='supplier changed',lines=(replace(original['lines'][0],unit_price=15000),)))
        window.approve()
        self.assertIsNone(window.saved)
        self.assertFalse(window.approve_button.isEnabled())
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM rfq_awards').fetchone()[0],0)

    def test_keyboard_quantity_commit_does_not_trigger_a_purchase_action(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest, QSignalSpy
        window = self.dialog()
        index = window.proxy.index(0,1)
        QTest.mouseClick(window.table.fixed.viewport(),Qt.MouseButton.LeftButton,
                         pos=window.table.fixed.visualRect(index).center())
        self.assertTrue(wait_until(lambda:window.need_editor.active_editor is not None))
        editor = window.need_editor.active_editor
        spy = QSignalSpy(window.best_button.clicked)
        approve = QSignalSpy(window.approve_button.clicked)
        QTest.keyClick(editor,Qt.Key.Key_A,Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(editor,'4')
        QTest.keyClick(editor,Qt.Key.Key_Return)
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial and window.entries[0]['qty']==4))
        self.assertEqual((spy.count(),approve.count()),(0,0))
        self.assertIsNone(window.saved)

    def test_manual_shortfall_needs_explicit_acknowledgement_and_reason(self):
        from PySide6.QtCore import Qt
        window = self.dialog()
        self.quantity(window,4)
        window.matrix.setData(window.matrix.index(0,3),2,Qt.ItemDataRole.EditRole)
        self.assertTrue(wait_until(lambda:window.plan is not None and window.ready_serial==window.serial))
        self.assertFalse(window.plan.complete)
        window.reason.setText('buy available quantity only')
        self.assertFalse(window.approve_button.isEnabled())
        window.shortfall.setChecked(True)
        self.assertTrue(window.approve_button.isEnabled())
        window.reason.clear()
        self.assertFalse(window.approve_button.isEnabled())
        window.reason.setText('explicit partial decision')
        window.approve()
        self.assertIsNotNone(window.saved)
        self.assertEqual(self.f.con.execute('SELECT sum(qty) FROM rfq_award_lines').fetchone()[0],2)

    def test_need_indices_do_not_silently_reassign_an_explicit_alternative(self):
        from PySide6.QtCore import Qt
        window = self.dialog()
        self.quantity(window,2)
        window.add_need(self.f.f.items[0],'tire','another DOT requirement')
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        window.matrix.setData(window.matrix.index(1,1),3,Qt.ItemDataRole.EditRole)
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        lid = next(iter(window.data.sources))
        window.matches[lid] = 2
        window.invalidate('manual')
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        window.change_need(0,qty=0)
        self.assertEqual(window.matches,{lid:1})
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        self.assertEqual(dict(window.data.matches)[lid],1)
        self.assertEqual(len(window.data.matches),2)
        self.assertEqual({target for _,target in window.data.matches},{1})


    def in_modal(self, window, open_dialog, action):
        from PySide6.QtCore import QTimer
        errors = []

        def act():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsNotNone(dialog)
                action(dialog)
            except BaseException as error:
                errors.append(error)
            finally:
                from shiboken6 import isValid
                if dialog is not None and isValid(dialog) and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0,window,act)
        open_dialog()
        if errors:
            raise errors[0]

    def test_direct_advisory_cell_and_header_switch_without_dialog_or_writes(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from morv.core.rfq import QuoteLine
        from morv.infra import rfq
        from morv.ui.rfq_decision import DecisionDialog
        from morv.ui import rfq_decision_options
        tire, battery = self.f.f.items[:2]
        selection = []
        for i, lines in enumerate((
                (QuoteLine(None,'tire',10,10000,offered_item_id=tire),
                 QuoteLine(None,'battery',10,20000,offered_item_id=battery)),
                (QuoteLine(None,'tire-a',2,12500,offered_item_id=tire),
                 QuoteLine(None,'tire-b',2,12500,offered_item_id=tire),
                 QuoteLine(None,'battery',10,10000,offered_item_id=battery)),
                (QuoteLine(None,'tire',1,15000,offered_item_id=tire),
                 QuoteLine(None,'battery',10,25000,offered_item_id=battery)))):
            saved = rfq.save_quote(self.f.con,self.f.by,**self.f.args(
                supplier_id=self.f.f.suppliers[i],reference=f'direct-{i}',lines=lines))
            selection.append((saved.offer_id,saved.revision_id))
        window = own_widget(self,DecisionDialog(self.session,tuple(selection),advisory=True))
        window.show()
        self.assertTrue(wait_until(lambda:window.data is not None and window.ready_serial==window.serial))
        self.assertNotIn('اختيار الدفعات والكميات',window.advisory_actions)
        window.table.fixed.setCurrentIndex(window.proxy.index(0,0))
        window.update_advisory_options()
        self.assertFalse(window.advisory_actions['شروط العرض المحدد'].isVisible())
        self.assertFalse(window.advisory_actions['تعديل عرض المورد المحدد'].isVisible())
        unchecked = window.matrix.headerData(3,Qt.Orientation.Horizontal,Qt.ItemDataRole.DecorationRole)
        self.assertFalse(unchecked.isNull())
        self.assertEqual(window.matrix.headerData(3,Qt.Orientation.Horizontal,Qt.ItemDataRole.CheckStateRole),
                         Qt.CheckState.Unchecked)
        self.assertFalse(hasattr(rfq_decision_options,'choose_lots'))
        for row,entry in enumerate(window.entries):
            window.change_need(row,qty=4 if entry['item_id']==tire else 2)
            self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        self.assertEqual(window.plan.payable,60000)
        before = self.f.con.total_changes
        row = next(i for i,e in enumerate(window.entries) if e['item_id']==tire)
        def click(col):
            index = window.proxy.index(row,col)
            window.table.view.scrollTo(index)
            QTest.mouseClick(window.table.view.viewport(),Qt.MouseButton.LeftButton,
                             pos=window.table.view.visualRect(index).center())
            self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
            self.assertIn(self.app.activeModalWidget(),(None,window))
        click(4)
        self.assertEqual(window.plan.payable,70000)
        self.assertEqual(len([p for p in window.plan.picks if p.offer_index==1]),3)
        previous = dict(window.picks)
        click(5)
        self.assertEqual(window.picks,previous)
        self.assertIn('بقي الاختيار السابق',window.feedback)
        self.assertIsNone(window.status)
        self.assertTrue(window.notice.isVisibleTo(window))
        self.assertIn('بقي الاختيار السابق',window.notice.text())
        header = window.table.view.horizontalHeader()
        x = header.sectionViewportPosition(3)+header.sectionSize(3)//2
        QTest.mouseClick(header.viewport(),Qt.MouseButton.LeftButton,pos=QPoint(x,header.height()//2))
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        self.assertEqual(window.plan.payable,80000)
        self.assertTrue(all(p.offer_index==0 for p in window.plan.picks))
        self.assertNotIn('☑',window.matrix.headerData(3,Qt.Orientation.Horizontal))
        self.assertEqual(window.matrix.headerData(3,Qt.Orientation.Horizontal,Qt.ItemDataRole.CheckStateRole),
                         Qt.CheckState.Checked)
        checked = window.matrix.headerData(3,Qt.Orientation.Horizontal,Qt.ItemDataRole.DecorationRole)
        self.assertFalse(checked.isNull())
        self.assertNotEqual(checked.pixmap(16,16).toImage(),unchecked.pixmap(16,16).toImage())
        self.assertEqual(window.selected_offer_index(),0)
        window.update_advisory_options()
        self.assertTrue(window.advisory_actions['شروط العرض المحدد'].isVisible())
        self.assertTrue(window.advisory_actions['تعديل عرض المورد المحدد'].isVisible())
        self.assertTrue(window.notice.isHidden())
        window.reload_button.click()
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        self.assertEqual(window.plan.payable,60000)
        self.assertEqual(self.f.con.total_changes,before)

    def test_need_requirements_cancel_and_apply_are_draft_only(self):
        from PySide6.QtWidgets import QAbstractButton,QPlainTextEdit
        from morv.ui.rfq_decision_options import edit_need
        window = self.dialog()
        self.quantity(window,4)
        before = self.f.con.total_changes

        def cancel(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText('discarded draft')
            dialog.reject()

        self.in_modal(window,lambda:edit_need(window,0),cancel)
        self.assertEqual(window.entries[0].get('notes',''),'')

        def apply(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText('approved draft requirement')
            next(b for b in dialog.findChildren(QAbstractButton) if b.text()=='تطبيق').click()

        self.in_modal(window,lambda:edit_need(window,0),apply)
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        self.assertEqual(window.entries[0]['notes'],'approved draft requirement')
        self.assertEqual(self.f.con.total_changes,before)
        self.assertFalse(window.approve_button.isEnabled())

    def test_offer_history_loads_canonical_award_and_cancel_preserves_sources(self):
        from morv.infra import rfq_comparison,rfq_awards
        from morv.ui.rfq_award_history import CancelPlanDialog,OfferAwardsDialog
        data = rfq_comparison.load(self.f.con,self.f.by,self.selection,((self.f.f.items[0],4,None),))
        saved = rfq_comparison.approve(self.f.con,self.f.by,selection=self.selection,
            needs=((self.f.f.items[0],4,None),),expected_token=data.token,request_key=self.f.f.key(),
            method='manual',picks=((data.offers[0].line_ids[0],4),),reason='manual choice')
        history = own_widget(self,OfferAwardsDialog(self.session,self.a.offer_id))
        history.show()
        self.assertTrue(wait_until(lambda:history.model.rowCount()==1))
        self.assertEqual(history.model.rows[0].key,saved.award_id)
        cancel = own_widget(self,CancelPlanDialog(self.session,saved.award_id))
        cancel.reason.setText('release unreceived plan')
        cancel.save()
        self.assertTrue(cancel.saved)
        awards = rfq_awards.get_awards(self.f.con,self.f.by,offer_id=self.a.offer_id)
        self.assertEqual(sum(line['remaining'] for line in awards[0]['lines']),0)
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM supplier_quote_revisions').fetchone()[0],2)


    def test_multiline_warnings_keep_compact_status_and_full_details(self):
        window = self.dialog()
        text = 'manual decision\nWarnings:\nfirst requirement\nsecond requirement'
        window.set_feedback(text)
        self.assertNotIn('\n',window.status.text())
        self.assertIn('2',window.status.text())
        self.assertEqual(window.feedback,text)
        self.assertEqual(window.status.toolTip(),text)
        window.search_button.setChecked(True)
        window.resize(window.width()-1,window.height())
        self.app.processEvents()
        self.assertFalse(window.table.summary.isVisible())

    def test_request_selector_requires_explicit_business_identity(self):
        from PySide6.QtCore import QItemSelectionModel
        from morv.core.rfq import RequestLine
        from morv.infra import rfq
        from morv.ui.rfq_decision_options import RequestNeedsDialog
        saved = rfq.save_request(self.f.con,self.f.by,request_key=self.f.f.key(),
            issued=self.f.f.issued,expires=self.f.f.expires,
            lines=(RequestLine('needed',self.f.f.items[0],3),),supplier_ids=self.f.f.suppliers)
        dialog = own_widget(self,RequestNeedsDialog(self.session))
        dialog.show()
        self.assertTrue(wait_until(lambda:dialog.model.rowCount()==1))
        dialog.accept()
        self.assertIsNone(dialog.selected_request)
        index = dialog.proxy.index(0,0)
        dialog.view.selectionModel().select(index,QItemSelectionModel.SelectionFlag.ClearAndSelect |
            QItemSelectionModel.SelectionFlag.Rows)
        dialog.accept()
        self.assertEqual(dialog.selected_request,(saved.request_id,saved.revision_id))


    def test_write_failure_retains_draft_and_retry_creates_one_award(self):
        window = self.dialog()
        self.quantity(window,4)
        window.best_button.click()
        self.assertTrue(wait_until(lambda:window.approve_button.isEnabled()))
        chosen = dict(window.picks)
        self.f.con.execute("CREATE TEMP TRIGGER fail_decision_write BEFORE INSERT ON rfq_award_lines "
                           "BEGIN SELECT RAISE(ABORT,'simulated write failure'); END")
        window.approve()
        self.assertIsNone(window.saved)
        self.assertEqual(window.picks,chosen)
        self.assertEqual(window.entries[0]['qty'],4)
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM comparison_cycles').fetchone()[0],0)
        self.assertFalse(window.approve_button.isEnabled())
        self.f.con.execute('DROP TRIGGER fail_decision_write')
        window.invalidate('manual')
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        window.reason.setText('retry the reviewed plan')
        self.assertTrue(window.approve_button.isEnabled())
        window.approve()
        self.assertIsNotNone(window.saved)
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM rfq_awards').fetchone()[0],1)

    def test_real_comparison_reader_uses_private_connection_off_ui_thread(self):
        import threading
        from unittest.mock import patch
        from morv.infra import rfq_comparison
        from morv.ui import workers
        window = self.dialog()
        previous = workers.SYNC
        self.addCleanup(setattr,workers,'SYNC',previous)
        workers.SYNC = False
        observed = []
        original = rfq_comparison.load

        def read(con, *args, **kwargs):
            observed.append((threading.get_ident(),con is self.f.con))
            return original(con,*args,**kwargs)

        with patch('morv.ui.rfq_decision.rfq_comparison.load',side_effect=read):
            self.quantity(window,4)
        self.assertEqual(len(observed),1)
        self.assertNotEqual(observed[0][0],threading.get_ident())
        self.assertFalse(observed[0][1])

    def test_coalesced_invalidations_discard_old_comparison_without_parallel_reader(self):
        from unittest.mock import patch
        window = self.dialog()
        callbacks = []
        with patch('morv.ui.rfq_decision.run_async',
                   side_effect=lambda fn,done,owner,con:callbacks.append((fn,done))):
            window.change_need(0,qty=4)
            self.app.processEvents()
            self.assertEqual(len(callbacks),1)
            window.change_need(0,qty=3)
            window.change_need(0,qty=2)
            self.app.processEvents()
            self.assertEqual(len(callbacks),1)
            callbacks[0][1](callbacks[0][0](self.f.con),'')
            self.assertFalse(window.approve_button.isEnabled())
            self.app.processEvents()
            self.assertEqual(len(callbacks),2)
            callbacks[1][1](callbacks[1][0](self.f.con),'')
        self.assertEqual(window.data.needs[0].qty,2)
        self.assertEqual(window.ready_serial,window.serial)
        self.assertFalse(window.running)

    def test_padded_text_requirements_keep_canonical_supplier_matches(self):
        window = self.dialog()
        self.quantity(window,4)
        window.change_need(0,notes='  warranty requirement\n ')
        self.assertTrue(wait_until(lambda:window.ready_serial==window.serial))
        self.assertEqual(window.data.needs[0].notes,'warranty requirement')
        self.assertIsNotNone(window.matrix.need(0))
        self.assertEqual(len(window.matrix.lines(window.matrix.index(0,3))),1)
        self.assertEqual(window.entries[0]['notes'],'  warranty requirement\n ')
