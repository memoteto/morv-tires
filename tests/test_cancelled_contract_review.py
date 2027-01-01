"""Interest review and period lock for a contract cancelled by a full return: it counts until that date."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import (business_alerts, cash_closing, installment_report, installments, interest_recognition,
                        interest_review, ledger, period_lock, profit, sale_returns, sales, treasury, users)
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.period_lock import LockError
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn

R = interest_review
PERIOD_LOCKS = "SELECT count(*) FROM period_locks"


class CancelledContractReviewTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="morv_cancelled_review_"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.con = open_main_db(self.folder / "synthetic.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "rev_admin", "مدير اختبار", "Admin12345", "manager")
        self.customer = self.con.execute(
            "INSERT INTO customers (name,name_norm,mobile,credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000051',1000000000) RETURNING id").fetchone()[0]
        self.service = self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('service','REV-SVC','خدمة','خدمه',1200000,1200000,1200000) RETURNING id").fetchone()[0]
        self.n = 0

    def contract(self, down=0):
        self.n += 1
        sale = sales.post_sale(
            self.con, self.admin, request_key=f"rev-sale-{self.n:04d}", customer_id=self.customer,
            lines=[SaleLineIn(self.service, 1, 1200000)], payments=[Payment("installment", 1200000)],
            sale_date="2025-07-10")
        contract = installments.post_contract(
            self.con, self.admin, request_key=f"rev-contract-{self.n:04d}", sale_id=sale.id, down=down, rate_bp=1500,
            months=10, first_due="2025-08-13", national_id="29001011201234", down_method="cash" if down else None,
            contract_date="2025-07-13")
        return sale, contract

    def cancel(self, sale, day):
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        return sale_returns.post_return(
            self.con, self.admin, request_key=f"rev-return-{sale.id:04d}", sale_id=sale.id,
            lines=[ReturnLineIn(line, 1, "sound")], reason="عيب في الصنف", return_date=day)

    def lock(self, through):
        return period_lock.lock_period(self.con, self.admin, request_key=f"rev-lock-{through}", through_date=through)

    def rich_contract(self, cancelled_on):
        """Down payment, one instalment, July interest recognised on time, then a full return."""
        sale, contract = self.contract(down=200000)
        installments.collect_payment(self.con, self.admin, request_key="rev-pay-0001", contract_id=contract.id,
                                     amount=115000, method="cash", payment_date="2025-08-13")
        interest_recognition.recognise_month(self.con, self.admin, contract_id=contract.id, period="2025-07",
                                             entry_date="2025-07-31")
        self.cancel(sale, cancelled_on)
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key="rev-close-0001", closing_date="2025-09-15",
                               counted=book, expected_book=book)
        return sale, contract

    def view(self, through):
        return [(i.period, i.status) for i in R.review(self.con, through)]

    def test_a_cancelled_contract_blocks_before_its_cancellation_date_and_not_from_it(self):
        sale, contract = self.contract()
        self.cancel(sale, "2025-08-20")
        blocked = R.review(self.con, "2025-07-31")                 # a period that ended before the cancellation
        self.assertEqual([(i.period, i.status) for i in blocked], [("2025-07", R.BLOCKED)])
        self.assertIn("مرتجع", blocked[0].reason)
        with self.assertRaisesRegex(LockError, "عقد خارج نطاق الاعتراف الآلي"):
            self.lock("2025-07-31")
        self.assertEqual(self.con.execute(PERIOD_LOCKS).fetchone()[0], 0)
        for through in ("2025-08-20", "2025-08-31"):               # the cancellation day itself and after it
            with self.subTest(through=through):
                self.assertEqual(R.review(self.con, through), [])
                self.assertFalse(R.has_dialog_items(self.con, through))
        self.lock("2025-08-31")
        self.assertEqual(ledger.locked_through(self.con), "2025-08-31")

    def test_the_cancelled_contract_leaves_the_report_the_alert_and_the_profit_preview(self):
        sale, contract = self.contract()
        self.cancel(sale, "2025-08-20")
        self.assertEqual(installment_report.unrecognised(self.con, "2025-08-31"), [])
        self.assertFalse([a for a in business_alerts.get(self.con, "2025-09-05") if a.kind == "interest"])
        self.lock("2025-08-31")
        a = treasury.add_partner(self.con, self.admin, "أحمد").id
        b = treasury.add_partner(self.con, self.admin, "بهاء").id
        profit.set_shares(self.con, self.admin, request_key="rev-shares-0001", effective_from="2025-07-01",
                          shares=[(a, 6000), (b, 4000)], memo="محضر اعتماد وهمي")
        self.assertEqual(profit.preview(self.con, "2025-08-31").through_date, "2025-08-31")

    def test_months_follow_the_cancellation_date_for_a_contract_with_payments_and_recognition(self):
        sale, contract = self.rich_contract("2025-09-10")
        self.assertEqual(self.view("2025-07-31"), [])              # July was recognised on time
        self.assertEqual(self.view("2025-08-31"), [("2025-08", R.BLOCKED)])      # August never was
        self.assertEqual(self.view("2025-09-10"), [])
        self.assertEqual(self.view("2025-09-30"), [])
        self.lock("2025-07-31")
        with self.assertRaisesRegex(LockError, "عقد خارج نطاق الاعتراف الآلي"):
            self.lock("2025-08-31")
        self.lock("2025-09-30")
        self.assertEqual(ledger.locked_through(self.con), "2025-09-30")

    def test_a_cancelled_contract_nets_to_zero_on_the_three_accounts(self):
        sale, contract = self.rich_contract("2025-09-10")
        for account in ("1320", "2410", "4140"):
            self.assertEqual(ledger.account_balance(self.con, account), 0)
        self.assertEqual(installments.cancellation(self.con, contract.id)[1], "2025-09-10")

    def test_a_settlement_the_ledger_does_not_confirm_stays_blocked(self):
        sale, contract = self.contract()
        self.cancel(sale, "2025-08-20")
        self.assertIsNotNone(installments.cancellation(self.con, contract.id))
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2025-08-21", "sale", sale.id, "قيد شاذ",
                              [("1320", 100, 0), ("4130", 0, 100)])
        self.assertIsNone(installments.cancellation(self.con, contract.id))
        self.assertEqual(self.view("2025-08-31"), [("2025-07", R.BLOCKED)])
        with self.assertRaisesRegex(LockError, "عقد خارج نطاق الاعتراف الآلي"):
            self.lock("2025-08-31")

    def test_a_settlement_with_unpaid_rows_left_stays_blocked(self):
        sale, contract = self.contract()
        self.cancel(sale, "2025-08-20")
        with patch.object(installments, "remaining_rows", return_value=[(1, 1, "2025-08-13", 115000, 115000)]):
            self.assertIsNone(installments.cancellation(self.con, contract.id))
            self.assertEqual(self.view("2025-08-31"), [("2025-07", R.BLOCKED)])

    def test_live_contracts_and_old_returns_are_not_affected(self):
        sale, _ = self.contract()
        self.cancel(sale, "2025-08-20")
        _, live = self.contract()
        items = R.review(self.con, "2025-08-31")
        self.assertEqual([(i.number, i.period, i.status) for i in items],
                         [(live.number, "2025-07", R.READY), (live.number, "2025-08", R.READY)])
        self.assertIsNone(installments.cancellation(self.con, live.id))

    def test_the_review_and_the_cancellation_check_never_write(self):
        sale, contract = self.contract()
        self.cancel(sale, "2025-08-20")
        before = tuple(self.con.iterdump())
        R.review(self.con, "2025-08-31")
        installments.cancellation(self.con, contract.id)
        self.assertEqual(tuple(self.con.iterdump()), before)


if __name__ == "__main__":
    unittest.main()
