"""Reports screen: cost hidden or refused by right, and rights withdrawn while open or loading."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import capture_refusals, get_app, require_qt, wait_until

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
        import csv
        from openpyxl import load_workbook
        from openpyxl.utils.cell import coordinate_from_string
        with (self.tmp / "a.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(tuple(rows[2]), page.table.headers)
        self.assertEqual(len(rows[3:]), len(page.table.rows))
        for word in ("الربح", "الهامش", "التكلفة"):
            self.assertNotIn(word, (self.tmp / "a.csv").read_text(encoding="utf-8-sig"))
        workbook = load_workbook(self.tmp / "a.xlsx")
        try:
            sheet = workbook.active
            header = coordinate_from_string(sheet.freeze_panes)[1] - 1
            self.assertEqual(tuple(c.value for c in sheet[header]), page.table.headers)
            self.assertEqual(sheet.max_row, header + len(page.table.rows))
        finally:
            workbook.close()
        self.assertEqual((self.tmp / "a.pdf").read_bytes()[:4], b"%PDF")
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

    def test_preview_after_revocation_cannot_reopen_cached_cost(self):
        page = self.page(self.user_session("preview", ["reports.view", "items.cost_view"]), "sales_profit")
        row_id = page.model.rows[0][0]
        page.show_preview_id(row_id)
        self.assertFalse(page.preview.isHidden())
        self.users.set_permission(self.con, self.admin, self.uid, "items.cost_view", False)
        page.show_preview_id(row_id)
        self.assertIsNone(page.table)
        self.assertTrue(page.preview.isHidden())
        self.assertEqual(page.model.rows, [])

    def test_visible_cached_report_is_cleared_without_user_action(self):
        page = self.page(self.user_session("visible", ["reports.view", "items.cost_view"]), "sales_profit")
        page.show()
        page.show_preview_id(page.model.rows[0][0])
        self.users.set_permission(self.con, self.admin, self.uid, "items.cost_view", False)
        self.assertTrue(wait_until(lambda: page.table is None))
        self.assertTrue(page.preview.isHidden())
        self.assertEqual(page.model.rows, [])
        self.assertNotIn("تخصيص طبقات", page.count_label.text())
        self.assertEqual(self.shown, [])

    def test_journal_csv_refuses_revocation_inside_the_read_snapshot(self):
        from morv.infra import reports
        from morv.infra.db.connection import open_db
        page = self.page(self.user_session("stream", ["reports.view", "items.cost_view"]), "journal")
        target = self.tmp / "journal.csv"
        target.write_bytes(b"previous")
        writer = open_db(self.tmp / "morv_tires.db")
        self.addCleanup(writer.close)
        original = reports._journal_groups
        revoked = []

        def groups(con, start, end):
            for group in original(con, start, end):
                if not revoked:
                    self.users.set_permission(writer, self.admin, self.uid, "items.cost_view", False)
                    revoked.append(True)
                yield group

        with patch.object(reports, "_journal_groups", groups):
            page.export_csv_to(str(target))
        self.assertEqual(revoked, [True])
        self.assertEqual(target.read_bytes(), b"previous")
        self.assertFalse(list(self.tmp.glob("*.part")))
        self.assertIsNone(page.table)

    def test_pdf_and_xlsx_recheck_before_publication_and_keep_previous_file(self):
        from morv.ui import report_export
        for kind, name in (("pdf", "export_pdf"), ("xlsx", "export_xlsx")):
            with self.subTest(kind=kind):
                page = self.page(self.user_session("revoke_" + kind,
                                 ["reports.view", "items.cost_view"]), "sales_profit")
                target = self.tmp / ("protected." + kind)
                target.write_bytes(b"previous")
                original = getattr(report_export, name)

                def render(*args, original=original, **kwargs):
                    original(*args, **kwargs)
                    self.users.set_permission(self.con, self.admin, self.uid, "items.cost_view", False)

                with patch.object(report_export, name, side_effect=render):
                    getattr(page, name + "_to")(str(target))
                self.assertEqual(target.read_bytes(), b"previous")
                self.assertFalse(list(self.tmp.glob("*.part")))
                self.assertIsNone(page.table)

    def test_balance_sheet_needs_both_rights_and_withdrawal_blocks_every_export(self):
        for index, perms in enumerate((["reports.view"], ["items.cost_view"])):
            page = self.page(self.user_session(f"bsrefused{index}", perms), "balance_sheet")
            self.assertIsNone(page.table)
            self.assertFalse(page.export_csv_btn.isEnabled())
            self.assertFalse(page.export_pdf_btn.isEnabled())
        for right in ("items.cost_view", "reports.view"):
            page = self.page(self.user_session("bsboth_" + right[:5], ["reports.view", "items.cost_view"]),
                             "balance_sheet")
            self.assertEqual(page.table.key, "balance_sheet")
            self.users.set_permission(self.con, self.admin, self.uid, right, False)
            for name, export in ((f"{right}.csv", page.export_csv_to), (f"{right}.xlsx", page.export_xlsx_to),
                                 (f"{right}.pdf", page.export_pdf_to)):
                export(str(self.tmp / name))
                self.assertFalse((self.tmp / name).exists(), name)
            self.assertIsNone(page.table)
            self.assertEqual(page.model.rows, [])

    def test_balance_sheet_exports_keep_every_row_and_warning(self):
        import csv

        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-10", "test", 991, "x",
                              [("1110", 25_000, 0), ("3500", 0, 25_000)])
        page = self.page(self.user_session("bsexport", ["reports.view", "items.cost_view"]), "balance_sheet")
        page.export_csv_to(str(self.tmp / "bs.csv"))
        with (self.tmp / "bs.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(tuple(rows[2]), page.table.headers)
        body = rows[3:]
        self.assertEqual(len(body), len(page.table.rows))
        text = " ".join(" ".join(r) for r in body)
        self.assertIn("3500", text)
        self.assertIn("تنبيه", text)
        self.assertIn("نتيجة الأعمال المتراكمة غير المقفلة", text)
        page.export_pdf_to(str(self.tmp / "bs.pdf"))
        self.assertEqual((self.tmp / "bs.pdf").read_bytes()[:4], b"%PDF")

    def test_cash_flow_needs_both_rights_and_withdrawal_blocks_every_export(self):
        for index, perms in enumerate((["reports.view"], ["items.cost_view"])):
            page = self.page(self.user_session(f"cfrefused{index}", perms), "cash_flow")
            self.assertIsNone(page.table)
            self.assertFalse(page.export_csv_btn.isEnabled())
        page = self.page(self.user_session("cfboth", ["reports.view", "items.cost_view"]), "cash_flow")
        self.assertEqual(page.table.key, "cash_flow")
        self.users.set_permission(self.con, self.admin, self.uid, "items.cost_view", False)
        for name, export in (("cf.csv", page.export_csv_to), ("cf.xlsx", page.export_xlsx_to),
                             ("cf.pdf", page.export_pdf_to)):
            export(str(self.tmp / name))
            self.assertFalse((self.tmp / name).exists(), name)
        self.assertIsNone(page.table)

    def test_cash_flow_exports_keep_every_row_and_warning(self):
        import csv

        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-10", "test", 992, "x",
                              [("1120", 4_000, 0), ("1110", 0, 4_000)])
        page = self.page(self.user_session("cfexport", ["reports.view", "items.cost_view"]), "cash_flow")
        page.export_csv_to(str(self.tmp / "cf.csv"))
        with (self.tmp / "cf.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(tuple(rows[2]), page.table.headers)
        self.assertEqual(len(rows[3:]), len(page.table.rows))
        text = " ".join(" ".join(r) for r in rows[3:])
        self.assertIn("تنبيه", text)
        self.assertIn("1120", text)
        page.export_pdf_to(str(self.tmp / "cf.pdf"))
        self.assertEqual((self.tmp / "cf.pdf").read_bytes()[:4], b"%PDF")


if __name__ == "__main__":
    unittest.main()
