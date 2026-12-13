"""Exercise the actual unified dialog, selection and document previews without sending or printing."""
import unittest
from unittest.mock import patch

from tests import test_party_account
from tests.qt_app import get_app, own_widget, require_qt
from tools.ui_audit import _settle


@require_qt()
class PartyAccountUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session

        self.fixture = test_party_account.PartyAccountTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        self.session = Session(self.fixture.con, self.fixture.admin)

    def test_actual_register_and_reviewed_previews_in_both_themes(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        from morv.infra import installments, treasury
        from morv.ui import printing, theme
        from morv.ui.party_account_dialog import PartyAccountDialog

        f = self.fixture
        contract_id = f.con.execute("SELECT id FROM installment_contracts").fetchone()[0]
        installments.collect_payment(f.con, f.admin, request_key="ui-party-collect", contract_id=contract_id,
                                     amount=40000, method="cash", payment_date=f.day)
        treasury.post_movement(f.con, f.admin, request_key="ui-party-pay", kind="supplier_payment",
                               amount=50000, memo="Test", money_account="1110", supplier_id=f.supplier,
                               movement_date=f.day)
        before = tuple(f.con.iterdump())
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for party, identity in (("customer", f.customer), ("supplier", f.supplier)):
                with self.subTest(dark=dark, party=party):
                    dlg = own_widget(self, PartyAccountDialog(self.session, party, identity, "Test"))
                    dlg.show()
                    _settle(self.app)
                    self.assertIsNone(dlg.selected())
                    self.assertFalse(dlg.preview_button.isEnabled())
                    self.assertFalse(dlg.reverse_btn.isEnabled())
                    self.assertTrue(dlg.model.rows)
                    self.assertEqual(dlg.mode_filter.currentData(), "all" if party == "customer" else "2110")
                    same_table = dlg.view
                    for mode in (("1310", "1320", "2340") if party == "customer" else ("2110",)):
                        dlg.mode_filter.setCurrentIndex(dlg.mode_filter.findData(mode))
                        _settle(self.app)
                        self.assertIs(dlg.view, same_table)
                        self.assertEqual([c[0] for c in dlg.model.columns][-3:], ["مدين", "دائن", "الرصيد"])
                        self.assertIsNotNone(dlg._data.period)
                        self.assertTrue(dlg.period_summary.isVisible())
                        self.assertIsNone(dlg.selected())
                        self.assertTrue(dlg.model.rows)
                        expected = dlg._data.period.closing
                        opened = []

                        def inspect_statement(preview, expected=expected, opened=opened):
                            preview._review_document()
                            self.assertFalse(preview._render_page(0).isNull())
                            self.assertEqual(preview.table.rows[-1][1][-1], expected)
                            opened.append(True)
                            return 0

                        with patch.object(printing.ReportPreview, "exec", inspect_statement):
                            dlg.statement_button.click()
                        self.assertEqual(opened, [True])
                        dlg.order_filter.setCurrentIndex(dlg.order_filter.findData("oldest"))
                        _settle(self.app)
                        self.assertEqual(dlg.model.rows[-1].balance, expected)
                        dlg.order_filter.setCurrentIndex(dlg.order_filter.findData("newest"))
                        _settle(self.app)
                        row = dlg.model.rows[0]
                        dlg.search.setText(row.number)
                        dlg.reset_filter()
                        _settle(self.app)
                        self.assertIn(row, dlg.model.rows)
                        self.assertEqual(dlg._data.period.closing, expected)
                        dlg.search.clear()
                        dlg.reset_filter()
                        _settle(self.app)
                    dlg.mode_filter.setCurrentIndex(dlg.mode_filter.findData("all"))
                    _settle(self.app)
                    self.assertIs(dlg.view, same_table)
                    self.assertEqual([c[0] for c in dlg.model.columns],
                                     ["التاريخ", "رقم المستند", "العملية", "قيمة المستند", "نوع الحساب", "الحالة"])
                    self.assertFalse(dlg.period_summary.isVisible())
                    self.assertIn(dlg.name, dlg.title_label.text())
                    self.assertIn(dlg.mobile, dlg.phone_label.text())
                    self.assertEqual(dlg.phone_label.parentWidget(), dlg.title_label.parentWidget())
                    self.assertTrue(all("للمحل" not in v.text() for v in dlg.metrics.values()))
                    self.assertEqual(dlg.statement_button.objectName(), "primary")
                    self.assertFalse(dlg.notes.isVisible())
                    self.assertEqual(dlg.count.text(), f"{len(dlg.model.rows)} عملية")
                    metrics = tuple(label.text() for label in dlg.metrics.values())
                    first = dlg.model.rows[0]
                    dlg.search.setText(first.number)
                    dlg.reset_filter()
                    self.assertIn(first, dlg.model.rows)
                    self.assertEqual(tuple(label.text() for label in dlg.metrics.values()), metrics)
                    dlg.search.clear()
                    dlg.reset_filter()
                    _settle(self.app)
                    self.assertIsNone(dlg.selected())
                    checked = []

                    def inspect(preview, checked=checked):
                        preview._review_current() if isinstance(preview, printing.PrintPreview) else preview._review_document()
                        self.assertGreater(preview.page_count, 0)
                        self.assertFalse(preview._render_page(0).isNull())
                        checked.append(True)
                        return 0

                    rows = list(dlg.model.rows)
                    frame = dlg.geometry()
                    preview_geometry = dlg.statement_button.geometry()
                    footer_geometry = dlg.footer.geometry()
                    for index, row in enumerate(rows):
                        dlg.view.columns.reflow()
                        cell = dlg.model.index(index, 0)
                        dlg.view.scrollTo(cell)
                        _settle(self.app)
                        point = dlg.view.visualRect(cell).center()
                        self.assertTrue(dlg.view.viewport().rect().contains(point), row.key)
                        self.assertEqual(dlg.view.indexAt(point), cell)
                        QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
                        selected = dlg.selected()
                        self.assertIsNotNone(selected, row.key)
                        self.assertEqual(selected.key, row.key)
                        self.assertEqual([i.row() for i in dlg.view.selectionModel().selectedRows()], [index])
                        _settle(self.app)
                        self.assertEqual(dlg.geometry(), frame)
                        self.assertEqual(dlg.footer.geometry(), footer_geometry)
                        self.assertEqual(dlg.statement_button.geometry(), preview_geometry)
                        details = row.details.strip() if row.details else ""
                        self.assertEqual(dlg.notes.toPlainText(), details)
                        self.assertEqual(dlg.notes.isVisible(), bool(details))
                        if details:
                            from morv.ui import tokens
                            line = dlg.notes.fontMetrics().lineSpacing()
                            padding = tokens.LAYOUT["document_detail_padding"]
                            self.assertLessEqual(dlg.notes.height(), 3 * line + padding)
                            if details == "مرتجع تجريبي":
                                self.assertLessEqual(dlg.notes.height(), line + padding + 2)
                        with patch.object(printing.PrintPreview, "exec", inspect), \
                                patch.object(printing.ReportPreview, "exec", inspect):
                            dlg.preview_selected()
                        self.assertEqual(len(checked), index + 1, row.key)
                    dlg.close()
        self.assertEqual(tuple(f.con.iterdump()), before)

    def test_pending_history_fit_is_destroyed_with_each_closed_account(self):
        from shiboken6 import isValid

        from morv.ui.party_account_dialog import PartyAccountDialog
        from morv.ui.widgets import dispose
        from tests.qt_app import assert_no_widget_leaks

        assert_no_widget_leaks(self)
        calls = []

        class ObservedAccount(PartyAccountDialog):
            def _fit_history_content(self):
                calls.append(isValid(self))
                super()._fit_history_content()

        f = self.fixture
        for _ in range(3):
            for party, identity in (("customer", f.customer), ("supplier", f.supplier)):
                dlg = own_widget(self, ObservedAccount(self.session, party, identity, "Test"))
                dlg.show()
                _settle(self.app)
                self.assertTrue(calls and all(calls))
                timer = dlg._history_fit_timer
                self.assertIs(timer.parent(), dlg)
                dlg.set_page_records(dlg.model.rows, "لا توجد عمليات")
                self.assertTrue(timer.isActive())
                dlg.close()
                before = len(calls)
                dispose(dlg, self.app)
                self.assertFalse(isValid(dlg))
                self.assertFalse(isValid(timer))
                _settle(self.app)
                self.assertEqual(len(calls), before, "a fit callback outlived its closed dialog")
        self.assertTrue(all(calls))

    def test_compact_notes_preserve_long_text_and_do_not_change_other_detail_widgets(self):
        from PySide6.QtCore import Qt
        from morv.ui import tokens
        from morv.ui.widgets import document_detail

        note = own_widget(self, document_detail(compact=True))
        regular = own_widget(self, document_detail())
        note.resize(380, 100)
        note.show()
        note.setPlainText("مرتجع تجريبي")
        _settle(self.app)
        line = note.fontMetrics().lineSpacing()
        padding = tokens.LAYOUT["document_detail_padding"]
        self.assertLessEqual(note.height(), line + padding + 2)
        self.assertEqual(note.document().defaultTextOption().textDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertTrue(note.document().defaultTextOption().alignment() & Qt.AlignmentFlag.AlignRight)
        long_text = "ملاحظة طويلة للاختبار " * 80
        note.setPlainText(long_text)
        _settle(self.app)
        self.assertEqual(note.toPlainText(), long_text)
        self.assertGreaterEqual(note.height(), 2 * line + padding)
        self.assertLessEqual(note.height(), 3 * line + padding)
        self.assertGreater(note.verticalScrollBar().maximum(), 0)
        self.assertEqual(regular.minimumHeight(), 0)
