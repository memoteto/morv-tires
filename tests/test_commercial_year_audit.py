"""Commercial acceptance: first linked year, using independent integer ledger expectations."""
import os
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import (
    cash_closing, customer_receipts, customer_statement, customers, income_statement,
    inventory, items, ledger, opening_balances, period_lock, profit, purchasing,
    sales, suppliers, treasury, users,
)
from morv.infra.db.bootstrap import open_main_db
from morv.infra.opening_balances import OpeningLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn


class CommercialYearTest(unittest.TestCase):
    def test_linked_year_without_vat(self):
        with tempfile.TemporaryDirectory(prefix="morv-commercial-") as tmp:
            with patch.dict(os.environ, {"MORV_DATA_DIR": tmp}):
                con = open_main_db(Path(tmp) / "audit.db")
                try:
                    self.run_year(con)
                finally:
                    con.close()

    def run_year(self, con):
        admin = users.create_user(con, None, "admin", "Test manager", "Admin12345", "manager")
        partners = [treasury.add_partner(con, admin, f"Test partner {i}") for i in range(4)]
        customer = customers.create(con, admin, customers.Customer(
            None, "Test customer", "01000000011", credit_limit=1_000_000, credit_days=30))
        supplier = suppliers.create(con, admin, suppliers.Supplier(None, "Test supplier", "01000000001"))
        tire = items.create(con, admin, items.Item(
            None, "tire", "TR-AUDIT", "Test tire", brand="Michelin", model="M1", price_retail=150_000,
            attrs={"size": "195/65R15", "li": "91", "si": "H", "cat": "ملاكي", "cons": "Radial"}))
        battery = items.create(con, admin, items.Item(
            None, "battery", "BT-AUDIT", "Test battery", brand="Varta", price_retail=90_000,
            attrs={"volt": "12V", "ah": "60", "cca": "600", "tech": "EFB", "box": "L3",
                   "pol": "الموجب يمين", "dims": "278×175×190"}))
        expected = Counter()

        def check(stage, changes=None, stock=None, qty=None, debt=None, owed=None):
            expected.update(changes or {})
            actual = dict(con.execute(
                "SELECT l.account_code, sum(l.debit-l.credit) FROM journal_lines l "
                "JOIN journal_entries e ON e.id=l.entry_id WHERE e.status='posted' "
                "GROUP BY l.account_code HAVING sum(l.debit-l.credit)<>0"))
            self.assertEqual(actual, {k: v for k, v in expected.items() if v}, stage)
            self.assertEqual(sum(actual.values()), 0, stage)
            self.assertEqual(con.execute(
                "SELECT e.id FROM journal_entries e LEFT JOIN journal_lines l ON l.entry_id=e.id "
                "GROUP BY e.id HAVING e.status<>'posted' OR count(l.id)<>e.line_count "
                "OR coalesce(sum(l.debit),0)<>coalesce(sum(l.credit),0)").fetchall(), [], stage)
            self.assertEqual(inventory.reconcile(con), [], stage)
            if stock is not None:
                self.assertEqual(con.execute("SELECT coalesce(sum(cost_remaining),0) FROM cost_layers")
                                 .fetchone()[0], stock, stage)
                self.assertEqual(inventory.book_value(con), stock, stage)
            if qty is not None:
                self.assertEqual(tuple(inventory.on_hand(con, i.id) for i in (tire, battery)), qty, stage)
            if debt is not None:
                self.assertEqual(customer_receipts.customer_balance(con, customer.id), debt, stage)
                self.assertEqual(customer_statement.statement(con, customer.id).closing, debt, stage)
            if owed is not None:
                self.assertEqual(treasury.supplier_owed(con, supplier.id), owed, stage)

        opening_balances.post_opening(
            con, admin, request_key="audit-opening", opening_date="2025-01-01",
            lines=[OpeningLine("account", 4_000_000, account="1110")] +
            [OpeningLine("partner_capital", 1_000_000, partner_id=p.id) for p in partners])
        check("opening", {"1110": 4_000_000, **{p.capital_account: -1_000_000 for p in partners}},
              stock=0, qty=(0, 0))
        profit.set_shares(con, admin, request_key="audit-shares", effective_from="2025-01-01",
                          shares=[(p.id, 2500) for p in partners], memo="Test agreement")

        for month in range(1, 13):
            day = f"2025-{month:02d}-15"
            prefix = f"audit-{month:02d}"
            first = purchasing.post_invoice(
                con, admin, request_key=prefix+"-buy-a", supplier_id=supplier.id,
                supplier_invoice_no=prefix+"-A", invoice_date=day,
                lines=[PurchaseLine(tire.id, 2, 100_000, "2424")],
                freight_amount=6_000, invoice_discount=2_000)
            self.assertEqual(first.total, 204_000)
            check(prefix+" first purchase", {"1410": 204_000, "2110": -204_000},
                  stock=204_000, qty=(2, 0), owed=204_000)
            purchasing.post_invoice(
                con, admin, request_key=prefix+"-buy-b", supplier_id=supplier.id,
                supplier_invoice_no=prefix+"-B", invoice_date=day,
                lines=[PurchaseLine(tire.id, 2, 120_000, "1024"), PurchaseLine(battery.id, 2, 60_000)])
            check(prefix+" second purchase", {"1410": 360_000, "2110": -360_000},
                  stock=564_000, qty=(4, 2), owed=564_000)
            lines = [SaleLineIn(tire.id, 2, 150_000), SaleLineIn(battery.id, 1, 90_000)]
            cash_args = dict(request_key=prefix+"-cash", customer_id=None, sale_date=day,
                             lines=lines, payments=[Payment("cash", 390_000, received=390_000)])
            cash = sales.post_sale(con, admin, **cash_args)
            check(prefix+" cash sale", {"1110": 390_000, "4110": -300_000, "4120": -90_000,
                                        "5110": 204_000, "5120": 60_000, "1410": -264_000},
                  stock=300_000, qty=(2, 1))
            self.assertEqual(dict(con.execute(
                "SELECT dot,sum(qty_on_hand) FROM stock_lots WHERE item_id=? GROUP BY dot",
                (tire.id,))), {"2424": 2, "1024": 0})
            replay = sales.post_sale(con, admin, **cash_args)
            self.assertEqual((replay.id, replay.replayed), (cash.id, True))
            check(prefix+" replay", stock=300_000, qty=(2, 1))
            sales.post_sale(con, admin, request_key=prefix+"-credit", customer_id=customer.id,
                            sale_date=day, lines=lines, payments=[Payment("credit", 390_000)])
            check(prefix+" credit sale", {"1310": 390_000, "4110": -300_000, "4120": -90_000,
                                          "5110": 240_000, "5120": 60_000, "1410": -300_000},
                  stock=0, qty=(0, 0), debt=390_000)
            customer_receipts.post_receipt(con, admin, request_key=prefix+"-receipt",
                                           customer_id=customer.id, amount=390_000,
                                           method="cash", receipt_date=day)
            check(prefix+" receipt", {"1110": 390_000, "1310": -390_000}, debt=0)
            treasury.post_movement(con, admin, request_key=prefix+"-supplier", kind="supplier_payment",
                                   amount=564_000, memo="Test supplier payment", money_account="1110",
                                   supplier_id=supplier.id, movement_date=day, confirmed=True)
            check(prefix+" supplier paid", {"2110": 564_000, "1110": -564_000}, owed=0)
            treasury.post_movement(con, admin, request_key=prefix+"-rent", kind="expense", amount=20_000,
                                   memo="Test rent", money_account="1110", other_account="5210",
                                   movement_date=day, confirmed=True)
            check(prefix+" expense", {"5210": 20_000, "1110": -20_000})
            closing = cash_closing.close_day(con, admin, request_key=prefix+"-close", closing_date=day,
                                             counted=4_000_000+month*196_000,
                                             expected_book=4_000_000+month*196_000)
            self.assertEqual(closing.difference, 0)
            check(prefix+" closing", stock=0, qty=(0, 0), debt=0, owed=0)
            print(f"MONTH {month:02d} matched; cash={4_000_000+month*196_000}; profit={month*196_000}",
                  flush=True)

        report = income_statement.build(con, "2025-01-01", "2025-12-31")
        self.assertEqual((report.revenue_total, report.cost_total, report.expense_total, report.net_result),
                         (9_360_000, 6_768_000, 240_000, 2_352_000))
        period_lock.lock_period(con, admin, request_key="audit-year-lock", through_date="2025-12-31")
        self.assertEqual(ledger.locked_through(con), "2025-12-31")
        with self.assertRaises(treasury.TreasuryError):
            treasury.post_movement(con, admin, request_key="audit-locked-expense", kind="expense", amount=100,
                                   memo="Forbidden", money_account="1110", other_account="5210",
                                   movement_date="2025-12-31")
        check("locked period refusal")
        self.assertEqual(profit.preview(con, "2025-12-31").max_amount, 2_352_000)
        profit.distribute(con, admin, request_key="audit-distribution", through_date="2025-12-31",
                          amount=2_352_000, memo="Test distribution")
        check("distribution", {"3200": 2_352_000, **{p.account: -588_000 for p in partners}})
        self.assertEqual([treasury.partner_balance(con, p.id) for p in partners], [588_000]*4)
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        print("YEAR matched; profit=2352000; cash=6352000; partner shares=588000 each", flush=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
