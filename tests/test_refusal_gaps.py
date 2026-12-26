"""Refusals that deliberate-error testing showed no test pinned: each asserts the message of its own rule."""
import os
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from morv.core.sales_rules import Payment
from morv.infra import (cash_closing, customer_deposits, customer_receipts, installments, interest_recognition,
                        opening_balances, sale_returns, sales, treasury, users)
from morv.infra.db.bootstrap import open_main_db
from morv.infra.sales import SaleError, SaleLineIn
from tests.test_opening_balances import OpeningBase
from tests.test_sale_output_vat import _Fixture
from tests import test_vat_treasury
from tests.test_purchasing import Base

NID = "29001011201234"


class _Shop(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "g.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.service = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',50000,50000,50000) RETURNING id").fetchone()[0]
        self.cust = self.customer("01000000011", 500000)
        self.n = 0

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def customer(self, mobile, limit):
        return self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي',?,?) RETURNING id", (mobile, limit)).fetchone()[0]

    def key(self):
        self.n += 1
        return f"gap-key-{self.n:04d}"

    def sell(self, amount=100000, payments=None, customer=None, price=None, day="2026-02-01", key=None):
        return sales.post_sale(
            self.con, self.admin, request_key=key or self.key(), customer_id=customer,
            lines=[SaleLineIn(self.service, 1, price or amount)], sale_date=day,
            payments=payments or [Payment("cash", amount, received=amount)])

    def credit_sale(self, amount=100000):
        return self.sell(amount, [Payment("credit", amount)], customer=self.cust)

    def give_back(self, sale, method=None, day="2026-02-20"):
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        return sale_returns.post_return(
            self.con, self.admin, request_key=self.key(), sale_id=sale.id,
            lines=[sale_returns.ReturnLineIn(line, 1)], reason="إلغاء", refund_method=method, return_date=day)

    def receipt(self, amount, day="2026-02-10"):
        return customer_receipts.post_receipt(self.con, self.admin, request_key=self.key(), customer_id=self.cust,
                                              amount=amount, method="cash", receipt_date=day)


class SalesRefusalTest(_Shop):
    def test_a_suspended_customer_and_a_suspended_item_cannot_be_sold_to(self):
        self.con.execute("UPDATE customers SET active=0 WHERE id=?", (self.cust,))
        with self.assertRaisesRegex(SaleError, "العميل موقوف"):
            self.sell(customer=self.cust)
        self.con.execute("UPDATE items SET active=0 WHERE id=?", (self.service,))
        with self.assertRaisesRegex(SaleError, "الصنف موقوف"):
            self.sell()

    def test_a_request_key_cannot_be_reused_for_another_price(self):
        self.sell(100000, key="gap-same-key-1")
        with self.assertRaisesRegex(SaleError, "مفتاح الطلب"):
            self.sell(90000, key="gap-same-key-1")


class ReturnRefusalTest(_Shop):
    def test_a_return_cannot_be_dated_before_its_sale(self):
        sale = self.sell()
        with self.assertRaisesRegex(sale_returns.ReturnError, "قبل تاريخ الفاتورة"):
            self.give_back(sale, day="2026-01-31")

    def test_a_credit_return_cannot_exceed_the_remaining_customer_debt(self):
        sale = self.credit_sale()
        self.receipt(40000)
        with self.assertRaisesRegex(sale_returns.ReturnError, "أكبر من دين العميل"):
            self.give_back(sale)

    def test_a_refund_must_use_a_method_the_invoice_was_paid_with(self):
        sale = self.sell()
        with self.assertRaisesRegex(sale_returns.ReturnError, "وسائل دفع الفاتورة الأصلية"):
            self.give_back(sale, method="card")


