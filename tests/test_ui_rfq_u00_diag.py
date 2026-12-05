"""Diagnostic-only reproduction of supplier offer entry and zero-need comparison behavior."""
from dataclasses import replace
import unittest

from morv.core.money import fmt
from morv.infra import rfq, supplier_offers
from tests import test_supplier_offers as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until


@require_qt()
class RfqU00Diagnostic(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session

        self.f = fixtures.SupplierOffersTest(
            'test_standalone_save_replay_multiple_offers_and_no_fake_request_or_posting')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.app = get_app()
        theme.load_bundled_fonts()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session = Session(self.f.con, self.f.by)

    def quote(self, revision=None):
        from morv.ui.rfq_dialogs import QuoteDialog

        window = own_widget(self, QuoteDialog(self.session, None, revision))
        window.show()
        self.app.processEvents()
        return window

    def test_tax_input_gate_and_automatic_refresh(self):
        window = self.quote()
        window.pick_supplier((self.f.f.suppliers[0], 'Supplier 0'))
        window.price_mode.setCurrentIndex(window.price_mode.findData('none'))
        window.item_search.pick(self.f.f.items[0], 'tire', 'Tire 0')
        window.qty.setText('2')
        window.price.setText('114.00')
        window.dot.setText('2324')
        window.add_line()
        self.assertEqual(len(window.lines), 1)
        self.assertTrue(wait_until(lambda: not window.totals.isHidden()))
        for mode in ('inclusive', 'exclusive'):
            with self.subTest(mode=mode):
                window.price_mode.setCurrentIndex(window.price_mode.findData(mode))
                self.assertTrue(wait_until(lambda: window.totals.isHidden()))
                self.assertIn('حدد نسبة الضريبة وقابلية خصمها', window.summary.text())
        window.price_mode.setCurrentIndex(window.price_mode.findData('inclusive'))
        window.edit_line(window.line_model.index(0, 0))
        window.tax_rate.setText('14')
        window.deductible.setCurrentIndex(window.deductible.findData(True))
        window.add_line()
        self.assertTrue(wait_until(lambda: not window.totals.isHidden()
                                   and fmt(22800) in window.summary_labels[5].text()))
        window.price_mode.setCurrentIndex(window.price_mode.findData('exclusive'))
        self.assertTrue(wait_until(lambda: not window.totals.isHidden()
                                   and fmt(25992) in window.summary_labels[5].text()))

    def test_saved_edit_has_two_independent_save_gates(self):
        first = rfq.save_quote(self.f.con, self.f.by, **self.f.args())
        window = self.quote(first.revision_id)
        window.edit_line(window.line_model.index(0, 0))
        window.price.setText('150')
        window.qty.setText('8')
        window.save()
        self.assertIsNone(window.saved)
        self.assertIn('أضف السطر الجاري', window.notice.text())
        window.add_line()
        window.save()
        self.assertIsNone(window.saved)
        self.assertIn('اكتب سبب تعديل العرض', window.notice.text())
        self.assertTrue(window.terms_dialog.isAncestorOf(window.reason))
        window.reason.setText('supplier change')
        window.save()
        self.assertIsNotNone(window.saved)
        current = supplier_offers.get_offer(self.f.con, self.f.by, first.offer_id)
        old = rfq.get_quote(self.f.con, self.f.by, first.revision_id)
        self.assertEqual((current['lines'][0].unit_price, current['lines'][0].available_qty),
                         (15000, 8))
        self.assertEqual((old['lines'][0].unit_price, old['lines'][0].available_qty), (12500, 10))

    def test_zero_need_masks_loaded_offer_prices(self):
        from PySide6.QtCore import Qt
        from morv.ui.rfq_decision import DecisionDialog

        first = rfq.save_quote(self.f.con, self.f.by, **self.f.args())
        args = self.f.args(supplier_id=self.f.f.suppliers[1], reference='B')
        args['lines'] = (replace(args['lines'][0], unit_price=15000),)
        second = rfq.save_quote(self.f.con, self.f.by, **args)
        selection = ((first.offer_id, first.revision_id), (second.offer_id, second.revision_id))
        window = own_widget(self, DecisionDialog(self.session, selection))
        window.show()
        self.assertTrue(wait_until(lambda: window.data is not None))
        self.assertEqual([entry['qty'] for entry in window.entries], [0])
        self.assertEqual(sorted(source['line'].unit_price for source in window.data.sources.values()),
                         [12500, 15000])
        for column in (3, 4):
            self.assertIn('حدد الكمية المطلوبة', window.matrix.data(window.matrix.index(0, column)))
        self.assertFalse(window.approve_button.isEnabled())
        self.assertTrue(window.matrix.setData(window.matrix.index(0, 1), 2, Qt.ItemDataRole.EditRole))
        self.assertTrue(wait_until(lambda: window.ready_serial == window.serial))
        for column, price in ((3, 12500), (4, 15000)):
            self.assertIn(fmt(price), window.matrix.data(window.matrix.index(0, column)))
        self.assertIsNone(window.saved)
