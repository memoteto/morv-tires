"""Customer receipt tests: posting, limits, reversal, statement, credit limit and immutability."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import customer_receipts as cr
from morv.infra import customer_statement, ledger, period_lock, reports, sale_returns, sale_view, sales, treasury, users
from morv.infra.customer_receipts import ReceiptError
from morv.infra.db.bootstrap import open_main_db
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleError, SaleLineIn


class CustomerReceiptsTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "cr.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.clerk = users.create_user(self.con, self.admin, "clerk", "موظف", "Clerk12345", "cashier")
        self.service = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',50000,50000,50000) RETURNING id").fetchone()[0]
        self.cust = self.customer("01000000011", 200000)
        self.other = self.customer("01000000012", 200000)
        self.n = 0

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def customer(self, mobile, limit):
        return self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي',?,?) RETURNING id", (mobile, limit)).fetchone()[0]

    def credit_sale(self, amount, customer=None, day="2026-02-01"):
        self.n += 1
        return sales.post_sale(self.con, self.admin, request_key=f"sale-key-{self.n:04d}",
                               customer_id=customer or self.cust, lines=[SaleLineIn(self.service, 1, amount)],
                               payments=[Payment("credit", amount)], sale_date=day)

    def receipt(self, amount, key="rcpt-key-0001", method="cash", day="2026-02-10", customer=None):
        return cr.post_receipt(self.con, self.admin, request_key=key, customer_id=customer or self.cust,
                               amount=amount, method=method, receipt_date=day)

    def test_receipt_reduces_the_debt_and_the_ledger_agrees(self):
        self.credit_sale(100000)
        doc = self.receipt(40000, method="transfer")
        self.assertTrue(doc.number.startswith("CR-2026-"))
        self.assertEqual(cr.customer_balance(self.con, self.cust), 60000)
        self.assertEqual(ledger.account_balance(self.con, "1310"), 60000)
        self.assertEqual(ledger.account_balance(self.con, "1210"), 40000)

    def test_replay_returns_the_same_document_and_changed_payload_is_refused(self):
        self.credit_sale(100000)
        first = self.receipt(40000)
        again = self.receipt(40000)
        self.assertEqual((first.id, again.replayed), (again.id, True))
        with self.assertRaises(ReceiptError):
            self.receipt(30000)
        self.assertEqual(cr.customer_balance(self.con, self.cust), 60000)

    def test_overpaying_and_no_debt_are_refused(self):
        with self.assertRaises(ReceiptError):
            self.receipt(1000)
        self.credit_sale(100000)
        with self.assertRaises(ReceiptError):
            self.receipt(100001)
        self.assertEqual(ledger.account_balance(self.con, "1310"), 100000)

    def test_backdated_receipt_cannot_collect_future_debt(self):
        self.credit_sale(10000)
        self.credit_sale(90000, day="2026-02-20")
        snapshot = tuple(self.con.iterdump())
        with self.assertRaisesRegex(ReceiptError, "الدين المتاح"):
            self.receipt(40000)
        self.assertEqual(tuple(self.con.iterdump()), snapshot)
        doc = self.receipt(10000)
        self.assertEqual(customer_statement.statement(self.con, self.cust, date_to="2026-02-10").closing, 0)
        self.assertEqual(cr.customer_balance(self.con, self.cust), 90000)
        self.assertEqual(ledger.account_balance(self.con, "1310"), 90000)
        snapshot = tuple(self.con.iterdump())
        self.assertEqual(self.receipt(10000).id, doc.id)
        self.assertEqual(tuple(self.con.iterdump()), snapshot)

    def test_backdated_receipt_must_not_overdraw_a_later_historical_day(self):
        self.credit_sale(100000)
        self.receipt(80000, day="2026-02-15")
        self.credit_sale(90000, day="2026-02-20")
        snapshot = tuple(self.con.iterdump())
        with self.assertRaisesRegex(ReceiptError, "الدين المتاح"):
            self.receipt(30000, key="earlier-receipt-01")
        self.assertEqual(tuple(self.con.iterdump()), snapshot)
        self.receipt(20000, key="earlier-receipt-01")
        self.assertEqual(customer_statement.statement(self.con, self.cust, date_to="2026-02-15").closing, 0)
        self.assertEqual(cr.customer_balance(self.con, self.cust), 90000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_other_customers_debt_is_not_collectable(self):
        self.credit_sale(100000)
        with self.assertRaises(ReceiptError):
            self.receipt(1000, customer=self.other)

    def test_invalid_input_and_permission(self):
        self.credit_sale(100000)
        for bad in (0, -5, 10.5):
            with self.assertRaises(ReceiptError):
                self.receipt(bad, key=f"bad-key-{abs(int(bad))}-x")
        with self.assertRaises(ReceiptError):
            self.receipt(1000, method="credit")
        with self.assertRaises(ReceiptError):
            self.receipt(1000, day="2999-01-01")
        with self.assertRaises(ReceiptError):
            self.receipt(1000, day="2026-01-01")
        with self.assertRaises(ReceiptError):
            cr.post_receipt(self.con, self.clerk, request_key="clerk-key-01", customer_id=self.cust,
                            amount=1000, method="cash")

    def test_spent_receipt_reversal_is_atomic_until_cash_is_funded(self):
        self.credit_sale(100000)
        doc = self.receipt(40000)
        treasury.post_movement(self.con, self.admin, request_key="receipt-spent-001", kind="transfer",
                               amount=40000, memo="تحويل فعلي", money_account="1110", other_account="1210")
        tables = ("customer_receipts", "journal_entries", "journal_lines", "audit_log")
        before = {t: self.con.execute(f"SELECT * FROM {t} ORDER BY id").fetchall() for t in tables}
        args = dict(request_key="receipt-reverse-001", receipt_id=doc.id, reason="تصحيح")
        with self.assertRaisesRegex(ReceiptError, "رصيد الحساب الدافع لا يكفي"):
            cr.reverse_receipt(self.con, self.admin, **args)
        self.assertEqual(before, {t: self.con.execute(f"SELECT * FROM {t} ORDER BY id").fetchall() for t in tables})
        self.assertEqual(cr.customer_balance(self.con, self.cust), 60000)
        treasury.post_movement(self.con, self.admin, request_key="receipt-fund-001", kind="transfer",
                               amount=40000, memo="تمويل فعلي", money_account="1210", other_account="1110")
        rev = cr.reverse_receipt(self.con, self.admin, **args)
        self.assertEqual(cr.reverse_receipt(self.con, self.admin, **args).id, rev.id)
        self.assertEqual(cr.customer_balance(self.con, self.cust), 100000)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)

    def test_reversal_restores_the_debt_once(self):
        self.credit_sale(100000)
        doc = self.receipt(40000)
        rev = cr.reverse_receipt(self.con, self.admin, request_key="rev-key-0001", receipt_id=doc.id, reason="خطأ")
        self.assertEqual(rev.amount, 40000)
        self.assertEqual(cr.customer_balance(self.con, self.cust), 100000)
        with self.assertRaises(ReceiptError):
            cr.reverse_receipt(self.con, self.admin, request_key="rev-key-0002", receipt_id=doc.id, reason="مرة ثانية")
        with self.assertRaises(ReceiptError):
            cr.reverse_receipt(self.con, self.admin, request_key="rev-key-0003", receipt_id=rev.id, reason="عكس العكس")
        with self.assertRaises(ReceiptError):
            cr.reverse_receipt(self.con, self.admin, request_key="rev-key-0004", receipt_id=doc.id, reason="")

    def test_statement_shows_receipts_and_reversals_for_the_right_customer(self):
        self.credit_sale(100000)
        self.credit_sale(30000, customer=self.other)
        doc = self.receipt(40000)
        cr.reverse_receipt(self.con, self.admin, request_key="rev-key-0001", receipt_id=doc.id, reason="خطأ")
        st = customer_statement.statement(self.con, self.cust)
        self.assertEqual([(r.debit, r.credit) for r in st.rows], [(100000, 0), (0, 40000), (40000, 0)])
        self.assertEqual(st.closing, 100000)
        self.assertEqual(customer_statement.statement(self.con, self.other).closing, 30000)
        self.assertEqual(customer_statement.unassigned(self.con), [])

    def test_receipt_frees_the_credit_limit_and_reversal_takes_it_back(self):
        self.credit_sale(150000)
        with self.assertRaises(SaleError):
            self.credit_sale(100000)
        doc = self.receipt(100000)
        self.credit_sale(100000, day="2026-02-10")
        self.assertEqual(cr.customer_balance(self.con, self.cust), 150000)
        cr.reverse_receipt(self.con, self.admin, request_key="rev-key-0001", receipt_id=doc.id, reason="خطأ")
        with self.assertRaises(SaleError):
            self.credit_sale(50000)

    def test_receipt_into_a_locked_period_is_refused(self):
        self.credit_sale(100000)
        period_lock.lock_period(self.con, self.admin, request_key="lock-key-0001", through_date="2026-02-28")
        with self.assertRaises(ReceiptError):
            self.receipt(1000)
        self.assertEqual(cr.history(self.con, self.cust), [])

    def credit_return(self, sale, key, day="2026-02-20"):
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        return sale_returns.post_return(self.con, self.admin, request_key=key, sale_id=sale.id,
                                        lines=[ReturnLineIn(line, 1)], reason="إلغاء الخدمة", return_date=day)

    def test_credit_return_cannot_exceed_the_remaining_debt(self):
        sale = self.credit_sale(100000)
        self.receipt(100000)
        with self.assertRaises(sale_returns.ReturnError):
            self.credit_return(sale, "ret-key-0001")
        self.assertEqual(ledger.account_balance(self.con, "1310"), 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_returns").fetchone()[0], 0)

    def test_credit_return_within_the_debt_still_posts_and_partial_debt_refuses(self):
        sale = self.credit_sale(100000)
        self.receipt(40000)
        with self.assertRaises(sale_returns.ReturnError):
            self.credit_return(sale, "ret-key-0001")
        cr.reverse_receipt(self.con, self.admin, request_key="rev-key-0001",
                           receipt_id=cr.history(self.con, self.cust)[0][0], reason="خطأ")
        self.assertEqual(cr.customer_balance(self.con, self.cust), 100000)
        self.assertEqual(cr.historical_debt_room(self.con, self.cust, "2026-02-20"), 60000)
        before = tuple(self.con.iterdump())
        with self.assertRaisesRegex(sale_returns.ReturnError, "الدين المتاح في تاريخ المرتجع"):
            self.credit_return(sale, "ret-key-0002")
        self.assertEqual(tuple(self.con.iterdump()), before)
        reversal_day = self.con.execute(
            "SELECT receipt_date FROM customer_receipts WHERE kind='reversal'").fetchone()[0]
        self.assertEqual(cr.historical_debt_room(self.con, self.cust, reversal_day), 100000)
        self.credit_return(sale, "ret-key-0002", day=reversal_day)
        self.assertEqual(ledger.account_balance(self.con, "1310"), 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def money_return(self, sale, key, qty=1, method="cash"):
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        return sale_returns.post_return(self.con, self.admin, request_key=key, sale_id=sale.id,
                                        lines=[ReturnLineIn(line, qty)], reason="إلغاء الخدمة",
                                        refund_method=method, return_date="2026-02-20")

    def two_unit_sale(self):
        self.n += 1
        return sales.post_sale(self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=self.cust,
                               lines=[SaleLineIn(self.service, 2, 50000)], payments=[Payment("credit", 100000)],
                               sale_date="2026-02-01")

    def test_collected_credit_invoice_is_refunded_in_money_and_ledger_stays_tied(self):
        sale = self.credit_sale(100000)
        self.receipt(100000)
        self.assertIn("cash", sale_view.refund_methods(self.con, sale.id))
        self.money_return(sale, "ret-key-0001", method="cash")
        self.assertEqual((ledger.account_balance(self.con, "1310"), ledger.account_balance(self.con, "1110")), (0, 0))
        self.assertEqual(cr.customer_balance(self.con, self.cust), 0)
        self.assertEqual(reports.credit_aging(self.con, "2026-02-28").subtitle.count("يطابق الدفتر"), 1)

    def test_money_refund_uses_collected_cash_once_and_the_rest_goes_on_account(self):
        sale = self.two_unit_sale()
        self.receipt(60000)
        self.money_return(sale, "ret-key-0001")                 # 50000 of the 60000 collected
        self.money_return(sale, "ret-key-0002")                 # 10000 money, 40000 on account
        parts = self.con.execute("SELECT total, credit_part FROM sale_returns ORDER BY id").fetchall()
        self.assertEqual(parts, [(50000, 0), (50000, 40000)])
        self.assertEqual((ledger.account_balance(self.con, "1310"), ledger.account_balance(self.con, "1110")), (0, 0))
        self.assertEqual(cr.customer_balance(self.con, self.cust), 0)
        self.assertIn("يطابق الدفتر", reports.credit_aging(self.con, "2026-02-28").subtitle)

    def mixed_sale(self, cash=40000, credit=60000):
        self.n += 1
        return sales.post_sale(self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=self.cust,
                               lines=[SaleLineIn(self.service, 1, cash + credit)],
                               payments=[Payment("cash", cash, received=cash), Payment("credit", credit)],
                               sale_date="2026-02-01")

    def test_mixed_invoice_return_in_cash_pays_only_what_was_paid_and_settles_the_rest_on_account(self):
        sale = self.mixed_sale()
        self.money_return(sale, "ret-key-0001")
        self.assertEqual(self.con.execute("SELECT total, credit_part FROM sale_returns").fetchone(), (100000, 60000))
        self.assertEqual((ledger.account_balance(self.con, "1110"), ledger.account_balance(self.con, "1310")), (0, 0))
        self.assertEqual(cr.customer_balance(self.con, self.cust), 0)

    def test_mixed_invoice_return_never_leaves_the_customer_a_credit_balance(self):
        sale = self.mixed_sale()
        self.receipt(60000)
        self.money_return(sale, "ret-key-0001")
        self.assertEqual(self.con.execute("SELECT total, credit_part FROM sale_returns").fetchone(), (100000, 0))
        self.assertEqual((ledger.account_balance(self.con, "1110"), ledger.account_balance(self.con, "1310")), (0, 0))

    def test_money_refund_before_any_receipt_is_refused_and_cash_sales_keep_the_old_rule(self):
        sale = self.credit_sale(100000)
        with self.assertRaises(sale_returns.ReturnError):
            self.money_return(sale, "ret-key-0001")
        self.n += 1
        paid = sales.post_sale(self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=self.cust,
                               lines=[SaleLineIn(self.service, 1, 50000)],
                               payments=[Payment("cash", 50000, received=50000)], sale_date="2026-02-01")
        with self.assertRaises(sale_returns.ReturnError):
            self.money_return(paid, "ret-key-0002", method="card")
        self.assertNotIn("card", sale_view.refund_methods(self.con, paid.id))

    def test_receipt_behind_a_money_refund_cannot_be_reversed(self):
        sale = self.credit_sale(100000)
        doc = self.receipt(100000)
        self.money_return(sale, "ret-key-0001")
        with self.assertRaises(ReceiptError):
            cr.reverse_receipt(self.con, self.admin, request_key="rev-key-0001", receipt_id=doc.id, reason="خطأ")
        self.assertEqual(cr.customer_balance(self.con, self.cust), 0)

    def test_documents_are_immutable(self):
        self.credit_sale(100000)
        doc = self.receipt(40000)
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE customer_receipts SET amount=1 WHERE id=?", (doc.id,))
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("DELETE FROM customer_receipts WHERE id=?", (doc.id,))


if __name__ == "__main__":
    unittest.main()
