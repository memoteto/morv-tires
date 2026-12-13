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

    def click_header(self, dlg, column=0):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        header = dlg.view.horizontalHeader()
        point = QPoint(header.sectionViewportPosition(column) + header.sectionSize(column) // 2,
                       header.viewport().height() // 2)
        self.assertTrue(header.viewport().rect().contains(point))
        self.assertEqual(header.logicalIndexAt(point), column)
        QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=point)
        _settle(self.app)

    def test_actual_register_and_reviewed_previews_in_both_themes(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPlainTextEdit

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
                        prior = tuple(dlg.model.rows)
                        self.click_header(dlg)
                        self.assertTrue(dlg.date_order.oldest)
                        self.assertEqual(dlg.view.horizontalHeader().sortIndicatorOrder(),
                                         Qt.SortOrder.AscendingOrder)
                        self.assertEqual(tuple(dlg.model.rows), tuple(reversed(prior)))
                        self.assertEqual(dlg.model.rows[-1].balance, expected)
                        self.click_header(dlg)
                        self.assertFalse(dlg.date_order.oldest)
                        self.assertEqual(tuple(dlg.model.rows), prior)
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
                    self.assertFalse(dlg.findChildren(QPlainTextEdit))
                    self.assertFalse(hasattr(dlg, "order_filter"))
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
                    table_geometry = dlg.view.geometry()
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
                        self.assertEqual(dlg.view.geometry(), table_geometry)
                        self.assertFalse(dlg.findChildren(QPlainTextEdit))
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

    def test_date_header_orders_all_pages_and_height_only_grows(self):
        from datetime import date, timedelta

        from PySide6.QtCore import Qt

        from morv.core.sales_rules import Payment
        from morv.infra import sales
        from morv.ui import tokens
        from morv.ui.party_account_dialog import PartyAccountDialog

        f = self.fixture
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        customer = f.con.execute(
            "INSERT INTO customers(name,name_norm,mobile,credit_limit) VALUES(?,?,?,?) RETURNING id",
            ("عميل اختبار الترتيب", "عميل اختبار الترتيب", "01000000019", 1000000)).fetchone()[0]
        service = f.con.execute("SELECT id FROM items WHERE kind='service'").fetchone()[0]
        older = (date.today() - timedelta(days=1)).isoformat()
        posted = []

        def post(index):
            day = f.day if index % 2 == 0 else older
            sale = sales.post_sale(f.con, f.admin, request_key=f"ui-date-order-{index:04d}",
                                   customer_id=customer, sale_date=day,
                                   lines=[sales.SaleLineIn(service, 1, 50000)],
                                   payments=[Payment("cash", 49999, 49999), Payment("credit", 1)])
            posted.append((day, sale.id))

        dlg = own_widget(self, PartyAccountDialog(self.session, "customer", customer, "Test"))
        dlg.show()
        _settle(self.app)
        limit = max(1, dlg.screen().availableGeometry().height() - tokens.LAYOUT["modal_screen_margin_y"])
        initial = min(tokens.LAYOUT["document_dialog_height"], limit)
        self.assertEqual(dlg.height(), initial)
        self.assertFalse(dlg.model.rows)
        width = dlg.width()
        post(0)
        dlg.reload()
        _settle(self.app)
        self.assertEqual(len(dlg.model.rows), 1)
        self.assertEqual(dlg.height(), initial)
        self.assertEqual(dlg.view.verticalScrollBar().maximum(), 0)
        for index in range(1, 105):
            post(index)
        dlg.reload()
        _settle(self.app)
        self.assertEqual(dlg.height(), limit)
        self.assertEqual(dlg.width(), width)
        self.assertGreater(dlg.view.verticalScrollBar().maximum(), 0)
        self.assertTrue(dlg.screen().availableGeometry().contains(dlg.frameGeometry()))
        before = tuple(f.con.iterdump())
        ordered = sorted(posted)
        for mode in ("all", "1310"):
            dlg.mode_filter.setCurrentIndex(dlg.mode_filter.findData(mode))
            _settle(self.app)
            for oldest in (False, True):
                if dlg.date_order.oldest != oldest:
                    self.click_header(dlg)
                self.assertEqual(dlg.offset, 0)
                header = dlg.view.horizontalHeader()
                self.assertTrue(header.isSortIndicatorShown())
                self.assertEqual(header.sortIndicatorSection(), 0)
                self.assertEqual(header.sortIndicatorOrder(), Qt.SortOrder.AscendingOrder if oldest
                                 else Qt.SortOrder.DescendingOrder)
                self.assertFalse(dlg.view.isSortingEnabled())
                rows = list(dlg.model.rows)
                self.assertEqual(len(rows), 100)
                self.assertTrue(dlg.next.isEnabled())
                dlg.next.click()
                _settle(self.app)
                self.assertEqual(dlg.offset, 100)
                self.assertFalse(dlg.next.isEnabled())
                rows.extend(dlg.model.rows)
                self.assertEqual([(r.day, r.id) for r in rows], ordered if oldest else ordered[::-1])
                self.assertEqual(len({r.key for r in rows}), 105)
                self.click_header(dlg, 1)
                self.assertEqual(dlg.offset, 100)
                self.assertEqual(dlg.date_order.oldest, oldest)
                self.assertEqual(header.sortIndicatorSection(), 0)
                if mode == "1310":
                    balances = {row.key: row.balance for row in rows}
                    self.assertEqual(balances, {("sale", identity): i+1 for i, (_, identity) in enumerate(ordered)})
                    self.assertEqual(dlg._data.period.closing, 105)
                self.assertEqual(dlg.height(), limit)
                # The next direction is chosen at page two; changing it must reset pagination.
                self.click_header(dlg)
                self.assertEqual(dlg.offset, 0)
            self.assertEqual(dlg.width(), width)
        dlg.search.setText("no-document-matches-123")
        dlg.reset_filter()
        _settle(self.app)
        self.assertFalse(dlg.model.rows)
        self.assertEqual(dlg.height(), limit)
        self.assertEqual(dlg.view.verticalScrollBar().maximum(), 0)
        self.assertEqual(tuple(f.con.iterdump()), before)
