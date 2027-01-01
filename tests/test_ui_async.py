"""Real threaded path of run_async: delivery, errors, and owners destroyed mid-fetch."""
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt


@require_qt()
class RunAsyncTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import workers
        self.app = get_app()
        assert_no_widget_leaks(self)
        self.workers = workers
        workers.SYNC = False
        self.addCleanup(setattr, workers, "SYNC", True)

    def pump(self, until, timeout=5.0):
        end = time.time() + timeout
        while not until() and time.time() < end:
            self.app.processEvents()
            time.sleep(0.005)

    def file_db(self):
        from morv.infra.db.bootstrap import open_main_db
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        os.environ["MORV_DATA_DIR"] = str(tmp)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        con = open_main_db(tmp / "morv_tires.db")
        self.addCleanup(con.close)
        self.addCleanup(self.workers.wait_all)
        return con

    def test_closing_window_rejects_pending_and_new_work_without_affecting_other_windows(self):
        from PySide6.QtWidgets import QWidget
        old = own_widget(self, QWidget())
        page = QWidget(old)
        new = own_widget(self, QWidget())
        calls = []
        self.workers.run_task(lambda: "pending", lambda value, err: calls.append(value), page)
        old._morv_retired = True
        self.workers.run_task(lambda: calls.append("started"), lambda *_: calls.append("late"), page)
        self.workers.run_task(lambda: "current", lambda value, err: calls.append(value), new)
        self.pump(lambda: "current" in calls)
        self.workers.wait_all()
        self.app.processEvents()
        self.assertEqual(["current"], calls)

    def test_result_is_delivered_on_the_ui_thread(self):
        from PySide6.QtWidgets import QWidget
        con = self.file_db()
        owner = own_widget(self, QWidget())
        got = []
        self.workers.run_async(lambda c: threading.current_thread().name,
                               lambda r, e: got.append((r, e, threading.current_thread().name)), owner, con)
        self.pump(lambda: got)
        self.assertEqual(len(got), 1)
        worker_thread, err, delivered_on = got[0]
        self.assertEqual(err, "")
        self.assertEqual(delivered_on, threading.main_thread().name)
        self.assertNotEqual(worker_thread, threading.main_thread().name)

    def test_journal_csv_is_written_by_a_reader_off_the_ui_thread(self):
        from PySide6.QtWidgets import QWidget

        from morv.infra import ledger, reports, users
        from morv.infra.db.connection import transaction
        con = self.file_db()
        admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
        with transaction(con):
            ledger.post_entry(con, admin, "2026-11-02", "sale", 1, "بيع", [("1110", 500, 0), ("4110", 0, 500)])
        target = Path(tempfile.mkdtemp()) / "journal.csv"
        self.addCleanup(shutil.rmtree, target.parent, True)
        owner, got = own_widget(self, QWidget()), []
        self.workers.run_async(lambda c: (threading.current_thread().name,
                                          reports.journal_csv(c, "2026-11-01", "2026-11-30", str(target))),
                               lambda r, e: got.append((r, e)), owner, con)
        self.pump(lambda: got)
        (worker_thread, _), err = got[0]
        self.assertEqual(err, "")
        self.assertNotEqual(worker_thread, threading.main_thread().name)
        self.assertIn("1 قيدًا", target.read_text(encoding="utf-8-sig"))

    def test_error_is_reported_not_swallowed(self):
        from PySide6.QtWidgets import QWidget
        con = self.file_db()
        owner = own_widget(self, QWidget())
        got = []

        def boom(_c):
            raise ValueError("bad query")

        self.workers.run_async(boom, lambda r, e: got.append((r, e)), owner, con)
        self.pump(lambda: got)
        self.assertEqual(got, [(None, "bad query")])

    def test_owner_destroyed_mid_fetch_neither_crashes_nor_calls_back(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QWidget
        con = self.file_db()
        owner = own_widget(self, QWidget())
        gate = threading.Event()
        self.addCleanup(gate.set)
        got = []
        self.workers.run_async(lambda c: gate.wait(5), lambda r, e: got.append(r), owner, con)
        owner.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gate.set()
        self.workers.wait_all()
        self.pump(lambda: not self.workers._LIVE)
        self.assertEqual(got, [])
        self.assertEqual(len(self.workers._LIVE), 0)

    def test_reader_is_closed_even_when_the_fetch_fails(self):
        import sqlite3
        from PySide6.QtWidgets import QWidget
        seen = []
        real = self.workers.open_reader

        def spy(path):
            seen.append(real(path))
            return seen[-1]

        self.workers.open_reader = spy
        self.addCleanup(setattr, self.workers, "open_reader", real)
        got = []

        def boom(_c):
            raise ValueError("x")

        con = self.file_db()
        owner = own_widget(self, QWidget())
        self.workers.run_async(boom, lambda r, e: got.append(e), owner, con)
        self.pump(lambda: got)
        self.assertEqual(len(seen), 1)
        with self.assertRaises(sqlite3.ProgrammingError):
            seen[0].execute("SELECT 1")

    def test_every_list_page_fetches_through_a_read_only_reader(self):
        self.workers.SYNC = True    # pages load inline here; only fetch() is run on the reader
        from morv.infra import dashboard_view, users
        from morv.infra.db.connection import db_path, open_reader
        from morv.ui.customers_page import CustomersPage
        from morv.ui.inventory_page import ItemsPage
        from morv.ui.installments_page import ContractsPage
        from morv.ui.purchases_page import PurchasesListPage
        from morv.ui.sales_page import SalesPage
        from morv.ui.session import Session
        from morv.ui.stock_pages import LotsPage, StockPage
        from morv.ui.suppliers_page import SuppliersPage
        con = self.file_db()
        admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
        session = Session(con, admin)
        reader = open_reader(db_path(con))
        self.addCleanup(reader.close)
        for cls in (CustomersPage, ItemsPage, ContractsPage, PurchasesListPage, SalesPage, LotsPage,
                    StockPage, SuppliersPage):
            with self.subTest(page=cls.__name__):
                page = own_widget(self, cls(session))
                self.assertIsInstance(page.fetch(reader, "", page.filter_key, 0), list)
        self.assertIsNotNone(dashboard_view.get(reader, period="today"))

    def test_failed_setup_and_test_dispose_widgets_before_closing_database(self):
        import sqlite3
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QWidget
        from shiboken6 import isValid

        for fail_setup in (False, True):
            with self.subTest(fail_setup=fail_setup):
                destroyed, timed_out, widgets = [], [], []

                class FailingCase(unittest.TestCase):
                    def setUp(self, widgets=widgets, destroyed=destroyed,
                              timed_out=timed_out, fail_setup=fail_setup):
                        assert_no_widget_leaks(self)
                        con = sqlite3.connect(":memory:")
                        self.addCleanup(con.close)
                        widget = own_widget(self, QWidget())
                        widgets.append(widget)
                        widget.destroyed.connect(lambda: destroyed.append(con.execute("SELECT 1").fetchone()))
                        timer = QTimer(widget, singleShot=True, interval=0)
                        timer.timeout.connect(lambda: timed_out.append(True))
                        timer.start()
                        if fail_setup:
                            self.fail("intentional setup failure")

                    def runTest(self):
                        self.fail("intentional test failure")

                result = unittest.TestResult()
                FailingCase().run(result)
                self.assertEqual(len(result.failures), 1)
                self.assertEqual(result.errors, [])
                self.assertEqual(destroyed, [(1,)])
                self.assertEqual(timed_out, [])
                self.assertFalse(isValid(widgets[0]))


@require_qt()
class NavigationRefreshTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(self.con.close)
        admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, admin)
        self.app = get_app()
        assert_no_widget_leaks(self)

    def test_dashboard_rechecks_treasury_permission_on_delivery(self):
        from morv.core.money import fmt
        from morv.core.text import ltr
        from morv.infra import dashboard_view, ledger, users
        from morv.infra.db.connection import transaction
        from morv.ui.dashboard_page import DashboardPage

        admin = self.session.user
        cashier = users.create_user(self.con, admin, "cashier", "كاشير", "Cashier123", "cashier")
        users.set_permission(self.con, admin, cashier.id, "treasury.view", True)
        self.session.user = cashier
        with transaction(self.con):
            ledger.post_entry(self.con, admin, "2026-11-16", "test_sale", 1, "Test",
                              [("1110", 500000, 0), ("4110", 0, 500000)])
        page = own_widget(self, DashboardPage(self.session))
        view = dashboard_view.get(self.con, by=cashier, include_alerts=False)
        page._on_data(view)
        value, sub = page.kpi_values["cash"]
        self.assertEqual(value.text(), ltr(fmt(500000)))
        users.set_permission(self.con, admin, cashier.id, "treasury.view", False)
        page._on_data(view)
        self.assertEqual(value.text(), "—")
        self.assertEqual(sub.text(), "غير مصرح بالعرض")
        page._on_data(None)
        self.assertEqual(value.text(), "—")

    def test_returning_to_a_screen_shows_rows_added_meanwhile(self):
        from morv.ui.shell import MainWindow
        from morv.ui.widgets import dispose
        w = MainWindow(self.session, self.app)
        w.health_timer.stop()
        self.addCleanup(dispose, w, self.app)
        w.go_key("suppliers")
        page = w.pages["suppliers"]
        self.assertEqual(len(page.model.rows), 0)
        w.go_key("home")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        w.go_key("suppliers")
        self.assertEqual(len(page.model.rows), 1)


if __name__ == "__main__":
    unittest.main()
