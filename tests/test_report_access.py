"""Cost visibility in reports: manager, reports.view-only and no-rights users, enforced on the data."""
import os
import re
import sys
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from morv.core import report_access
from morv.infra import reports, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.reports import ReportError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.seed_fake import seed_activity  # noqa: E402

PERIOD = ("2026-01-01", "2026-12-31")
COST_HEADERS = ("التكلفة", "الربح", "الهامش", "القيمة الدفترية", "متوسط التكلفة", "متوسط تكلفة الاقتناء",
                "قيمة المخزون", "فرق التسوية", "متوسط سعر الشراء", "متوسط السعر السابق", "كمية مرتجعة")


class ReportAccessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["MORV_DATA_DIR"] = self.tmp.name
        self.con = open_main_db(Path(self.tmp.name) / "a.db")
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(closing(self.con).__exit__, None, None, None)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        seed_activity(self.con, self.admin, 12, 15)
        self.viewer = self._cashier("viewer", ["reports.view"])
        self.nobody = self._cashier("nobody", [])

    def _cashier(self, name, perms):
        user = users.create_user(self.con, self.admin, name, name, "Karim12345", "cashier")
        for perm in perms:
            users.set_permission(self.con, self.admin, user.id, perm, True)
        return users.get_user(self.con, user.id)

    def build(self, actor, key, account=""):
        return reports.build_for(self.con, actor, key, *PERIOD, account)

    def test_manager_sees_cost_and_profit(self):
        table = self.build(self.admin, "sales_profit")
        for header in ("التكلفة", "الربح", "الهامش"):
            self.assertIn(header, table.headers)

    def test_view_only_user_gets_sales_without_any_cost_derivable_column(self):
        full = self.build(self.admin, "sales_profit")
        table = self.build(self.viewer, "sales_profit")
        self.assertEqual(table.headers, ("الكود", "الصنف", "الكمية الصافية", "المبيعات", "المرتجعات", "الخصومات"))
        self.assertEqual(len(table.rows), len(full.rows))
        for _kind, cells in table.rows:
            self.assertEqual(len(cells), len(table.headers))
        self.assertEqual(table.kinds, full.kinds[:5] + full.kinds[-1:])
        self.assertEqual(table.stretch, 1)
        self.assertNotIn("التكلفة", table.subtitle)
        costs = {c for _k, cells in full.rows for c in cells[5:7] if isinstance(c, int) and c}
        shown = {c for _k, cells in table.rows for c in cells if isinstance(c, int)}
        self.assertTrue(costs)
        self.assertFalse(costs - {c for _k, cells in full.rows for c in cells[3:5]} & shown)

    def test_slow_moving_keeps_quantities_and_ages_but_not_value_or_its_subtitle(self):
        full = self.build(self.admin, "slow_moving", "30")
        table = self.build(self.viewer, "slow_moving", "30")
        self.assertNotIn("القيمة الدفترية", table.headers)
        self.assertEqual(table.headers, ("الكود", "الصنف", "الرصيد", "آخر بيع", "أيام بلا بيع"))
        self.assertEqual(len(table.rows), len(full.rows))
        self.assertNotIn("القيمة", table.subtitle)
        self.assertGreater(len(table.rows), 1)

    def test_reports_that_cannot_hide_cost_are_refused_before_building(self):
        from morv.infra import treasury
        treasury.add_partner(self.con, self.admin, "شريك تجريبي")
        account = self.con.execute("SELECT current_account FROM partners LIMIT 1").fetchone()[0]
        required = {"income", "trial", "journal", "ledger", "partner",
                    "stock_valuation", "purchases", "item_card"}
        self.assertTrue(required <= report_access.DENIED_WITHOUT_COST)
        for key in sorted(required):
            arg = {"item_card": "1", "ledger": "5110", "partner": account}.get(key, "")
            with self.subTest(key=key):
                with patch.object(reports, "build", wraps=reports.build) as build:
                    with self.assertRaises(ReportError):
                        self.build(self.viewer, key, arg)
                    build.assert_not_called()
                self.assertEqual(self.build(self.admin, key, arg),
                                 reports.build(self.con, key, *PERIOD, arg))

    def test_user_without_view_right_gets_nothing_and_none_actor_too(self):
        for key in ("income", "sales_profit", "top_items"):
            with self.assertRaises(ReportError, msg=key):
                self.build(self.nobody, key)
            with self.assertRaises(ReportError, msg=key):
                self.build(None, key)

    def test_sales_and_operational_reports_stay_open_to_the_view_right(self):
        for key in ("daily_sales", "top_items", "returns", "aging", "credit_aging",
                    "supplier_aging", "suppliers", "collections", "expenses",
                    "cash_count_history", "suspended", "vat", "vat_differences"):
            with self.subTest(key=key):
                self.assertEqual(self.build(self.viewer, key), self.build(self.admin, key))

    def test_centred_columns_follow_their_headings_when_cost_columns_are_hidden(self):
        table = reports.Table("purchase_returns", "t", "s", ("أ", "الكمية", "ب", "قيمة المخزون", "ج"),
                              (reports.TEXT,) * 5, (("line", ("1", "2", "3", "4", "5")),), centered=(2, 4))
        safe = reports.restrict(table, False)
        self.assertEqual(safe.headers, ("أ", "ب", "ج"))
        self.assertEqual(tuple(safe.headers[i] for i in safe.centered), ("ب", "ج"))
        self.assertEqual(reports.restrict(table, True).centered, (2, 4))
        hidden_centre = replace(table, centered=(1, 2))              # a hidden column is no longer centred
        self.assertEqual(tuple(reports.restrict(hidden_centre, False).headers[i] for i in
                               reports.restrict(hidden_centre, False).centered), ("ب",))

    def test_permission_revoked_during_build_is_rechecked(self):
        holder = self._cashier("midbuild", ["reports.view", "items.cost_view"])
        original = reports.build

        def revoke_cost(*args, **kwargs):
            table = original(*args, **kwargs)
            users.set_permission(self.con, self.admin, holder.id, "items.cost_view", False)
            return table

        with patch.object(reports, "build", side_effect=revoke_cost):
            table = self.build(holder, "sales_profit")
        self.assertNotIn("الربح", table.headers)
        users.set_permission(self.con, self.admin, holder.id, "items.cost_view", True)
        with patch.object(reports, "build", side_effect=revoke_cost):
            with self.assertRaises(ReportError):
                self.build(holder, "journal")

    def test_view_permission_revoked_during_build_refuses_result(self):
        original = reports.build

        def revoke_view(*args, **kwargs):
            table = original(*args, **kwargs)
            users.set_permission(self.con, self.admin, self.viewer.id, "reports.view", False)
            return table

        with patch.object(reports, "build", side_effect=revoke_view):
            with self.assertRaises(ReportError):
                self.build(self.viewer, "daily_sales")

    def test_safe_rows_match_the_original_projection_and_do_not_write(self):
        before = tuple(self.con.iterdump())
        for key, account in (("sales_profit", ""), ("slow_moving", "30")):
            full = self.build(self.admin, key, account)
            safe = self.build(self.viewer, key, account)
            keep = [full.headers.index(h) for h in safe.headers]
            self.assertEqual(safe.rows, tuple((kind, tuple(row[i] for i in keep))
                                              for kind, row in full.rows))
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_rights_are_read_live_so_revoking_cost_hides_it_on_the_next_build(self):
        holder = self._cashier("holder", ["reports.view", "items.cost_view"])
        self.assertIn("الربح", self.build(holder, "sales_profit").headers)
        users.set_permission(self.con, self.admin, holder.id, "items.cost_view", False)
        self.assertNotIn("الربح", self.build(users.get_user(self.con, holder.id), "sales_profit").headers)

    def test_leak_rule_is_decided_from_the_table_itself(self):
        full = self.build(self.admin, "sales_profit")
        self.assertTrue(report_access.leaks("sales_profit", full.headers, False))
        self.assertFalse(report_access.leaks("sales_profit", full.headers, True))
        self.assertFalse(report_access.leaks("sales_profit", self.build(self.viewer, "sales_profit").headers, False))
        self.assertTrue(report_access.leaks("stock_valuation", (), False))

    def test_every_cost_header_in_the_catalog_is_covered_by_the_policy(self):
        for key in reports.KEYS:
            if key in report_access.DENIED_WITHOUT_COST:
                continue
            args = {"ledger": "1110", "partner": "", "item_card": "1"}.get(key, "")
            try:
                headers = reports.build(self.con, key, *PERIOD, args).headers
            except ReportError:
                continue
            exposed = [h for h in headers if h in COST_HEADERS and h not in report_access.hidden_columns(key)]
            self.assertEqual(exposed, [], key)

    def test_screens_never_call_the_unchecked_build(self):
        root = Path(__file__).resolve().parent.parent / "morv" / "ui"
        offenders = [p.name for p in root.glob("*.py") if re.search(r"\breports\.build\(", p.read_text(encoding="utf-8"))]
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
