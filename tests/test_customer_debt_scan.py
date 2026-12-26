"""Customer debt movements: one customer's query equals the full scan and ignores other customers' rows."""
import os
import random
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import customer_deposits, customer_receipts, customer_statement as cs
from morv.infra import opening_balances, sale_returns, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.opening_balances import OpeningLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn

REFERENCE = ("SELECT entry_date, sum(debit-credit) FROM (" + cs._MOVES + ") WHERE party_id=? "
             "GROUP BY entry_date ORDER BY entry_date")


class DebtMovementsScanTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "scan.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.service = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',50000,50000,50000) RETURNING id").fetchone()[0]
        self.customers = [self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES (?,?,?,99999999) RETURNING id", (f"عميل {i}", f"عميل {i}", f"0100000010{i}")).fetchone()[0]
            for i in range(4)]
        self.n = 0

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def key(self, prefix):
        self.n += 1
        return f"{prefix}-{self.n:06d}"

    def history(self, rng):
        """Random multi-customer history: credit sales, returns, receipts, reversals, deposits, opening."""
        first = opening_balances.post_opening(
            self.con, self.admin, request_key=self.key("open"), opening_date="2026-01-01",
            lines=[OpeningLine("customer", 50000, customer_id=self.customers[3]), OpeningLine("account", 50000, account="2310")])
        opening_balances.reverse_opening(self.con, self.admin, request_key=self.key("orev"),
                                         opening_id=first.id, reason="تصحيح قبل التشغيل")
        opening_balances.post_opening(
            self.con, self.admin, request_key=self.key("open"), opening_date="2026-01-01",
            lines=[OpeningLine("customer", 70000, customer_id=c) for c in self.customers[:2]]
            + [OpeningLine("retained", 140000)])
        sold = []
        for _ in range(40):
            c = rng.choice(self.customers)
            day = f"2026-02-{rng.randint(1, 28):02d}"
            amount = rng.randint(1, 9) * 10000
            sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=c,
                                   lines=[SaleLineIn(self.service, 1, amount)],
                                   payments=[Payment("credit", amount)], sale_date=day)
            sold.append((c, sale, day))
        for _customer, sale, _day in rng.sample(sold, 8):
            line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
            sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale.id,
                                     lines=[ReturnLineIn(line, 1)], reason="إلغاء الخدمة", return_date="2026-03-01")
        receipts = []
        for c in self.customers:
            owed = customer_receipts.customer_balance(self.con, c)
            if owed > 20000:
                receipts.append(customer_receipts.post_receipt(
                    self.con, self.admin, request_key=self.key("rec"), customer_id=c, amount=10000,
                    method="cash", receipt_date="2026-03-05"))
        customer_receipts.reverse_receipt(self.con, self.admin, request_key=self.key("rrev"),
                                          receipt_id=receipts[0].id, reason="خطأ في الإدخال")
        customer_deposits.post_document(self.con, self.admin, request_key=self.key("dep"), customer_id=self.customers[2],
                                        kind="deposit", amount=30000, method="cash", doc_date="2026-03-06")
        customer_deposits.post_document(self.con, self.admin, request_key=self.key("app"), customer_id=self.customers[2],
                                        kind="apply", amount=20000, doc_date="2026-03-07")

    def test_one_customer_query_equals_the_full_scan_for_every_customer(self):
        self.history(random.Random(20261210))
        for c in self.customers:
            self.assertEqual(list(cs.daily_debt_movements(self.con, c)),
                             list(self.con.execute(REFERENCE, (c,))), c)
        self.assertTrue(any(list(cs.daily_debt_movements(self.con, c)) for c in self.customers))

    def test_query_plan_never_scans_all_ledger_lines_of_the_customers_account(self):
        self.history(random.Random(7))
        plan = " ".join(r[3] for r in self.con.execute(
            "EXPLAIN QUERY PLAN SELECT entry_date, sum(debit-credit) FROM (" + cs._MOVES_OF_ONE
            + ") WHERE party_id=? GROUP BY entry_date", (1,) * 6))
        self.assertNotIn("journal_lines_account", plan)
        self.assertNotIn("SCAN l", plan)
        self.assertIn("SEARCH l USING", plan)
        self.assertIn("source_type=? AND source_id=?", plan)
