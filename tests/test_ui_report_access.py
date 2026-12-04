"""Reports screen: cost hidden or refused by right, and rights withdrawn while open or loading."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import capture_refusals, get_app, require_qt

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@require_qt()
class ReportAccessScreenTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        from tools.seed_fake import seed_activity
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        seed_activity(self.con, self.admin, 12, 15)
        self.shown = capture_refusals(self)
        self.users, self.Session, self.app = users, Session, get_app()

    def user_session(self, name, perms):
        user = self.users.create_user(self.con, self.admin, name, name, "Karim12345", "cashier")
        for perm in perms:
            self.users.set_permission(self.con, self.admin, user.id, perm, True)
        self.uid = user.id
        return self.Session(self.con, self.users.get_user(self.con, user.id))

    def page(self, session, key):
        from morv.ui.reports_page import CUSTOM, ReportsPage
        from morv.ui.widgets import dispose
        page = ReportsPage(session)
        self.addCleanup(dispose, page, self.app)
        page.from_edit.setText("2026-01-01")
        page.to_edit.setText("2026-12-31")
        page.set_filter(CUSTOM)
        page.report_combo.setCurrentIndex(page.report_combo.findData(key))
        return page

    def test_view_only_user_sees_and_exports_sales_without_cost_columns(self):
        page = self.page(self.user_session("viewer1", ["reports.view"]), "sales_profit")
        self.assertNotIn("الربح", page.table.headers)
        for name, export in (("a.csv", page.export_csv_to), ("a.xlsx", page.export_xlsx_to), ("a.pdf", page.export_pdf_to)):
            path = self.tmp / name
            export(str(path))
            self.assertTrue(path.exists(), name)
        text = (self.tmp / "a.csv").read_text(encoding="utf-8-sig")
        for word in ("الربح", "الهامش", "التكلفة"):
            self.assertNotIn(word, text)
        self.assertEqual(self.shown, [])

    def test_stock_valuation_is_refused_without_cost_right_and_exports_stay_off(self):
        page = self.page(self.user_session("viewer2", ["reports.view"]), "stock_valuation")
        self.assertIsNone(page.table)
        self.assertFalse(page.export_csv_btn.isEnabled())
        self.assertFalse(page.export_pdf_btn.isEnabled())
        self.assertIn("التكلفة", page.empty_label.text())

    def test_cost_right_withdrawn_while_open_blocks_every_export_and_clears_the_table(self):
        page = self.page(self.user_session("viewer3", ["reports.view", "items.cost_view"]), "sales_profit")
        self.assertIn("الربح", page.table.headers)
        self.users.set_permission(self.con, self.admin, self.uid, "items.cost_view", False)
        for name, export in (("b.csv", page.export_csv_to), ("b.xlsx", page.export_xlsx_to), ("b.pdf", page.export_pdf_to)):
            export(str(self.tmp / name))
            self.assertFalse((self.tmp / name).exists(), name)
        self.assertIsNone(page.table)
        self.assertEqual(page.model.rows, [])
        self.assertGreaterEqual(len(self.shown), 1)

    def test_view_right_withdrawn_while_open_blocks_export(self):
        page = self.page(self.user_session("viewer4", ["reports.view"]), "daily_sales")
        self.assertIsNotNone(page.table)
        self.users.set_permission(self.con, self.admin, self.uid, "reports.view", False)
        page.export_csv_to(str(self.tmp / "c.csv"))
        self.assertFalse((self.tmp / "c.csv").exists())
        self.assertIsNone(page.table)

    def test_result_loaded_before_a_revocation_is_dropped_when_it_arrives(self):
        from morv.infra import reports
        from morv.ui.reports_page import _Rows
        page = self.page(self.user_session("viewer5", ["reports.view", "items.cost_view"]), "sales_profit")
        full = reports.build(self.con, "sales_profit", "2026-01-01", "2026-12-31")
        self.users.set_permission(self.con, self.admin, self.uid, "items.cost_view", False)
        rows = _Rows(enumerate(full.rows, start=1))
        rows.table = full
        page._on_fetch_done(rows, None, None, page._fetch_gen)
        self.assertIsNone(page.table)
        self.assertEqual(page.model.rows, [])


if __name__ == "__main__":
    unittest.main()
