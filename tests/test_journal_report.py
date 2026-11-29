"""Journal report: identical to the per-entry reference, constant query count, whole-entry screen limit."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.infra import ledger, reports, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction


def reference_journal(con, start, end, full=False):
    """The pre-change algorithm (one SELECT per entry), kept as the oracle for the new one."""
    start, end = reports._range(start, end)
    rows, shown, truncated, dt, ct = [], 0, False, 0, 0
    entries = con.execute("SELECT id, entry_date, source_type, source_id, coalesce(memo, '') FROM journal_entries "
                          "WHERE status = 'posted' AND entry_date BETWEEN ? AND ? ORDER BY entry_date, id",
                          (start, end)).fetchall()
    for entry_id, day, source, source_id, memo in entries:
        lines = con.execute("SELECT l.account_code, a.name, l.debit, l.credit FROM journal_lines l "
                            "JOIN accounts a ON a.code = l.account_code WHERE l.entry_id = ? ORDER BY l.line_no",
                            (entry_id,)).fetchall()
        if not full and shown + len(lines) > reports.JOURNAL_LIMIT:
            truncated = True
            break
        rows.append(("head", (day, f"{reports.SOURCE_TEXT.get(source, source)} #{source_id}", memo, "", None, None)))
        for code, name, debit, credit in lines:
            rows.append(("line", ("", "", "", f"{code} {name}", debit, credit)))
            dt, ct = dt + debit, ct + credit
        shown += len(lines)
    rows.append(("grand", ("", "", "الإجمالي", "", dt, ct)))
    note = f" · عُرضت أول {shown} سطرًا فقط؛ ضيّق الفترة أو صدّر التقرير للكل" if truncated else ""
    return f"من {start} إلى {end} · {len(entries)} قيدًا{note}", tuple(rows)


class JournalReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = open_main_db(Path(self.tmp.name) / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.n = 0

    def seed(self, count):
        for i in range(count):
            self.n += 1
            amount = 1_000 + i
            extra = [("5110", 300, 0), ("1410", 0, 300)] if i % 3 == 0 else []
            memo = "" if i % 4 == 0 else f"بيان {i}"
            with transaction(self.con):
                ledger.post_entry(self.con, self.admin, f"2026-11-{1 + i % 5:02d}", "sale" if i % 2 else "mystery",
                                  self.n, memo, [("1110", amount, 0), ("4110", 0, amount)] + extra)

    def statements(self, fn):
        seen = []
        self.con.set_trace_callback(seen.append)
        try:
            fn()
        finally:
            self.con.set_trace_callback(None)
        return len(seen)

    def test_matches_the_per_entry_reference_for_screen_and_export(self):
        self.seed(40)
        with patch.object(reports, "JOURNAL_LIMIT", 25):
            for full in (False, True):
                with self.subTest(full=full):
                    table = reports.journal(self.con, "2026-11-01", "2026-11-30", full=full)
                    self.assertEqual((table.subtitle, table.rows),
                                     reference_journal(self.con, "2026-11-01", "2026-11-30", full=full))

    def test_screen_limit_keeps_whole_entries_and_exports_have_everything(self):
        self.seed(12)
        with patch.object(reports, "JOURNAL_LIMIT", 7):
            screen = reports.journal(self.con, "2026-11-01", "2026-11-30")
            full = reports.journal(self.con, "2026-11-01", "2026-11-30", full=True)
        self.assertIn("عُرضت أول", screen.subtitle)
        self.assertIn("12 قيدًا", screen.subtitle)
        lines = [r for r in screen.rows if r[0] == "line"]
        self.assertLessEqual(len(lines), 7)
        sizes, current = [], None
        for kind, _ in screen.rows[:-1]:
            if kind == "head":
                sizes.append(0)
                current = len(sizes) - 1
            else:
                sizes[current] += 1
        self.assertTrue(sizes and all(size in (2, 4) for size in sizes))     # no entry is cut in the middle
        self.assertEqual(len([r for r in full.rows if r[0] == "head"]), 12)
        self.assertNotIn("عُرضت أول", full.subtitle)

    def test_totals_balance_and_equal_the_ledger(self):
        self.seed(30)
        table = reports.journal(self.con, "2026-11-01", "2026-11-30", full=True)
        debit, credit = table.rows[-1][1][4], table.rows[-1][1][5]
        self.assertEqual(debit, credit)
        self.assertEqual(debit, self.con.execute("SELECT sum(debit) FROM journal_lines").fetchone()[0])

    def test_query_count_does_not_grow_with_the_number_of_entries(self):
        self.seed(5)
        small = self.statements(lambda: reports.journal(self.con, "2026-11-01", "2026-11-30", full=True))
        self.seed(60)
        large = self.statements(lambda: reports.journal(self.con, "2026-11-01", "2026-11-30", full=True))
        self.assertEqual(small, large)
        self.assertLessEqual(large, 3)


if __name__ == "__main__":
    unittest.main()
