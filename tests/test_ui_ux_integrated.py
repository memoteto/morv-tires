"""One fake shop journey from keyboard sale refusal to posting, search, return and dashboard."""
import os
import tempfile
import unittest
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from tests.qt_app import capture_refusals, get_app, own_widget, require_qt, wait_until


@require_qt()
class IntegratedUxTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui import theme, workers
        from morv.ui.session import Session
        from morv.ui.shell import MainWindow
        from tools import try_ux

        tmp = tempfile.TemporaryDirectory(prefix="morv-ux-test-")
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name}))
        try_ux.prepare(Path(tmp.name))
        self.con = open_main_db(Path(tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.list_users(self.con)[0]
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        self.enterContext(patch.object(workers, "SYNC", True))
        theme.load_bundled_fonts()
        theme.apply(self.app)
        self.refusals = capture_refusals(self)
        # No old battery is received in this keyboard/stock journey.
        self.enterContext(patch("morv.ui.pos_page.ask_forgotten_old_battery", return_value="none"))
        self.win = own_widget(self, MainWindow(self.session, self.app))
        self.win.health_timer.stop()
        self.win.alert_feed.timer.stop()
        self.win.resize(1366, 720)
        self.win.show()
        self.app.processEvents()
        self.activate(self.win)
        self.keys = 0

    def activate(self, window):
        from PySide6.QtWidgets import QApplication

        QApplication.setActiveWindow(window)
        self.assertTrue(wait_until(window.isActiveWindow), "The test window did not become active")

    def press(self, key, mods=None):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        target = self.app.focusWidget()
        self.assertIsNotNone(target)
        QTest.keyClick(target, key, mods if mods is not None else Qt.KeyboardModifier.NoModifier)
        self.keys += 1
        self.app.processEvents()

    def type_text(self, text):
        from PySide6.QtTest import QTest

        target = self.app.focusWidget()
        self.assertIsNotNone(target)
        QTest.keyClicks(target, text)
        self.keys += len(text)
        self.app.processEvents()

    def enter_cash(self, pos, text):
        from PySide6.QtCore import Qt

        self.press(Qt.Key.Key_F8)
        self.assertTrue(wait_until(pos.pay1_method.hasFocus))
        for _ in range(60):
            if pos.pay1_received.hasFocus():
                break
            self.press(Qt.Key.Key_Tab)
        self.assertTrue(pos.pay1_received.hasFocus(), "Cash amount must be reachable from F8 by Tab")
        self.press(Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        self.type_text(text)
        self.press(Qt.Key.Key_Return)
        self.assertTrue(wait_until(pos.post_btn.hasFocus))

    def snapshot(self):
        tables = ("sales", "sale_lines", "sale_payments", "sale_returns", "journal_entries", "journal_lines",
                  "stock_issues", "stock_lots", "stock_movements", "cost_layers", "cost_allocations", "audit_log")
        return tuple(self.con.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in tables)

    def test_refusal_keyboard_sale_search_return_dashboard_and_rights(self):
        from PySide6.QtCore import Qt
        from morv.core.money import fmt
        from morv.core.text import ltr
        from morv.infra import dashboard_view, inventory, ledger, reports, sale_returns, users
        from morv.infra.sale_returns import ReturnLineIn
        from morv.ui.global_search import GlobalSearchDialog
        from tools.try_ux import BATTERY_BARCODE

        self.win.go_key("pos")
        self.app.processEvents()
        pos = self.win.pages["sales"].form_page
        self.activate(self.win)
        self.assertTrue(wait_until(pos.item_search.hasFocus))
        start = perf_counter()
        self.type_text(BATTERY_BARCODE)
        self.press(Qt.Key.Key_Return)
        self.assertEqual(len(pos._rows), 1)
        row = pos._rows[0]
        self.press(Qt.Key.Key_F6)
        self.assertTrue(wait_until(row["qty_spin"].hasFocus))
        self.press(Qt.Key.Key_Up)
        self.press(Qt.Key.Key_Up)
        self.assertEqual(row["qty_spin"].value(), 3)
        self.enter_cash(pos, "6000.00")
        before = self.snapshot()
        self.press(Qt.Key.Key_F9)
        self.assertIsNone(pos.posted)
        self.assertEqual(len(self.refusals), 1)
        self.assertEqual(self.refusals[0].headline, "الكمية المتاحة غير كافية")
        self.assertEqual([(f.label, f.value) for f in self.refusals[0].facts],
                         [("المتاح", "2"), ("المطلوب", "3"), ("العجز", "1")])
        self.assertEqual(row["qty_spin"].value(), 3)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(wait_until(row["qty_spin"].hasFocus))

        self.press(Qt.Key.Key_Down)
        self.press(Qt.Key.Key_Down)
        self.assertEqual(row["qty_spin"].value(), 1)
        self.enter_cash(pos, "2000.00")
        self.assertEqual(self.snapshot(), before)
        self.activate(self.win)
        self.press(Qt.Key.Key_F9)
        self.assertTrue(wait_until(lambda: pos.posted is not None))
        posted = pos.posted
        self.assertEqual(posted.total, 200000)
        self.assertTrue(wait_until(pos.item_search.hasFocus))
        self.assertEqual(ledger.account_balance(self.con, "1110"), 550000)
        self.assertEqual(ledger.account_balance(self.con, "1410"), 600000)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(ledger.incomplete_entries(self.con), [])
        print(f"UX05 keyboard refusal-retry-post: clicks=0 keys={self.keys} "
              f"elapsed_ms={(perf_counter() - start) * 1000:.1f}", flush=True)

        after = self.snapshot()
        self.press(Qt.Key.Key_F9)
        self.assertEqual(self.snapshot(), after)
        dlg = own_widget(self, GlobalSearchDialog(self.session, self.win, blocked=self.win._search_block_reason))
        dlg.show()
        self.activate(dlg)
        self.assertTrue(wait_until(dlg.search.hasFocus))
        start = perf_counter()
        first_key = self.keys
        self.type_text(posted.number)
        self.assertTrue(wait_until(lambda: dlg.results.currentItem() is not None))
        self.assertEqual(dlg.results.currentItem().data(Qt.ItemDataRole.UserRole).record_id, posted.id)
        self.press(Qt.Key.Key_Return)
        self.assertIsNotNone(dlg.hit)
        self.assertEqual((dlg.hit.kind, dlg.hit.record_id), ("sales", posted.id))
        self.assertTrue(self.win._open_search_hit(dlg.hit))
        workspace = self.win.pages["sales"]
        self.assertIs(workspace.tabs.currentWidget(), workspace.list_page)
        self.assertEqual(workspace.list_page.current_id, posted.id)
        self.assertEqual(self.snapshot(), after)
        print(f"UX05 search dialog to record: keys={self.keys - first_key} "
              f"elapsed_ms={(perf_counter() - start) * 1000:.1f}", flush=True)

        self.win.go_key("home")
        home = self.win.pages["home"]
        home.reload()
        self.assertEqual(home.kpi_values["sales"][0].text(), ltr(fmt(200000)))
        self.assertEqual(home.kpi_values["coll"][0].text(), ltr(fmt(200000)))
        self.assertEqual(home.kpi_values["cash"][0].text(), ltr(fmt(550000)))
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (posted.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key="ux05-return-01", sale_id=posted.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="مرتجع تجريبي",
                                 refund_method="cash")
        home.reload()
        self.assertEqual(home.kpi_values["sales"][0].text(), ltr(fmt(0)))
        self.assertEqual(home.kpi_values["coll"][0].text(), ltr(fmt(0)))
        self.assertEqual(home.kpi_values["cash"][0].text(), ltr(fmt(350000)))
        self.assertEqual(home.chart.points[-1].value, 0)
        from datetime import date
        day = date.today().isoformat()
        self.assertEqual(reports.daily_sales(self.con, day, day).rows[-1][1][4], 0)
        self.assertEqual(ledger.account_balance(self.con, "1410"), 720000)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(ledger.incomplete_entries(self.con), [])

        cashier = users.create_user(self.con, self.admin, "uxcashier", "كاشير تجريبي", "Cash12345", "cashier")
        for perm in ("sales.post", "reports.view", "installments.manage", "treasury.view"):
            users.set_permission(self.con, self.admin, cashier.id, perm, False)
        self.session.user = cashier
        before = self.snapshot()
        home.reload()
        view = dashboard_view.get(self.con, by=cashier, include_alerts=False)
        self.assertEqual(view.allowed, frozenset())
        self.assertEqual(home.chart.points, ())
        self.assertTrue(all(value.text() == "—" for value, _ in home.kpi_values.values()))
        self.assertTrue(all(not button.isEnabled() for button in home.kpi_buttons.values()))
        self.assertFalse(self.win._open_search_hit(dlg.hit))
        self.assertEqual(self.snapshot(), before)
