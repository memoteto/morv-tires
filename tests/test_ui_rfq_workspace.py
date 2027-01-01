"""RFQ workspace loading, fixed columns, keyboard navigation and read-only boundaries."""
import unittest
from unittest.mock import patch

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until
from tests import test_rfq as fixtures


@require_qt()
class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session
        self.fixture = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.app = get_app()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session = Session(self.fixture.con, self.fixture.admin)
        self.request = self.fixture.request()

    def window(self):
        from morv.ui.rfq_workspace import RfqWorkspace
        window = own_widget(self, RfqWorkspace(self.session, self.request.request_id))
        window.show()
        self.assertTrue(wait_until(lambda: not window._running))
        self.app.processEvents()
        return window

    def settle(self, table):
        """Pump events until the table's fit passes stop changing its range and geometry."""
        bar = table.view.horizontalScrollBar()

        def state():
            return bar.maximum(), table.fixed.geometry(), table.view.geometry()

        stable, last = 0, None
        for _ in range(500):
            self.app.processEvents()
            now = state()
            stable = stable + 1 if now == last and not table._fit_timer.isActive() else 0
            if stable >= 5:
                return
            last = now
        self.fail("the table never settled")

    def assert_no_workspace_approval(self, window):
        from PySide6.QtWidgets import QAbstractButton
        self.assertFalse(hasattr(window, 'approve_button'))
        self.assertNotIn('اعتماد الشراء', [b.text() for b in window.footer.findChildren(QAbstractButton)])
        self.assertEqual(window.close_button.text(), 'إغلاق')
        self.assertFalse(window.close_button.isHidden())

    def test_workspace_close_preserves_unsaved_changes_confirmation(self):
        from morv.ui.rfq_workspace import RfqWorkspace
        window = own_widget(self, RfqWorkspace(self.session, self.request.request_id, editable=True))
        window.show()
        self.assertTrue(wait_until(lambda: not window._running))
        self.assert_no_workspace_approval(window)
        with patch.object(window.editing, 'confirm_leave', return_value=False) as confirm:
            window.close_button.click()
            confirm.assert_called_once()
            self.assertTrue(window.isVisible())
        with patch.object(window.editing, 'confirm_leave', return_value=True) as confirm:
            window.close_button.click()
            confirm.assert_called_once()
            self.assertFalse(window.isVisible())

    def test_existing_request_is_read_only_and_unknown_is_not_zero(self):
        from PySide6.QtCore import Qt
        before = '\n'.join(self.fixture.con.iterdump())
        window = self.window()
        self.assertEqual(window.matrix.rowCount(), 2)
        self.assertEqual(window.matrix.columnCount(), 6)
        self.assertIn('سعر غير مقدم', window.matrix.index(0, 3).data())
        from morv.core.text import ltr
        self.assertEqual(window.matrix.index(0, 2).data(), '—\n'+ltr('0'))
        self.assertFalse(window.matrix.flags(window.matrix.index(0, 3)) & Qt.ItemFlag.ItemIsEditable)
        self.assert_no_workspace_approval(window)
        self.assertEqual(before, '\n'.join(self.fixture.con.iterdump()))

    def test_search_fold_and_supplier_columns_keep_saved_data(self):
        window = self.window()
        window.search_button.click()
        self.assertTrue(window.query.isVisible())
        window.query.setText('not-in-this-request')
        self.assertEqual(window.proxy.rowCount(), 0)
        window.search_button.click()
        self.assertEqual(window.query.text(), 'not-in-this-request')
        window.query.clear()
        self.assertEqual(window.proxy.rowCount(), 2)
        from PySide6.QtCore import Qt
        window.parties.model.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.assertEqual(window.matrix.columnCount(), 5)
        self.assertEqual(window.totals.columnCount(), 5)
        window.parties.model.item(0).setCheckState(Qt.CheckState.Checked)
        self.assertEqual(window.matrix.columnCount(), 6)
        self.assert_no_workspace_approval(window)

    def test_reloading_supplier_list_notifies_its_view_and_small_table_remains_usable(self):
        from PySide6.QtTest import QSignalSpy
        window = self.window()
        window.setFixedWidth(1053)
        window.resize(1053, 554)
        inserted = QSignalSpy(window.parties.model.rowsInserted)
        window.reload()
        self.assertTrue(wait_until(lambda: not window._running))
        self.assertEqual(inserted.count(), len(window.responses))
        window.suppliers_button.click()
        self.app.processEvents()
        for row in range(len(window.responses)):
            rect = window.parties.selection.visualRect(window.parties.model.index(row, 0))
            self.assertFalse(rect.isEmpty())
        self.assertGreaterEqual(window.table.view.viewport().height(), window.table.view.rowHeight(0))
        window.suppliers_button.click()
        self.assertTrue(window.table.summary.isVisible())

    def test_ten_supplier_scroll_keeps_summary_under_its_supplier(self):
        from PySide6.QtCore import QPoint
        window = self.window()
        rows = [(i+100, f'Supplier {i}', None, None) for i in range(10)]
        many_lines = dict(window.request, lines=window.request['lines']*20)
        window.matrix.load(many_lines, rows, {})
        window.totals.load(many_lines, rows, {})
        table = window.table
        self.assertTrue(wait_until(lambda: table.view.horizontalScrollBar().maximum() > 0 and not table._fit_timer.isActive()))
        self.settle(table)
        before = table.fixed.geometry()
        table.view.horizontalScrollBar().setValue(table.view.horizontalScrollBar().maximum())
        self.app.processEvents()
        self.assertEqual(table.fixed.geometry(), before)
        self.assertEqual(table.view.horizontalScrollBar().value(), table.summary.horizontalScrollBar().value())
        for col in (3, 6, 12):
            body = table.view.visualRect(window.proxy.index(0, col))
            foot = table.summary.visualRect(window.totals.index(0, col))
            bx = table.view.viewport().mapTo(table, QPoint(body.x(), 0)).x()
            fx = table.summary.viewport().mapTo(table, QPoint(foot.x(), 0)).x()
            self.assertLessEqual(abs(bx-fx), 1)
        self.assertEqual(table.fixed.horizontalScrollBar().maximum(), 0)
        self.assertEqual(table.fixed.viewport().height(), table.view.viewport().height())

    def test_ten_supplier_scroll_keeps_geometry_and_range_stable(self):
        from PySide6.QtTest import QTest
        window = self.window()
        rows = [(i+100, f'Supplier {i}', None, None) for i in range(10)]
        many_lines = dict(window.request, lines=window.request['lines']*20)
        window.matrix.load(many_lines, rows, {})
        window.totals.load(many_lines, rows, {})
        table = window.table
        bar = table.view.horizontalScrollBar()
        self.assertTrue(wait_until(lambda: bar.maximum() > 0 and not table._fit_timer.isActive()))
        self.settle(table)  # the scroll bar appearing re-fits the table once more; under load that was late
        before, maximum = table.fixed.geometry(), bar.maximum()
        for fraction in (0, 25, 50, 75, 100, 50, 0):
            with self.subTest(fraction=fraction):
                bar.setValue(bar.maximum()*fraction//100)
                self.app.processEvents()
                QTest.qWait(100)
                self.assertEqual(table.fixed.geometry(), before)
                self.assertEqual(bar.maximum(), maximum)
                self.assertEqual(table.fixed.viewport().height(), table.view.viewport().height())
                self.assertEqual(bar.value(), table.summary.horizontalScrollBar().value())

    def test_tab_arrows_cross_fixed_and_scrollable_views_in_rtl(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        window = self.window()
        table = window.table
        table.fixed.setCurrentIndex(window.proxy.index(0, 2))
        table.fixed.setFocus()
        QTest.keyClick(table.fixed, Qt.Key.Key_Tab)
        self.assertEqual(table.view.currentIndex().column(), 3)
        QTest.keyClick(table.view, Qt.Key.Key_Right)
        self.assertEqual(table.fixed.currentIndex().column(), 2)
        QTest.keyClick(table.fixed, Qt.Key.Key_Left)
        self.assertEqual(table.view.currentIndex().column(), 3)
        QTest.keyClick(table.view, Qt.Key.Key_Down)
        self.assertEqual(table.view.currentIndex().row(), 1)
        table.view.setCurrentIndex(window.proxy.index(window.proxy.rowCount()-1, window.proxy.columnCount()-1))
        table.view.setFocus()
        self.app.processEvents()
        QTest.keyClick(table.view, Qt.Key.Key_Tab)
        self.assertIsNotNone(self.app.focusWidget())
        self.assertNotIn(self.app.focusWidget(), (table.fixed, table.view))
        table.fixed.setCurrentIndex(window.proxy.index(0, 0))
        table.fixed.setFocus()
        QTest.keyClick(table.fixed, Qt.Key.Key_Backtab)
        self.assertIsNotNone(self.app.focusWidget())
        self.assertNotIn(self.app.focusWidget(), (table.fixed, table.view))

    def test_load_failure_clears_old_prices_and_remains_distinct_from_empty(self):
        window = self.window()
        with patch('morv.ui.rfq_workspace.rfq.get_request', side_effect=ValueError('denied')):
            window.reload()
            self.assertTrue(wait_until(lambda: not window._running))
        self.assertEqual(window.matrix.rowCount(), 0)
        self.assertIn('تعذر', window.meta.text())
        self.assertIn('denied', window.notice.text())
        self.assert_no_workspace_approval(window)
        self.assertFalse(window.edit_button.isEnabled())

    def test_current_permission_is_rechecked_on_reload(self):
        window = self.window()
        window.session.user = self.fixture.cashier
        window.reload()
        self.assertTrue(wait_until(lambda: not window._running))
        self.assertEqual(window.matrix.rowCount(), 0)
        self.assertEqual(window.matrix.responses, ())
        self.assertIn('0', window.parties.count_label.text())
        self.assertFalse(window.edit_button.isEnabled())

    def test_file_database_snapshot_load_runs_off_the_ui_thread(self):
        import threading
        from morv.infra import rfq
        from morv.ui import workers
        from morv.ui.rfq_workspace import RfqWorkspace
        old = workers.SYNC
        self.addCleanup(setattr, workers, 'SYNC', old)
        workers.SYNC = False
        current, called = threading.get_ident(), []
        original = rfq.get_request

        def read(con, user, request_id):
            called.append(threading.get_ident())
            return original(con, user, request_id)

        with patch('morv.ui.rfq_workspace.rfq.get_request', side_effect=read):
            window = own_widget(self, RfqWorkspace(self.session, self.request.request_id))
            window.show()
            self.assertTrue(wait_until(lambda: not window._running))
        self.assertEqual(window.matrix.rowCount(), 2)
        self.assertTrue(called)
        self.assertTrue(all(t != current for t in called))

    def test_reloads_coalesce_without_parallel_workers_or_stale_display(self):
        window = self.window()
        callbacks = []
        with patch('morv.ui.rfq_workspace.run_async', side_effect=lambda fn, done, owner, con: callbacks.append((fn, done))):
            window.reload()
            window.reload()
            window.reload()
            self.assertEqual(len(callbacks), 1)
            data = callbacks[0][0](self.fixture.con)
            callbacks[0][1](data, '')
            self.assertEqual(len(callbacks), 2)
            callbacks[1][1](data, '')
            self.assertFalse(window._running)

    def test_page_opens_editable_workspace_for_new_and_existing_request(self):
        from morv.ui.rfq_page import RfqPage
        page = own_widget(self, RfqPage(self.session,requests=True))
        with patch('morv.ui.rfq_page.RfqWorkspace') as workspace:
            workspace.return_value.exec.return_value = 0
            workspace.return_value.saved = None
            page.open_dialog(self.request.request_id)
            workspace.assert_called_once_with(self.session, self.request.request_id, page, editable=True)
            workspace.reset_mock()
            page.open_dialog(None)
            workspace.assert_called_once_with(self.session, None, page, editable=True)

    def test_committed_editor_change_refreshes_page_even_when_workspace_closes_normally(self):
        from morv.ui.rfq_page import RfqPage
        page = own_widget(self, RfqPage(self.session,requests=True))
        with patch('morv.ui.rfq_page.RfqWorkspace') as workspace, patch.object(page, 'reload') as reload:
            workspace.return_value.exec.return_value = 0
            workspace.return_value.saved = self.request
            page.open_dialog(self.request.request_id)
            reload.assert_called_once_with(keep_id=self.request.request_id)

    def test_multiple_dot_lots_alternative_and_terms_survive_view_filters(self):
        from morv.core.rfq import Discount, QuantityPrice, QuoteLine, QuoteTerms
        from morv.infra import rfq
        from PySide6.QtCore import Qt
        row = rfq.get_request(self.fixture.con, self.fixture.admin, self.request.request_id)['lines'][0]
        terms = QuoteTerms(price_mode='exclusive', freight_amount=1500, freight_taxable=True,
                           invoice_discount=Discount('percent', 100), payment_days=30, warranty='warranty')
        saved = rfq.save_quote(self.fixture.con, self.fixture.admin, **self.fixture.quote_args(
            self.request, terms=terms, lines=(
                QuoteLine(row['id'], 'lot-a', 4, 10000, dot='2324', conformity='match',
                          tax_rate_bp=1400, deductible=True, tiers=(QuantityPrice(2, 9900),)),
                QuoteLine(row['id'], 'lot-b', 6, 12000, dot='2424', conformity='different',
                          offered_item_id=self.fixture.items[2], tax_rate_bp=1400, deductible=False))))
        expected = rfq.get_quote(self.fixture.con, self.fixture.admin, saved.revision_id)
        before = '\n'.join(self.fixture.con.iterdump())
        window = self.window()
        column = next(i+3 for i, r in enumerate(window.matrix.responses) if r[0] == self.fixture.suppliers[0])
        cell = window.matrix.index(0, column)
        self.assertIn('2 دفعات', cell.data())
        self.assertIn('2324', cell.data(Qt.ItemDataRole.ToolTipRole))
        self.assertIn('2424', cell.data(Qt.ItemDataRole.ToolTipRole))
        loaded = window.offers[self.fixture.suppliers[0]]
        self.assertEqual(loaded.terms, expected['terms'])
        self.assertEqual(loaded.lines, expected['lines'])
        window.query.setText('unknown')
        window.query.clear()
        window.reload()
        self.assertTrue(wait_until(lambda: not window._running))
        self.assertEqual(before, '\n'.join(self.fixture.con.iterdump()))

    def test_existing_full_ui_cycle_with_partial_receipts_survives_workspace_visits(self):
        from morv.infra import rfq_awards
        from morv.ui.rfq_compare_dialog import CompareDialog
        from morv.ui.rfq_dialogs import QuoteDialog, RequestDialog
        from morv.ui.rfq_receive_dialog import ReceiveDialog, ReceiveModel
        create = own_widget(self, RequestDialog(self.session))
        for sid in self.fixture.suppliers[:2]:
            create.parties.add_party((sid, f'Supplier {sid}', '01000000000'))
        for item, qty in zip(self.fixture.items[:2], (10, 5), strict=True):
            create._add_row(item, 'tire', f'Tire {item}')
            create.qty.setText(str(qty))
            create.add_line()
        create.save()
        self.assertIsNotNone(create.saved, create.notice.text())
        self.request = create.saved
        window = self.window()
        quote = own_widget(self, QuoteDialog(self.session, self.request.request_id))
        quote.price_mode.setCurrentIndex(quote.price_mode.findData('none'))
        for price in ('100.00', '200.00'):
            quote.price.setText(price)
            quote.dot.setText('2324')
            quote.conformity.setCurrentIndex(quote.conformity.findData('match'))
            quote.add_line()
        quote.save()
        self.assertIsNotNone(quote.saved, quote.notice.text())
        compare = own_widget(self, CompareDialog(self.session, self.request.request_id))
        compare.run_best()
        self.assertIsNotNone(compare.plan)
        self.assertTrue(compare.plan.complete)
        compare.approve()
        self.assertIsNotNone(compare.saved, compare.notice.text())
        con = self.fixture.con
        self.assertEqual(con.execute('SELECT count(*) FROM journal_entries').fetchone()[0], 0)
        self.assertEqual(con.execute('SELECT count(*) FROM stock_lots').fetchone()[0], 0)
        window.reload()
        self.assertTrue(wait_until(lambda: not window._running))
        self.assert_no_workspace_approval(window)
        award = rfq_awards.get_awards(con, self.fixture.admin, self.request.request_id)[-1]
        for i, quantities, remaining, total_received in ((1, (4, 2), [10, 5], 6), (2, (6, 3), [6, 3], 15)):
            receive = own_widget(self, ReceiveDialog(self.session, award['id']))
            self.assertEqual([line['remaining'] for line in receive.model.lines], remaining)
            self.assertEqual(receive.model.quantities, [0, 0])
            self.assertIsNone(receive.preview)
            receive.invoice_no.setText(f'UX01-{i}')
            receive.reviewed.setChecked(True)
            self.assertFalse(receive.post_button.isEnabled())
            receive.save()
            self.assertIsNone(receive.saved)
            self.assertEqual(con.execute('SELECT count(*) FROM purchase_invoices').fetchone()[0], i-1)
            for row, qty in enumerate(quantities):
                self.assertTrue(receive.model.setData(receive.model.index(row, ReceiveModel.QTY), qty))
            self.assertFalse(receive.reviewed.isChecked())
            self.assertIsNotNone(receive.preview, receive.notice.text())
            self.assertFalse(receive.post_button.isEnabled())
            receive.reviewed.setChecked(True)
            self.assertTrue(receive.post_button.isEnabled())
            receive.save()
            self.assertIsNotNone(receive.saved, receive.notice.text())
            self.assertEqual(con.execute('SELECT sum(qty) FROM purchase_lines').fetchone()[0], total_received)
        self.assertEqual(con.execute('SELECT sum(qty) FROM purchase_lines').fetchone()[0], 15)
        self.assertEqual(con.execute('SELECT sum(qty_on_hand) FROM stock_lots').fetchone()[0], 15)
        self.assertEqual(con.execute('SELECT count(*) FROM purchase_invoices').fetchone()[0], 2)
        self.assertEqual(con.execute('SELECT count(*) FROM purchase_rfq_links').fetchone()[0], 4)
        self.assertEqual(con.execute('SELECT sum(debit)-sum(credit) FROM journal_lines').fetchone()[0], 0)
        self.assertFalse(rfq_awards.get_awards(con, self.fixture.admin, self.request.request_id)[-1]['effective'])
