"""Profit shares and distribution: locked-period rule, reserve, loss carry-forward, reversal, immutability."""
import re
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from morv.core.text import ltr
from morv.infra import cash_closing, income_statement, ledger, opening_balances, period_lock, profit, treasury, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.opening_balances import OpeningLine
from morv.infra.profit import ProfitError

D = [(date.today() - timedelta(days=n)).isoformat() for n in range(0, 9)]


def raw_dates(text: str) -> list[str]:
    """ISO dates in the text that do not sit inside a left-to-right isolate."""
    return re.findall(r"\d{4}-\d{2}-\d{2}", re.sub(r"\u2066\d{4}-\d{2}-\d{2}\u2069", "", text))


class ProfitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = open_main_db(Path(self.tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        self.a = treasury.add_partner(self.con, self.admin, "أحمد").id
        self.b = treasury.add_partner(self.con, self.admin, "بهاء").id
        self.n = 0
        self.post(D[8], "1110", "4110", 100_000)      # revenue
        self.post(D[8], "5110", "1410", 40_000)       # cost of sales
        self.post(D[8], "5210", "1110", 10_000)       # rent  -> net result 50,000
        self.close_and_lock(D[8], D[6])

    def key(self):
        self.n += 1
        return f"profit-key-{self.n:04d}"

    def post(self, day, debit, credit, amount):
        self.n += 1
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, day, "test", 900 + self.n, "قيد وهمي",
                              [(debit, amount, 0), (credit, 0, amount)])

    def close_and_lock(self, close_day, through):
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=self.key(), closing_date=close_day, counted=book,
                               expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date=through)

    def shares(self, a=6000, b=4000, day=D[8], by=None):
        return profit.set_shares(self.con, by or self.admin, request_key=self.key(), effective_from=day,
                                 shares=[(self.a, a), (self.b, b)], memo="محضر اعتماد وهمي")

    def dist(self, amount, through=D[6], by=None, key=None, memo="توزيع"):
        return profit.distribute(self.con, by or self.admin, request_key=key or self.key(), through_date=through,
                                 amount=amount, memo=memo)

    def test_needs_a_locked_period_and_approved_shares(self):
        with self.assertRaises(ProfitError):
            profit.preview(self.con, D[5])                 # beyond the lock
        with self.assertRaises(ProfitError) as ctx:
            profit.preview(self.con, D[6])
        self.assertIn("حصص", str(ctx.exception))
        self.shares()
        self.assertEqual(profit.preview(self.con, D[6]).max_amount, 50_000)

    def test_distribution_rechecks_integrity_even_under_an_old_lock(self):
        from unittest import mock
        self.shares()
        with mock.patch.object(period_lock, "blockers", return_value=["فوائد تقسيط مستحقة لم يُعترف بها"]):
            with self.assertRaises(ProfitError) as ctx:
                profit.preview(self.con, D[6])
            self.assertIn("سلامة الفترة", str(ctx.exception))
            with self.assertRaises(ProfitError):
                self.dist(1_000)
        self.assertEqual(self.con.execute("SELECT count(*) FROM profit_distributions").fetchone()[0], 0)

    def test_unlocked_ledger_cannot_be_distributed(self):
        period_lock.unlock_period(self.con, self.admin, request_key=self.key(),
                                  lock_id=period_lock.latest_lock(self.con)[0], memo="x")
        self.shares()
        with self.assertRaises(ProfitError):
            self.dist(1_000)

    def test_reserve_and_exact_split_touch_equity_only(self):
        self.shares()
        profit.set_reserve_bp(self.con, self.admin, 1000)         # 10% of the period result
        p = profit.preview(self.con, D[6])
        self.assertEqual((p.reserve_amount, p.max_amount), (5_000, 45_000))
        cash_before = [ledger.account_balance(self.con, c) for c in ("1110", "1210", "1220", "1230", "1130")]
        done = self.dist(45_001 - 1)
        self.assertEqual(treasury.partner_balance(self.con, self.a), 27_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 18_000)
        self.assertEqual(ledger.account_balance(self.con, "3250"), -5_000)
        self.assertEqual(ledger.account_balance(self.con, "3200"), 50_000)
        self.assertEqual([ledger.account_balance(self.con, c) for c in ("1110", "1210", "1220", "1230", "1130")],
                         cash_before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(done.amount, 45_000)

    def test_amount_limits_and_permission(self):
        self.shares()
        for bad in (0, -5, 50_001):
            with self.assertRaises(ProfitError):
                self.dist(bad)
        with self.assertRaises(ProfitError):
            self.dist(100, by=self.cashier)
        with self.assertRaises(ProfitError):
            self.dist(100, memo="")
        self.assertEqual(self.dist(30_000).amount, 30_000)

    def test_partial_distribution_then_the_rest_in_a_later_period(self):
        self.shares()
        self.dist(30_000)                                           # 20,000 of the profit stays undistributed
        self.post(D[5], "1110", "4110", 8_000)                      # next period earns 8,000
        self.close_and_lock(D[5], D[4])
        p = profit.preview(self.con, D[4])
        self.assertEqual((p.from_date, p.period_net, p.max_amount), (D[5], 8_000, 28_000))
        self.dist(28_000, through=D[4])
        self.assertEqual(profit.latest_distribution(self.con)[2], D[4])

    def test_losses_of_earlier_periods_are_absorbed_before_distributing(self):
        self.shares()
        self.dist(50_000)
        self.post(D[5], "5210", "1110", 20_000)                     # a losing period
        self.close_and_lock(D[5], D[4])
        self.assertEqual(profit.preview(self.con, D[4]).max_amount, 0)
        self.post(D[3], "1110", "4110", 26_000)                     # then a profitable one
        self.close_and_lock(D[3], D[2])
        p = profit.preview(self.con, D[2])
        # No distribution was made for the losing period, so the open period spans both: -20,000 + 26,000
        self.assertEqual((p.from_date, p.period_net, p.cumulative_net, p.max_amount), (D[5], 6_000, 56_000, 6_000))

    def test_a_loss_booked_after_the_chosen_end_date_caps_a_new_distribution(self):
        self.shares()
        self.post(D[5], "5210", "1110", 20_000)                     # a loss in a later closed period
        self.close_and_lock(D[5], D[4])
        with self.assertRaises(profit.ProfitError) as ctx:
            profit.preview(self.con, D[6])                          # would pay 50,000 while only 30,000 is left
        self.assertIn("الربح المتاح فعليًا", str(ctx.exception))
        self.assertEqual(profit.preview(self.con, D[4]).max_amount, 30_000)
        self.dist(30_000, through=D[4])                             # nothing posted earlier is touched

    def test_replay_and_changed_payload(self):
        self.shares()
        first = self.dist(10_000, key="fixed-key-0001")
        again = self.dist(10_000, key="fixed-key-0001")
        self.assertTrue(again.replayed)
        self.assertEqual(again.id, first.id)
        self.assertEqual(treasury.partner_balance(self.con, self.a), 6_000)
        with self.assertRaises(ProfitError):
            self.dist(20_000, key="fixed-key-0001")

    def test_reverse_only_the_newest_and_reopen_the_amount(self):
        self.shares()
        first = self.dist(20_000)
        self.post(D[5], "1110", "4110", 1_000)
        self.close_and_lock(D[5], D[4])
        second = self.dist(1_000, through=D[4])
        with self.assertRaises(ProfitError):
            profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=first.id, memo="x")
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=second.id, memo="خطأ")
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=first.id, memo="خطأ")
        self.assertEqual(treasury.partner_balance(self.con, self.a), 0)
        self.assertEqual(ledger.account_balance(self.con, "3200"), 0)
        self.assertEqual(profit.preview(self.con, D[6]).max_amount, 50_000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_stopped_partner_blocks_distribution_until_new_shares(self):
        self.shares()
        treasury.set_partner_active(self.con, self.admin, self.b, False)
        with self.assertRaises(ProfitError):
            self.dist(1_000)

    def test_share_set_rules(self):
        with self.assertRaises(ProfitError):
            self.shares(a=6000, b=3000)                              # not 100%
        with self.assertRaises(ProfitError):
            self.shares(by=self.cashier)
        self.shares()
        with self.assertRaises(ProfitError):
            self.shares(day=D[8])                                    # not after the newest set
        self.dist(1_000)
        with self.assertRaises(ProfitError):
            self.shares(day=D[6])                                    # reaches into a distributed period
        self.shares(a=5000, b=5000, day=D[5])                        # a later one is fine
        self.assertEqual(profit.shares_effective(self.con, D[7])[2][0][2], 6000)
        self.assertEqual(profit.shares_effective(self.con, D[5])[2][0][2], 5000)

    def test_sole_owner_is_a_single_partner_with_all_the_profit(self):
        solo = tempfile.TemporaryDirectory()
        self.addCleanup(solo.cleanup)
        con = open_main_db(Path(solo.name) / "morv_tires.db")
        self.addCleanup(con.close)
        admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
        owner = treasury.add_partner(con, admin, "المالك").id
        with transaction(con):
            ledger.post_entry(con, admin, D[8], "test", 1, "بيع", [("1110", 7_001, 0), ("4110", 0, 7_001)])
        book = cash_closing.book_snapshot(con)[1]
        cash_closing.close_day(con, admin, request_key="solo-key-0001", closing_date=D[8], counted=book, expected_book=book)
        period_lock.lock_period(con, admin, request_key="solo-key-0002", through_date=D[6])
        profit.set_shares(con, admin, request_key="solo-key-0003", effective_from=D[8], shares=[(owner, 10_000)],
                          memo="مالك وحيد")
        profit.distribute(con, admin, request_key="solo-key-0004", through_date=D[6], amount=7_001, memo="توزيع")
        self.assertEqual(treasury.partner_balance(con, owner), 7_001)

    def test_documents_are_immutable(self):
        self.shares()
        self.dist(1_000)
        for table in ("profit_share_sets", "profit_share_lines", "profit_distributions",
                      "profit_distribution_lines"):
            for sql in (f"UPDATE {table} SET rowid = rowid", f"DELETE FROM {table}"):
                with self.assertRaises(sqlite3.IntegrityError):
                    with transaction(self.con):
                        self.con.execute(sql)

    def test_reserve_setting_validation(self):
        with self.assertRaises(ProfitError):
            profit.set_reserve_bp(self.con, self.admin, 10_001)
        with self.assertRaises(ProfitError):
            profit.set_reserve_bp(self.con, self.cashier, 100)
        self.assertEqual(profit.reserve_bp(self.con), 0)

    def unlock_latest(self):
        return period_lock.unlock_period(self.con, self.admin, request_key=self.key(),
                                         lock_id=period_lock.latest_lock(self.con)[0], memo="تصحيح")

    def lock(self, day):
        return period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date=day)

    def test_new_shares_inside_the_range_refuse_until_the_range_is_split(self):
        self.shares()                                                # 60/40 from D[8]
        self.shares(a=5000, b=5000, day=D[5])                        # 50/50 from D[5], inside D[8]..D[4]
        self.post(D[5], "1310", "4110", 8_000)
        self.lock(D[4])
        with self.assertRaises(ProfitError) as ctx:
            profit.preview(self.con, D[4])
        self.assertIn(ltr(D[5]), str(ctx.exception))                 # when the new shares start
        self.assertIn(ltr(D[6]), str(ctx.exception))                 # where to cut the range
        self.assertIn("وزّع أولًا حتى", str(ctx.exception))          # what to do first
        self.assertIn(f"ربح قابل للتوزيع قدره {ltr('500.00')} تحقّق قبل تغيّر الحصص", str(ctx.exception))      # the case
        self.assertEqual(raw_dates(str(ctx.exception)), [])
        with self.assertRaises(ProfitError):
            self.dist(1_000, through=D[4])
        self.assertEqual(self.con.execute("SELECT count(*) FROM profit_distributions").fetchone()[0], 0)
        self.dist(50_000, through=D[6])                              # the escape: everything before D[5], old shares
        p = profit.preview(self.con, D[4])
        self.assertEqual((p.from_date, p.max_amount, [bp for _, _, bp in p.shares]), (D[5], 8_000, [5000, 5000]))
        self.dist(8_000, through=D[4])                               # then the rest, new shares
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 4_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 20_000 + 4_000)

    def test_new_shares_from_the_first_day_of_the_range_are_not_inside_it(self):
        self.shares()
        self.dist(50_000)                                            # through D[6]; nothing is left over
        self.shares(a=5000, b=5000, day=D[5])                        # D[5] is the first day of the next range
        self.post(D[5], "1310", "4110", 8_000)
        self.lock(D[4])
        self.dist(8_000, through=D[4])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 4_000)

    def test_new_shares_on_the_last_day_of_the_range_are_inside_it(self):
        self.shares()
        self.dist(50_000)
        self.shares(a=5000, b=5000, day=D[4])
        self.post(D[5], "1310", "4110", 8_000)
        self.post(D[4], "1310", "4110", 2_000)
        self.lock(D[4])
        with self.assertRaises(ProfitError) as ctx:
            profit.preview(self.con, D[4])
        self.assertIn(ltr(D[4]), str(ctx.exception))
        self.assertIn(ltr(D[5]), str(ctx.exception))
        self.assertEqual(raw_dates(str(ctx.exception)), [])
        self.dist(8_000, through=D[5])                               # D[5] by the old shares
        self.dist(2_000, through=D[4])                               # the last day by the new ones
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 4_800 + 1_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 20_000 + 3_200 + 1_000)

    def test_new_shares_after_the_range_are_not_inside_it(self):
        self.shares()
        self.shares(a=5000, b=5000, day=D[3])
        self.post(D[5], "1310", "4110", 8_000)
        self.lock(D[4])
        p = profit.preview(self.con, D[4])
        self.assertEqual((p.max_amount, [bp for _, _, bp in p.shares]), (58_000, [6000, 4000]))
        self.dist(58_000, through=D[4])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 34_800)

    def test_the_same_shares_approved_again_are_not_a_change(self):
        self.shares()
        self.shares(day=D[5])                                        # same percentages, new approval document
        self.post(D[5], "1310", "4110", 8_000)
        self.lock(D[4])
        self.dist(58_000, through=D[4])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 34_800)

    def count_distributions(self):
        return self.con.execute("SELECT count(*) FROM profit_distributions").fetchone()[0]

    def bps(self, through):
        return [bp for _, _, bp in profit.preview(self.con, through).shares]

    def test_new_shares_take_the_whole_profit_when_nothing_was_left_before_them(self):
        self.shares()
        first = self.dist(50_000)                                    # through D[6]; D[5] has no result
        self.shares(a=5000, b=5000, day=D[4])
        self.post(D[4], "1310", "4110", 9_000)
        self.lock(D[3])
        p = profit.preview(self.con, D[3])
        self.assertEqual((p.from_date, p.shares_from, p.period_net, p.max_amount), (D[5], D[4], 9_000, 9_000))
        done = self.dist(9_000, through=D[3])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 4_500)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 20_000 + 4_500)
        new_set = profit.shares_effective(self.con, D[4])[0]
        self.assertEqual(self.con.execute("SELECT share_set_id FROM profit_distributions WHERE id=?",
                                          (done.id,)).fetchone()[0], new_set)
        # Reversing both and distributing each part by its own shares gives every partner the same money.
        for doc in (done, first):
            profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=doc.id,
                                        memo="مقارنة")
        self.dist(50_000, through=D[5])
        self.dist(9_000, through=D[3])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 4_500)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_new_shares_take_the_new_profit_when_the_old_ones_ended_at_exactly_zero(self):
        self.shares()
        self.post(D[5], "5210", "2110", 50_000)                      # the old shares: +50,000 then -50,000
        self.shares(a=5000, b=5000, day=D[4])
        self.post(D[4], "1310", "4110", 9_000)
        self.lock(D[3])
        self.assertEqual(self.bps(D[3]), [5000, 5000])
        self.dist(9_000, through=D[3])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 4_500)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 4_500)

    def test_a_partner_who_left_with_nothing_due_does_not_block_the_new_shares(self):
        self.shares()
        self.dist(50_000)
        treasury.set_partner_active(self.con, self.admin, self.b, False)
        profit.set_shares(self.con, self.admin, request_key=self.key(), effective_from=D[4], shares=[(self.a, 10_000)],
                          memo="محضر خروج شريك")
        self.post(D[4], "1310", "4110", 9_000)
        self.lock(D[3])
        self.dist(9_000, through=D[3])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 9_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 20_000)

    def assert_refused(self, through, *shown, reversal=False):
        rows = self.count_distributions()
        with self.assertRaises(ProfitError) as ctx:
            profit.preview(self.con, through)
        text = str(ctx.exception)
        for part in shown:
            self.assertIn(ltr(part), text)
        self.assertEqual("اعكس" in text, reversal)
        self.assertEqual(raw_dates(text), [])
        with self.assertRaises(ProfitError):
            self.dist(1, through=through)
        self.assertEqual(self.count_distributions(), rows)

    def test_a_loss_left_by_the_old_shares_is_never_charged_to_the_new_ones(self):
        self.shares()
        self.post(D[5], "5210", "2110", 60_000)                      # 10,000 of loss is left when the shares change
        self.shares(a=5000, b=5000, day=D[4])
        self.post(D[4], "1310", "4110", 30_000)
        self.lock(D[3])
        self.assert_refused(D[3], D[4], D[5], "100.00")              # no distribution exists to be reversed
        with self.assertRaisesRegex(ProfitError, "لا تُحمَّل على شركاء آخرين تلقائيًا"):
            profit.preview(self.con, D[3])
        self.assertEqual(ledger.account_balance(self.con, "3200"), 0)

    def test_a_loss_after_a_distribution_refuses_and_the_reversal_is_the_way_out(self):
        self.shares()
        first = self.dist(50_000)
        self.post(D[5], "5210", "2110", 20_000)
        self.shares(a=5000, b=5000, day=D[4])
        self.post(D[4], "1310", "4110", 30_000)
        self.lock(D[3])
        self.assert_refused(D[3], D[4], D[5], D[6], first.number, "200.00", reversal=True)
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=first.id,
                                    memo="إعادة")
        self.dist(30_000, through=D[5])                              # the old shares: 50,000 - 20,000
        self.dist(30_000, through=D[3])                              # the new ones: their own 30,000
        self.assertEqual(treasury.partner_balance(self.con, self.a), 18_000 + 15_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 12_000 + 15_000)

    def test_every_change_of_shares_in_the_range_is_checked(self):
        self.shares()
        self.dist(50_000)
        self.shares(a=5000, b=5000, day=D[5])
        self.post(D[5], "1310", "4110", 4_000)                       # the second set earns, then a third applies
        self.shares(a=2000, b=8000, day=D[4])
        self.post(D[4], "1310", "4110", 10_000)
        self.lock(D[3])
        self.assert_refused(D[3], D[4], D[5])
        self.dist(4_000, through=D[5])
        self.dist(10_000, through=D[3])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 2_000 + 2_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 20_000 + 2_000 + 8_000)

    def new_shares_after_profit(self, net=8_000):
        """60/40 earned 50,000 through D[6]; 50/50 applies from D[5] and earned net."""
        self.shares()
        self.shares(a=5000, b=5000, day=D[5])
        self.post(D[5], *(("1310", "4110", net) if net > 0 else ("5210", "2110", -net)))
        self.lock(D[4])

    def post_plan(self, parts, key=None, memo="توزيع", by=None):
        return profit.distribute_plan(self.con, by or self.admin, request_key=key or self.key(), expected=parts, memo=memo)

    def test_a_change_of_shares_plans_one_document_for_each_set(self):
        self.new_shares_after_profit()
        profit.set_reserve_bp(self.con, self.admin, 1000)
        parts = profit.plan(self.con, D[4])
        self.assertEqual([(p.from_date, p.through_date, p.period_net, p.reserve_amount, p.max_amount,
                           [bp for _, _, bp in p.shares]) for p in parts],
                         [(D[8], D[6], 50_000, 5_000, 45_000, [6000, 4000]), (D[5], D[4], 8_000, 800, 7_200, [5000, 5000])])
        self.assertEqual(self.count_distributions(), 0)              # a plan writes nothing
        first, second = self.post_plan(parts)
        self.assertNotEqual(first.number, second.number)
        self.assertEqual(treasury.partner_balance(self.con, self.a), 27_000 + 3_600)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 18_000 + 3_600)
        self.assertEqual(ledger.account_balance(self.con, "3250"), -5_800)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        # Each document is reversed on its own, the newest first, and planned again as it was.
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=second.id, memo="خطأ")
        self.assertEqual(treasury.partner_balance(self.con, self.a), 27_000)
        self.assertEqual(profit.plan(self.con, D[4]), (parts[1],))
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=first.id, memo="خطأ")
        self.assertEqual(profit.plan(self.con, D[4]), parts)

    def test_a_plan_posts_all_its_documents_or_none(self):
        from unittest import mock
        self.new_shares_after_profit()
        parts, real, calls = profit.plan(self.con, D[4]), ledger.post_entry, []

        def fail_second(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise ledger.LedgerError("عطل وهمي")
            return real(*args, **kwargs)

        with mock.patch.object(ledger, "post_entry", side_effect=fail_second), self.assertRaises(ProfitError):
            self.post_plan(parts)
        self.assertEqual((len(calls), self.count_distributions()), (2, 0))
        self.assertEqual(ledger.account_balance(self.con, "3200"), 0)

    def test_a_plan_replays_once_and_refuses_changes_and_strangers(self):
        self.new_shares_after_profit()
        parts = profit.plan(self.con, D[4])
        with self.assertRaises(ProfitError):
            self.post_plan(parts, by=self.cashier)
        done = self.post_plan(parts, key="plan-key-0001")
        again = self.post_plan(parts, key="plan-key-0001")
        self.assertEqual([(p.id, p.replayed) for p in again], [(p.id, True) for p in done])
        with self.assertRaises(ProfitError):
            self.post_plan(parts, key="plan-key-0001", memo="بيان آخر")
        with self.assertRaisesRegex(ProfitError, "تبدأ من|تغيّر حساب التوزيع"):
            self.post_plan(parts)                                    # already distributed: the plan is stale
        self.assertEqual(self.count_distributions(), 2)

    def test_a_plan_changed_after_the_review_is_refused(self):
        self.new_shares_after_profit()
        parts = profit.plan(self.con, D[4])
        profit.set_reserve_bp(self.con, self.admin, 1000)
        with self.assertRaisesRegex(ProfitError, "تغيّر حساب التوزيع"):
            self.post_plan(parts)
        self.assertEqual(self.count_distributions(), 0)

    def test_a_loss_after_the_change_is_not_taken_from_the_old_profit(self):
        self.new_shares_after_profit(net=-4_000)
        self.assert_refused(D[4], D[5], "40.00")
        with self.assertRaises(profit.ProfitError) as ctx:           # decision 100 (E): only what is really left
            self.bps(D[6])
        self.assertIn("الربح المتاح فعليًا", str(ctx.exception))

    def test_the_last_part_without_a_result_needs_no_document(self):
        self.shares()
        self.shares(a=5000, b=5000, day=D[5])
        self.lock(D[4])
        part, = profit.plan(self.con, D[4])
        self.assertEqual((part.through_date, part.max_amount, part.shares_from), (D[6], 50_000, D[8]))

    def test_two_changes_with_nothing_before_the_second_use_the_last_shares(self):
        self.shares()
        self.dist(50_000)
        self.shares(a=5000, b=5000, day=D[4])
        self.shares(a=2000, b=8000, day=D[3])
        self.post(D[3], "1310", "4110", 10_000)
        self.lock(D[2])
        self.dist(10_000, through=D[2])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 2_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 20_000 + 8_000)

    def left_over_under_other_shares(self, loss=0):
        """60/40 distribution of 30,000 out of 50,000, then 50/50 shares from D[5] and 8,000 of new profit."""
        self.shares()
        first = self.dist(30_000)                                    # through D[6]; 20,000 stays undistributed
        self.shares(a=5000, b=5000, day=D[5])
        self.post(D[5], "1310", "4110", 8_000)
        if loss:
            self.post(D[5], "5210", "2110", loss)
        self.lock(D[4])
        return first

    def redo_in_full(self, first):
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=first.id,
                                    memo="إعادة")
        self.assertEqual(profit.preview(self.con, D[6]).max_amount, 50_000)
        self.dist(50_000, through=D[6])

    def test_profit_left_over_under_other_shares_refuses_until_it_is_distributed_with_them(self):
        first = self.left_over_under_other_shares()
        with self.assertRaises(ProfitError) as ctx:
            profit.preview(self.con, D[4])
        for text in (D[5], D[6], first.number):                      # new shares date, last through date, document
            self.assertIn(ltr(text), str(ctx.exception))
        self.assertEqual(raw_dates(str(ctx.exception)), [])
        with self.assertRaises(ProfitError):
            self.dist(1_000, through=D[4])
        self.assertEqual(self.con.execute("SELECT count(*) FROM profit_distributions").fetchone()[0], 1)
        self.redo_in_full(first)                                     # the escape: reverse, distribute it all again
        p = profit.preview(self.con, D[4])
        self.assertEqual((p.from_date, p.max_amount, [bp for _, _, bp in p.shares]), (D[5], 8_000, [5000, 5000]))
        self.dist(8_000, through=D[4])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 4_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 20_000 + 4_000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_the_way_out_still_works_after_a_partner_withdrew_his_share(self):
        first = self.left_over_under_other_shares()
        treasury.post_movement(self.con, self.admin, request_key=self.key(), kind="partner_withdrawal", amount=10_000,
                               memo="سحب", money_account="1110", partner_id=self.a, movement_date=D[0], confirmed=True)
        with self.assertRaises(ProfitError):
            profit.preview(self.con, D[4])
        self.redo_in_full(first)
        self.dist(8_000, through=D[4])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 4_000 - 10_000)

    def test_the_way_out_works_for_a_partner_who_left(self):
        self.shares()
        first = self.dist(30_000)
        treasury.set_partner_active(self.con, self.admin, self.b, False)
        profit.set_shares(self.con, self.admin, request_key=self.key(), effective_from=D[5], shares=[(self.a, 10_000)],
                          memo="محضر خروج شريك")
        self.post(D[5], "1310", "4110", 8_000)
        self.lock(D[4])
        with self.assertRaises(ProfitError) as ctx:
            profit.preview(self.con, D[4])
        self.assertIn("بهاء", str(ctx.exception))                    # says whom to switch on for the way out
        self.assertEqual(raw_dates(str(ctx.exception)), [])
        treasury.set_partner_active(self.con, self.admin, self.b, True)      # even the reversal needs his accounts
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=first.id,
                                    memo="إعادة")
        self.dist(50_000, through=D[6])
        treasury.set_partner_active(self.con, self.admin, self.b, False)
        self.dist(8_000, through=D[4])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 8_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 20_000)

    def test_left_over_profit_with_the_same_shares_does_not_refuse(self):
        self.shares()
        self.dist(30_000)
        self.shares(day=D[5])                                        # same percentages, new approval document
        self.post(D[5], "1310", "4110", 8_000)
        self.lock(D[4])
        self.assertEqual(profit.preview(self.con, D[4]).max_amount, 28_000)

    def test_left_over_profit_does_not_refuse_when_nothing_can_be_distributed_anyway(self):
        first = self.left_over_under_other_shares(loss=30_000)       # the new period loses more than it earned
        p = profit.preview(self.con, D[4])
        self.assertEqual((p.period_net, p.max_amount), (-22_000, 0))
        self.assertEqual(profit.latest_distribution(self.con)[0], first.id)

    def test_a_split_that_cannot_be_posted_refuses_naming_the_blocker_until_it_is_cleared(self):
        from unittest import mock
        self.shares()
        self.shares(a=5000, b=5000, day=D[5])
        self.post(D[5], "1310", "4110", 8_000)
        self.lock(D[4])
        real = period_lock.blockers
        with mock.patch.object(period_lock, "blockers",
                               side_effect=lambda con, day: ["مانع وهمي"] if day == D[6] else real(con, day)):
            with self.assertRaises(ProfitError) as ctx:
                profit.preview(self.con, D[4])                       # D[6] cannot be posted now
            text = str(ctx.exception)
            self.assertIn("مانع وهمي", text)                         # what blocks, exactly
            self.assertIn(ltr(D[5]), text)
            self.assertIn(ltr(D[6]), text)
            self.assertEqual(raw_dates(text), [])
            with self.assertRaises(ProfitError):
                self.dist(58_000, through=D[4])                      # never the whole amount by the old shares
        self.assertEqual(self.count_distributions(), 0)
        with self.assertRaises(ProfitError) as ctx:
            profit.preview(self.con, D[4])                           # blocker cleared: the ordinary way out
        self.assertNotIn("مانع", str(ctx.exception))
        self.dist(50_000, through=D[6])
        self.dist(8_000, through=D[4])
        self.assertEqual(treasury.partner_balance(self.con, self.a), 30_000 + 4_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 20_000 + 4_000)

    def test_a_period_check_that_fails_only_before_the_change_refuses_until_it_is_cleared(self):
        from morv.infra import bank_reconciliation
        self.shares()
        self.shares(a=5000, b=5000, day=D[4])
        self.post(D[5], "1210", "4110", 3_000)                       # a bank movement before the change
        self.post(D[4], "1310", "4110", 8_000)
        bank_reconciliation.reconcile(self.con, self.admin, request_key=self.key(), account="1210",
                                      statement_date=D[3], statement_balance=3_000, expected_program=3_000)
        self.lock(D[3])                                              # reconciled at the end of the period only
        with self.assertRaises(ProfitError) as ctx:
            profit.preview(self.con, D[3])
        text = str(ctx.exception)
        self.assertIn("لم تُطابَق", text)                            # the real blocker, as the lock check words it
        self.assertIn(ltr(D[5]), text)
        with self.assertRaises(ProfitError):
            self.dist(61_000, through=D[3])
        self.assertEqual(self.count_distributions(), 0)
        bank_reconciliation.reconcile(self.con, self.admin, request_key=self.key(), account="1210",
                                      statement_date=D[5], statement_balance=3_000, expected_program=3_000)
        with self.assertRaises(ProfitError) as ctx:
            profit.preview(self.con, D[3])                           # now only the ordinary split refusal is left
        self.assertNotIn("لم تُطابَق", str(ctx.exception))
        self.dist(53_000, through=D[5])                              # everything before the change, old shares
        self.dist(8_000, through=D[3])                               # then the rest, new shares
        self.assertEqual(treasury.partner_balance(self.con, self.a), 31_800 + 4_000)
        self.assertEqual(treasury.partner_balance(self.con, self.b), 21_200 + 4_000)

    def test_a_lock_under_a_live_distribution_cannot_be_unlocked(self):
        self.shares()
        done = self.dist(10_000)
        rows = self.con.execute("SELECT count(*) FROM period_locks").fetchone()[0]
        with self.assertRaises(period_lock.LockError) as ctx:
            self.unlock_latest()
        self.assertIn("وُزّعت", str(ctx.exception))
        self.assertIn(ltr(D[6]), str(ctx.exception))                 # the through date of the distribution
        self.assertEqual(raw_dates(str(ctx.exception)), [])
        self.assertEqual(self.con.execute("SELECT count(*) FROM period_locks").fetchone()[0], rows)
        self.assertEqual(ledger.locked_through(self.con), D[6])
        with self.assertRaises(ledger.LedgerError):
            self.post(D[6], "1110", "4110", 100)                     # the distributed period is still frozen
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=done.id,
                                    memo="خطأ")
        self.unlock_latest()
        self.assertIsNone(ledger.locked_through(self.con))

    def test_locks_open_in_step_with_the_distributions_they_rest_on(self):
        self.shares()
        first = self.dist(10_000)                                    # through D[6]
        self.post(D[5], "1110", "4110", 1_000)
        self.close_and_lock(D[5], D[4])
        second = self.dist(1_000, through=D[4])
        with self.assertRaises(period_lock.LockError):
            self.unlock_latest()                                     # the D[4] lock carries the second one
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=second.id,
                                    memo="خطأ")
        self.unlock_latest()                                         # the first one still rests on D[6]
        self.assertEqual(ledger.locked_through(self.con), D[6])
        with self.assertRaises(period_lock.LockError):
            self.unlock_latest()
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=first.id,
                                    memo="خطأ")
        self.unlock_latest()
        self.assertIsNone(ledger.locked_through(self.con))


