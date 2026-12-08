"""REP07 readiness: independent accounting values, unchanged data, rights on every report, known defects."""
import hashlib
import os
import tempfile
import re
import unittest
from datetime import date
from pathlib import Path

from morv.core import report_access
from morv.core.sales_rules import Payment
from morv.infra import (customer_receipts, ledger, purchase_returns, reports, sales, stock_adjustments, treasury,
                        users)
from morv.infra.db.connection import transaction
from morv.infra.purchase_returns import ReturnLine
from morv.infra.reports import ReportError
from morv.infra.sales import SaleLineIn
from morv.infra.stock_adjustments import AdjustLine
from tests import test_purchasing as fixture

START, END = "2026-11-01", "2026-11-30"
# Every header that reveals or lets a reader derive purchase or stock cost, as the policy defines them.
COST_HEADERS = ("التكلفة", "الربح", "الهامش", "القيمة الدفترية", "متوسط التكلفة", "متوسط تكلفة الاقتناء",
                "قيمة المخزون", "فرق التسوية", "متوسط سعر الشراء", "متوسط السعر السابق", "كمية مرتجعة")


class _Ledger(fixture.Base):
    """Hand-computed November: two suppliers, a payment and a return, cash and credit sales, a receipt, an expense."""

    def setUp(self):
        super().setUp()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد ب','مورد ب','01000000002')")
        self.sup_b = self.con.execute("SELECT id FROM suppliers WHERE name = 'مورد ب'").fetchone()[0]
        self.customer = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES ('عميل','عميل','01000000011', 9000000) "
            "RETURNING id").fetchone()[0]
        self.buy(self.tire, 4, 100000, invoice_date="2026-11-05")                       # A owes 400000
        self.buy(self.tire2, 2, 50000, invoice_date="2026-11-06", supplier_id=self.sup_b)    # B owes 100000
        funder = treasury.add_partner(self.con, self.admin, "ممول الاختبار")
        treasury.post_movement(self.con, self.admin, request_key="rep7-fund-0001", kind="partner_deposit",
                               amount=150000, memo="تمويل اختبار", money_account="1110",
                               partner_id=funder.id, movement_date="2026-11-09")
        self.pay(self.sup, 150000, "2026-11-10")
        self.line = self.con.execute("SELECT id FROM purchase_lines ORDER BY id LIMIT 1").fetchone()[0]
        self.return_ = purchase_returns.post_return(
            self.con, self.admin, request_key="rep7-ret-0001", supplier_id=self.sup, lines=[ReturnLine(self.line, 1)],
            reason="عيب تصنيع", return_date="2026-11-12")                                 # settles 100000 off A
        self.sell([Payment("cash", 400000, received=400000)], 2, "2026-11-15")           # cash in 400000
        self.sell([Payment("credit", 200000)], 1, "2026-11-16", self.customer)          # customer owes 200000
        customer_receipts.post_receipt(self.con, self.admin, request_key="rep7-rc-0001", customer_id=self.customer,
                                       amount=50000, method="cash", receipt_date="2026-11-20")
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-18", "test", 1, "مصروف", [("5210", 30000, 0), ("1110", 0, 30000)])

    def pay(self, supplier, amount, day):
        self.n += 1
        return treasury.post_movement(self.con, self.admin, request_key=f"rep7-pay-{self.n:04d}", kind="supplier_payment",
                                      amount=amount, memo="سداد", money_account="1110", supplier_id=supplier,
                                      movement_date=day, confirmed=True)

    def sell(self, payments, qty, day, customer=None):
        self.n += 1
        return sales.post_sale(self.con, self.admin, request_key=f"rep7-sale-{self.n:04d}", customer_id=customer,
                               lines=[SaleLineIn(self.tire, qty, 200000)], payments=payments, sale_date=day)

    def table(self, key, account=""):
        return reports.build(self.con, key, START, END, account)

    def rows(self, key, account=""):
        return {c[0]: c for k, c in self.table(key, account).rows if k == "line"}


