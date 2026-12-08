"""Keyboard, stale results, authorization and draft protection for global search."""
import os
import unittest
from unittest.mock import patch

from tests import test_global_search as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until


@require_qt()
class GlobalSearchUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme, workers
        from morv.ui.session import Session
        self.f = fixtures.GlobalSearchTest("test_arabic_names_phones_barcode_code_and_size")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": self.f.tmp.name}))
        self.app = get_app()
        self.enterContext(patch.object(workers, "SYNC", True))
        theme.load_bundled_fonts()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session = Session(self.f.con, self.f.admin)

    def window(self):
        from morv.ui.shell import MainWindow
        win = own_widget(self, MainWindow(self.session, self.app))
        win.health_timer.stop()
        win.show()
        self.app.processEvents()
        return win

    def dialog(self, by=None):
        from PySide6.QtWidgets import QWidget
        from morv.ui.global_search import GlobalSearchDialog
        from morv.ui.session import Session
        parent = own_widget(self, QWidget())
        parent.show()
        dlg = own_widget(self, GlobalSearchDialog(Session(self.f.con, by or self.f.admin), parent))
        dlg.show()
        return dlg

    def test_keyboard_skips_headers_and_opens_selected_record(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.f.documents()
        dlg = self.dialog()
        dlg.search.setText("احمد")
        self.assertTrue(wait_until(lambda: dlg.results.currentItem() is not None))
        role = Qt.ItemDataRole.UserRole
        self.assertEqual(dlg.results.currentItem().data(role).kind, "customers")
        QTest.keyClick(dlg.search, Qt.Key.Key_Down)
        self.assertEqual(dlg.results.currentItem().data(role).kind, "sales")
        QTest.keyClick(dlg.search, Qt.Key.Key_Up)
        QTest.keyClick(dlg.search, Qt.Key.Key_Return)
        self.assertEqual((dlg.hit.kind, dlg.hit.record_id), ("customers", self.f.customer))

    def test_coalesces_edits_and_ignores_stale_and_closed_callbacks(self):
        from PySide6.QtCore import Qt
        dlg = self.dialog()
        pending = []

        def defer(fn, done, owner, con):
            pending.append((fn, done))

        with patch("morv.ui.global_search.run_async", side_effect=defer):
            dlg.search.setText("احمد")
            dlg._timer.stop()
            dlg._launch()
            dlg.search.setText("النور")
            dlg._timer.stop()
            dlg._launch()
            self.assertEqual(len(pending), 1)
            fn, done = pending[0]
            done(fn(self.f.con), "")
            self.assertEqual(dlg.results.count(), 0)
            self.assertEqual(len(pending), 2)
            fn, done = pending[1]
            done(fn(self.f.con), "")
            self.assertEqual(dlg.results.currentItem().data(Qt.ItemDataRole.UserRole).kind, "suppliers")
            dlg.search.setText("احمد")
            dlg._timer.stop()
            dlg._launch()
            dlg.reject()
            fn, done = pending[2]
            done(fn(self.f.con), "")
            self.assertEqual(dlg.results.count(), 0)
            self.assertFalse(dlg._timer.isActive())

    def test_permission_revoked_during_read_and_before_open(self):
        from morv.infra import global_search, users
        _, sale, _ = self.f.documents()
        dlg = self.dialog(self.f.cashier)
        before = global_search.search(self.f.con, self.f.cashier, sale.number)
        self.assertTrue(any(h.kind == "sales" for h in before))
        with patch("morv.ui.global_search.run_async"):
            dlg.search.setText(sale.number)
            dlg._timer.stop()
            dlg._launch()
            users.set_permission(self.f.con, self.f.admin, self.f.cashier.id, "sales.post", False)
            dlg._complete(dlg._generation, before, "")
            self.assertEqual(dlg.results.count(), 0)
            users.set_permission(self.f.con, self.f.admin, self.f.cashier.id, "sales.post", True)
            dlg._complete(dlg._generation, before, "")
            self.assertIsNotNone(dlg.results.currentItem())
            users.set_permission(self.f.con, self.f.admin, self.f.cashier.id, "sales.post", False)
            dlg._activate(dlg.results.currentItem())
            self.assertIsNone(dlg.hit)
            self.assertEqual(dlg.results.count(), 0)

    def test_all_destinations_open_exact_record_and_do_not_post(self):
        from morv.infra import global_search
        buy, sale, contract = self.f.documents()
        win = self.window()
        con = self.f.con
        tables = ("journal_entries", "purchase_invoices", "sales", "installment_contracts", "stock_movements")
        before = tuple(con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables)
        for kind, record_id in (("customers", self.f.customer), ("suppliers", self.f.supplier),
                                ("inventory", self.f.tire), ("sales", sale.id),
                                ("purchases", buy.id), ("installments", contract.id)):
            with self.subTest(kind=kind):
                if kind == "sales":
                    win.go_key("sales")
                    workspace = win.pages["sales"]
                    self.assertIsNotNone(workspace.quotes_page)
                    workspace.tabs.setCurrentWidget(workspace.quotes_page)
                    self.assertIs(workspace.tabs.currentWidget(), workspace.quotes_page)
                hit = global_search.resolve(con, self.f.admin, kind, record_id)
                self.assertTrue(win._open_search_hit(hit))
                page = win.pages[kind]
                if kind == "inventory":
                    page = page.items_tab
                elif kind == "sales":
                    self.assertIs(page.tabs.currentWidget(), page.list_page)
                    page = page.list_page
                elif kind in ("purchases", "installments"):
                    page = page.list_page
                self.assertEqual(page.current_id, record_id)
        self.assertEqual(before, tuple(con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables))

    def test_pos_and_purchase_drafts_block_navigation_without_discard(self):
        from morv.infra import global_search
        win = self.window()
        hit = global_search.resolve(self.f.con, self.f.admin, "customers", self.f.customer)
        win.go_key("pos")
        pos = win.pages["sales"].form_page
        pos.note.setText("مسودة تجريبية")
        self.assertFalse(win._open_search_hit(hit))
        self.assertIs(win.stack.currentWidget(), win.pages["sales"])
        self.assertIs(win.pages["sales"].currentWidget(), pos)
        self.assertEqual(pos.note.text(), "مسودة تجريبية")
        pos.note.clear()
        win.go_key("purchases")
        purchases = win.pages["purchases"]
        purchases.open_form()
        purchases.form_page.inv_no.setText("DRAFT-TEST")
        self.assertFalse(win._open_search_hit(hit))
        self.assertIs(purchases.currentWidget(), purchases.form_page)
        self.assertEqual(purchases.form_page.inv_no.text(), "DRAFT-TEST")

    def test_destination_rechecks_after_its_async_fetch(self):
        from morv.infra import global_search
        win = self.window()
        win.go_key("customers")
        page = win.pages["customers"]
        hit = global_search.resolve(self.f.con, self.f.admin, "customers", self.f.customer)
        pending = []
        with patch("morv.ui.listpage.run_async", side_effect=lambda fn, done, *a: pending.append((fn, done))):
            self.assertTrue(win._open_search_hit(hit))
            self.assertEqual(len(pending), 1)
            fn, done = pending[0]
            rows = fn(self.f.con)
            self.f.con.execute("UPDATE customers SET active=0 WHERE id=?", (self.f.customer,))
            done(rows, "")
        self.assertIsNone(page.current_id)
        self.assertFalse(page.model.rows)

    def test_close_while_real_worker_runs(self):
        from morv.ui import workers
        dlg = self.dialog()
        with patch.object(workers, "SYNC", False):
            dlg.search.setText("احمد")
            dlg._timer.stop()
            dlg._launch()
            self.assertTrue(dlg._running)
            dlg.reject()
            self.assertTrue(wait_until(lambda: not workers._LIVE))
        self.assertEqual(dlg.results.count(), 0)
        self.assertIsNone(dlg.hit)
