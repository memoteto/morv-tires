"""Closing history: immutable count snapshots, cancellation links, ledger ties and handover."""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from morv.infra import cash_closing, ledger, reports, safe_count, treasury, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction


class CashCountHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = open_main_db(Path(self.tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.today = date.today().isoformat()
        self.yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.n = 0
        self.post(self.yesterday, [("1110", 50_000, 0), ("1130", 20_000, 0), ("4110", 0, 70_000)])

    def key(self):
        self.n += 1
        return f"history-key-{self.n:05d}"

    def post(self, day, lines):
        self.n += 1
        with transaction(self.con):
            return ledger.post_entry(self.con, self.admin, day, "test", self.n, "قيد وهمي", lines)

    def close(self, day, counted, memo=None):
        return cash_closing.close_day(self.con, self.admin, request_key=self.key(), closing_date=day,
                                      counted=counted, expected_book=cash_closing.book_snapshot(self.con)[1],
                                      memo=memo)

    def count(self, day, counted, memo=None):
        return safe_count.count_safe(self.con, self.admin, request_key=self.key(), count_date=day,
                                     counted=counted, expected_book=cash_closing.book_snapshot(self.con, "1130")[1],
                                     memo=memo)

    def report(self, start=None, end=None):
        return reports.build(self.con, "cash_count_history", start or self.yesterday, end or self.today)

    def test_all_states_and_frozen_balances_including_zero_difference(self):
        first = self.close(self.yesterday, 49_000, "عجز")
        reverse = cash_closing.cancel_closing(self.con, self.admin, request_key=self.key(),
                                              closing_id=first.id, memo="إعادة العد")
        exact = self.close(self.yesterday, 50_000)
        safe = self.count(self.today, 21_500, "زيادة")
        self.post(self.today, [("1110", 200, 0), ("4110", 0, 200)])
        before = tuple(self.con.iterdump())
        table = self.report()
        rows = {cells[1]: cells for _, cells in table.rows}
        self.assertEqual(set(rows), {first.number, reverse.number, exact.number, safe.number})
        self.assertEqual(rows[first.number][2:6], ("ملغى", 50_000, 49_000, -1000))
        self.assertIn(reverse.number, rows[first.number][6])
        self.assertEqual(rows[reverse.number][2:6], ("إلغاء", None, None, None))
        self.assertIn(first.number, rows[reverse.number][6])
        self.assertIn("إعادة العد", rows[reverse.number][6])
        self.assertEqual(rows[exact.number][2:6], ("ساري", 50_000, 50_000, 0))
        self.assertEqual(rows[safe.number][2:6], ("ساري", 20_000, 21_500, 1500))
        self.assertIn("المستخدم: admin", rows[safe.number][6])
        self.assertIn("وقت التسجيل:", rows[safe.number][6])
        self.assertIn("قيود الفروق تطابق المستندات", table.subtitle)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_period_filters_document_date_not_current_status_or_registration_time(self):
        closing = self.close(self.yesterday, 50_000)
        self.count(self.today, 20_000)
        cancel = cash_closing.cancel_closing(self.con, self.admin, request_key=self.key(),
                                             closing_id=closing.id, memo="إلغاء")
        rows = self.report(self.yesterday, self.yesterday).rows
        self.assertEqual({cells[1] for _, cells in rows}, {closing.number, cancel.number})
        self.assertIn("الحالة الحالية", self.report().subtitle)
        self.assertEqual(self.report("2000-01-01", "2000-01-01").rows, ())
        with self.assertRaises(reports.ReportError):
            self.report(self.today, self.yesterday)

    def test_wrong_posting_is_flagged_even_when_the_journal_is_balanced(self):
        entry = self.post(self.today, [("5210", 1000, 0), ("1110", 0, 1000)])
        with transaction(self.con):
            self.con.execute(
                "INSERT INTO cash_closings (number,request_key,payload_hash,kind,closing_date,cutoff_line_id,"
                "book_balance,counted,difference,memo,journal_entry_id,user_id) "
                "VALUES ('CC-TEST','wrong-key-01','hash','close',?,0,50000,49000,-1000,'اختبار',?,?)",
                (self.today, entry, self.admin.id))
        table = self.report()
        self.assertIn("1 قيد فرق غير مطابق", table.subtitle)
        self.assertIn("قيد الفرق لا يطابق المستند", table.rows[0][1][6])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_handover_remains_independent_on_cancellation(self):
        first = treasury.close_and_hand_over(
            self.con, self.admin, request_key=self.key(), closing_date=self.today, counted=49_000,
            expected_book=50_000, memo="عجز", handover=40_000, bank_account="1130")
        number = self.con.execute("SELECT number FROM treasury_movements").fetchone()[0]
        cash_closing.cancel_closing(self.con, self.admin, request_key=self.key(),
                                    closing_id=first.id, memo="إعادة العد")
        self.assertEqual(ledger.account_balance(self.con, "1110"), 10_000)
        self.assertEqual(ledger.account_balance(self.con, "1130"), 60_000)
        self.assertEqual(ledger.account_balance(self.con, "5291"), 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM treasury_movements").fetchone()[0], 1)
        row = next(cells for _, cells in self.report().rows if cells[1] == first.number)
        self.assertIn(f"حركة تسليم مستقلة: {number}", row[6])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_later_same_day_cash_activity_is_detected_by_period_coverage(self):
        self.close(self.today, 50_000)
        self.post(self.today, [("1110", 100, 0), ("4110", 0, 100)])
        self.assertEqual(cash_closing.coverage(self.con, self.today).late_lines, 1)
        self.assertEqual(self.report().rows[0][1][3:6], (50_000, 50_000, 0))
