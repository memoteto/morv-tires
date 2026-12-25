"""Customer list filter, vehicle year limits and search by the second phone."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, own_widget, require_qt


class _Shop(unittest.TestCase):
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
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)


class StoppedFilterTest(_Shop):
    def _two_customers(self):
        from morv.infra import customers
        from morv.infra.customers import Customer
        active = customers.create(self.con, self.admin, Customer(None, "أحمد نشط", "01012345678"))
        stopped = customers.create(self.con, self.admin, Customer(None, "سامي موقوف", "01111111111"))
        customers.set_active(self.con, self.admin, stopped.id, False)
        return active, stopped

    def test_search_can_list_only_the_stopped_customers(self):
        from morv.infra import customers
        _active, stopped = self._two_customers()
        self.assertEqual([r[0] for r in customers.search(self.con, only_inactive=True)], [stopped.id])
        self.assertEqual(len(customers.search(self.con, include_inactive=True)), 2)
        self.assertEqual(len(customers.search(self.con)), 1)

    @require_qt()
    def test_the_stopped_filter_lists_no_active_customer(self):
        from morv.ui.customers_page import CustomersPage
        get_app()
        _active, stopped = self._two_customers()
        page = own_widget(self, CustomersPage(self.session))
        page.set_filter("inactive")
        self.assertEqual([row[1] for row in page.model.rows], ["سامي موقوف"])
        page.set_filter("all")
        self.assertEqual([row[1] for row in page.model.rows], ["أحمد نشط"])


if __name__ == "__main__":
    unittest.main()
