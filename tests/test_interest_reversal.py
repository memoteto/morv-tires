"""Interest recognition reversal tests: ledger effect, latest-month rule, re-recognition and refusals."""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.core.text import ltr
from morv.infra import (cash_closing, installments, interest_recognition, interest_reversal, interest_review, ledger,
                        period_lock, profit, sales, treasury, users)
from morv.infra.db.bootstrap import open_main_db
from morv.infra.interest_reversal import ReversalError
from morv.infra.sales import SaleLineIn
from tests.legacy_document_fixtures import seed_legacy_return

R = interest_review


class InterestReversalTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="morv_irevsl_"))
        self.con = open_main_db(self.folder / "test.db")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "irs_admin", "مدير وهمي", "Admin12345", "manager")
        self.clerk = users.create_user(self.con, self.admin, "irs_clerk", "موظف", "Clerk12345", "cashier")
        customer = self.con.execute(
            "INSERT INTO customers (name,name_norm,mobile,credit_limit) VALUES ('عميل وهمي','عميل وهمي','01000000051',100000000) "
            "RETURNING id").fetchone()[0]
        service = self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('service','IRS-SVC','خدمة وهمية','خدمه وهميه',1200000,1200000,1200000) RETURNING id").fetchone()[0]
        sale = sales.post_sale(self.con, self.admin, request_key="irs-sale-0001", customer_id=customer,
                               lines=[SaleLineIn(service, 1, 1200000)], payments=[Payment("installment", 1200000)],
                               sale_date="2025-07-10")
        self.contract = installments.post_contract(
            self.con, self.admin, request_key="irs-contract-0001", sale_id=sale.id, down=200000, rate_bp=1500,
            months=10, first_due="2025-08-13", national_id="29001011201234", down_method="cash",
            contract_date="2025-07-13")
        self.n = 0

    def recognise(self, period, entry_date):
        return interest_recognition.recognise_month(self.con, self.admin, contract_id=self.contract.id,
                                                    period=period, entry_date=entry_date)

    def reverse(self, rec, by=None, key=None, reason="تاريخ خاطئ"):
        self.n += 1
        return interest_reversal.reverse(self.con, by or self.admin, request_key=key or f"irs-rev-{self.n:04d}",
                                         recognition_id=rec.id, reason=reason)

    def balance(self, code):
        return ledger.account_balance(self.con, code)

    def test_reversal_restores_the_ledger_and_the_month_can_be_recognised_again(self):
        rec = self.recognise("2025-07", "2025-09-15")
        deferred, income = self.balance("2410"), self.balance("4140")
        rev = self.reverse(rec)
        self.assertEqual(rev.amount, rec.amount)
        self.assertEqual((self.balance("2410"), self.balance("4140")), (deferred - rec.amount, income + rec.amount))   # debit-positive: 2410 is credit-normal
        self.assertEqual(interest_reversal.reversible(self.con), [])
        self.assertEqual([(i.period, i.status) for i in R.review(self.con, "2025-07-31")], [("2025-07", R.READY)])
        again = self.recognise("2025-07", "2025-07-31")
        self.assertNotEqual(again.id, rec.id)
        self.assertEqual((self.balance("2410"), self.balance("4140")), (deferred, income))
        self.assertEqual(self.con.execute("SELECT generation FROM interest_recognitions WHERE id=?",
                                          (again.id,)).fetchone()[0], 2)
        self.assertEqual(R.review(self.con, "2025-07-31"), [])

    def test_notification_cache_invalidates_after_recognition_reversal(self):
        from datetime import date
        from morv.infra import business_alerts

        rec = self.recognise("2025-07", "2025-07-31")
        cache = {}
        today = "2025-08-15"
        self.assertLess(date.fromisoformat(today), date.today())
        self.assertNotIn("interest", {a.kind for a in business_alerts.active(
            self.con, self.admin, today, cache=cache)})
        self.reverse(rec)
        expected = business_alerts.active(self.con, self.admin, today)
        actual = business_alerts.active(self.con, self.admin, today, cache=cache)
        self.assertEqual(actual, expected)
        alert = next(a for a in actual if a.kind == "interest")
        self.assertEqual((alert.count, alert.amount), (1, rec.amount))

    def test_a_misdated_month_is_fixed_by_reverse_and_repost(self):
        rec = self.recognise("2025-07", "2025-09-15")
        self.assertEqual([(i.period, i.status) for i in R.review(self.con, "2025-07-31")], [("2025-07", R.MISDATED)])
        self.reverse(rec)
        self.recognise("2025-07", "2025-07-31")
        self.assertEqual(R.review(self.con, "2025-07-31"), [])

    def test_only_the_latest_month_of_a_contract_can_be_reversed(self):
        first = self.recognise("2025-07", "2025-07-31")
        second = self.recognise("2025-08", "2025-08-31")
        with self.assertRaises(ReversalError):
            self.reverse(first)
        self.assertEqual([r[2] for r in interest_reversal.reversible(self.con)], ["2025-08"])
        self.reverse(second)
        self.reverse(first)
        self.assertEqual(self.balance("4140"), 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM active_interest_recognitions").fetchone()[0], 0)

    def test_replay_conflict_double_reversal_and_validation(self):
        rec = self.recognise("2025-07", "2025-07-31")
        a = self.reverse(rec, key="irs-same-0001")
        b = self.reverse(rec, key="irs-same-0001")
        self.assertTrue(b.replayed and a.id == b.id)
        with self.assertRaises(ReversalError):
            self.reverse(rec, key="irs-same-0001", reason="سبب آخر")
        with self.assertRaises(ReversalError):
            self.reverse(rec)                                   # already reversed under a new key
        rec2 = self.recognise("2025-07", "2025-07-31")
        for kw in (dict(reason="x"), dict(key="short")):
            with self.assertRaises(ReversalError):
                self.reverse(rec2, **kw)
        with self.assertRaises(ReversalError):
            interest_reversal.reverse(self.con, self.admin, request_key="irs-miss-0001", recognition_id=99999,
                                      reason="غير موجود")
        self.assertEqual(self.con.execute("SELECT count(*) FROM interest_recognition_reversals").fetchone()[0], 1)

    def test_permission_and_immutability(self):
        rec = self.recognise("2025-07", "2025-07-31")
        with self.assertRaises(ReversalError):
            self.reverse(rec, by=self.clerk)
        self.reverse(rec)
        for sql in ("UPDATE interest_recognition_reversals SET reason='xxx'", "DELETE FROM interest_recognition_reversals",
                    "DELETE FROM interest_recognitions"):
            with self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(sql)

    def test_contract_with_a_return_is_refused(self):
        rec = self.recognise("2025-07", "2025-07-31")
        sale_id = self.con.execute("SELECT id FROM sales").fetchone()[0]
        seed_legacy_return(self.con, sale_id, "IRS-RET-001", "irs-return-test", "2025-07-20",
                           "synthetic")
        with self.assertRaises(ReversalError):
            self.reverse(rec)
        self.assertEqual(interest_reversal.reversible(self.con), [])

    def lock_july(self):
        """July recognised on its last day, the till closed, and the period locked through it."""
        rec = self.recognise("2025-07", "2025-07-31")
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key="irs-close-0001", closing_date="2025-07-31",
                               counted=book, expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key="irs-lock-0001", through_date="2025-07-31")
        return rec

    def test_a_month_inside_a_locked_period_cannot_be_reversed(self):
        rec = self.lock_july()
        before = (self.balance("2410"), self.balance("4140"))
        with self.assertRaises(ReversalError) as ctx:
            self.reverse(rec)
        self.assertIn("مقفلة", str(ctx.exception))
        self.assertIn(ltr("2025-07-31"), str(ctx.exception))
        self.assertEqual((self.balance("2410"), self.balance("4140")), before)
        self.assertEqual(self.con.execute("SELECT count(*) FROM interest_recognition_reversals").fetchone()[0], 0)
        self.assertEqual(period_lock.blockers(self.con, "2025-07-31"), [])      # the closing stays valid

    def test_the_distribution_of_a_locked_month_stays_valid(self):
        rec = self.lock_july()
        partner = treasury.add_partner(self.con, self.admin, "شريك وهمي").id
        profit.set_shares(self.con, self.admin, request_key="irs-shares-0001", effective_from="2025-07-01",
                          shares=[(partner, 10_000)], memo="محضر وهمي")
        before = profit.preview(self.con, "2025-07-31")
        with self.assertRaises(ReversalError):
            self.reverse(rec)
        self.assertEqual(profit.preview(self.con, "2025-07-31"), before)

    def test_a_month_after_the_lock_can_still_be_reversed_and_opening_the_lock_is_the_way_out(self):
        july = self.lock_july()
        august = self.recognise("2025-08", "2025-08-31")
        self.reverse(august)
        period_lock.unlock_period(self.con, self.admin, request_key="irs-unlock-0001",
                                  lock_id=period_lock.latest_lock(self.con)[0], memo="تصحيح فائدة")
        self.reverse(july)
        self.assertEqual(self.balance("4140"), 0)

    def test_a_reversal_made_before_the_lock_still_replays_after_it(self):
        rec = self.recognise("2025-07", "2025-07-31")
        self.reverse(rec, key="irs-replay-0001")
        self.lock_july()
        self.assertTrue(self.reverse(rec, key="irs-replay-0001").replayed)


if __name__ == "__main__":
    unittest.main()