class ProfitOpeningLossTest(unittest.TestCase):
    # The opening balance must be posted before any other document, so this class cannot reuse ProfitTest.setUp;
    # it borrows the helpers without inheriting the tests.
    key, post, close_and_lock, shares, dist = (ProfitTest.key, ProfitTest.post, ProfitTest.close_and_lock,
                                               ProfitTest.shares, ProfitTest.dist)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = open_main_db(Path(self.tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.a = treasury.add_partner(self.con, self.admin, "أحمد").id
        self.b = treasury.add_partner(self.con, self.admin, "بهاء").id
        self.n = 0

    def opening(self, retained, cap=100_000, day=D[8]):
        lines = [OpeningLine("account", cap + retained, account="1110"),
                 OpeningLine("partner_capital", cap, partner_id=self.a)]
        if retained:
            lines.append(OpeningLine("retained", retained))
        return opening_balances.post_opening(self.con, self.admin, request_key=self.key(), opening_date=day,
                                             lines=lines)

    def trade(self):
        """Net result 50,000 (revenue 100,000, cost 40,000, rent 10,000), locked through D[6]."""
        self.post(D[8], "1110", "4110", 100_000)
        self.post(D[8], "5110", "1410", 40_000)
        self.post(D[8], "5210", "1110", 10_000)
        self.close_and_lock(D[8], D[6])
        self.shares()

    def accumulated(self):
        """Retained earnings on 3200 plus the whole result; it must never be negative after a distribution."""
        net = income_statement.build(self.con, profit.BEGINNING, D[0]).net_result
        return net - ledger.account_balance(self.con, "3200")

    def test_an_opening_loss_is_absorbed_before_the_ceiling(self):
        self.opening(-20_000)
        self.trade()
        p = profit.preview(self.con, D[6])
        self.assertEqual((p.period_net, p.cumulative_net, p.max_amount), (50_000, 50_000, 30_000))
        with self.assertRaises(ProfitError):
            self.dist(30_001)
        self.dist(30_000)
        self.assertEqual(treasury.partner_balance(self.con, self.a), 18_000)
        self.assertEqual(self.accumulated(), 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_a_loss_larger_than_the_profit_blocks_distribution_until_later_profit(self):
        self.opening(-60_000)
        self.trade()
        self.assertEqual(profit.preview(self.con, D[6]).max_amount, 0)
        with self.assertRaises(ProfitError):
            self.dist(1)
        self.post(D[5], "1110", "4110", 26_000)
        self.close_and_lock(D[5], D[4])
        self.assertEqual(profit.preview(self.con, D[4]).max_amount, 16_000)      # 76,000 of results - 60,000 loss
        with self.assertRaises(ProfitError):
            self.dist(16_001, through=D[4])
        self.dist(16_000, through=D[4])
        self.assertEqual(self.accumulated(), 0)

    def test_the_opening_loss_is_absorbed_once_across_periods(self):
        self.opening(-20_000)
        self.trade()
        self.dist(10_000)                                             # 20,000 of the available 30,000 stays
        self.post(D[5], "1110", "4110", 8_000)
        self.close_and_lock(D[5], D[4])
        p = profit.preview(self.con, D[4])
        self.assertEqual((p.from_date, p.period_net, p.distributed_before, p.max_amount), (D[5], 8_000, 10_000, 28_000))
        self.dist(28_000, through=D[4])
        self.assertEqual(self.accumulated(), 0)

    def test_the_reserve_comes_out_of_what_is_left_after_the_loss(self):
        self.opening(-20_000)
        self.trade()
        profit.set_reserve_bp(self.con, self.admin, 1000)             # 10% of the 50,000 period result
        p = profit.preview(self.con, D[6])
        self.assertEqual((p.reserve_amount, p.max_amount), (5_000, 25_000))
        self.dist(25_000)
        self.assertEqual(ledger.account_balance(self.con, "3250"), -5_000)
        self.assertEqual(ledger.account_balance(self.con, "3200"), 50_000)
        self.assertEqual(self.accumulated(), 0)

    def test_the_reserve_never_exceeds_what_is_left_after_the_loss(self):
        self.opening(-48_000)
        self.trade()
        profit.set_reserve_bp(self.con, self.admin, 1000)
        p = profit.preview(self.con, D[6])
        self.assertEqual((p.reserve_amount, p.max_amount), (2_000, 0))

    def test_only_the_live_opening_counts(self):
        first = self.opening(-20_000)
        opening_balances.reverse_opening(self.con, self.admin, request_key=self.key(), opening_id=first.id,
                                         reason="خطأ إدخال")
        self.opening(-5_000, day=D[0])      # a reversed line is re-entered on the reversal date or later
        self.trade()
        self.assertEqual(profit.preview(self.con, D[6]).max_amount, 45_000)

    def test_an_opening_profit_does_not_change_the_ceiling(self):
        self.opening(20_000)
        self.trade()
        self.assertEqual(profit.preview(self.con, D[6]).max_amount, 50_000)

    def change_shares(self, first_net, second_net=0):
        """60/40 from D[8] earning first_net, 50/50 from D[5] earning second_net, 20/80 from D[4] earning 9,000."""
        for day, net in ((D[8], first_net), (D[5], second_net), (D[4], 9_000)):
            if net > 0:
                self.post(day, "1310", "4110", net)
            elif net:
                self.post(day, "5210", "2110", -net)
        self.shares()
        if second_net:
            self.shares(a=5000, b=5000, day=D[5])
        self.shares(a=2000, b=8000, day=D[4])
        self.close_and_lock(D[8], D[3])

    def test_an_opening_loss_is_absorbed_first_by_the_old_profit_then_by_the_new_one(self):
        self.opening(-10_000)
        self.change_shares(6_000)                                     # 4,000 of the opening loss is left at D[4]
        profit.set_reserve_bp(self.con, self.admin, 1000)
        p = profit.preview(self.con, D[3])
        self.assertEqual((p.from_date, p.shares_from, p.period_net, p.reserve_amount, p.max_amount),
                         (D[8], D[4], 15_000, 1_500, 3_500))          # 15,000 - 10,000 - 10% of the range result
        self.dist(3_500, through=D[3])
        self.assertEqual(self.balances(), (15_000, -1_500, 700, 2_800))
        self.assertEqual(self.accumulated(), 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_profit_before_the_change_that_the_reserve_absorbs_goes_to_the_reserve_only(self):
        self.opening(-48_000)
        profit.set_reserve_bp(self.con, self.admin, 1000)
        self.change_shares(50_000)                                    # 2,000 is left, less than the reserve of 5,000
        p, = profit.plan(self.con, D[3])
        self.assertEqual((p.shares_from, p.reserve_amount, p.max_amount), (D[4], 2_000 + 900, 8_100))
        profit.distribute_plan(self.con, self.admin, request_key=self.key(), expected=(p,), memo="توزيع")
        self.assertEqual(self.balances(), (48_000 + 11_000, -2_900, 1_620, 6_480))      # only 9,000 - 900 is shared
        self.assertEqual(self.accumulated(), 0)

    def test_an_opening_profit_is_never_in_a_plan(self):
        self.opening(20_000)
        self.change_shares(16_000)
        parts = profit.plan(self.con, D[3])
        self.assertEqual([p.max_amount for p in parts], [16_000, 9_000])
        profit.distribute_plan(self.con, self.admin, request_key=self.key(), expected=parts, memo="توزيع")
        self.assertEqual(self.accumulated(), 20_000)                  # still carried, still undistributed
        with self.assertRaises(ProfitError):
            self.dist(1, through=D[3])

    def test_a_trading_loss_on_top_of_the_opening_one_refuses(self):
        for first, second in ((-1_000, 0), (1_000, -1_000), (-1_000, 1_000)):
            with self.subTest(first=first, second=second):
                self.start_over()
                self.opening(-2_000)
                self.change_shares(first, second)
                with self.assertRaises(ProfitError) as ctx:
                    profit.preview(self.con, D[3])
                self.assertIn("وفق اتفاق الشركاء ويعتمدها المحاسب", str(ctx.exception))
                self.assertEqual(raw_dates(str(ctx.exception)), [])
                with self.assertRaises(ProfitError):
                    self.dist(1, through=D[3])

    def start_over(self):
        self.doCleanups()
        self.setUp()

    def test_the_old_shares_are_served_first_when_profit_is_left_after_the_opening_loss(self):
        self.opening(-10_000)
        self.change_shares(16_000)
        with self.assertRaisesRegex(ProfitError, "وزّع أولًا"):
            profit.preview(self.con, D[3])
        self.dist(6_000, through=D[5])
        self.dist(9_000, through=D[3])
        self.assertEqual(self.balances(), (25_000, 0, 3_600 + 1_800, 2_400 + 7_200))

    def balances(self):
        """3200 and 3250 (debit minus credit), then what the shop owes each partner."""
        return (ledger.account_balance(self.con, "3200"), ledger.account_balance(self.con, "3250"),
                treasury.partner_balance(self.con, self.a), treasury.partner_balance(self.con, self.b))

    def entry_lines(self, distribution_id):
        rows = self.con.execute(
            "SELECT l.account_code, l.debit, l.credit FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "WHERE e.source_type = 'profit_distribution' AND e.source_id = ? ORDER BY l.line_no", (distribution_id,))
        return [tuple(r) for r in rows]

    def test_reversals_never_count_profit_or_distributions_twice(self):
        self.opening(-20_000)
        self.trade()
        profit.set_reserve_bp(self.con, self.admin, 1000)
        first = self.dist(25_000)                                      # plus 5,000 of reserve
        self.post(D[5], "1310", "4110", 8_000)
        period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date=D[4])
        p = profit.preview(self.con, D[4])
        # 58,000 of results - 20,000 opening loss - 30,000 already taken out
        self.assertEqual((p.distributed_before, p.reserve_amount, p.max_amount), (30_000, 800, 7_200))
        second = self.dist(7_200, through=D[4])
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=second.id,
                                    memo="خطأ")
        p = profit.preview(self.con, D[4])
        self.assertEqual((p.distributed_before, p.reserve_amount, p.max_amount), (30_000, 800, 7_200))
        profit.reverse_distribution(self.con, self.admin, request_key=self.key(), distribution_id=first.id,
                                    memo="خطأ")
        p = profit.preview(self.con, D[4])
        self.assertEqual((p.from_date, p.distributed_before, p.reserve_amount, p.max_amount),
                         (D[8], 0, 5_800, 32_200))                    # 58,000 - 20,000 - 5,800 of reserve
        self.assertEqual(profit.preview(self.con, D[6]).max_amount, 25_000)
        self.assertEqual(self.balances(), (20_000, 0, 0, 0))           # only the opening loss is left on 3200
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_a_period_without_a_result_has_nothing_left_after_a_full_distribution(self):
        self.opening(-20_000)
        self.trade()
        self.dist(30_000)
        self.post(D[5], "1310", "4110", 1_000)
        self.post(D[5], "5210", "2110", 1_000)
        period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date=D[4])
        p = profit.preview(self.con, D[4])
        self.assertEqual((p.period_net, p.max_amount), (0, 0))
        with self.assertRaises(ProfitError):
            self.dist(1, through=D[4])
        self.assertEqual(self.accumulated(), 0)

    def test_entries_and_balances_when_the_opening_loss_exceeds_the_first_profit(self):
        self.opening(-5_000_000, cap=10_000_000)
        self.post(D[8], "1110", "4110", 3_000_000)
        self.close_and_lock(D[8], D[6])
        self.shares()
        p = profit.preview(self.con, D[6])
        self.assertEqual((p.cumulative_net, p.max_amount), (3_000_000, 0))
        with self.assertRaises(ProfitError):
            self.dist(1)
        journal = "SELECT count(*) FROM journal_entries WHERE source_type = 'profit_distribution'"
        self.assertEqual(self.con.execute(journal).fetchone()[0], 0)
        self.assertEqual(self.balances(), (5_000_000, 0, 0, 0))
        self.post(D[5], "1310", "4110", 4_000_000)
        period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date=D[4])
        self.assertEqual(profit.preview(self.con, D[4]).max_amount, 2_000_000)      # 7,000,000 - 5,000,000
        done = self.dist(2_000_000, through=D[4])
        accounts = dict(self.con.execute("SELECT id, current_account FROM partners"))
        self.assertEqual(self.entry_lines(done.id), [("3200", 2_000_000, 0), (accounts[self.a], 0, 1_200_000),
                                                     (accounts[self.b], 0, 800_000)])
        self.assertEqual(self.balances(), (7_000_000, 0, 1_200_000, 800_000))
        self.assertEqual(self.accumulated(), 0)


if __name__ == "__main__":
    unittest.main()
