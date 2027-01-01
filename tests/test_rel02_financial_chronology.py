"""Regression tests for dated credit headroom and immutable installment allocation order."""
import unittest

from morv.core.sales_rules import Payment
from morv.infra import customer_deposits, customer_receipts, customer_statement
from morv.infra import installment_report, installments, inventory, ledger, sale_returns, sales
from tests import test_customer_receipts


class FinancialChronologyTest(unittest.TestCase):
    def setUp(self):
        self.shop = test_customer_receipts.CustomerReceiptsTest()
        self.shop.setUp()
        self.addCleanup(self.shop.doCleanups)
        self.addCleanup(self.shop.tearDown)
        self.con = self.shop.con

    def _sound(self):
        self.assertFalse(self.con.in_transaction)
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(ledger.incomplete_entries(self.con), [])
        self.assertEqual(ledger.open_entries(self.con), [])
        self.assertEqual(inventory.reconcile(self.con), [])

    def _refuse_sale(self, amount, day):
        before = tuple(self.con.iterdump())
        with self.assertRaisesRegex(sales.SaleError, "ائتمان"):
            self.shop.credit_sale(amount, day=day)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self._sound()

    def _debt(self, day):
        return customer_statement.statement(self.con, self.shop.cust, date_to=day).closing

    def _deposit(self, kind, amount, day, key):
        return customer_deposits.post_document(
            self.con, self.shop.admin, request_key=key, customer_id=self.shop.cust,
            kind=kind, amount=amount, method="transfer", doc_date=day)

    def test_credit_cannot_use_a_later_receipt(self):
        self.shop.credit_sale(100000, day="2026-02-01")
        self.shop.receipt(100000, method="transfer", day="2026-02-20")
        self.assertEqual(customer_receipts.customer_balance(self.con, self.shop.cust), 0)
        self.assertEqual(self._debt("2026-02-10"), 100000)
        self._refuse_sale(150000, "2026-02-10")
        self.shop.credit_sale(100000, day="2026-02-10")
        self.assertEqual(self._debt("2026-02-10"), 200000)
        self.assertEqual(ledger.account_balance(self.con, "1310"), 100000)
        self._sound()

    def test_credit_must_fit_later_historical_peak(self):
        self.shop.credit_sale(100000, day="2026-02-20")
        self.shop.receipt(100000, method="transfer", day="2026-02-25")
        self.assertEqual(self._debt("2026-02-10"), 0)
        self._refuse_sale(150000, "2026-02-10")
        self.shop.credit_sale(100000, day="2026-02-10")
        self.assertEqual(self._debt("2026-02-20"), 200000)
        self.assertEqual(ledger.account_balance(self.con, "1310"), 100000)
        self._sound()

    def test_credit_cannot_use_future_deposit(self):
        self._deposit("deposit", 100000, "2026-02-20", "chronology-deposit-01")
        self._refuse_sale(250000, "2026-02-10")
        self.shop.credit_sale(200000, day="2026-02-10")
        self.shop.credit_sale(100000, day="2026-02-20")
        self.assertEqual(self._debt("2026-02-10"), 200000)
        self.assertEqual(self._debt("2026-02-20"), 300000)
        self.assertEqual(ledger.account_balance(self.con, "2340"), -100000)
        self._sound()

    def test_credit_must_fit_after_a_later_deposit_refund(self):
        self._deposit("deposit", 100000, "2026-02-01", "chronology-deposit-01")
        self._deposit("refund", 100000, "2026-02-15", "chronology-refund-01")
        self._deposit("deposit", 100000, "2026-02-20", "chronology-deposit-02")
        self._refuse_sale(250000, "2026-02-10")
        self.shop.credit_sale(200000, day="2026-02-10")
        self.assertEqual(self._debt("2026-02-15"), 200000)
        self.assertEqual(ledger.account_balance(self.con, "1310"), 200000)
        self._sound()

    def _credit_return(self, sale, day):
        line_id = self.con.execute(
            "SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        return sale_returns.post_return(
            self.con, self.shop.admin, request_key="chronology-credit-return",
            sale_id=sale.id, lines=[sale_returns.ReturnLineIn(line_id, 1)],
            reason="إلغاء الخدمة", refund_method="credit", return_date=day)

    def _refuse_credit_return(self, sale, day, allowed_day):
        self.assertEqual(customer_receipts.customer_balance(self.con, self.shop.cust), 100000)
        before = tuple(self.con.iterdump())
        with self.assertRaises(sale_returns.ReturnError):
            self._credit_return(sale, day)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self._sound()
        returned = self._credit_return(sale, allowed_day)
        self.assertEqual(returned.total, 100000)
        self.assertEqual(self._debt(allowed_day), 0)
        self.assertEqual(ledger.account_balance(self.con, "1310"), 0)
        before = tuple(self.con.iterdump())
        replay = self._credit_return(sale, allowed_day)
        self.assertEqual((replay.id, replay.replayed), (returned.id, True))
        self.assertEqual(tuple(self.con.iterdump()), before)
        self._sound()

    def test_credit_return_cannot_settle_a_debt_that_arose_later(self):
        sale = self.shop.credit_sale(100000, day="2026-02-01")
        self.shop.receipt(100000, method="transfer", day="2026-02-05")
        self.shop.credit_sale(100000, day="2026-02-20")
        self.assertEqual(self._debt("2026-02-10"), 0)
        self._refuse_credit_return(sale, "2026-02-10", "2026-02-20")

    def test_credit_return_cannot_consume_debt_needed_by_later_receipt(self):
        sale = self.shop.credit_sale(100000, day="2026-02-01")
        self.shop.receipt(100000, method="transfer", day="2026-02-20")
        self.shop.credit_sale(100000, day="2026-02-25")
        self.assertEqual(self._debt("2026-02-10"), 100000)
        self.assertEqual(self._debt("2026-02-20"), 0)
        self._refuse_credit_return(sale, "2026-02-10", "2026-02-25")

    def _contract(self):
        self.con.execute("UPDATE customers SET credit_limit=100000000 WHERE id=?", (self.shop.cust,))
        sale = sales.post_sale(
            self.con, self.shop.admin, request_key="chronology-contract-sale",
            customer_id=self.shop.cust, lines=[sales.SaleLineIn(self.shop.service, 1, 1200000)],
            payments=[Payment("installment", 1200000)], sale_date="2026-08-10")
        return installments.post_contract(
            self.con, self.shop.admin, request_key="chronology-contract", sale_id=sale.id,
            down=200000, rate_bp=1500, months=10, first_due="2026-09-13",
            national_id="29001011201234", down_method="transfer", contract_date="2026-08-13")

    def _pay(self, contract, day, key):
        return installments.collect_payment(
            self.con, self.shop.admin, request_key=key, contract_id=contract.id,
            amount=115000, method="transfer", payment_date=day)

    def test_earlier_installment_collection_refused_without_reallocation(self):
        contract = self._contract()
        first = self._pay(contract, "2026-10-01", "chronology-pay-first")
        before = tuple(self.con.iterdump())
        with self.assertRaisesRegex(installments.ContractError, "تاريخ التحصيل"):
            self._pay(contract, "2026-09-10", "chronology-pay-second")
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(ledger.account_balance(self.con, "1320"), 1035000)
        same_day = self._pay(contract, "2026-10-01", "chronology-pay-second")
        self.assertFalse(same_day.replayed)
        before = tuple(self.con.iterdump())
        replay = self._pay(contract, "2026-10-01", "chronology-pay-first")
        self.assertEqual((replay.id, replay.replayed), (first.id, True))
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(ledger.account_balance(self.con, "1320"), 920000)
        self._sound()

    def test_chronological_installments_and_earlier_exact_replay(self):
        contract = self._contract()
        first = self._pay(contract, "2026-09-10", "chronology-pay-first")
        self._pay(contract, "2026-10-01", "chronology-pay-second")
        before = tuple(self.con.iterdump())
        replay = self._pay(contract, "2026-09-10", "chronology-pay-first")
        self.assertEqual((replay.id, replay.replayed), (first.id, True))
        self.assertEqual(tuple(self.con.iterdump()), before)
        report = installment_report.expected(self.con, "2026-09-01", "2026-09-30")
        self.assertEqual(report[0][4:7], (115000, 115000, 0))
        self.assertEqual(installment_report.late_contracts(self.con, "2026-09-30"), [])
        self.assertEqual(ledger.account_balance(self.con, "1320"), 920000)
        self._sound()


if __name__ == "__main__":
    unittest.main()