class IndependentValuesTest(_Ledger):
    """Expected figures are worked out by hand above, never read back from the report's own tie text."""

    def test_the_ledger_itself_holds_the_hand_computed_balances(self):
        self.assertEqual(ledger.account_balance(self.con, "2110"), -250000)     # 400000 + 100000 - 150000 - 100000
        self.assertEqual(ledger.account_balance(self.con, "5210"), 30000)

    def test_supplier_balances_and_aging_equal_the_hand_figures(self):
        rows = self.rows("suppliers")
        self.assertEqual(rows["مورد وهمي"][1:], (300000, 150000, 150000))
        self.assertEqual(rows["مورد ب"][1:], (100000, 0, 100000))
        self.assertEqual(self.table("suppliers").rows[-1][1][1:], (400000, 150000, 250000))
        self.assertEqual(self.table("supplier_aging").rows[-1][1][-1], 250000)

    def test_purchases_returns_and_performance_equal_the_hand_figures(self):
        self.assertEqual(self.table("purchases").rows[-1][1][3], 500000)
        total = [c for k, c in self.table("purchase_returns").rows if k == "total"][0]
        self.assertEqual(total[1:], ("1", "0", "1", 100000, 100000, 0))
        rows = self.rows("supplier_performance")
        self.assertEqual(rows["مورد وهمي"][2:6], (400000, "80.0%", 100000, "25.0%"))
        self.assertEqual(rows["مورد ب"][2:6], (100000, "20.0%", 0, "0.0%"))

    def test_sales_side_equal_the_hand_figures(self):
        self.assertEqual(self.table("expenses").rows[-1][1][2], 30000)
        self.assertEqual(self.table("collections").rows[-1][1][4], 50000)
        credit = self.table("credit_aging").rows[-1][1]
        self.assertEqual(credit[-1], 150000)                                     # 200000 owed less the 50000 receipt
        self.assertEqual(ledger.account_balance(self.con, "1310"), 150000)

    def test_the_trial_balance_balances_and_carries_the_same_payable(self):
        grand = self.table("trial").rows[-1][1]
        self.assertEqual(grand[-2], grand[-1])
        rows = {c[0]: c for k, c in self.table("trial").rows if k == "line"}
        self.assertEqual(rows["2110"][-1] - rows["2110"][-2], 250000)


class UnchangedDataTest(_Ledger):
    def _params(self):
        treasury.add_partner(self.con, self.admin, "شريك")
        account = self.con.execute("SELECT current_account FROM partners LIMIT 1").fetchone()[0]
        return {"ledger": "1110", "partner": account, "item_card": str(self.tire), "sales_profit": "item",
                "purchases": "supplier", "bank_reconciliations": "all", "slow_moving": "90"}

    def _digest(self) -> str:
        h = hashlib.sha256()
        for line in self.con.iterdump():
            h.update(line.encode("utf-8"))
        return h.hexdigest()

    def test_building_and_exporting_every_report_changes_no_stored_value(self):
        params = self._params()
        before = self._digest()
        with tempfile.TemporaryDirectory() as tmp:
            for key in reports.KEYS:
                with self.subTest(key=key):
                    table = reports.build(self.con, key, START, END, params.get(key, ""))
                    reports.to_csv(table, str(Path(tmp) / f"{key}.csv"))
        self.assertEqual(before, self._digest())

    def test_a_second_build_returns_identical_rows(self):
        params = self._params()
        for key in reports.KEYS:
            with self.subTest(key=key):
                first = reports.build(self.con, key, START, END, params.get(key, ""))
                self.assertEqual(first, reports.build(self.con, key, START, END, params.get(key, "")))


