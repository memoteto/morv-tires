"""Bank reconciliation tests: frozen program balance, difference rules, cancel, immutability, no entries."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.infra import bank_reconciliation as br
from morv.infra import bank_report
from morv.infra import cash_closing, ledger, period_lock, safe_count, users
from morv.infra.bank_reconciliation import ReconciliationError
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction


class BankReconciliationTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "br.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.clerk = users.create_user(self.con, self.admin, "clerk", "موظف", "Clerk12345", "cashier")
        self.n = 0
        self.post("2026-10-05", "1210", 500000)
        self.post("2026-10-20", "1210", 200000)
        self.post("2026-10-10", "1230", 90000)

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def post(self, day, account, amount):
        self.n += 1
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, day, "test", self.n, "قيد وهمي",
                              [(account, amount, 0), ("3250", 0, amount)])

    def key(self):
        self.n += 1
        return f"rec-key-{self.n:04d}"

    def rec(self, statement, day="2026-10-31", account="1210", expected=None, **kw):
        expected = br.program_balance(self.con, account, day) if expected is None else expected
        return br.reconcile(self.con, self.admin, request_key=kw.pop("key", self.key()), account=account,
                            statement_date=day, statement_balance=statement, expected_program=expected, **kw)

    def test_history_report_lists_saved_values_and_marks_cancelled_records(self):
        self.assertEqual([code for code, _ in bank_report.choices(self.con)], ["all", "1210", "1220", "1230"])
        first = self.rec(695000, memo="رسوم لم تُسجَّل")
        br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=first.id, memo="خطأ إدخال")
        self.rec(700000, day="2026-10-31")
        rows = bank_report.rows(self.con, "1210", "2026-10-01", "2026-10-31")
        self.assertEqual([r[2] for r in rows], ["مطابقة", "إلغاء", "مطابقة (ملغاة)"])
        by_kind = {r[2]: r for r in rows}
        self.assertEqual(by_kind["مطابقة (ملغاة)"][5:8], (695000, 700000, -5000))
        self.assertEqual(by_kind["إلغاء"][8], first.number)
        self.assertEqual(bank_report.rows(self.con, "1230", "2026-10-01", "2026-10-31"), [])
        self.assertEqual(len(bank_report.rows(self.con, "all", "2026-11-01", "2026-11-30")), 0)

    def test_program_balance_is_taken_up_to_the_date_only(self):
        self.assertEqual(br.program_balance(self.con, "1210", "2026-10-10"), 500000)
        self.assertEqual(br.program_balance(self.con, "1210", "2026-10-31"), 700000)
        self.assertEqual(br.program_balance(self.con, "1230", "2026-10-31"), 90000)

    def test_matching_record_needs_no_reason_and_posts_no_entry(self):
        before = self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0]
        doc = self.rec(700000, reference="كشف أكتوبر")
        self.assertEqual((doc.difference, doc.number[:8]), (0, "BR-2026-"))
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0], before)

    def test_difference_is_signed_and_needs_a_reason(self):
        with self.assertRaises(ReconciliationError):
            self.rec(695000)
        self.assertEqual(self.rec(695000, memo="رسوم بنكية لم تُسجَّل").difference, -5000)
        self.assertEqual(self.rec(710000, day="2026-10-25", account="1210", memo="إيداع في الطريق").difference,
                         710000 - 700000)

    def test_program_balance_is_frozen_and_drift_is_reported(self):
        self.rec(700000)
        self.assertFalse(br.drifted(self.con, "1210"))
        self.post("2026-10-15", "1210", 1000)
        self.assertTrue(br.drifted(self.con, "1210"))
        self.assertEqual(br.latest(self.con, "1210")[4], 700000)

    def test_changed_balance_since_the_dialog_was_opened_is_refused(self):
        seen = br.program_balance(self.con, "1210", "2026-10-31")
        self.post("2026-10-15", "1210", 1000)
        with self.assertRaises(ReconciliationError):
            self.rec(700000, expected=seen)
        self.assertEqual(br.history(self.con, "1210"), [])

    def test_validation_permission_and_one_live_record_per_date(self):
        for bad in ({"account": "1110"}, {"account": "1130"}, {"day": "2999-01-01"}):
            with self.assertRaises(ReconciliationError):
                self.rec(0, **{"memo": "x", **bad})
        with self.assertRaises(ReconciliationError):
            br.reconcile(self.con, self.clerk, request_key=self.key(), account="1210",
                         statement_date="2026-10-31", statement_balance=700000, expected_program=700000)
        self.rec(700000)
        with self.assertRaises(ReconciliationError):
            self.rec(700000)

    def test_replay_and_changed_payload(self):
        first = self.rec(700000, key="same-key-0001")
        self.assertTrue(self.rec(700000, key="same-key-0001").replayed)
        with self.assertRaises(ReconciliationError):
            self.rec(690000, key="same-key-0001", memo="x")
        self.assertEqual(len(br.history(self.con, "1210")), 1)
        self.assertEqual(first.id, br.latest(self.con, "1210")[0])

    def test_cancel_only_the_newest_live_record_and_then_reconcile_again(self):
        old = self.rec(700000, day="2026-10-25")
        new = self.rec(700000, day="2026-10-31")
        with self.assertRaises(ReconciliationError):
            br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=old.id, memo="خطأ")
        with self.assertRaises(ReconciliationError):
            br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=new.id, memo="")
        br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=new.id, memo="خطأ إدخال")
        self.assertEqual(br.latest(self.con, "1210")[0], old.id)
        self.assertEqual(self.rec(700000, day="2026-10-31").difference, 0)

    def test_gaps_name_each_account_with_a_reason_and_clear_when_reconciled(self):
        gaps = br.gaps(self.con, "2026-10-31")
        self.assertEqual(len(gaps), 2)
        self.assertTrue(all("لم تُطابَق قط" in g for g in gaps))
        self.assertEqual(br.gaps(self.con, "2026-10-01"), [])
        self.rec(700000, day="2026-10-20")
        self.rec(90000, day="2026-10-10", account="1230")
        self.assertEqual(br.gaps(self.con, "2026-10-31"), [])
        self.post("2026-10-28", "1210", 1000)
        self.assertIn("تسبق آخر حركة", br.gaps(self.con, "2026-10-31")[0])
        self.post("2026-10-05", "1230", 1000)
        self.assertIn("تغيّر رصيد البرنامج", br.gaps(self.con, "2026-10-31")[1])

    def test_gaps_use_only_live_reconciliations_covering_the_requested_period(self):
        self.rec(90000, day="2026-10-10", account="1230")
        later = self.rec(700000, day="2026-11-30")
        cutoff = "2026-10-31"
        before = tuple(self.con.iterdump())
        self.assertEqual(br.latest(self.con, "1210")[0], later.id)
        self.assertIsNone(br.latest(self.con, "1210", through=cutoff))
        self.assertIn("لم تُطابَق قط", br.gaps(self.con, cutoff)[0])
        self.assertEqual(len(br.gaps(self.con, cutoff)), 1)
        self.assertEqual(tuple(self.con.iterdump()), before)
        earlier = self.rec(700000, day="2026-10-31")
        self.assertEqual(br.latest(self.con, "1210", through=cutoff)[0], earlier.id)
        self.assertEqual(br.gaps(self.con, cutoff), [])
        self.post("2026-11-15", "1210", 1000)
        self.assertTrue(br.drifted(self.con, "1210"))
        self.assertEqual(br.gaps(self.con, cutoff), [])
        self.post("2026-10-15", "1210", 1000)
        self.assertIn("تغيّر رصيد البرنامج", br.gaps(self.con, cutoff)[0])
        br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=later.id, memo="تصحيح")
        br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=earlier.id, memo="تصحيح")
        self.assertIsNone(br.latest(self.con, "1210", through=cutoff))
        self.assertIn("لم تُطابَق قط", br.gaps(self.con, cutoff)[0])

    def test_notification_review_respects_live_approval_without_relaxing_next_lock(self):
        from morv.infra import business_alerts

        def alerts(day="2026-11-20"):
            return {a.kind: a for a in business_alerts.active(self.con, self.admin, day)}

        self.assertEqual(alerts()["bank_review"].count, 2)
        self.assertEqual(alerts()["bank_review"].through, "2026-10-31")
        self.assertEqual(alerts()["bank_review"].tone, "warn")
        self.rec(90000, day="2026-10-10", account="1230")
        doc = self.rec(695000, memo="فرق موثق")
        self.assertEqual(alerts()["bank_review"].tone, "bad")
        self.assertEqual(alerts()["period_lock"].tone, "bad")
        self.assertEqual([c.account for c in br.review_checks(self.con, "2026-10-31")], ["1210"])
        day = "2026-10-31"
        approval = period_lock.BankApproval(doc.id, -5000, day, "فرق معتمد")
        lock = period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date=day,
                                       bank_approvals=(approval,))
        self.assertNotIn("bank_review", alerts())
        self.assertNotIn("period_lock", alerts())
        self.assertEqual(br.review_checks(self.con, "2026-11-30"), [])
        self.assertTrue(br.gaps(self.con, "2026-11-30"))
        self.assertNotIn("period_lock", alerts("2026-12-20"))
        # The absence of a reminder must not authorize a later lock.
        with self.assertRaises(period_lock.LockError):
            period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date="2026-11-30")
        self.post("2026-11-05", "1220", 1000)
        self.assertEqual(alerts("2026-12-20")["period_lock"].tone, "bad")
        self.assertEqual(alerts("2026-12-20")["bank_review"].count, 1)
        period_lock.unlock_period(self.con, self.admin, request_key=self.key(), lock_id=lock.id, memo="مراجعة")
        self.assertEqual(alerts()["bank_review"].tone, "bad")
        before = tuple(self.con.iterdump())
        with self.assertRaises(ReconciliationError):
            self.rec(700000)
        self.assertEqual(tuple(self.con.iterdump()), before)
        br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=doc.id, memo="تصحيح المطابقة")
        self.assertIn("bank_review", alerts())
        self.rec(700000)
        self.assertNotIn("bank_review", alerts())
        self.assertEqual(alerts()["period_lock"].tone, "warn")
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_unsettled_difference_is_reported_and_blocks_a_lock(self):
        self.rec(695000, day="2026-10-20", memo="رسوم")
        self.rec(90000, day="2026-10-10", account="1230")
        self.assertIn("فرق غير مسوّى", br.gaps(self.con, "2026-10-20")[0])
        self.assertEqual(period_lock.warnings(self.con, "2026-10-31"), [])
        self.assertEqual(period_lock.blockers(self.con, "2026-10-31"), br.gaps(self.con, "2026-10-31"))
        self._assert_bank_blocks_lock("فرق غير مسوّى")

    def _assert_bank_blocks_lock(self, message):
        cutoff = "2026-10-31"
        self.assertTrue(any(message in gap for gap in br.gaps(self.con, cutoff)))
        before = tuple(self.con.iterdump())
        with self.assertRaises(period_lock.LockError) as caught:
            period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date=cutoff)
        self.assertIn(message, str(caught.exception))
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)

    def test_lock_refuses_missing_bank_and_wallet_reconciliation(self):
        self.assertEqual(len(br.gaps(self.con, "2026-10-31")), 2)
        self._assert_bank_blocks_lock("لم تُطابَق قط")

    def test_lock_refuses_reconciliation_dated_after_cutoff(self):
        self.rec(90000, day="2026-10-10", account="1230")
        self.rec(700000, day="2026-11-30")
        self._assert_bank_blocks_lock("لم تُطابَق قط")

    def test_lock_refuses_reconciliation_older_than_latest_movement(self):
        self.rec(90000, day="2026-10-10", account="1230")
        self.rec(700000, day="2026-10-20")
        self.post("2026-10-28", "1210", 1000)
        self._assert_bank_blocks_lock("تسبق آخر حركة")

    def test_lock_refuses_reconciliation_with_changed_book_balance(self):
        self.rec(90000, day="2026-10-10", account="1230")
        self.rec(700000)
        self.post("2026-10-15", "1210", 1000)
        self._assert_bank_blocks_lock("تغيّر رصيد البرنامج")

    def test_lock_refuses_unapproved_reconciliation_difference(self):
        self.rec(90000, day="2026-10-10", account="1230")
        self.rec(695000, memo="فرق في الكشف")
        self._assert_bank_blocks_lock("فرق غير مسوّى")

    def test_lock_allows_no_activity_and_then_matched_accounts(self):
        period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date="2026-10-01")
        self.rec(90000, day="2026-10-10", account="1230")
        self.rec(700000)
        before = self.con.execute("SELECT * FROM journal_lines ORDER BY id").fetchall()
        self.assertEqual(br.gaps(self.con, "2026-10-31"), [])
        period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date="2026-10-31")
        self.assertEqual(self.con.execute("SELECT * FROM journal_lines ORDER BY id").fetchall(), before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_reconciliation_supporting_a_lock_cannot_be_cancelled(self):
        self.rec(90000, day="2026-10-10", account="1230")
        doc = self.rec(700000)
        lock = period_lock.lock_period(
            self.con, self.admin, request_key=self.key(), through_date="2026-10-31")
        before = tuple(self.con.iterdump())
        with self.assertRaises(ReconciliationError):
            br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=doc.id, memo="تصحيح")
        self.assertEqual(tuple(self.con.iterdump()), before)
        period_lock.unlock_period(self.con, self.admin, request_key=self.key(), lock_id=lock.id, memo="تصحيح")
        br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=doc.id, memo="تصحيح")
        self.assertIn("لم تُطابَق قط", br.gaps(self.con, "2026-10-31")[0])

    def test_manager_approval_is_specific_to_record_difference_and_period(self):
        self.rec(90000, day="2026-10-10", account="1230")
        doc = self.rec(695000, memo="تحويل بالطريق")
        day = "2026-10-31"
        approval = period_lock.BankApproval(doc.id, -5000, day, "تحويل بالطريق تم التحقق منه")
        key = self.key()
        before = tuple(self.con.iterdump())
        invalid = (period_lock.BankApproval(doc.id, -4000, day, approval.reason),
                   period_lock.BankApproval(doc.id, -5000, "2026-10-30", approval.reason),
                   period_lock.BankApproval(doc.id, -5000, day, " "))
        for item in invalid:
            with self.assertRaises(period_lock.LockError):
                period_lock.lock_period(self.con, self.admin, request_key=key, through_date=day,
                                        bank_approvals=(item,))
            self.assertEqual(tuple(self.con.iterdump()), before)
        lines = self.con.execute("SELECT * FROM journal_lines ORDER BY id").fetchall()
        lock = period_lock.lock_period(self.con, self.admin, request_key=key, through_date=day,
                                       memo="إقفال أكتوبر", bank_approvals=(approval,))
        note = self.con.execute("SELECT memo FROM period_locks WHERE id=?", (lock.id,)).fetchone()[0]
        for value in (doc.number, approval.reason, "إقفال أكتوبر"):
            self.assertIn(value, note)
        detail = self.con.execute("SELECT detail FROM audit_log WHERE action='period.lock' AND entity_id=?",
                                  (str(lock.id),)).fetchone()[0]
        self.assertIn(approval.reason, detail)
        self.assertIn(doc.number, detail)
        self.assertEqual(self.con.execute("SELECT * FROM journal_lines ORDER BY id").fetchall(), lines)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        after = tuple(self.con.iterdump())
        replay = period_lock.lock_period(self.con, self.admin, request_key=key, through_date=day,
                                         memo="إقفال أكتوبر", bank_approvals=(approval,))
        self.assertEqual((replay.id, replay.replayed), (lock.id, True))
        self.assertEqual(tuple(self.con.iterdump()), after)
        with self.assertRaises(period_lock.LockError):
            period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date="2026-11-01")
        self.assertEqual(tuple(self.con.iterdump()), after)

    def test_period_permission_does_not_grant_manager_exception(self):
        self.rec(90000, day="2026-10-10", account="1230")
        doc = self.rec(695000, memo="تحويل بالطريق")
        users.set_permission(self.con, self.admin, self.clerk.id, "period.lock", True)
        self.assertTrue(users.has_permission(self.con, self.clerk, "period.lock"))
        self.assertFalse(users.is_active_manager(self.con, self.clerk))
        before = tuple(self.con.iterdump())
        approval = period_lock.BankApproval(doc.id, -5000, "2026-10-31", "فرق موثق")
        with self.assertRaisesRegex(period_lock.LockError, "المدير النشط"):
            period_lock.lock_period(self.con, self.clerk, request_key=self.key(), through_date="2026-10-31",
                                    bank_approvals=(approval,))
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_approved_difference_does_not_override_other_missing_or_drifted_records(self):
        doc = self.rec(695000, memo="تحويل بالطريق")
        approval = period_lock.BankApproval(doc.id, -5000, "2026-10-31", "فرق موثق")
        key = self.key()
        before = tuple(self.con.iterdump())
        with self.assertRaisesRegex(period_lock.LockError, "لم تُطابَق قط"):
            period_lock.lock_period(self.con, self.admin, request_key=key, through_date="2026-10-31",
                                    bank_approvals=(approval,))
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.rec(90000, day="2026-10-10", account="1230")
        self.post("2026-10-15", "1210", 1000)
        before = tuple(self.con.iterdump())
        with self.assertRaisesRegex(period_lock.LockError, "لم يعد صالحًا"):
            period_lock.lock_period(self.con, self.admin, request_key=key, through_date="2026-10-31",
                                    bank_approvals=(approval,))
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_only_reconciliation_used_by_a_live_lock_is_protected(self):
        self.rec(90000, day="2026-10-10", account="1230")
        original = self.rec(700000)
        period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date="2026-10-31")
        later = self.rec(700000, day="2026-11-01")
        br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=later.id, memo="تصحيح")
        before = tuple(self.con.iterdump())
        with self.assertRaises(ReconciliationError):
            br.cancel(self.con, self.admin, request_key=self.key(), reconciliation_id=original.id, memo="تصحيح")
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_statement_shortfall_can_be_booked_as_a_bank_fee_and_reconciled_in_one_call(self):
        doc = br.reconcile_fee(self.con, self.admin, request_key="fee-key-0001", account="1210",
                               statement_date="2026-10-31", statement_balance=695000, expected_program=700000,
                               reference="كشف أكتوبر")
        self.assertEqual(doc.difference, 0)
        self.assertEqual(ledger.account_balance(self.con, "5260"), 5000)
        self.assertEqual(br.program_balance(self.con, "1210", "2026-10-31"), 695000)
        again = br.reconcile_fee(self.con, self.admin, request_key="fee-key-0001", account="1210",
                                 statement_date="2026-10-31", statement_balance=695000, expected_program=700000,
                                 reference="كشف أكتوبر")
        self.assertTrue(again.replayed)
        self.assertEqual(ledger.account_balance(self.con, "5260"), 5000)
        self.assertFalse(br.drifted(self.con, "1210"))

    def fee(self, key, balance, reference=None, day="2026-10-31", expected=None, con=None, by=None):
        con = con or self.con
        if expected is None:
            expected = br.program_balance(con, "1210", day)
        return br.reconcile_fee(con, by or self.admin, request_key=key, account="1210", statement_date=day,
                                statement_balance=balance, expected_program=expected, reference=reference)

    def snapshot(self):
        return (ledger.account_balance(self.con, "5260"), br.program_balance(self.con, "1210", "2026-10-31"),
                self.con.execute("SELECT count(*) FROM treasury_movements").fetchone()[0],
                self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0],
                self.con.execute("SELECT count(*) FROM bank_reconciliations").fetchone()[0],
                self.con.execute("SELECT count(*) FROM audit_log").fetchone()[0])

    def legacy_fee(self, key, balance, reference=None, day="2026-10-31"):
        """Rebuilds the end state of the pre-fix code: a committed fee, then a plain reconcile record."""
        from morv.infra import treasury
        shortfall = br.program_balance(self.con, "1210", day) - balance
        with transaction(self.con):
            treasury.post_movement_in_transaction(
                self.con, self.admin, request_key=f"{key}-fee", kind="expense", amount=shortfall,
                memo="رسوم بنكية حسب كشف الحساب", money_account="1210", other_account="5260", movement_date=day,
                reference=reference, confirmed=True)
        legacy = br._digest("reconcile", "1210", day, balance, balance, reference, None)
        with transaction(self.con):
            return br._record(self.con, self.admin, key, legacy, "1210", day, balance, balance, reference, None)

    def test_duplicate_date_fee_rolls_back_the_expense_completely(self):
        self.fee("fee-key-0001", 695000)
        before = self.snapshot()
        with self.assertRaises(ReconciliationError):
            self.fee("fee-key-0002", 694000)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.con.in_transaction)

    def test_fee_key_replay_with_a_changed_payload_is_refused_without_writes(self):
        self.fee("fee-key-0001", 695000, "كشف أكتوبر")
        before = self.snapshot()
        for balance, reference, day in ((694000, "كشف أكتوبر", "2026-10-31"), (695000, "غيره", "2026-10-31"),
                                        (695000, "كشف أكتوبر", "2026-10-30")):
            with self.assertRaises(ReconciliationError):
                self.fee("fee-key-0001", balance, reference, day, expected=700000)
        self.assertEqual(self.snapshot(), before)

    def test_fee_failure_after_the_expense_leaves_nothing_behind(self):
        before = self.snapshot()
        original = br._record
        def boom(*args, **kwargs):
            raise ReconciliationError("عطل مقصود")
        br._record = boom
        try:
            with self.assertRaises(ReconciliationError):
                self.fee("fee-key-0001", 695000)
        finally:
            br._record = original
        self.assertEqual(self.snapshot(), before)

    def test_fee_refuses_a_program_balance_that_changed_after_the_preview(self):
        seen = br.program_balance(self.con, "1210", "2026-10-31")
        self.post("2026-10-25", "1210", 2000)
        before = self.snapshot()
        with self.assertRaises(ReconciliationError) as caught:
            self.fee("fee-key-0001", 695000, expected=seen)
        self.assertIn("تغيّر رصيد البرنامج", str(caught.exception))
        self.assertEqual(self.snapshot(), before)

    def test_fee_amount_is_exactly_what_the_user_saw(self):
        self.fee("fee-key-0001", 695000, expected=700000)
        self.assertEqual(ledger.account_balance(self.con, "5260"), 5000)

    def test_one_request_key_cannot_be_reused_for_the_other_operation(self):
        self.fee("fee-key-0001", 695000)
        before = self.snapshot()
        with self.assertRaises(ReconciliationError):
            self.rec_with("fee-key-0001", 695000, 695000)
        self.assertEqual(self.snapshot(), before)
        self.rec_with("plain-key-01", 700000, 700000, day="2026-10-30")
        before = self.snapshot()
        with self.assertRaises(ReconciliationError):
            self.fee("plain-key-01", 695000, day="2026-10-30", expected=700000)
        self.assertEqual(self.snapshot(), before)

    def rec_with(self, key, statement, expected, day="2026-10-31"):
        return br.reconcile(self.con, self.admin, request_key=key, account="1210", statement_date=day,
                            statement_balance=statement, expected_program=expected)

    def test_records_created_before_the_fix_still_replay_and_conflict_correctly(self):
        self.legacy_fee("old-fee-key1", 695000, "كشف أكتوبر")
        before = self.snapshot()
        again = self.fee("old-fee-key1", 695000, "كشف أكتوبر", expected=700000)
        self.assertTrue(again.replayed)
        for changed in (695000, 700001, 699999):
            with self.assertRaises(ReconciliationError):
                self.fee("old-fee-key1", 695000, "كشف أكتوبر", expected=changed)
        with self.assertRaises(ReconciliationError):
            self.fee("old-fee-key1", 694000, "كشف أكتوبر", expected=700000)
        with self.assertRaises(ReconciliationError):
            self.fee("old-fee-key1", 695000, "غيره", expected=700000)
        with self.assertRaises(ReconciliationError):
            br.reconcile(self.con, self.admin, request_key="old-fee-key1", account="1210",
                         statement_date="2026-10-31", statement_balance=695000, expected_program=695000,
                         reference="كشف أكتوبر")
        self.assertEqual(self.snapshot(), before)

    def test_unrelated_fee_suffix_does_not_identify_a_legacy_fee_record(self):
        from morv.infra import treasury
        self.rec_with("plain-key-01", 700000, 700000)
        with transaction(self.con):
            treasury.post_movement_in_transaction(
                self.con, self.admin, request_key="plain-key-01-fee", kind="expense",
                amount=1000, memo="رسوم بنكية حسب كشف الحساب", money_account="1230",
                other_account="5260", movement_date="2026-10-31", confirmed=True)
        before = tuple(self.con.iterdump())
        with self.assertRaises(ReconciliationError):
            self.fee("plain-key-01", 700000, expected=701000)
        self.assertTrue(self.rec_with("plain-key-01", 700000, 700000).replayed)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_a_plain_record_is_not_taken_for_a_fee_record(self):
        self.rec_with("plain-key-01", 700000, 700000)
        with self.assertRaises(ReconciliationError):
            self.fee("plain-key-01", 700000, expected=700000)

    def run_threads(self, jobs):
        import threading
        barrier, out = threading.Barrier(len(jobs)), [None] * len(jobs)

        def work(i, key, balance):
            con = open_main_db(self.dir / "br.db")
            try:
                by = users.login(con, "admin", "Admin12345")
                barrier.wait()
                try:
                    out[i] = self.fee(key, balance, con=con, by=by, expected=700000)
                except ReconciliationError as e:
                    out[i] = e
            finally:
                con.close()
        threads = [threading.Thread(target=work, args=(i, *job)) for i, job in enumerate(jobs)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        return out

    def test_concurrent_same_key_posts_one_fee_and_replays_the_other(self):
        out = self.run_threads([("fee-key-0001", 695000)] * 2)
        self.assertFalse(any(isinstance(r, Exception) for r in out), out)
        self.assertEqual(sorted(r.replayed for r in out), [False, True])
        self.assertEqual(ledger.account_balance(self.con, "5260"), 5000)
        self.assertEqual(self.con.execute("SELECT count(*) FROM bank_reconciliations").fetchone()[0], 1)

    def test_concurrent_different_keys_same_account_and_day_post_one_fee_only(self):
        out = self.run_threads([("fee-key-0001", 695000), ("fee-key-0002", 695000)])
        errors = [r for r in out if isinstance(r, Exception)]
        self.assertEqual(len(errors), 1, out)
        self.assertEqual(ledger.account_balance(self.con, "5260"), 5000)
        self.assertEqual(self.con.execute("SELECT count(*) FROM bank_reconciliations").fetchone()[0], 1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM treasury_movements").fetchone()[0], 1)

    def test_orphan_scan_is_exact_and_read_only(self):
        from morv.infra import treasury
        from tools.orphan_bank_fees import orphans
        self.fee("fee-key-0001", 695000)
        self.legacy_fee("old-fee-key1", 694000, day="2026-10-30")
        def lone(key, day, account="1210", other="5260"):
            with transaction(self.con):
                return treasury.post_movement_in_transaction(
                    self.con, self.admin, request_key=key, kind="expense", amount=1000, memo="رسوم",
                    money_account=account, other_account=other, movement_date=day, confirmed=True)
        lone("lost-key-1-fee", "2026-10-29")
        reversed_ = lone("rev-key-001-fee", "2026-10-27")
        treasury.reverse_movement(self.con, self.admin, request_key="rev-key-0001", movement_id=reversed_.id,
                                  memo="عكس")
        path = self.dir / "br.db"
        before = self.con.execute("PRAGMA data_version").fetchone()[0]
        found = [row[4] for row in orphans(str(path))]
        self.assertIn("lost-key-1-fee", found)
        self.assertNotIn("fee-key-0001-fee", found)
        self.assertNotIn("old-fee-key1-fee", found)
        self.assertNotIn("rev-key-001-fee", found)
        self.assertEqual(self.con.execute("PRAGMA data_version").fetchone()[0], before)

    def test_fee_booking_refuses_a_statement_that_is_not_lower(self):
        with self.assertRaises(ReconciliationError):
            br.reconcile_fee(self.con, self.admin, request_key="fee-key-0002", account="1210",
                             statement_date="2026-10-31", statement_balance=700000, expected_program=700000)
        with self.assertRaises(ReconciliationError):
            br.reconcile_fee(self.con, self.clerk, request_key="fee-key-0003", account="1210",
                             statement_date="2026-10-31", statement_balance=690000, expected_program=700000)
        self.assertEqual(ledger.account_balance(self.con, "5260"), 0)

    def test_safe_gap_warns_until_a_count_covers_the_last_movement(self):
        self.assertIsNone(safe_count.gap(self.con, "2026-10-31"))
        self.post("2026-10-10", "1130", 50000)
        self.assertIn("لم تُجرد قط", safe_count.gap(self.con, "2026-10-31"))
        self.assertIn("الخزنة", period_lock.warnings(self.con, "2026-10-31")[0])
        _, book = cash_closing.book_snapshot(self.con, "1130")
        safe_count.count_safe(self.con, self.admin, request_key=self.key(), count_date="2026-10-15", counted=book,
                              expected_book=book)
        self.assertIsNone(safe_count.gap(self.con, "2026-10-31"))
        self.post("2026-10-20", "1130", 1000)
        self.assertIn("يسبق آخر حركة", safe_count.gap(self.con, "2026-10-31"))
        self.assertIsNone(safe_count.gap(self.con, "2026-10-12"))

    def test_records_are_immutable(self):
        doc = self.rec(700000)
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE bank_reconciliations SET statement_balance=1 WHERE id=?", (doc.id,))
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("DELETE FROM bank_reconciliations WHERE id=?", (doc.id,))


if __name__ == "__main__":
    unittest.main()
