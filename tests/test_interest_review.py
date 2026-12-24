"""Interest review: what is unrecognised, beyond the engine or mis-dated; wired into the period lock."""
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import installments, interest_recognition, interest_review, period_lock, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.sales import SaleLineIn
from tests.legacy_document_fixtures import seed_legacy_return

R = interest_review


class InterestReviewTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="morv_irev_"))
        self.con = open_main_db(self.folder / "test.db")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "irev_admin", "مدير وهمي", "Admin12345", "manager")
        customer = self.con.execute(
            "INSERT INTO customers (name,name_norm,mobile,credit_limit) VALUES ('عميل وهمي','عميل وهمي','01000000041',100000000) "
            "RETURNING id").fetchone()[0]
        service = self.con.execute(
            "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('service','IR-SVC','خدمة وهمية','خدمه وهميه',1200000,1200000,1200000) RETURNING id").fetchone()[0]
        sale = sales.post_sale(self.con, self.admin, request_key="irev-sale-0001", customer_id=customer,
                               lines=[SaleLineIn(service, 1, 1200000)], payments=[Payment("installment", 1200000)],
                               sale_date="2025-07-10")
        self.contract = installments.post_contract(
            self.con, self.admin, request_key="irev-contract-0001", sale_id=sale.id, down=200000, rate_bp=1500,
            months=10, first_due="2025-08-13", national_id="29001011201234", down_method="cash",
            contract_date="2025-07-13")

    def pay(self, day, key, amount=115000):
        installments.collect_payment(self.con, self.admin, request_key=key, contract_id=self.contract.id,
                                     amount=amount, method="cash", payment_date=day)

    def recognise(self, period, entry_date):
        return interest_recognition.recognise_month(self.con, self.admin, contract_id=self.contract.id,
                                                    period=period, entry_date=entry_date)

    def test_dialog_availability_matches_the_review_and_stops_at_first_item(self):
        from unittest.mock import patch
        from morv.infra import interest_reversal

        before = tuple(self.con.iterdump())
        self.assertFalse(R.has_dialog_items(self.con, "2025-06-30"))
        self.assertFalse(interest_reversal.has_reversible(self.con))
        with patch.object(interest_recognition, "evaluate", wraps=interest_recognition.evaluate) as evaluate:
            self.assertTrue(R.has_dialog_items(self.con, "2025-08-31"))
            self.assertEqual(evaluate.call_count, 1)
        self.assertEqual(tuple(self.con.iterdump()), before)
        recognition = self.recognise("2025-07", "2025-08-01")
        self.assertEqual([i.status for i in R.review(self.con, "2025-07-31")], [R.MISDATED])
        self.assertFalse(R.has_dialog_items(self.con, "2025-07-31"))
        self.assertTrue(interest_reversal.has_reversible(self.con))
        self.assertEqual(interest_reversal.has_reversible(self.con), bool(interest_reversal.reversible(self.con)))
        interest_reversal.reverse(self.con, self.admin, request_key="irev-visibility-reverse",
                                  recognition_id=recognition.id, reason="اختبار الظهور")
        self.assertFalse(interest_reversal.has_reversible(self.con))
        self.assertTrue(R.has_dialog_items(self.con, "2025-07-31"))
        self.add_return()
        self.assertTrue(R.has_dialog_items(self.con, "2025-07-31"))
        self.assertEqual(R.review(self.con, "2025-07-31")[0].status, R.BLOCKED)

    def test_unrecognised_months_are_ready_and_chain_without_posting(self):
        self.pay("2025-08-13", "irev-pay-0001")
        items = R.review(self.con, "2025-08-31")
        self.assertEqual([(i.period, i.status) for i in items], [("2025-07", R.READY), ("2025-08", R.READY)])
        self.assertTrue(all(i.amount > 0 for i in items))
        self.assertEqual(self.con.execute("SELECT count(*) FROM interest_recognitions").fetchone()[0], 0)

    def test_snapshot_schedule_reuse_matches_uncached_evaluation_with_prior_recognition(self):
        from unittest.mock import patch

        from morv.core import eir

        self.recognise('2025-07', '2025-07-31')
        cache, simulated = {}, {}
        for period in ('2025-07', '2025-08', '2025-09', '2025-10'):
            end = R.month_end(period)
            expected = interest_recognition.evaluate(self.con, self.contract.id, period, end, simulated)
            with patch.object(eir, 'calculate', wraps=eir.calculate) as calculate:
                actual = interest_recognition.evaluate(self.con, self.contract.id, period, end, simulated,
                                                       _schedule_cache=cache)
                self.assertEqual(calculate.call_count, 1 if period == '2025-07' else 0)
            self.assertEqual(actual, expected)
            if actual[0] == 'ready':
                simulated[period] = actual[1]

    def test_a_late_installment_does_not_block_contractual_interest(self):
        items = R.review(self.con, "2025-08-31")          # the 13 August installment is unpaid at month end
        self.assertEqual([(i.period, i.status) for i in items], [("2025-07", R.READY), ("2025-08", R.READY)])

    def test_read_only_schedule_cache_is_bounded_and_evicts_old_entries(self):
        cache = {('old', i): None for i in range(256)}
        result = interest_recognition.evaluate(self.con, self.contract.id, '2025-07',
                                               R.month_end('2025-07'), _schedule_cache=cache)
        self.assertEqual(result[0], 'ready')
        self.assertEqual(len(cache), 256)
        self.assertNotIn(('old', 0), cache)

    def add_return(self):
        sale_id = self.con.execute("SELECT id FROM sales").fetchone()[0]
        seed_legacy_return(self.con, sale_id, "IR-RET-001", "irev-return-test", "2025-07-20",
                           "synthetic")

    def test_a_returned_sale_is_beyond_the_engine_with_its_reason_and_amount(self):
        self.add_return()
        items = R.review(self.con, "2025-07-31")
        self.assertEqual([(i.period, i.status) for i in items], [("2025-07", R.BLOCKED)])
        self.assertIn("مرتجع", items[0].reason)
        self.assertGreater(items[0].amount, 0)

    def test_recognised_months_leave_the_review_and_misdated_ones_are_reported(self):
        self.recognise("2025-07", "2025-08-01")           # July interest dated in August
        self.assertEqual(R.review(self.con, "2025-07-31")[0].status, R.MISDATED)
        self.assertEqual([i.status for i in R.review(self.con, "2025-08-01") if i.period == "2025-07"], [])

    def test_month_end_dating_is_never_misdated(self):
        self.recognise("2025-07", "2025-07-31")
        self.assertEqual(R.review(self.con, "2025-07-31"), [])

    def test_the_review_never_writes(self):
        before = self.con.execute("SELECT (SELECT count(*) FROM journal_entries), (SELECT count(*) FROM audit_log)").fetchone()
        R.review(self.con, "2026-06-30")
        self.assertEqual(self.con.execute(
            "SELECT (SELECT count(*) FROM journal_entries), (SELECT count(*) FROM audit_log)").fetchone(), before)

    def test_lock_blockers_name_the_contract_month_amount_and_reason(self):
        self.add_return()
        text = "\n".join(period_lock.blockers(self.con, "2025-08-31"))
        self.assertIn(self.contract.number, text)
        self.assertIn("2025-07", text)
        self.assertIn("153.74", text)
        self.assertIn("خارج نطاق الاعتراف الآلي", text)
        self.assertIn("مرتجع", text)

    def test_lock_blockers_name_unrecognised_ready_interest(self):
        text = "\n".join(period_lock.blockers(self.con, "2025-08-31"))
        self.assertIn("لم يُعترف بها", text)
        self.assertIn(self.contract.number, text)
        self.assertIn("2025-08", text)

    def test_blockers_clear_once_everything_is_recognised_at_month_end(self):
        self.pay("2025-08-13", "irev-pay-0002")
        self.recognise("2025-07", "2025-07-31")
        self.recognise("2025-08", "2025-08-31")
        text = "\n".join(period_lock.blockers(self.con, "2025-08-31"))
        self.assertNotIn("تقسيط", text)
        self.assertNotIn("الاعتراف الآلي", text)

    def test_months_after_the_lock_date_are_not_reviewed(self):
        self.assertEqual(R.review(self.con, "2025-06-30"), [])


    def test_post_ready_posts_at_month_end_even_when_installments_are_late(self):
        result = R.post_ready(self.con, self.admin, R.review(self.con, "2025-08-31"))
        self.assertEqual((result.posted, result.failed), (2, ()))
        dates = [r[0] for r in self.con.execute(
            "SELECT e.entry_date FROM interest_recognitions r JOIN journal_entries e ON e.id=r.journal_entry_id "
            "ORDER BY e.entry_date")]
        self.assertEqual(dates, ["2025-07-31", "2025-08-31"])
        self.assertEqual(R.review(self.con, "2025-08-31"), [])

    def test_post_ready_chains_months_in_order_and_is_not_misdated(self):
        self.pay("2025-08-13", "irev-pay-0002")
        result = R.post_ready(self.con, self.admin, R.review(self.con, "2025-08-31"))
        self.assertEqual(result.posted, 2)
        self.assertEqual(R.review(self.con, "2025-08-31"), [])

    def test_post_ready_reports_a_refusal_without_raising(self):
        items = R.review(self.con, "2025-07-31")
        self.add_return()  # A return really blocks recognition; an existing recognition is idempotent.
        result = R.post_ready(self.con, self.admin, items)
        self.assertEqual(result.posted, 0)
        self.assertEqual(len(result.failed), 1)

    def test_stale_review_replay_creates_no_second_recognition_or_journal(self):
        items = R.review(self.con, '2025-07-31')
        first = self.recognise('2025-07', '2025-07-31')
        before = self.con.execute('SELECT count(*) FROM journal_entries').fetchone()[0]
        result = R.post_ready(self.con, self.admin, items)
        self.assertEqual(result.failed, ())
        self.assertEqual(self.con.execute('SELECT count(*) FROM journal_entries').fetchone()[0], before)
        self.assertEqual(self.con.execute('SELECT id FROM interest_recognitions').fetchall(), [(first.id,)])

    def test_contract_dated_on_a_month_end_is_zero_for_that_month_not_blocked(self):
        service = self.con.execute("SELECT id FROM items WHERE code='IR-SVC'").fetchone()[0]
        customer = self.con.execute("SELECT id FROM customers").fetchone()[0]
        sale = sales.post_sale(self.con, self.admin, request_key="irev-sale-0002", customer_id=customer,
                               lines=[SaleLineIn(service, 1, 600000)], payments=[Payment("installment", 600000)],
                               sale_date="2025-07-31")
        late = installments.post_contract(
            self.con, self.admin, request_key="irev-contract-0002", sale_id=sale.id, down=0, rate_bp=1500,
            months=3, first_due="2025-08-31", national_id="29001011201235", contract_date="2025-07-31")
        self.assertIsNone(interest_recognition.recognise_month(
            self.con, self.admin, contract_id=late.id, period="2025-07", entry_date="2025-07-31"))
        items = [i for i in R.review(self.con, "2025-09-30") if i.contract_id == late.id]
        self.assertEqual([(i.period, i.status) for i in items], [("2025-08", R.READY), ("2025-09", R.READY)])
        self.assertEqual(R.post_ready(self.con, self.admin, items).failed, ())

    def test_month_before_the_contract_month_is_still_refused(self):
        with self.assertRaisesRegex(interest_recognition.RecognitionError, "خارج مدة الفوائد"):
            self.recognise("2025-06", "2025-06-30")
        self.assertEqual(self.con.execute("SELECT count(*) FROM interest_recognitions").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
