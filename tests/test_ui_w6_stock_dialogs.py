"""W6.4 regressions for central DOT and inventory dialog fields."""
import unittest

from PySide6.QtCore import QItemSelectionModel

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

    def diag253(self, dlg, tag):
        import json
        import sys

        from PySide6.QtGui import QFontMetrics
        from PySide6.QtWidgets import QApplication

        table = dlg.view if hasattr(dlg, "view") else dlg.line_table
        header, hbar, vbar = table.horizontalHeader(), table.horizontalScrollBar(), table.verticalScrollBar()
        cols = range(header.count())
        fitter = getattr(dlg, "columns", None)
        info = dict(
            tag=tag, test=self.id().rsplit(".", 1)[-1], viewport=table.viewport().width(), table=table.width(),
            frame=table.frameWidth(), hmax=hbar.maximum(), hpage=hbar.pageStep(), vvisible=vbar.isVisible(),
            vmax=vbar.maximum(), vwidth=vbar.width(), widths=[table.columnWidth(c) for c in cols],
            hidden=[table.isColumnHidden(c) for c in cols], length=header.length(),
            natural=[table.sizeHintForColumn(c) for c in cols], hints=[header.sectionSizeHint(c) for c in cols],
            timer=None if fitter is None else fitter.timer.isActive(), font=table.font().family(),
            point=table.font().pointSizeF(), info=table.fontInfo().family(), appfont=QApplication.font().family(),
            sample=QFontMetrics(table.font()).horizontalAdvance("القيمة / مصدر التكلفة"),
            dialog=dlg.width(), rows=table.model().rowCount(), dpr=table.devicePixelRatioF(),
            style=QApplication.style().objectName(), platform=QApplication.platformName())
        import time
        info["t"] = round(time.perf_counter() - getattr(self, "_t0", time.perf_counter()), 3)
        info["remaining"] = None if fitter is None else fitter.timer.remainingTime()
        info["sum"] = sum(w for w, h in zip(info["widths"], info["hidden"], strict=True) if not h)
        text = "DIAG253 " + json.dumps(info, ensure_ascii=False)
        print(text, file=sys.stderr, flush=True)
        return text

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
        if dlg.scroll is not None:
            self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
        else:
            table = dlg.view if hasattr(dlg, "view") else dlg.line_table
            if table.horizontalScrollBar().maximum() != 0:
                from PySide6.QtTest import QTest

                seen = [self.diag253(dlg, "F0 at failure")]
                dlg.columns.reflow()
                seen.append(self.diag253(dlg, "F1 after forced reflow"))
                QTest.qWait(300)
                seen.append(self.diag253(dlg, "F2 after 300ms"))
                self.fail("horizontal scroll maximum is not 0\n" + "\n".join(seen))

    def skipped_diag253_repeat(self):
        import time

        from PySide6.QtTest import QTest

        from morv.ui import theme
        from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog

        rows = []
        details = []
        for i in range(40):
            dark = bool(i % 2)
            began = time.perf_counter()
            theme.apply(self.app, dark=dark)
            applied = time.perf_counter()
            dlg = own_widget(self, StockAdjustmentDialog(self.session, self.tire))
            built = time.perf_counter()
            dlg.show()
            shown = time.perf_counter()
            QTest.qWait(100)
            waited = time.perf_counter()
            table = dlg.line_table
            if table.horizontalScrollBar().maximum() != 0 and len(details) < 3:
                from PySide6.QtWidgets import QApplication

                first = self.diag253(dlg, f"R{i}-0")
                QTest.qWait(300)
                second = self.diag253(dlg, f"R{i}-300ms")
                details.append((first, second, len(QApplication.topLevelWidgets())))
            rows.append((i, dark, round((applied - began) * 1000), round((built - applied) * 1000),
                         round((shown - built) * 1000), round((waited - shown) * 1000),
                         table.horizontalScrollBar().maximum(), dlg.columns.timer.isActive(),
                         [table.columnWidth(c) for c in range(table.horizontalHeader().count())],
                         table.viewport().width()))
        print("DIAG253R " + repr(rows), flush=True)
        print("DIAG253D " + repr(details), flush=True)
        bad = [r for r in rows if r[6] != 0]
        self.assertEqual(bad, [], f"{len(bad)} of {len(rows)} iterations had a horizontal scroll range")

    def skipped_diag253_busy(self):
        import time

        from PySide6.QtCore import QTimer
        from PySide6.QtTest import QTest

        from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog

        def busy():
            time.sleep(0.008)

        def settle(dlg, table):
            end = time.perf_counter() + 3
            while time.perf_counter() < end:
                if not dlg.columns.timer.isActive() and table.horizontalScrollBar().maximum() == 0:
                    return True
                QTest.qWait(10)
            return False

        report = {}
        for mode in ("old", "new"):
            bad = []
            for i in range(12):
                tick = QTimer(self.app)
                tick.timeout.connect(busy)
                tick.start(0)
                dlg = own_widget(self, StockAdjustmentDialog(self.session, self.tire))
                dlg.show()
                table = dlg.line_table
                if mode == "old":
                    QTest.qWait(100)
                    ok = table.horizontalScrollBar().maximum() == 0
                else:
                    ok = settle(dlg, table)
                tick.stop()
                if not ok:
                    bad.append((i, table.horizontalScrollBar().maximum(), table.horizontalHeader().length(),
                                table.viewport().width()))
            report[mode] = bad
        print("DIAG253B " + repr(report), flush=True)

    def test_diag253_series(self):
        import time

        from PySide6.QtTest import QTest

        from morv.ui import theme
        from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog

        out = []
        for i in range(30):
            theme.apply(self.app, dark=bool(i % 2))
            dlg = own_widget(self, StockAdjustmentDialog(self.session, self.tire))
            table = dlg.line_table
            start = time.perf_counter()
            dlg.show()
            t_timer = t_zero = None
            at100 = None
            while time.perf_counter() - start < 0.6:
                QTest.qWait(1)
                now = round((time.perf_counter() - start) * 1000)
                if t_timer is None and not dlg.columns.timer.isActive():
                    t_timer = now
                if t_zero is None and table.horizontalScrollBar().maximum() == 0:
                    t_zero = now
                if at100 is None and now >= 100:
                    at100 = table.horizontalScrollBar().maximum()
            out.append((i, t_timer, t_zero, at100))
        print("DIAG253S " + repr(out), flush=True)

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
        import time

        from PySide6.QtTest import QTest

        self._t0 = time.perf_counter()

        from morv.ui import theme
        from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog
        from morv.ui.tokens import LAYOUT

        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, StockAdjustmentDialog(self.session, self.tire))
                dlg.show()
                self.diag253(dlg, f"dark={dark} P0 after show")
                QTest.qWait(100)
                self.diag253(dlg, f"dark={dark} P1 after qWait100")
                self.assertFalse(dlg.post_btn.isEnabled())
                self.check_fields(dlg, [dlg.item, dlg.direction, dlg.qty, dlg.reason, dlg.date])
                self.assertFalse(dlg.dot.isVisible())
                self.assertFalse(dlg.cost.isVisible())
                dlg.direction.setCurrentIndex(dlg.direction.findData("gain"))
                QTest.qWait(100)
                self.check_fields(dlg, [dlg.dot, dlg.cost])
                dlg.direction.setCurrentIndex(dlg.direction.findData("loss"))
                self.assertEqual(dlg._preferred_width, LAYOUT["document_dialog_width"])
                dlg.qty.setText("2")
                dlg.reason.setText("جرد دوري")
                dlg.review()
                self.assertTrue(dlg.post_btn.isEnabled())
                self.assertIn("5270", " ".join(row[0] for row in dlg.journal_model.rows))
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
                self.assertTrue(dlg.search_field.isHidden())
                self.assertTrue(dlg.reverse_btn.isHidden())
                self.assertTrue(dlg.footer.isVisible())
                dlg.close()

    def test_history_uses_the_shared_read_only_footer(self):
        from unittest.mock import patch

        from PySide6.QtGui import QKeySequence, QShortcut
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog, QPushButton

        from morv.infra import customer_deposits, customer_receipts, purchase_returns, stock_adjustments
        from morv.ui import theme
        from morv.ui.deposit_dialogs import CustomerDocumentsDialog
        from morv.ui.document_table import HistoryDialog
        from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
        from morv.ui.stock_adjustment_dialogs import AdjustmentsHistoryDialog
        from morv.ui.tokens import LAYOUT

        cases = (
            (AdjustmentsHistoryDialog, (), stock_adjustments,
             [(1, "AD-1", "adjustment", "2026-11-01", 0, 100, "جرد", False),
              (2, "AD-2", "adjustment", "2026-11-02", 0, 100, "جرد", True)]),
            (SupplierReturnsDialog, (), purchase_returns,
             [(1, "PR-1", "return", "2026-11-01", "مورد", 100, "مرتجع", False),
              (2, "PR-2", "return", "2026-11-02", "مورد", 100, "مرتجع", True)]),
            (CustomerDocumentsDialog, (1, "عميل"), customer_receipts,
             [(1, "RC-1", "receipt", "2026-11-02", "cash", 100, "", False),
              (2, "RC-2", "receipt", "2026-11-01", "cash", 100, "", True)]),
        )
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for cls, args, source, records in cases:
                with (
                    self.subTest(dark=dark, dialog=cls.__name__),
                    patch.object(source, "history", return_value=[]) as history,
                    patch.object(customer_deposits, "history", return_value=[]),
                ):
                    dlg = own_widget(self, cls(self.session, *args))
                    dlg.show()
                    QTest.qWait(80)
                    self.assertIsInstance(dlg, HistoryDialog)
                    self.assertEqual(dlg._preferred_width, LAYOUT["document_dialog_width"])
                    self.assertEqual(dlg.model.rowCount(), 0)
                    self.assertFalse(dlg.reverse_btn.isEnabled())
                    self.assertTrue(dlg.search_field.isHidden())
                    self.assertTrue(dlg.reverse_btn.isHidden())
                    self.assertTrue(dlg.note.isVisible())
                    self.assertEqual(dlg.reverse_btn.parentWidget(), dlg.footer)
                    buttons = dlg.footer.findChildren(QPushButton)
                    self.assertEqual(set(buttons), {dlg.close_button, dlg.reverse_btn})
                    self.assertEqual([b.text() for b in buttons if b.isVisible()], ["إغلاق"])
                    self.assertFalse(any(s.key() == QKeySequence("Ctrl+S")
                                         for s in dlg.findChildren(QShortcut)))
                    dlg.reverse_selected()
                    history.return_value = records
                    dlg._fill()
                    QTest.qWait(100)
                    self.assertEqual(dlg.model.rowCount(), 2)
                    self.assertTrue(dlg.search_field.isVisible())
                    self.assertTrue(dlg.reverse_btn.isVisible())
                    self.check_fields(dlg, [dlg.search])
                    self.assertGreater(dlg.close_button.x(), dlg.reverse_btn.x())
                    for index, enabled in ((0, True), (1, False)):
                        dlg.view.selectionModel().select(
                            dlg.proxy.index(index, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect |
                            QItemSelectionModel.SelectionFlag.Rows)
                        self.assertEqual(dlg.reverse_btn.isEnabled(), enabled)
                        self.assertEqual(dlg.selected_record().key,
                                         dlg.model.rows[index].key)
                    dlg.reverse_selected()
                    history.return_value = []
                    dlg._fill()
                    QTest.qWait(100)
                    self.assertTrue(dlg.search_field.isHidden())
                    self.assertTrue(dlg.reverse_btn.isHidden())
                    self.assertFalse(dlg.reverse_btn.isEnabled())
                    self.assertEqual([b.text() for b in buttons if b.isVisible()], ["إغلاق"])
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
        viewport = dlg.form_scroll.viewport()
        for control in (dlg.item, dlg.qty, dlg.cost, dlg.reason, dlg.date):
            pos = control.mapTo(viewport, QPoint())
            self.assertGreaterEqual(pos.x(), 0)
            self.assertLessEqual(pos.x() + control.width(), viewport.width())
