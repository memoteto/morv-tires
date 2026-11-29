"""Streamed journal CSV: same bytes as the table export, one read snapshot, clean failure."""
import tempfile
import threading
import traceback
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.infra import ledger, reports, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import NestedTransaction, open_reader, read_snapshot, transaction


class JournalCsvTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.con = open_main_db(self.dir / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.n = 0
        for i in range(25):
            self.post(i)

    def post(self, i, memo=None):
        self.n += 1
        amount = 5_000 + i * 10
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, f"2026-11-{1 + i % 4:02d}", "sale", self.n,
                              memo if memo is not None else (f"=SUM(A{i})" if i == 3 else f"بيان {i}"),
                              [("1110", amount, 0), ("4110", 0, amount - 100), ("2350", 0, 100)])

    def export(self, con, name="out.csv"):
        path = str(self.dir / name)
        reports.journal_csv(con, "2026-11-01", "2026-11-30", path)
        return Path(path).read_bytes()

    def test_bytes_equal_the_table_export_including_formula_guard(self):
        reports.to_csv(reports.journal(self.con, "2026-11-01", "2026-11-30", full=True), str(self.dir / "ref.csv"))
        streamed = self.export(self.con)
        self.assertEqual(streamed, (self.dir / "ref.csv").read_bytes())
        self.assertIn("'=SUM(A3)".encode(), streamed)
        self.assertTrue(streamed.startswith(b"\xef\xbb\xbf"))

    def test_reader_connection_gives_the_same_file(self):
        reader = open_reader(self.dir / "morv_tires.db")
        self.addCleanup(reader.close)
        self.assertEqual(self.export(reader, "a.csv"), self.export(self.con, "b.csv"))

    def test_a_commit_during_the_export_is_not_half_included(self):
        reader = open_reader(self.dir / "morv_tires.db")
        self.addCleanup(reader.close)
        real = reports._journal_groups
        fired = []

        def groups(con, start, end):
            for item in real(con, start, end):
                if not fired:
                    fired.append(1)
                    self.post(99, "قيد وصل أثناء التصدير")      # committed by the writer mid-stream
                yield item

        with patch.object(reports, "_journal_groups", groups):
            data = self.export(reader).decode("utf-8-sig")
        self.assertIn("25 قيدًا", data)
        self.assertNotIn("قيد وصل أثناء التصدير", data)
        self.assertIn("26 قيدًا", self.export(self.con, "after.csv").decode("utf-8-sig"))

    def test_failure_leaves_no_partial_file_and_keeps_the_old_one(self):
        target = self.dir / "out.csv"
        target.write_bytes(b"old")
        real = reports._journal_groups

        def broken(con, start, end):
            for i, item in enumerate(real(con, start, end)):
                if i == 3:
                    raise OSError("disk full")
                yield item

        with patch.object(reports, "_journal_groups", broken):
            with self.assertRaises(OSError):
                reports.journal_csv(self.con, "2026-11-01", "2026-11-30", str(target))
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual([p.name for p in self.dir.glob("*.part")], [])
        self.assertFalse(self.con.in_transaction)

    def test_overlapping_exports_to_one_path_never_corrupt_it(self):
        target = str(self.dir / "shared.csv")
        real = reports._journal_groups
        started, release = threading.Event(), threading.Event()
        errors = []

        def slow(con, start, end):
            for i, item in enumerate(real(con, start, end)):
                if i == 2:
                    started.set()
                    release.wait(5)
                yield item

        def first():
            reader = open_reader(self.dir / "morv_tires.db")
            try:
                with patch.object(reports, "_journal_groups", slow):
                    reports.journal_csv(reader, "2026-11-01", "2026-11-30", target)
            except Exception as e:       # noqa: BLE001 - surfaced by the assertion below
                errors.append("".join(traceback.format_exception(e)))
            finally:
                reader.close()

        t = threading.Thread(target=first)
        t.start()
        self.assertTrue(started.wait(5))
        reports.journal_csv(self.con, "2026-11-01", "2026-11-30", target)      # a second export meanwhile
        release.set()
        t.join(10)
        self.assertEqual(errors, [])
        reports.to_csv(reports.journal(self.con, "2026-11-01", "2026-11-30", full=True), str(self.dir / "ref.csv"))
        self.assertEqual(Path(target).read_bytes(), (self.dir / "ref.csv").read_bytes())
        self.assertEqual([p.name for p in self.dir.glob("*.part")], [])

    def test_a_failed_export_removes_only_its_own_temp_file(self):
        other = self.dir / "out.csv.someone-else.part"
        other.write_bytes(b"in use by another export")
        real = reports._journal_groups

        def broken(con, start, end):
            for i, item in enumerate(real(con, start, end)):
                if i == 2:
                    raise OSError("disk full")
                yield item

        with patch.object(reports, "_journal_groups", broken):
            with self.assertRaises(OSError):
                reports.journal_csv(self.con, "2026-11-01", "2026-11-30", str(self.dir / "out.csv"))
        self.assertEqual(other.read_bytes(), b"in use by another export")
        self.assertEqual([p.name for p in self.dir.glob("*.part")], [other.name])

    def test_snapshot_refuses_nesting_and_always_ends(self):
        with transaction(self.con):
            with self.assertRaises(NestedTransaction):
                with read_snapshot(self.con):
                    pass
        with self.assertRaises(ValueError):
            with read_snapshot(self.con):
                raise ValueError("boom")
        self.assertFalse(self.con.in_transaction)


if __name__ == "__main__":
    unittest.main()
