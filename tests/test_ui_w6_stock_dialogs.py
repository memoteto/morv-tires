"""W6.4 regressions for central DOT and inventory dialog fields."""
import unittest

from tests import test_ui_stock_adjustments
from tests.qt_app import assert_no_widget_leaks, own_widget, require_qt


@require_qt()
class StockCentralDialogsTest(unittest.TestCase):
    item = test_ui_stock_adjustments.StockAdjustmentDialogsUiTest.item

    def setUp(self):
        from morv.ui import theme

        test_ui_stock_adjustments.StockAdjustmentDialogsUiTest.setUp(self)
        assert_no_widget_leaks(self)
        self.addCleanup(theme.apply, self.app)

    def check_fields(self, dlg, editors):
        from PySide6.QtWidgets import QLabel

        from morv.ui.widgets import Field

        for editor in editors:
            wrapper = editor.parentWidget()
            self.assertIsInstance(wrapper, Field)
            label = wrapper.findChild(QLabel, "fieldLabel")
            self.assertIsNotNone(label)
            self.assertTrue(label.isVisible())
            self.assertLess(label.geometry().bottom(), editor.geometry().top())
        self.assertTrue(dlg.footer.isVisible())
        self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())

    def test_dot_override_reason_uses_central_field(self):
        from PySide6.QtTest import QTest

        from PySide6.QtCore import Qt

        from morv.infra import users
        from morv.ui import theme
        from morv.ui.dot_pick_dialog import DotPickDialog

        users.set_permission(self.con, self.admin, self.admin.id, "stock.pick_lot", True)
        lots = [(1, "old", "2324", 4, 4), (2, "new", "2424", 3, 3)]
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, DotPickDialog(
                    self.session, lots, {1: 4, 2: 3}, 2, 1, lambda _lot: 150000, "طلب العميل"))
                dlg.show()
                QTest.qWait(100)
                self.assertTrue(dlg.reason_row.isVisible())
                self.assertEqual(dlg.reason.text(), "طلب العميل")
                self.check_fields(dlg, [dlg.reason])
                self.assertEqual([i.row() for i in dlg.view.selectionModel().selectedRows()], [1])
                QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton,
                                 pos=dlg.view.visualRect(dlg.model.index(0, 0)).center())
                QTest.qWait(100)
                self.assertFalse(dlg.reason_row.isVisible())
                QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton,
                                 pos=dlg.view.visualRect(dlg.model.index(1, 0)).center())
                QTest.qWait(100)
                self.assertTrue(dlg.reason_row.isVisible())
                self.assertEqual(dlg.reason.text(), "طلب العميل")
                dlg.save()
                self.assertEqual((dlg.result_lot, dlg.result_reason), (2, "طلب العميل"))

    def test_adjustment_fields_and_review_gate(self):
        from PySide6.QtTest import QTest

        from morv.ui import theme
        from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog
        from morv.ui.tokens import LAYOUT

        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, StockAdjustmentDialog(self.session, self.tire))
                dlg.show()
                QTest.qWait(100)
                self.assertFalse(dlg.post_btn.isEnabled())
                self.check_fields(dlg, [dlg.item, dlg.direction, dlg.qty, dlg.dot,
                                        dlg.cost, dlg.reason, dlg.date])
                self.assertEqual(dlg._preferred_width, LAYOUT["modal_medium_width"])
                dlg.qty.setText("2")
                dlg.reason.setText("جرد دوري")
                dlg.review()
                self.assertTrue(dlg.post_btn.isEnabled())
                self.assertIn("5270", dlg.summary.text())
                self.assertIsNone(dlg.saved)
                dlg.close()

    def test_reversal_and_history_fields(self):
        from PySide6.QtTest import QTest

        from morv.ui import theme
        from morv.ui.stock_adjustment_dialogs import AdjustmentsHistoryDialog, ReverseAdjustmentDialog
        from morv.ui.tokens import LAYOUT

        for dark in (False, True):
            with self.subTest(dark=dark, dialog="reverse"):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, ReverseAdjustmentDialog(self.session, 1))
                dlg.show()
                QTest.qWait(100)
                self.check_fields(dlg, [dlg.reason])
                self.assertEqual(dlg._preferred_width, LAYOUT["modal_small_width"])
                self.assertIsNone(dlg.saved)
                dlg.close()
            with self.subTest(dark=dark, dialog="history"):
                dlg = own_widget(self, AdjustmentsHistoryDialog(self.session))
                dlg.show()
                QTest.qWait(100)
                self.assertFalse(dlg.reverse_btn.isEnabled())
                self.check_fields(dlg, [dlg.docs])
                dlg.close()

    def test_history_uses_the_shared_read_only_footer(self):
        from PySide6.QtGui import QKeySequence, QShortcut
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog, QPushButton

        from morv.ui import theme
        from morv.ui.modal import HistoryDialog
        from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
        from morv.ui.stock_adjustment_dialogs import AdjustmentsHistoryDialog
        from morv.ui.tokens import LAYOUT

        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for cls in (AdjustmentsHistoryDialog, SupplierReturnsDialog):
                with self.subTest(dark=dark, dialog=cls.__name__):
                    dlg = own_widget(self, cls(self.session))
                    dlg.show()
                    QTest.qWait(80)
                    self.assertIsInstance(dlg, HistoryDialog)
                    self.assertEqual(dlg._preferred_width, LAYOUT["modal_medium_width"])
                    self.assertEqual(dlg.docs.count(), 0)
                    self.assertFalse(dlg.reverse_btn.isEnabled())
                    self.assertEqual(dlg.reverse_btn.parentWidget(), dlg.footer)
                    self.assertEqual(set(dlg.footer.findChildren(QPushButton)),
                                     {dlg.close_button, dlg.reverse_btn})
                    self.assertGreater(dlg.close_button.x(), dlg.reverse_btn.x())
                    self.assertFalse(any(s.key() == QKeySequence("Ctrl+S")
                                         for s in dlg.findChildren(QShortcut)))
                    dlg.close_button.click()
                    self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)

    def test_lot_prices_keep_existing_central_fields(self):
        from PySide6.QtTest import QTest

        from morv.infra import inventory
        from morv.ui import theme
        from morv.ui.lot_price_dialog import LotPriceDialog
        from morv.ui.tokens import LAYOUT

        lot_id = inventory.available_lots(self.con, self.tire)[0][0]
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, LotPriceDialog(self.session, lot_id))
                dlg.show()
                QTest.qWait(100)
                self.check_fields(dlg, dlg.edits)
                self.assertEqual(dlg._preferred_width, LAYOUT["modal_small_width"])
                self.assertEqual([edit.text() for edit in dlg.edits], ["", "", ""])
                dlg.close()

    def test_long_stock_names_stay_inside_the_form(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        from morv.ui import theme
        from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog

        theme.apply(self.app)
        dlg = own_widget(self, StockAdjustmentDialog(self.session, self.tire))
        dlg.item.setItemText(0, "اسم صنف تجريبي طويل مع المقاس والكود والرصيد " * 4)
        dlg.show()
        QTest.qWait(100)
        viewport = dlg.scroll.viewport()
        for control in (dlg.item, dlg.qty, dlg.cost, dlg.reason, dlg.date):
            pos = control.mapTo(viewport, QPoint())
            self.assertGreaterEqual(pos.x(), 0)
            self.assertLessEqual(pos.x() + control.width(), viewport.width())
