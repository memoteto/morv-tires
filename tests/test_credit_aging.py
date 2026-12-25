"""Credit-sale aging report: due dates, oldest-first receipts, returns, as-of dates and ledger tie."""
import random
from datetime import date

from morv.core.sales_rules import Payment
from morv.infra import business_alerts, customer_receipts, opening_balances, reports, sale_returns, sales, treasury
from morv.infra.sale_returns import ReturnError
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests.test_reports_batch2 import _Base


class CreditAgingTest(_Base):
    def setUp(self):
        super().setUp()
        self.service = self.item("service", "SV-1")
        self.cust = self.customer("01000000011", 30)
        self.n_sale = 0

    def customer(self, mobile, days):
        return self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit, credit_days) "
            "VALUES ('عميل وهمي','عميل وهمي',?,5000000,?) RETURNING id", (mobile, days)).fetchone()[0]

    def credit(self, day, amount, customer=None):
        return sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=customer or self.cust,
                               lines=[SaleLineIn(self.service, 1, amount)], payments=[Payment("credit", amount)],
                               sale_date=day)

    def receive(self, amount, day):
        return customer_receipts.post_receipt(self.con, self.admin, request_key=self.key("rcpt"),
                                              customer_id=self.cust, amount=amount, method="cash", receipt_date=day)

    def line(self, table):
        return [cells for kind, cells in table.rows if kind == "line"]

    def test_invoices_age_from_sale_date_plus_credit_days(self):
        self.credit("2026-09-01", 100000)      # due 10-01: 50 days late on 11-20 -> 31-60
        self.credit("2026-11-10", 50000)       # due 12-10: not due
        t = reports.credit_aging(self.con, "2026-11-20")
        self.assertEqual(self.line(t), [("عميل وهمي", 50000, 0, 100000, 0, 0, 150000)])
        self.assertIn("يطابق الدفتر", t.subtitle)

    def test_two_customers_with_one_name_are_two_lines_and_the_alerts_survive(self):
        partner = treasury.add_partner(self.con, self.admin, "الشريك الأول")
        twin = self.customer("01000000012", 30)         # same name as self.cust
        opening_balances.post_opening(
            self.con, self.admin, request_key=self.key("open"), opening_date="2026-09-01",
            lines=[opening_balances.OpeningLine("customer", 100000, customer_id=twin),
                   opening_balances.OpeningLine("partner_capital", 100000, partner_id=partner.id)])
        self.credit("2026-09-01", 200000)
        t = reports.credit_aging(self.con, "2026-11-20")
        self.assertEqual(sorted(self.line(t)), [("عميل وهمي", 0, 0, 100000, 0, 0, 100000),
                                                ("عميل وهمي", 0, 0, 200000, 0, 0, 200000)])
        self.assertIn("يطابق الدفتر", t.subtitle)
        self.assertIn("credit_due", {a.kind for a in business_alerts.active(self.con, self.admin, "2026-11-20")})

    def test_receipts_settle_the_oldest_invoice_first(self):
        self.credit("2026-09-01", 100000)
        self.credit("2026-11-10", 50000)
        self.receive(120000, "2026-11-12")
        t = reports.credit_aging(self.con, "2026-11-20")
        self.assertEqual(self.line(t), [("عميل وهمي", 30000, 0, 0, 0, 0, 30000)])
        self.assertIn("يطابق الدفتر", t.subtitle)

    def test_as_of_date_ignores_later_receipts_and_invoices(self):
        self.credit("2026-09-01", 100000)
        self.receive(100000, "2026-11-12")
        self.credit("2026-11-15", 20000)
        before = reports.credit_aging(self.con, "2026-11-11")
        self.assertEqual(self.line(before), [("عميل وهمي", 0, 0, 100000, 0, 0, 100000)])
        after = reports.credit_aging(self.con, "2026-11-20")
        self.assertEqual(self.line(after), [("عميل وهمي", 20000, 0, 0, 0, 0, 20000)])

    def test_credit_return_reduces_its_own_invoice(self):
        old = self.credit("2026-09-01", 100000)
        self.credit("2026-11-10", 50000)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (old.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=old.id,
                                 lines=[ReturnLineIn(line, 1)], reason="إلغاء", return_date="2026-11-12")
        t = reports.credit_aging(self.con, "2026-11-20")
        self.assertEqual(self.line(t), [("عميل وهمي", 50000, 0, 0, 0, 0, 50000)])
        self.assertIn("يطابق الدفتر", t.subtitle)

    def test_credit_refund_larger_than_the_invoice_credit_part_settles_older_debt(self):
        self.credit("2026-09-01", 1000000)
        mixed = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=self.cust,
                                lines=[SaleLineIn(self.service, 1, 1000000)],
                                payments=[Payment("cash", 600000, received=600000), Payment("credit", 400000)],
                                sale_date="2026-09-02")
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (mixed.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=mixed.id,
                                 lines=[ReturnLineIn(line, 1)], reason="إلغاء", refund_method="credit",
                                 return_date="2026-09-03")
        t = reports.credit_aging(self.con, "2026-11-20")
        self.assertEqual(t.rows[-1][1][-1], 400000)
        self.assertIn("يطابق الدفتر", t.subtitle)

    def test_reversed_receipt_reopens_the_debt_and_empty_report_is_zero(self):
        self.assertEqual(reports.credit_aging(self.con, "2026-11-20").rows[-1][1][-1], 0)
        self.credit("2026-09-01", 100000)
        doc = self.receive(100000, "2026-11-12")
        customer_receipts.reverse_receipt(self.con, self.admin, request_key=self.key("rev"), receipt_id=doc.id,
                                          reason="خطأ")
        t = reports.credit_aging(self.con, "2999-01-01")
        self.assertEqual(t.rows[-1][1][-1], 100000)
        self.assertIn("يطابق الدفتر", t.subtitle)

    def _mixed_credit_refund(self, credit_part=400000, cash_part=600000):
        mixed = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=self.cust,
                                lines=[SaleLineIn(self.service, 1, credit_part + cash_part)],
                                payments=[Payment("cash", cash_part, received=cash_part),
                                          Payment("credit", credit_part)], sale_date="2026-09-02")
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (mixed.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=mixed.id,
                                 lines=[ReturnLineIn(line, 1)], reason="إلغاء", refund_method="credit",
                                 return_date="2026-09-03")

    def assert_ties(self, end="2026-11-20"):
        t = reports.credit_aging(self.con, end)
        balance = customer_receipts.customer_balance(self.con, self.cust)
        self.assertEqual(t.rows[-1][1][-1], balance)
        self.assertIn("يطابق الدفتر", t.subtitle)
        return t

    def test_receipt_keeps_the_excess_credit_refund(self):
        self.credit("2026-09-01", 1000000)
        self._mixed_credit_refund()
        self.receive(100000, "2026-09-10")
        t = self.assert_ties()
        self.assertEqual(t.rows[-1][1][-1], 300000)

    def test_receipt_larger_than_one_invoice_and_a_reversed_receipt(self):
        self.credit("2026-09-01", 100000)
        self.credit("2026-09-05", 200000)
        self._mixed_credit_refund(credit_part=50000, cash_part=60000)
        self.receive(150000, "2026-09-10")
        gone = self.receive(80000, "2026-09-11")
        customer_receipts.reverse_receipt(self.con, self.admin, request_key=self.key("rev"),
                                          receipt_id=gone.id, reason="خطأ")
        t = self.assert_ties(date.today().isoformat())    # the reversal is dated today
        self.assertEqual(t.rows[-1][1][-1], 90000)   # 300000 debt - 110000 credit refund - 150000 live receipt

    def test_report_total_equals_customer_balance_on_random_histories(self):
        rnd = random.Random(7)
        customers = []
        for _ in range(8):
            self.cust = self.customer(f"010000{rnd.randint(10000, 99999)}", rnd.choice((0, 30)))
            customers.append(self.cust)
            for __ in range(rnd.randint(2, 5)):
                self.credit(f"2026-09-{rnd.randint(1, 20):02d}", rnd.randint(1, 20) * 10000)
            if rnd.random() < 0.6:
                try:
                    self._mixed_credit_refund(credit_part=rnd.randint(1, 15) * 10000, cash_part=10000)
                except ReturnError:
                    pass    # the owner rules refuse a credit refund above the open debt
            owed = customer_receipts.customer_balance(self.con, self.cust)
            if owed >= 10000 and rnd.random() < 0.8:
                self.receive(rnd.randint(1, owed // 10000) * 10000, "2026-09-25")
        expected = sum(max(customer_receipts.customer_balance(self.con, c), 0) for c in customers)
        self.assertEqual(reports.credit_aging(self.con, "2026-11-20").rows[-1][1][-1], expected)
