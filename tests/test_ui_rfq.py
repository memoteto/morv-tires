"""RFQ input round trips, stable actions, sequential prices and existing purchase navigation."""
import unittest

from tests.qt_app import get_app, own_widget, assert_no_widget_leaks, require_qt, wait_until
from tests import test_rfq as fixtures


@require_qt()
class RfqUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui.session import Session
        self.fixture = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.app = get_app()
        assert_no_widget_leaks(self)
        self.session = Session(self.fixture.con, self.fixture.admin)

    def own(self, widget):
        return own_widget(self, widget)

    def test_request_multiselect_add_edit_and_save(self):
        from morv.ui.rfq_dialogs import RequestDialog
        from morv.infra import rfq, suppliers
        dlg = self.own(RequestDialog(self.session))
        for sid in self.fixture.suppliers[:3]:
            sup = suppliers.get(self.session.con,sid)
            dlg.parties.add_party((sid,sup.name,sup.mobile))
        self.assertEqual(len(dlg.parties.selected_ids()),3)
        dlg._add_row(self.fixture.items[0],'tire','Tire')
        dlg.qty.setText('7')
        dlg.add_line()
        dlg.save()
        self.assertIsNotNone(dlg.saved,dlg.notice.text())
        saved = rfq.get_request(self.session.con,self.session.user,dlg.saved.request_id)
        self.assertEqual(saved['lines'][0]['qty'],7)
        edit = self.own(RequestDialog(self.session,dlg.saved.request_id))
        edit.reason.setText('quantity revision')
        edit.edit_line(edit.line_model.index(0,0))
        edit.qty.setText('8')
        edit.add_line()
        edit.save()
        self.assertEqual(edit.saved.revision_no,2)

    def test_quote_sequential_prices_unknown_price_and_header_roundtrip(self):
        from morv.ui.rfq_dialogs import QuoteDialog
        from morv.infra import rfq
        saved = self.fixture.request()
        dlg = self.own(QuoteDialog(self.session,saved.request_id))
        dlg.price_mode.setCurrentIndex(dlg.price_mode.findData('none'))
        dlg.price.setText('100.00')
        dlg.add_line()
        self.assertEqual(dlg.request_line.currentIndex(),1)
        dlg.price.clear()
        dlg.add_line()
        dlg.term_editors['freight_amount'][0].setText('15.00')
        dlg.save()
        self.assertIsNotNone(dlg.saved,dlg.notice.text())
        quote = rfq.get_quote(self.session.con,self.session.user,dlg.saved.revision_id)
        self.assertEqual(quote['lines'][0].unit_price,10000)
        self.assertIsNone(quote['lines'][1].unit_price)
        self.assertEqual(quote['terms'].freight_amount,1500)
        edit = self.own(QuoteDialog(self.session,saved.request_id,dlg.saved.revision_id))
        edit.reason.setText('supplier revised quote')
        edit.save()
        self.assertEqual(edit.saved.revision_no,2)

    def test_enter_adds_exactly_one_price_and_keeps_dialog_open(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui.rfq_dialogs import QuoteDialog
        saved = self.fixture.request()
        dlg = self.own(QuoteDialog(self.session,saved.request_id))
        dlg.show()
        dlg.price.setFocus()
        self.assertTrue(wait_until(dlg.price.hasFocus))
        QTest.keyClicks(dlg.price,'123.45')
        QTest.keyClick(dlg.price,Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(len(dlg.lines),1)
        self.assertEqual(dlg.lines[0].unit_price,12345)
        self.assertEqual(dlg.request_line.currentIndex(),1)
        self.assertIsNone(dlg.saved)
        self.assertTrue(dlg.isVisible())

    def test_advanced_rules_and_revised_lines_keep_values(self):
        from morv.core.rfq import QuantityPrice,OrderDiscount,Discount
        from morv.infra import rfq
        from morv.ui.rfq_dialogs import QuoteDialog,TierDialog
        saved = self.fixture.request()
        dlg = self.own(QuoteDialog(self.session,saved.request_id))
        dlg.price_mode.setCurrentIndex(dlg.price_mode.findData('none'))
        dlg.line_tiers = (QuantityPrice(5,9000),)
        dlg.price.setText('100')
        dlg.add_line()
        dlg.terms = __import__('dataclasses').replace(dlg.terms,
            order_tiers=(OrderDiscount(10000,1,Discount('percent',500)),))
        dlg.advanced_toggle.setChecked(True)
        dlg.term_editors['payment_days'][0].setText('30')
        dlg.advanced_toggle.setChecked(False)
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        edit = self.own(QuoteDialog(self.session,saved.request_id,dlg.saved.revision_id))
        edit.edit_line(edit.line_model.index(0,0))
        self.assertEqual(edit.line_tiers,(QuantityPrice(5,9000),))
        edit.price.setText('105')
        edit.add_line()
        edit.reason.setText('supplier updated')
        edit.save()
        result = rfq.get_quote(self.session.con,self.session.user,edit.saved.revision_id)
        self.assertEqual(result['terms'].payment_days,30)
        self.assertEqual(result['terms'].order_tiers,dlg.terms.order_tiers)
        self.assertEqual(result['lines'][0].tiers,(QuantityPrice(5,9000),))
        tiers = self.own(TierDialog((),quantity=True,mode='all_units',parent=None))
        tiers.minimum_qty.setText('5')
        tiers.amount.setText('90')
        tiers.add_line()
        self.assertEqual(tiers.tiers,[QuantityPrice(5,9000)])
        tiers.save()

    def test_request_and_quote_actions_are_visible_on_small_screen(self):
        from PySide6.QtCore import QRect
        from morv.ui.rfq_dialogs import RequestDialog,QuoteDialog
        saved = self.fixture.request()
        for factory in (lambda:RequestDialog(self.session), lambda:QuoteDialog(self.session,saved.request_id)):
            dlg = self.own(factory())
            dlg._apply_screen_limits(type("Screen", (), {"availableGeometry": lambda self: QRect(0,0,1093,614)})())
            dlg.show()
            self.assertTrue(wait_until(lambda dlg=dlg:dlg.add_button.isVisible()))
            self.app.processEvents()
            origin = dlg.add_button.mapTo(dlg,dlg.add_button.rect().topLeft())
            self.assertTrue(dlg.rect().contains(QRect(origin,dlg.add_button.size())))

    def test_purchase_tab_is_lazy_and_existing_invoice_navigation_is_preserved(self):
        from morv.ui.purchases_page import PurchasesPage
        page = self.own(PurchasesPage(self.session))
        self.assertIsNone(page.rfq_page)
        changed = []
        page.currentChanged.connect(changed.append)
        page.tabs.setCurrentIndex(1)
        self.assertTrue(changed, 'Shell must refresh its header when the purchase tab changes')
        self.assertIsNotNone(page.rfq_page)
        self.assertTrue(wait_until(lambda:page.rfq_page.model.rowCount()==0))
        page.open_form()
        self.assertIs(page.currentWidget(),page.form_page)
        page.back_to_list()
        self.assertIs(page.currentWidget(),page.list_page)
