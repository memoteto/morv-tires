"""General customer deposits never carry or repeat VAT: take, apply, refund, reverse, rate and switch changes."""
import unittest
from datetime import date
from unittest.mock import patch

from morv.core.sales_rules import PAYMENT_ACCOUNT, Payment
from morv.infra import customer_deposits as cd
from morv.infra import sale_returns
from morv.infra import customer_receipts, ledger, reports, settings
from morv.infra.customer_deposits import DepositError
from morv.infra.customer_statement import CUSTOMER_ACCOUNT
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests.test_sale_output_vat import _Fixture

WIDE = ("2020-01-01", "2099-12-31")


class DepositVatTest(_Fixture, unittest.TestCase):
    version = 43

    def setUp(self):
        super().setUp()
        self.n = 0

    def key(self):
        self.n += 1
        return f"dep-vat-{self.n:04d}"

    def deposit(self, kind, amount, method="cash", day=None):
        day = day or ("2026-11-10" if kind == "apply" else "2026-11-05")
        return cd.post_document(self.con, self.admin, request_key=self.key(), customer_id=self.customer, kind=kind,
                                amount=amount, method=None if kind == "apply" else method, doc_date=day)

    def credit_sale(self, price=100000, *, inclusive=False, key=None, vat=True):
        gross = price * 114 // 100 if vat and not inclusive else price
        return self.post(key or self.key(), [SaleLineIn(self.service, 1, price)], [Payment("credit", gross)],
                         customer_id=self.customer, prices_tax_inclusive=inclusive)

    def held(self):
        return customer_receipts.deposit_balance(self.con, self.customer)

    def debt(self):
        return customer_receipts.customer_balance(self.con, self.customer)

    def vat_report(self):
        table = reports.build(self.con, "vat", *WIDE)
        self.assertIn("تطابق الدفتر", table.subtitle)       # a deposit entry touching 2350 would raise the warning
        return dict(c for _, c in table.rows)

    def assert_no_tax_in_deposit_entries(self):
        rows = self.con.execute(
            "SELECT count(*) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "WHERE e.source_type = 'customer_deposit' AND l.account_code IN ('2350', '1520')").fetchone()[0]
        self.assertEqual(rows, 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_a_deposit_is_general_it_links_to_no_invoice_or_item(self):
        columns = {r[1] for r in self.con.execute("PRAGMA table_info(customer_deposits)")}
        self.assertFalse(columns & {"sale_id", "invoice_id", "item_id", "sale_line_id"})
        self.assertEqual(CUSTOMER_ACCOUNT, PAYMENT_ACCOUNT["credit"])

    def test_deposit_before_the_invoice_is_a_liability_with_no_tax(self):
        settings.put(self.con, "tax.enabled", "1")
        self.deposit("deposit", 50000)
        self.assertEqual((self.balance("1110"), self.balance("2340"), self.balance("2350")), (50000, -50000, 0))
        self.vat_report()
        self.assert_no_tax_in_deposit_entries()

    def test_applying_fully_and_partially_on_a_taxable_invoice_adds_no_tax(self):
        settings.put(self.con, "tax.enabled", "1")
        sale = self.credit_sale()
        self.assertEqual((self.debt(), self.balance("2350")), (114000, -14000))
        before = self.vat_report()
        self.deposit("deposit", 30000)
        self.deposit("apply", 30000)
        self.assertEqual((self.debt(), self.held(), self.balance("2340"), self.balance("2350")),
                         (84000, 0, 0, -14000))
        self.assertEqual(self.vat_report(), before)
        self.deposit("deposit", 84000, "transfer")
        self.deposit("apply", 84000)
        self.assertEqual((self.debt(), self.held(), self.balance("2340"), self.balance("2350")), (0, 0, 0, -14000))
        self.assertEqual(self.balance(CUSTOMER_ACCOUNT), 0)
        self.assertEqual(self.vat_report(), before)
        self.assertEqual(self.con.execute("SELECT tax_total, total FROM sales WHERE id=?", (sale.id,)).fetchone(),
                         (14000, 114000))
        self.assert_no_tax_in_deposit_entries()

    def test_applying_across_two_invoices_settles_the_customer_debt_not_one_invoice(self):
        settings.put(self.con, "tax.enabled", "1")
        self.credit_sale()
        self.credit_sale(57000, inclusive=True)
        self.assertEqual((self.debt(), self.balance("2350")), (171000, -21000))
        before = self.vat_report()
        self.deposit("deposit", 100000)
        self.deposit("apply", 100000)
        self.assertEqual((self.debt(), self.balance("2350")), (71000, -21000))
        with self.assertRaises(DepositError):
            self.deposit("apply", 1)                                    # no deposit left to apply
        self.deposit("deposit", 80000)
        with self.assertRaises(DepositError):
            self.deposit("apply", 80000)                                # more than the remaining debt
        self.assertEqual(self.vat_report(), before)
        self.assert_no_tax_in_deposit_entries()

    def test_refund_and_reversal_of_an_application_restore_balances_without_tax(self):
        settings.put(self.con, "tax.enabled", "1")
        self.credit_sale()
        before = self.vat_report()
        dep = self.deposit("deposit", 60000)
        self.deposit("refund", 10000)
        self.assertEqual((self.held(), self.balance("1110")), (50000, 50000))
        applied = self.deposit("apply", 50000)
        self.assertEqual((self.debt(), self.held()), (64000, 0))
        with self.assertRaises(DepositError):
            cd.reverse_document(self.con, self.admin, request_key=self.key(), document_id=dep.id, reason="اختبار")
        cd.reverse_document(self.con, self.admin, request_key=self.key(), document_id=applied.id, reason="اختبار عكس")
        self.assertEqual((self.debt(), self.held(), self.balance("2340")), (114000, 50000, -50000))
        self.assertEqual((self.balance("2350"), self.vat_report()), (-14000, before))
        self.assert_no_tax_in_deposit_entries()

    def test_everything_works_the_same_with_vat_disabled(self):
        sale = self.credit_sale(vat=False)
        self.assertEqual(self.con.execute("SELECT tax_enabled, tax_total FROM sales WHERE id=?", (sale.id,)).fetchone(),
                         (0, 0))
        self.deposit("deposit", 40000)
        self.deposit("apply", 40000)
        self.assertEqual((self.debt(), self.held(), self.balance("2350")), (60000, 0, 0))
        self.vat_report()
        self.assert_no_tax_in_deposit_entries()

    def test_switching_vat_off_or_changing_the_rate_after_posting_never_touches_the_booked_tax(self):
        settings.put(self.con, "tax.enabled", "1")
        sale = self.credit_sale()
        self.deposit("deposit", 114000)
        before = self.vat_report()
        settings.put(self.con, "tax.rate", "2000")
        settings.put(self.con, "tax.enabled", "0")
        self.deposit("apply", 50000)
        with patch("morv.infra.customer_deposits.date") as clock:
            clock.today.return_value = date(2026, 11, 20)
            cd.reverse_document(self.con, self.admin, request_key=self.key(), document_id=self.last_apply(),
                                reason="اختبار عكس")
        self.deposit("apply", 114000, day="2026-11-20")
        self.assertEqual((self.debt(), self.held(), self.balance("2350")), (0, 0, -14000))
        self.assertEqual(self.con.execute("SELECT tax_total, total FROM sales WHERE id=?", (sale.id,)).fetchone(),
                         (14000, 114000))
        self.assertEqual(self.vat_report(), before)
        self.assert_no_tax_in_deposit_entries()

    def test_deposit_first_then_taxable_invoice_then_application_in_one_flow(self):
        settings.put(self.con, "tax.enabled", "1")
        self.deposit("deposit", 114000, "transfer")
        self.assertEqual((self.held(), self.debt(), self.balance("2350")), (114000, 0, 0))
        sale = self.credit_sale()
        self.assertEqual((self.held(), self.debt(), self.balance("2340"), self.balance("2350")),
                         (114000, 114000, -114000, -14000))
        self.deposit("apply", 114000)
        self.assertEqual((self.held(), self.debt(), self.balance("2340"), self.balance(CUSTOMER_ACCOUNT)), (0, 0, 0, 0))
        self.assertEqual((self.balance("1210"), self.balance("1110"), self.balance("2350")), (114000, 0, -14000))
        self.assertEqual(self.con.execute("SELECT tax_total FROM sales WHERE id=?", (sale.id,)).fetchone()[0], 14000)
        self.vat_report()
        self.assert_no_tax_in_deposit_entries()

    def returned_after_application(self, qty):
        settings.put(self.con, "tax.enabled", "1")
        sale = self.post(self.key(), [SaleLineIn(self.service, 2, 50000)], [Payment("credit", 114000)],
                         customer_id=self.customer, prices_tax_inclusive=False)
        self.deposit("deposit", 114000)
        self.deposit("apply", 114000)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key(), sale_id=sale.id,
                                 lines=[ReturnLineIn(line, qty)], reason="اختبار مرتجع", refund_method="cash",
                                 return_date="2026-11-20")
        return sale

    def test_partial_return_after_application_refunds_cash_and_reverses_proportional_tax(self):
        self.returned_after_application(1)
        self.assertEqual((self.debt(), self.held(), self.balance("2340"), self.balance(CUSTOMER_ACCOUNT)), (0, 0, 0, 0))
        self.assertEqual((self.balance("1110"), self.balance("2350")), (57000, -7000))
        self.vat_report()
        self.assert_no_tax_in_deposit_entries()

    def test_full_return_after_application_refunds_everything_and_clears_the_tax(self):
        self.returned_after_application(2)
        self.assertEqual((self.debt(), self.held(), self.balance("2340"), self.balance(CUSTOMER_ACCOUNT)), (0, 0, 0, 0))
        self.assertEqual((self.balance("1110"), self.balance("2350")), (0, 0))
        self.vat_report()
        self.assert_no_tax_in_deposit_entries()

    def last_apply(self):
        return self.con.execute("SELECT max(id) FROM customer_deposits WHERE kind='apply'").fetchone()[0]


if __name__ == "__main__":
    unittest.main()
