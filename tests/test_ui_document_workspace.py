"""Shared document workspaces retain business gates and bound growing content."""
import unittest

from tests import test_ui_stock_adjustments
from tests.qt_app import assert_no_widget_leaks, own_widget, require_qt


@require_qt()
class DocumentWorkspaceTest(unittest.TestCase):
    def setUp(self):
        test_ui_stock_adjustments.StockAdjustmentDialogsUiTest.setUp(self)
        assert_no_widget_leaks(self)
        from morv.ui import theme
        theme.load_bundled_fonts()
        self.addCleanup(theme.apply, self.app)
    item = test_ui_stock_adjustments.StockAdjustmentDialogsUiTest.item
    dialog = test_ui_stock_adjustments.StockAdjustmentDialogsUiTest.dialog

    def test_loss_ignores_hidden_gain_inputs(self):
        dlg = self.dialog(self.tire)
        dlg.cost.setText("not money")
        dlg.dot.setText("not DOT")
        self.assertFalse(dlg.cost.isVisibleTo(dlg))
        dlg.add_line()
        self.assertEqual(len(dlg.lines), 1)
        self.assertIsNone(dlg.lines[0].manual_unit_cost)
        self.assertIsNone(dlg.lines[0].dot)
        dlg.review()
        self.assertTrue(dlg.post_btn.isEnabled())

    def test_document_actions_are_outside_approval_footer(self):
        from PySide6.QtWidgets import QPushButton
        from morv.ui.opening_dialogs import OpeningBalancesDialog
        for dlg in (self.dialog(self.tire), own_widget(self, OpeningBalancesDialog(self.session))):
            buttons = dlg.footer.findChildren(QPushButton)
            self.assertEqual(len(buttons), 2)
            self.assertEqual(buttons[0], dlg.post_btn)
            self.assertEqual(buttons[1].text(), "إلغاء")

    def test_shared_workspace_geometry_and_values_at_required_sizes(self):
        from unittest.mock import Mock
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QPushButton
        from morv.ui import theme
        from morv.ui.opening_dialogs import OpeningBalancesDialog
        from morv.ui.stock_adjustment_dialogs import StockAdjustmentDialog
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for width, height in ((1366, 768), (1920, 1080), (1093, 614)):
                screen = Mock()
                screen.availableGeometry.return_value = QRect(0, 0, width, height)
                for cls in (OpeningBalancesDialog, StockAdjustmentDialog):
                    dlg = own_widget(self, cls(self.session))
                    fit_trace = []
                    dlg._form_fit.timeout.connect(lambda d=dlg, trace=fit_trace: trace.append((
                        d.form_scroll.parentWidget().height(), d.form_scroll.widget().sizeHint().height(),
                        d.form_scroll.minimumHeight(), d.workspace.minimumSizeHint().height(),
                        d.workspace.columns)))
                    dlg.show()
                    dlg._apply_screen_limits(screen)
                    from tools.ui_audit import _settle
                    _settle(self.app)
                    self.assertTrue(fit_trace, "the actual form-fit timer must have run")
                    self.assertFalse(dlg._form_fit.isActive())
                    self.assertLessEqual(dlg.width(), width - 40)
                    self.assertLessEqual(dlg.height(), height - 60)
                    measurements = dict(dialog=cls.__name__, dark=dark, screen=(width, height),
                        form=(dlg.form_scroll.height(), dlg.form_scroll.minimumHeight(),
                              dlg.form_scroll.widget().height(), dlg.form_scroll.widget().minimumHeight(),
                              dlg.form_scroll.widget().sizeHint().height()),
                        body=dlg.form_scroll.parentWidget().size().toTuple(),
                        panels=(dlg.workspace.columns, dlg.workspace.height(),
                                dlg.workspace.minimumSizeHint().height()),
                        timer=dlg._form_fit.isActive(), fit_trace=fit_trace[-8:])
                    self.assertEqual(dlg.form_scroll.verticalScrollBar().maximum(), 0, measurements)
                    self.assertEqual(dlg.line_table.horizontalScrollBar().maximum(), 0)
                    self.assertGreaterEqual(dlg.line_table.height(), 64)
                    self.assertEqual(len(dlg.footer.findChildren(QPushButton)), 2)
                    self.assertGreater(dlg.post_btn.x(), dlg.footer.findChildren(QPushButton)[1].x())
                    self.assertTrue(dlg.add_button.isVisible())
                    self.assertGreater(dlg.add_button.mapTo(dlg, QPoint()).x(), dlg.width() // 2)
                    if isinstance(dlg, StockAdjustmentDialog):
                        dlg.direction.setCurrentIndex(dlg.direction.findData("gain"))
                        dlg.cost.setText("127.00")
                        dlg.direction.setCurrentIndex(dlg.direction.findData("loss"))
                        dlg.direction.setCurrentIndex(dlg.direction.findData("gain"))
                        self.assertEqual(dlg.cost.text(), "127.00")
                        continue
                    dlg.note.setText("ملاحظة تبقى بعد تغيير النوع")
                    dlg.kind.setCurrentIndex(dlg.kind.findData("inventory"))
                    dlg.qty.setText("7")
                    dlg.kind.setCurrentIndex(dlg.kind.findData("retained"))
                    dlg.kind.setCurrentIndex(dlg.kind.findData("inventory"))
                    self.assertEqual(dlg.qty.text(), "7")
                    self.assertEqual(dlg.note.text(), "ملاحظة تبقى بعد تغيير النوع")

    def test_history_search_sort_refresh_keep_real_identity_and_never_reverse_implicitly(self):
        from unittest.mock import Mock
        from PySide6.QtCore import QItemSelectionModel, Qt
        from PySide6.QtTest import QTest
        from morv.ui.document_table import HistoryDialog, HistoryRecord
        reverse = Mock()

        class ExampleHistory(HistoryDialog):
            def reverse_selected(self):
                reverse()

        dlg = own_widget(self, ExampleHistory("سجل تجريبي", headings=("الرقم", "المبلغ"),
                                              money_columns=(1,), reverse_text="عكس"))
        dlg.show()
        self.assertLess(dlg.height(), 300)
        records = [HistoryRecord(("receipt", 9), ("RC-9", 1000), True, "سبب عربي طويل " * 100),
                   HistoryRecord(("deposit", 9), ("DP-9", 200), False, "معكوس")]
        dlg.set_records(records)
        for _ in range(8):
            self.app.processEvents()
        self.assertIsNone(dlg.selected_record())
        self.assertFalse(dlg.reverse_btn.isEnabled())
        QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=dlg.view.visualRect(dlg.proxy.index(0, 0)).center())
        self.assertEqual(dlg.selected_record().key, ("receipt", 9))
        self.assertTrue(dlg.reverse_btn.isEnabled())
        QTest.mouseDClick(dlg.view.viewport(), Qt.MouseButton.LeftButton,
                          pos=dlg.view.visualRect(dlg.proxy.index(0, 0)).center())
        reverse.assert_not_called()
        dlg.view.sortByColumn(1, Qt.SortOrder.AscendingOrder)
        self.assertEqual(dlg.selected_record().key, ("receipt", 9))
        dlg.set_records(records)
        self.assertEqual(dlg.selected_record().key, ("receipt", 9))
        dlg.search.setText("DP-9")
        dlg.apply_search()
        self.assertEqual(dlg.proxy.rowCount(), 1)
        self.assertFalse(dlg.reverse_btn.isEnabled())
        dlg.view.selectionModel().select(dlg.proxy.index(0, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
        self.assertEqual(dlg.selected_record().key, ("deposit", 9))
        self.assertFalse(dlg.reverse_btn.isEnabled())
        dlg.search.setText("لا يوجد")
        dlg.apply_search()
        self.assertEqual(dlg.proxy.rowCount(), 0)
        self.assertIn("نتائج مطابقة", dlg.note.text())
        self.assertFalse(dlg.search_field.isHidden())
        dlg.set_records([])
        self.assertTrue(dlg.search_field.isHidden())
        self.assertIn("لا توجد مستندات", dlg.note.text())
        self.assertLess(dlg.height(), 300)

    def test_preview_is_invalidated_by_document_metadata_changes(self):
        dlg = self.dialog(self.tire)
        dlg.review()
        self.assertTrue(dlg.post_btn.isEnabled())
        dlg.reason.setText("سبب آخر")
        self.assertFalse(dlg.post_btn.isEnabled())
        self.assertEqual(dlg.journal_model.rowCount(), 0)
        self.assertEqual(dlg.line_model.rowCount(), 1)
        dlg.review()
        self.assertTrue(dlg.post_btn.isEnabled())
        dlg.date.setText("2026-11-29")
        self.assertFalse(dlg.post_btn.isEnabled())

    def test_history_loads_are_coalesced_and_failures_are_not_empty_results(self):
        from unittest.mock import Mock, patch
        from morv.ui.document_table import HistoryDialog, HistoryRecord
        calls = []

        class ExampleHistory(HistoryDialog):
            def reverse_selected(self):
                pass

        dlg = own_widget(self, ExampleHistory("سجل", headings=("الرقم",), reverse_text="عكس"))
        first, second, last = Mock(), Mock(), Mock()
        with patch("morv.ui.document_table.run_async", side_effect=lambda fn, done, *_: calls.append((fn, done))):
            dlg.reload_records(first, self.con)
            dlg.reload_records(second, self.con)
            dlg.reload_records(last, self.con)
            self.assertEqual(len(calls), 1)
            self.assertTrue(dlg._loading)
            self.assertFalse(dlg.reverse_btn.isEnabled())
            calls[0][1]([HistoryRecord(7, ("DOC-7",), True)], "")
            self.assertEqual(len(calls), 2)
            self.assertIs(calls[1][0], last)
            calls[1][1](None, "فشل القراءة التجريبي")
            self.assertFalse(dlg._loading)
            self.assertIn("فشل القراءة التجريبي", dlg.notice.text())
            self.assertNotIn("لا توجد مستندات", dlg.note.text())
            self.assertEqual(dlg.model.rowCount(), 1)

    def test_filtered_reversal_uses_real_id_and_disposes_confirmation(self):
        from unittest.mock import patch
        from PySide6.QtCore import QEvent, QItemSelectionModel
        from shiboken6 import isValid
        from morv.infra import stock_adjustments
        from morv.infra.stock_adjustments import AdjustLine
        from morv.ui.stock_adjustment_dialogs import AdjustmentsHistoryDialog, ReverseAdjustmentDialog
        posted = stock_adjustments.post_adjustment(self.con, self.admin, request_key="history-route-0001",
            adjust_date=None, reason="جرد تجريبي", lines=[AdjustLine(self.tire, "loss", 1)])
        dlg = own_widget(self, AdjustmentsHistoryDialog(self.session))
        dlg.search.setText(str(posted.number))
        dlg.apply_search()
        dlg.view.selectionModel().select(dlg.proxy.index(0, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
        confirmation = ReverseAdjustmentDialog(self.session, posted.id, dlg)
        confirmation.reason.setText("سبب عكس واضح")

        def execute():
            confirmation.save()
            return confirmation.result()

        with patch("morv.ui.stock_adjustment_dialogs.ReverseAdjustmentDialog", return_value=confirmation) as factory:
            with patch.object(confirmation, "exec", side_effect=execute):
                dlg.reverse_selected()
            factory.assert_called_once_with(self.session, posted.id, dlg)
        self.app.sendPostedEvents(confirmation, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(confirmation))
        self.assertTrue(dlg.changed)
        self.assertEqual(dlg.model.rowCount(), 2)
        self.assertFalse(dlg.reverse_btn.isEnabled())

    def test_repeated_history_exec_releases_closed_windows_without_global_cleanup(self):
        from PySide6.QtCore import QEvent, QTimer
        from shiboken6 import isValid
        from morv.ui.stock_adjustment_dialogs import AdjustmentsHistoryDialog
        for _ in range(5):
            dlg = AdjustmentsHistoryDialog(self.session)
            QTimer.singleShot(0, dlg.close_button.click)
            dlg.exec()
            self.app.sendPostedEvents(dlg, QEvent.Type.DeferredDelete)
            self.assertFalse(isValid(dlg))

    def test_invalid_line_input_stays_next_to_its_field_and_cannot_add_a_line(self):
        dlg = self.dialog(self.tire)
        dlg.qty.setText("not a quantity")
        dlg.add_line()
        self.assertEqual(dlg.lines, [])
        self.assertIn("عدد صحيح", dlg.qty.parentWidget()._error.text())
        dlg.qty.setText("1")
        dlg.direction.setCurrentIndex(dlg.direction.findData("gain"))
        dlg.cost.setText("not money")
        dlg.add_line()
        self.assertEqual(dlg.lines, [])
        self.assertTrue(dlg.cost.parentWidget()._error.text())
        self.assertFalse(dlg.post_btn.isEnabled())

    def test_verification_waits_for_delivered_layout_work_not_a_fixed_event_count(self):
        from PySide6.QtCore import QTimer
        from tools.ui_audit import _settle
        dlg = self.dialog(self.tire)
        dlg.show()
        delivered = []
        timer = QTimer(dlg, singleShot=True, interval=0)
        periodic = QTimer(dlg, interval=1000)
        periodic.start()

        def next_layout():
            delivered.append(len(delivered))
            if len(delivered) < 32:
                timer.start()

        timer.timeout.connect(next_layout)
        timer.start()
        _settle(self.app)
        self.assertEqual(len(delivered), 32)
        self.assertFalse(timer.isActive())
        self.assertTrue(periodic.isActive())
        periodic.stop()
        fit_ticks = []
        dlg._form_fit.timeout.connect(lambda: fit_ticks.append(1))
        from PySide6.QtCore import QEventLoop
        observation = QEventLoop()
        QTimer.singleShot(100, observation.quit)
        observation.exec()
        self.assertEqual(fit_ticks, [], "an idle draft must not feed its own layout requests")

    def test_unpriced_manual_gain_labels_unit_cost_separately_from_line_value(self):
        dlg = self.dialog(self.fresh)
        dlg.direction.setCurrentIndex(dlg.direction.findData("gain"))
        dlg.qty.setText("2")
        dlg.cost.setText("500.00")
        dlg.add_line()
        self.assertIn("تكلفة الوحدة", dlg.line_model.index(0, 3).data())
        self.assertIn("500.00", dlg.line_model.index(0, 3).data())
        self.assertFalse(dlg.post_btn.isEnabled())
        dlg.review()
        self.assertIn("1,000.00", dlg.line_model.index(0, 3).data())
        self.assertTrue(dlg.post_btn.isEnabled())

    def test_history_stays_on_screen_when_a_background_result_expands_it(self):
        from morv.ui.document_table import HistoryDialog, HistoryRecord
        from tools.ui_audit import _settle

        class ExampleHistory(HistoryDialog):
            def reverse_selected(self):
                pass

        dlg = own_widget(self, ExampleHistory("سجل", headings=("الرقم",), reverse_text="عكس"))
        dlg.show()
        _settle(self.app)
        center = dlg.frameGeometry().center()
        dlg.set_records([HistoryRecord(1, ("DOC-1",), True)])
        _settle(self.app)
        self.assertTrue(dlg.screen().availableGeometry().contains(dlg.frameGeometry()),
                        (dlg.screen().availableGeometry(), dlg.frameGeometry()))
        self.assertEqual(dlg.frameGeometry().center(), center)
        dlg.set_records([])
        _settle(self.app)
        self.assertTrue(dlg.screen().availableGeometry().contains(dlg.frameGeometry()))
        self.assertEqual(dlg.frameGeometry().center(), center)
