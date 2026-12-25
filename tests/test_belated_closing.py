"""Belated closing of a stranded till day: only there, with lock, sequence, earlier closings and audit intact."""
import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from morv.core.text import LRI, PDI, ltr
from morv.infra import (business_alerts, cash_closing, dashboard_view, ledger, period_lock, profit, safe_count,
                        treasury, users)
from morv.infra.cash_closing import ClosingError
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.period_lock import LockError
from morv.ui.audit_display import detail_text
from tests.qt_app import get_app, require_qt


def day(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


TODAY = day(0)
# first closing, second closing, the stranded day, a quiet day, the newest closing by date
A, B, C, H, E = day(9), day(8), day(7), day(6), day(5)


def assert_dates_isolated(case, message: str, *dates: str) -> None:
    """In a right-to-left label a bare ISO date reads reversed, so each must sit inside an isolate."""
    for shown in dates:
        case.assertIn(ltr(shown), message)
    bare = re.sub(f"{LRI}[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}{PDI}", "", message)
    case.assertEqual(re.findall("[0-9]{4}-[0-9]{2}-[0-9]{2}", bare), [], message)


class BelatedFixture:
    """Closings on A, B and E; the only till movement of C was posted after E was closed; H has none."""

    def build(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = open_main_db(Path(self.tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.n = 0
        for when, amount in ((A, 100_000), (B, 50_000), (E, 70_000)):
            self.sale(when, amount)
            self.close(when)
        self.expense(C, 5_000)

    def key(self):
        self.n += 1
        return f"belated-key-{self.n:04d}"

    def sale(self, when, amount):
        self.n += 1
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, when, "sale", 2000 + self.n, "بيع وهمي",
                              [("1110", amount, 0), ("4110", 0, amount)])

    def expense(self, when, amount):
        treasury.post_movement(self.con, self.admin, request_key=self.key(), kind="expense", amount=amount,
                               memo="مصروف رُحِّل متأخرًا", money_account="1110", other_account="5210",
                               movement_date=when, confirmed=True)

    def book(self):
        return cash_closing.book_snapshot(self.con)[1]

    def close(self, when, counted=None, memo=None, key=None):
        book = self.book()
        return cash_closing.close_day(self.con, self.admin, request_key=key or self.key(), closing_date=when,
                                      counted=book if counted is None else counted, expected_book=book, memo=memo)

    def cancel(self, closing_id, memo="عدّ خاطئ"):
        return cash_closing.cancel_closing(self.con, self.admin, request_key=self.key(), closing_id=closing_id,
                                           memo=memo)

    def lock(self, through):
        return period_lock.lock_period(self.con, self.admin, request_key=self.key(), through_date=through)

    def written(self):
        return tuple(self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("cash_closings", "journal_entries", "audit_log", "treasury_movements"))

    def cover(self, through=E):
        found = cash_closing.coverage(self.con, through)
        return found.never_closed, found.missing_days, found.late_lines


class BelatedClosingTest(BelatedFixture, unittest.TestCase):
    def setUp(self):
        self.build()

    def test_the_stranded_day_blocks_the_lock_before_it_is_closed(self):
        self.assertEqual(self.cover(), (False, (C,), 1))
        self.assertEqual(cash_closing.unclosed_days(self.con), 1)
        self.assertTrue([a for a in business_alerts.get(self.con, TODAY) if a.kind == "cash_close"])
        with self.assertRaisesRegex(LockError, "يوم بحركة صندوق بلا إقفال"):
            self.lock(E)

    def test_a_stranded_day_is_closed_late_and_the_lock_then_succeeds(self):
        entries = self.written()[1]
        done = self.close(C)
        self.assertEqual(done.difference, 0)
        self.assertEqual(self.written()[1], entries)            # a matching count posts nothing
        self.assertEqual(self.cover(), (False, (), 0))
        self.assertEqual(cash_closing.unclosed_days(self.con), 0)
        self.assertEqual(dashboard_view.get(self.con).unclosed_days, 0)
        self.assertEqual(period_lock.blockers(self.con, E), [])
        self.assertFalse([a for a in business_alerts.get(self.con, TODAY) if a.kind == "cash_close"])
        self.lock(E)
        self.assertEqual(ledger.locked_through(self.con), E)

    def test_a_real_difference_is_refused_for_the_stranded_day_and_nothing_is_written(self):
        for counted, memo in ((214_000, "عجز"), (217_500, "زيادة"), (214_000, None)):
            with self.subTest(counted=counted, memo=memo):
                before = self.written()
                with self.assertRaises(ClosingError) as refused:
                    self.close(C, counted=counted, memo=memo)
                message = str(refused.exception)
                assert_dates_isolated(self, message, C)
                self.assertIn("بفرق صفر", message)
                self.assertIn("إقفال اليوم الحالي", message)
                self.assertEqual(self.written(), before)
                self.assertEqual(self.cover(), (False, (C,), 1))
        self.assertEqual((ledger.account_balance(self.con, "5291"), ledger.account_balance(self.con, "2320")), (0, 0))

    def test_the_day_closes_with_a_zero_difference_and_the_real_one_goes_to_the_current_day(self):
        done = self.close(C)
        self.assertEqual(done.difference, 0)
        self.assertEqual(self.con.execute("SELECT book_balance, counted, difference FROM cash_closings WHERE id=?",
                                          (done.id,)).fetchone(), (215_000, 215_000, 0))
        self.lock(E)
        today = self.close(TODAY, counted=214_000, memo="عجز")
        self.assertEqual(today.difference, -1000)
        posted = self.con.execute("SELECT entry_date FROM journal_entries WHERE source_type='cash_closing' "
                                  "AND source_id=?", (today.id,)).fetchone()
        self.assertEqual(posted[0], TODAY)
        self.assertEqual(ledger.account_balance(self.con, "5291"), 1000)
        self.assertEqual(self.cover(TODAY), (False, (), 0))
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_earlier_closings_and_their_balances_are_not_touched(self):
        closings = self.con.execute("SELECT * FROM cash_closings ORDER BY id").fetchall()
        entries = self.con.execute("SELECT * FROM journal_entries ORDER BY id").fetchall()
        lines = self.con.execute("SELECT * FROM journal_lines ORDER BY id").fetchall()
        done = self.close(C)
        after = self.con.execute("SELECT * FROM cash_closings ORDER BY id").fetchall()
        self.assertEqual(after[:len(closings)], closings)
        self.assertEqual(len(after), len(closings) + 1)
        self.assertEqual(self.con.execute("SELECT * FROM journal_entries ORDER BY id").fetchall()[:len(entries)],
                         entries)
        self.assertEqual(self.con.execute("SELECT * FROM journal_lines ORDER BY id").fetchall()[:len(lines)], lines)
        newest = self.con.execute("SELECT book_balance, counted, difference FROM cash_closings WHERE closing_date=?",
                                  (E,)).fetchone()
        self.assertEqual(newest, (220_000, 220_000, 0))
        self.assertEqual(cash_closing.last_closed_date(self.con), E)
        self.assertEqual(cash_closing.latest_closing(self.con)[2], E)
        self.assertEqual(cash_closing.newest_closing(self.con)[0], done.id)

    def test_only_a_stranded_day_may_be_closed_late(self):
        refused = ((B, "مُقفل بالفعل"), (E, "مُقفل بالفعل"), (day(10), "يسبق أول إقفال"), (H, "لا حركة صندوق"))
        for when, message in refused:
            with self.subTest(when=when):
                before = self.written()
                with self.assertRaisesRegex(ClosingError, message):
                    self.close(when)
                self.assertEqual(self.written(), before)

    def test_dates_in_the_refusals_are_isolated_for_a_right_to_left_label(self):
        for when, shown in ((B, B), (E, E), (day(10), A), (H, H)):
            with self.subTest(when=when):
                with self.assertRaises(ClosingError) as refused:
                    self.close(when)
                assert_dates_isolated(self, str(refused.exception), shown)
        with patch.object(profit, "latest_distribution", return_value=(1, "PD-1", E, 100_000, 0)):
            with self.assertRaises(ClosingError) as refused:
                self.close(C)
        assert_dates_isolated(self, str(refused.exception), E)

    def test_a_day_after_the_newest_closing_still_closes_in_the_ordinary_way(self):
        done = self.close(day(4))
        self.assertEqual(self.con.execute("SELECT detail FROM audit_log WHERE action='cash.close' AND entity_id=?",
                                          (str(done.id),)).fetchone()[0].count("متأخر"), 0)
        self.assertEqual(cash_closing.last_closed_date(self.con), day(4))

    def test_a_stranded_day_inside_a_locked_period_is_refused(self):
        with patch.object(period_lock, "_till_blockers", return_value=[]):      # a lock made before the till rule
            self.lock(C)
            for through in (C, E):
                with self.subTest(through=through):
                    before = self.written()
                    with self.assertRaisesRegex(ClosingError, "فترة مالية مقفلة"):
                        self.close(C)
                    self.assertEqual(self.written(), before)
                    if through == C:
                        self.lock(E)

    def test_a_stranded_day_just_after_the_lock_date_is_accepted(self):
        self.lock(B)
        with self.assertRaisesRegex(ClosingError, "فترة مالية مقفلة"):
            self.close(B)                                    # closed already, but the lock is the reason shown
        done = self.close(C)
        self.assertEqual(done.difference, 0)
        self.lock(E)
        self.assertEqual(ledger.locked_through(self.con), E)

    def test_two_stranded_days_are_closed_one_by_one_and_the_lock_follows(self):
        self.expense(H, 2_000)
        self.assertEqual(self.cover(), (False, (C, H), 2))
        self.close(H)
        self.assertEqual(self.cover(), (False, (C,), 0))
        with self.assertRaisesRegex(LockError, "يوم بحركة صندوق بلا إقفال"):
            self.lock(E)
        self.assertEqual(self.close(C).difference, 0)         # the book is the same, so no difference either
        self.assertEqual(self.cover(), (False, (), 0))
        self.lock(E)

    def test_a_day_skipped_before_a_later_closing_is_stranded_too(self):
        skipped, later = day(4), day(3)
        self.sale(skipped, 3_000)
        self.close(later)                                      # the till was counted only on the next day
        self.assertEqual(self.cover(later), (False, (C, skipped), 0))
        self.close(skipped)
        self.close(C)
        self.assertEqual(self.cover(later), (False, (), 0))
        self.lock(later)

    def test_a_late_closing_is_cancelled_by_creation_order_and_the_day_is_stranded_again(self):
        by_date = cash_closing.latest_closing(self.con)
        late = self.close(C)
        self.assertEqual(cash_closing.latest_closing(self.con)[0], by_date[0])
        self.assertEqual(cash_closing.newest_closing(self.con)[0], late.id)
        before = self.written()
        with self.assertRaisesRegex(ClosingError, "آخر إقفال"):
            self.cancel(by_date[0])                               # the newest by date is not the last made
        self.assertEqual(self.written(), before)
        cancelled = self.cancel(late.id)
        self.assertEqual(cancelled.difference, 0)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 215_000)
        self.assertEqual(self.cover(TODAY), (False, (C,), 1))     # as before the closing; the reversal adds no day
        self.assertEqual(cash_closing.newest_closing(self.con)[0], by_date[0])
        self.cancel(by_date[0])
        self.assertEqual(cash_closing.last_closed_date(self.con), B)

    def test_cancelling_a_late_closing_inside_a_lock_is_refused_until_the_lock_is_opened(self):
        late = self.close(C)
        done = self.lock(E)
        before = self.written()
        with self.assertRaisesRegex(ClosingError, "داخل فترة مالية مقفلة"):
            self.cancel(late.id)
        self.assertEqual(self.written(), before)
        period_lock.unlock_period(self.con, self.admin, request_key=self.key(), lock_id=done.id, memo="تصحيح")
        self.cancel(late.id)
        self.assertEqual(self.cover(), (False, (C,), 1))

    def test_a_late_closing_is_audited_with_its_day(self):
        late = self.close(C)
        detail = self.con.execute("SELECT detail FROM audit_log WHERE action='cash.close' AND entity_id=?",
                                  (str(late.id),)).fetchone()[0]
        self.assertIn(f"إقفال متأخر لتاريخ {C}", detail)
        self.assertIn(late.number, detail)

    def test_the_audit_screen_reads_a_late_closing_in_money(self):
        late = self.close(C)
        detail = self.con.execute("SELECT detail FROM audit_log WHERE action='cash.close' AND entity_id=?",
                                  (str(late.id),)).fetchone()[0]
        self.assertEqual(detail_text("cash.close", detail),
                         f"{ltr(late.number)} · الفرق: {ltr('0.00')} ج.م · إقفال متأخر لتاريخ {ltr(C)}")
        older = f"{late.number} · فرق -5000 · إقفال متأخر لتاريخ {C}"       # a closing made before the zero rule
        self.assertEqual(detail_text("cash.close", older),
                         f"{ltr(late.number)} · الفرق: {ltr('-50.00')} ج.م · إقفال متأخر لتاريخ {ltr(C)}")

    def test_replaying_a_late_closing_returns_the_same_document(self):
        first = self.close(C, key="late-replay-0001")
        again = cash_closing.close_day(self.con, self.admin, request_key="late-replay-0001", closing_date=C,
                                       counted=215_000, expected_book=215_000)
        self.assertEqual((again.id, again.replayed), (first.id, True))
        with self.assertRaises(ClosingError):
            cash_closing.close_day(self.con, self.admin, request_key="late-replay-0001", closing_date=C,
                                   counted=214_000, expected_book=215_000, memo="x")

    def test_a_distributed_period_is_not_touched(self):
        before = self.written()
        for through in (E, C):
            with self.subTest(through=through), patch.object(profit, "latest_distribution",
                                                             return_value=(1, "PD-1", through, 100_000, 0)):
                with self.assertRaisesRegex(ClosingError, "وُزّعت أرباحها"):
                    self.close(C)
                self.assertEqual(self.written(), before)
        with patch.object(profit, "latest_distribution", return_value=(1, "PD-1", B, 100_000, 0)):
            self.assertEqual(self.close(C).difference, 0)         # a distribution that ends earlier does not matter


class BelatedHandoverTest(BelatedFixture, unittest.TestCase):
    def setUp(self):
        self.build()

    def test_a_late_closing_can_hand_over_the_surplus_to_the_safe(self):
        safe_before = ledger.account_balance(self.con, "1130")
        done = treasury.close_and_hand_over(
            self.con, self.admin, request_key="late-hand-0001", closing_date=C, counted=215_000, expected_book=215_000,
            memo=None, handover=100_000, bank_account="1130")
        self.assertEqual(done.difference, 0)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 115_000)
        self.assertEqual(ledger.account_balance(self.con, "1130"), safe_before + 100_000)
        moved = self.con.execute("SELECT movement_date FROM treasury_movements WHERE request_key='late-hand-0001:h'"
                                 ).fetchone()
        self.assertEqual(moved[0], TODAY)
        self.assertEqual(self.cover(E), (False, (), 0))
        self.assertEqual(self.cover(TODAY), (False, (), 0))       # the handover is part of the closing
        self.lock(E)
        counted = safe_count.count_safe(self.con, self.admin, request_key=self.key(), count_date=TODAY,
                                        counted=100_000, expected_book=100_000)
        self.assertEqual(counted.difference, 0)

    def test_a_refused_late_closing_leaves_the_handover_unposted(self):
        before = self.written()
        with self.assertRaisesRegex(ClosingError, "مُقفل بالفعل"):
            treasury.close_and_hand_over(
                self.con, self.admin, request_key="late-hand-0002", closing_date=B, counted=215_000,
                expected_book=215_000, memo=None, handover=100_000, bank_account="1130")
        self.assertEqual(self.written(), before)

    def test_the_safe_is_not_touched_by_a_late_closing_without_a_handover(self):
        safe = (ledger.account_balance(self.con, "1130"), safe_count.gap(self.con, E))
        self.close(C)
        self.assertEqual((ledger.account_balance(self.con, "1130"), safe_count.gap(self.con, E)), safe)


@require_qt()
class BelatedDialogTest(BelatedFixture, unittest.TestCase):
    def setUp(self):
        from morv.ui.session import Session
        self.app = get_app()
        self.build()
        self.session = Session(self.con, self.admin)

    def test_the_dialog_offers_to_cancel_the_closing_made_last(self):
        from morv.ui.treasury_dialogs import CloseDialog
        from morv.ui.widgets import dispose
        late = self.close(C)
        dlg = CloseDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        self.assertTrue(dlg.cancel_btn.isVisibleTo(dlg))
        with patch("morv.ui.treasury_dialogs.CancelClosingDialog") as cancelling:
            cancelling.return_value.exec.return_value = 0
            dlg.cancel_last()
        self.assertEqual(cancelling.call_args.args[1], late.id)

    def test_a_difference_on_the_stranded_day_is_refused_before_any_confirmation(self):
        from morv.ui.treasury_dialogs import CloseDialog
        from morv.ui.widgets import dispose
        dlg = CloseDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.date.setText(C)
        dlg.counted.setText(f"{(dlg._book + 100) / 100:.2f}")
        before = self.con.execute("SELECT count(*) FROM cash_closings").fetchone()[0]
        with patch("morv.ui.treasury_dialogs.ask") as asked:
            dlg.save()
        asked.assert_not_called()
        self.assertIn(ltr(C), dlg.notice.text())
        self.assertIn("بفرق صفر", dlg.notice.text())
        self.assertEqual(self.con.execute("SELECT count(*) FROM cash_closings").fetchone()[0], before)
        self.assertIsNone(dlg.saved)

    def test_a_difference_on_a_day_after_the_last_closing_is_still_confirmed(self):
        from morv.ui.treasury_dialogs import CloseDialog
        from morv.ui.widgets import dispose
        dlg = CloseDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.date.setText(TODAY)
        dlg.counted.setText(f"{(dlg._book + 100) / 100:.2f}")
        with patch("morv.ui.treasury_dialogs.ask", return_value=False) as asked:
            dlg.save()
        asked.assert_called_once()


if __name__ == "__main__":
    unittest.main()