class RightsOnEveryReportTest(_Ledger):
    def setUp(self):
        super().setUp()
        treasury.add_partner(self.con, self.admin, "شريك")
        self.params = {"ledger": "1110", "item_card": str(self.tire), "sales_profit": "item", "purchases": "supplier",
                       "bank_reconciliations": "all", "slow_moving": "90",
                       "partner": self.con.execute("SELECT current_account FROM partners LIMIT 1").fetchone()[0]}
        self.viewer = self._user("rep7view", ["reports.view"])
        self.holder = self._user("rep7cost", ["reports.view", "items.cost_view", "treasury.view"])
        self.nobody = self._user("rep7none", [])

    def _user(self, name, rights):
        user = users.create_user(self.con, self.admin, name, name, "Karim12345", "cashier")
        for right in rights:
            users.set_permission(self.con, self.admin, user.id, right, True)
        return users.get_user(self.con, user.id)

    def _csv(self, actor, key):
        table = reports.build_for(self.con, actor, key, START, END, self.params.get(key, ""))
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "r.csv")
            reports.export_for(self.con, actor, table, path, reports.to_csv)
            return table, Path(path).read_text(encoding="utf-8-sig")

    def test_no_rights_means_no_build_and_no_export_for_any_report(self):
        for key in reports.KEYS:
            with self.subTest(key=key), self.assertRaises(ReportError):
                self._csv(self.nobody, key)

    def test_a_view_only_reader_gets_no_cost_header_on_screen_or_in_the_export(self):
        for key in reports.KEYS:
            with self.subTest(key=key):
                if report_access.requires_cost(key):
                    with self.assertRaises(ReportError):
                        self._csv(self.viewer, key)
                    continue
                if key in report_access.EXTRA_PERMISSION:
                    with self.assertRaises(ReportError):
                        self._csv(self.viewer, key)
                    continue
                table, text = self._csv(self.viewer, key)
                self.assertFalse([h for h in table.headers if h in COST_HEADERS], table.headers)
                self.assertFalse([h for h in COST_HEADERS if h in text.splitlines()[2]], text.splitlines()[2])
                self.assertFalse(report_access.leaks(key, table.headers, False))

    def test_a_reader_with_every_right_gets_every_report_with_its_full_columns(self):
        for key in reports.KEYS:
            with self.subTest(key=key):
                table, _text = self._csv(self.holder, key)
                full = reports.build(self.con, key, START, END, self.params.get(key, ""))
                self.assertEqual(table, full)

    def test_withdrawing_the_view_right_after_loading_blocks_the_export_of_every_report(self):
        for index, key in enumerate(reports.KEYS):
            with self.subTest(key=key):
                reader = self._user(f"rep7late{index}", ["reports.view", "items.cost_view", "treasury.view"])
                table = reports.build_for(self.con, reader, key, START, END, self.params.get(key, ""))
                users.set_permission(self.con, self.admin, reader.id, "reports.view", False)
                with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ReportError):
                    reports.export_for(self.con, users.get_user(self.con, reader.id), table,
                                       str(Path(tmp) / "late.csv"), reports.to_csv)

    def test_every_report_is_classified_by_the_policy(self):
        for key in reports.KEYS:
            with self.subTest(key=key):
                known = (report_access.SAFE_WITHOUT_COST | report_access.DENIED_WITHOUT_COST
                         | set(report_access.HIDDEN_WITHOUT_COST))
                self.assertIn(key, known)