class ReceiptRefusalTest(_Shop):
    def test_a_receipt_cannot_exceed_the_customer_debt(self):
        self.credit_sale(100000)
        with self.assertRaisesRegex(customer_receipts.ReceiptError, "أكبر من دين العميل"):
            self.receipt(100001)

    def test_a_receipt_behind_a_money_refund_is_refused_for_that_reason(self):
        sale = self.credit_sale(100000)
        doc = self.receipt(100000)
        self.give_back(sale, method="cash")
        with self.assertRaisesRegex(customer_receipts.ReceiptError, "رُدّ للعميل نقدًا"):
            customer_receipts.reverse_receipt(self.con, self.admin, request_key=self.key(), receipt_id=doc.id,
                                              reason="خطأ")

    def test_a_deposit_cannot_be_refunded_or_applied_beyond_its_limits(self):
        def doc(kind, amount, method="cash"):
            return customer_deposits.post_document(
                self.con, self.admin, request_key=self.key(), customer_id=self.cust, kind=kind, amount=amount,
                method=None if kind == "apply" else method, doc_date="2026-02-12")
        self.credit_sale(30000)
        doc("deposit", 50000)
        with self.assertRaisesRegex(customer_deposits.DepositError, "أكبر من عربون العميل"):
            doc("refund", 50001)
        with self.assertRaisesRegex(customer_deposits.DepositError, "أكبر من دين العميل الآجل"):
            doc("apply", 30001)
        doc("apply", 30000)
        self.assertEqual(customer_receipts.customer_balance(self.con, self.cust), 0)


class CashClosingRefusalTest(_Shop):
    def test_a_book_that_moved_during_the_count_is_refused(self):
        self.sell(50000)
        book = cash_closing.book_snapshot(self.con)[1]
        with self.assertRaisesRegex(cash_closing.ClosingError, "تغيّر رصيد الصندوق"):
            cash_closing.close_day(self.con, self.admin, request_key=self.key(), closing_date="2026-02-02",
                                   counted=book, expected_book=book - 100)


class ContractRefusalTest(_Shop):
    def setUp(self):
        super().setUp()
        self.con.execute("UPDATE customers SET credit_limit=100000000")

    def instalment_sale(self, payments=None):
        return self.sell(1200000, payments or [Payment("installment", 1200000)], customer=self.cust,
                         day="2026-11-10")

    def contract(self, sale, nid=NID):
        return installments.post_contract(
            self.con, self.admin, request_key=self.key(), sale_id=sale.id, down=200000, rate_bp=1500, months=10,
            first_due="2026-12-13", national_id=nid, down_method="cash", contract_date="2026-11-13")

    def test_a_contract_needs_the_whole_invoice_sold_on_instalment(self):
        part = self.instalment_sale([Payment("cash", 200000, received=200000), Payment("installment", 1000000)])
        with self.assertRaisesRegex(installments.ContractError, "بكامل قيمتها"):
            self.contract(part)

    def test_a_second_contract_cannot_carry_another_national_id(self):
        self.con.execute("UPDATE customers SET national_id=? WHERE id=?", (NID, self.cust))
        self.contract(self.instalment_sale())
        with self.assertRaisesRegex(installments.ContractError, "تغير الرقم القومي في بطاقة العميل"):
            self.contract(self.instalment_sale(), nid="29101011201234")


class InterestMonthRefusalTest(_Shop):
    def test_a_month_is_open_through_its_last_day(self):
        class Today(date):
            @classmethod
            def today(cls):
                return cls(2026, 8, 31)
        with mock.patch.object(interest_recognition, "date", Today):
            with self.assertRaisesRegex(interest_recognition.RecognitionError, "لم ينتهِ"):
                interest_recognition._closed_month_end("2026-08")
            self.assertEqual(interest_recognition._closed_month_end("2026-07"), date(2026, 7, 31))


class PurchaseDateTest(Base):
    def test_the_purchase_entry_is_dated_by_the_receipt_not_the_supplier_invoice(self):
        invoice = self.buy(self.tire, 1, 10000, invoice_date="2026-10-20", received_date="2026-11-05")
        entry_date = self.con.execute(
            "SELECT e.entry_date FROM journal_entries e JOIN purchase_invoices p ON p.journal_entry_id = e.id "
            "WHERE p.id=?", (invoice.id,)).fetchone()[0]
        self.assertEqual(entry_date, "2026-11-05")