class SameNameSuppliersTest(fixture.Base):
    """Supplier names are not unique (the mobile is); two suppliers named alike must never merge in a report."""

    def setUp(self):
        super().setUp()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000002')")
        self.twin = self.con.execute("SELECT id FROM suppliers WHERE mobile = '01000000002'").fetchone()[0]
        self.buy(self.tire, 4, 100000, invoice_date="2026-11-05")
        self.buy(self.tire, 2, 50000, invoice_date="2026-11-06", supplier_id=self.twin)
        line = self.con.execute("SELECT id FROM purchase_lines ORDER BY id LIMIT 1").fetchone()[0]
        purchase_returns.post_return(self.con, self.admin, request_key="rep7-twin-0001", supplier_id=self.sup,
                                     lines=[ReturnLine(line, 1)], reason="عيب تصنيع", return_date="2026-11-12")

    def figures(self, key, column, account=""):
        table = reports.build(self.con, key, START, END, account)
        return sorted(c[column] for k, c in table.rows if k == "line" and c[0].startswith("مورد وهمي"))

    def test_balances_aging_and_performance_keep_the_two_suppliers_apart(self):
        self.assertEqual(self.figures("suppliers", 3), [100000, 300000])
        self.assertEqual(self.figures("supplier_aging", -1), [100000, 300000])
        self.assertEqual(self.figures("supplier_performance", 2), [100000, 400000])

    def test_twins_are_told_apart_by_mobile_in_every_supplier_report(self):
        self.twin_return()
        for key in ("suppliers", "supplier_aging", "supplier_performance", "purchases", "purchase_returns"):
            with self.subTest(key=key):
                table = reports.build(self.con, key, START, END)
                shown = {c[0] for k, c in table.rows if k in ("line", "head") and c[0].startswith("مورد وهمي")}
                self.assertEqual(len(shown), 2 if key != "purchase_returns" else 2, shown)
                self.assertTrue(all("·" in name and name[-11:].startswith("01") for name in shown), shown)

    def test_a_generated_label_never_collides_with_a_real_supplier_name(self):
        from morv.infra import purchase_report
        generated = f"مورد وهمي · {self.con.execute('SELECT mobile FROM suppliers WHERE id = ?', (self.sup,)).fetchone()[0]}"
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES (?,?,'01000000003')",
                         (generated, generated))
        labels = purchase_report.supplier_labels(self.con)
        self.assertEqual(len(set(labels.values())), len(labels), labels)
        real = self.con.execute("SELECT id FROM suppliers WHERE mobile = '01000000003'").fetchone()[0]
        self.assertEqual(labels[real], generated)
        self.assertTrue(labels[self.sup].endswith(f"#{self.sup}"), labels)

    def test_price_comparison_keeps_twins_apart(self):
        table = reports.build(self.con, "purchases", START, END, compare=True)
        shown = [c[0] for k, c in table.rows if k == "line" and c[0].startswith("مورد وهمي")]
        self.assertEqual(len(shown), 2)
        self.assertEqual(len(set(shown)), 2)

    def test_purchases_keep_the_two_suppliers_apart(self):
        table = reports.build(self.con, "purchases", START, END)
        heads = [c for k, c in table.rows if k == "head" and c[0].startswith("مورد وهمي")]
        self.assertEqual(sorted(h[3] for h in heads), [100000, 400000])

    def test_returns_report_keeps_same_name_suppliers_apart(self):
        self.twin_return()
        table = reports.build(self.con, "purchase_returns", START, END)
        section = table.rows[1:table.rows.index(next(r for r in table.rows if r[1][0] == "حسب السبب"))]
        rows = [c for k, c in section if k == "line"]
        self.assertEqual(sorted(r[4] for r in rows), [50000, 100000])

    def twin_return(self):
        line = self.con.execute("SELECT id FROM purchase_lines WHERE item_id = ? ORDER BY id DESC LIMIT 1",
                                (self.tire,)).fetchone()[0]
        purchase_returns.post_return(self.con, self.admin, request_key="rep7-twin-0002", supplier_id=self.twin,
                                     lines=[ReturnLine(line, 1)], reason="عيب تصنيع", return_date="2026-11-13")


class ItemCardMovementKindsTest(fixture.Base):
    def test_every_stock_movement_kind_has_a_label(self):
        sql = self.con.execute("SELECT sql FROM sqlite_master WHERE name = 'stock_movements'").fetchone()[0]
        kinds = set(re.findall(r"'(\w+)'", sql.split("CHECK (kind IN", 1)[1].split(")", 1)[0]))
        self.assertLessEqual(kinds, set(reports.ITEM_CARD_LABELS))
        self.assertTrue({"adjust_in", "adjust_out", "opening_in", "opening_out"} <= set(reports.ITEM_CARD_LABELS))

    def test_item_card_lists_a_count_adjustment(self):
        self.buy(self.tire, 2, 100000, invoice_date="2026-11-05")
        lot = self.lot_ids(self.tire)[0]
        stock_adjustments.post_adjustment(self.con, self.admin, request_key="rep7-adj-0001", adjust_date="2026-11-10",
                                          reason="جرد", lines=[AdjustLine(self.tire, "gain", 1, source_lot_id=lot)])
        # Movement dates are the registration time, so the range has to reach today.
        table = reports.build(self.con, "item_card", START, date.today().isoformat(), str(self.tire))
        self.assertEqual(table.rows[-1][1][4], "3")


class BenchDataProofTest(unittest.TestCase):
    def test_the_benchmark_seeders_give_every_report_real_data_lines(self):
        import subprocess
        import sys
        root = Path(__file__).resolve().parent.parent
        result = subprocess.run(
            [sys.executable, str(root / "tools" / "bench_reports.py"), "--items", "40", "--sales", "40",
             "--dimensions", "40", "--purchases", "40", "--installments", "10", "--documents", "10",
             "--adjustments", "10", "--repeat", "2", "--require-data", "--out", os.devnull],
            capture_output=True, text=True, timeout=600, cwd=str(root))
        self.assertEqual(result.returncode, 0, result.stderr[-600:])


if __name__ == "__main__":
    unittest.main()