class OpeningSignTest(OpeningBase):
    def post(self, lines):
        return opening_balances.post_opening(self.con, self.admin, request_key="gap-open-0001",
                                             opening_date="2026-11-01", lines=lines)

    def test_negative_retained_profit_is_a_debit_and_a_negative_partner_balance_a_debit(self):
        Line = opening_balances.OpeningLine
        self.post([Line("account", 300000, account="1110"), Line("partner_capital", 400000, partner_id=self.p1.id),
                   Line("retained", -100000)])
        self.assertEqual(self.con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines "
                                          "WHERE account_code=?", (opening_balances.RETAINED,)).fetchone()[0], 100000)

    def test_partner_current_account_sign_follows_who_owes_whom(self):
        Line = opening_balances.OpeningLine
        current = self.con.execute("SELECT current_account FROM partners WHERE id=?", (self.p2.id,)).fetchone()[0]

        def balance():
            return self.con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines WHERE account_code=?",
                                    (current,)).fetchone()[0]
        self.post([Line("account", 450000, account="1110"), Line("partner_capital", 400000, partner_id=self.p1.id),
                   Line("partner_current", 50000, partner_id=self.p2.id)])
        self.assertEqual(balance(), -50000)         # the shop owes the partner: a credit
        opening = self.con.execute("SELECT max(id) FROM opening_balances").fetchone()[0]
        opening_balances.reverse_opening(self.con, self.admin, request_key="gap-open-rev1", opening_id=opening,
                                         reason="تصحيح")
        opening_balances.post_opening(self.con, self.admin, request_key="gap-open-0002", opening_date=date.today().isoformat(),
                                      lines=[Line("account", 350000, account="1110"),
                                             Line("partner_capital", 400000, partner_id=self.p1.id),
                                             Line("partner_current", -50000, partner_id=self.p2.id)])
        self.assertEqual(balance(), 50000)          # the partner owes the shop: a debit


class DelegationTest(_Shop):
    def test_a_delegate_cannot_grant_a_cap_above_their_own_or_create_users_without_the_right(self):
        delegate = users.create_user(self.con, self.admin, "deleg", "مفوض", "Deleg12345", "cashier")
        clerk = users.create_user(self.con, self.admin, "clerk", "موظف", "Clerk12345", "cashier")
        with self.assertRaises(users.AuthError):
            users.create_user(self.con, delegate, "third", "ثالث", "Third12345", "cashier")
        users.set_permission(self.con, self.admin, delegate.id, "users.manage", True)
        users.set_permission(self.con, self.admin, delegate.id, "sales.discount", True, 500)
        with self.assertRaisesRegex(users.AuthError, "لا يمكن منح صلاحية"):
            users.set_permission(self.con, delegate, clerk.id, "sales.discount", True, 501)
        users.set_permission(self.con, delegate, clerk.id, "sales.discount", True, 500)
        self.assertEqual(users.permission_limit(self.con, clerk, "sales.discount"), 500)


class VatPaymentCapTest(_Fixture, unittest.TestCase):
    version = 43
    seed, pos, move = (test_vat_treasury.VatTreasuryTest.seed, test_vat_treasury.VatTreasuryTest.pos,
                       test_vat_treasury.VatTreasuryTest.move)

    def test_a_vat_payment_cannot_exceed_what_is_still_payable(self):
        self.seed()
        self.move("vat_settlement", 7000, "vat-settle-01")
        self.move("vat_payment", 3000, "vat-payment-01", money_account="1110", reference="RECEIPT-1")
        with self.assertRaisesRegex(treasury.TreasuryError, "أكبر من الضريبة المستحقة القابلة للسداد"):
            self.move("vat_payment", 4001, "vat-payment-03", money_account="1110", reference="RECEIPT-2",
                      confirmed=True)
        self.move("vat_payment", 4000, "vat-payment-04", money_account="1110", reference="RECEIPT-2")


if __name__ == "__main__":
    unittest.main()
