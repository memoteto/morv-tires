"""Streamed journal CSV: same bytes as the table export, one read snapshot, clean failure."""
import os
import tempfile
import threading
import time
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
        errors, done = [], []

        def slow(con, start, end):
            for i, item in enumerate(real(con, start, end)):
                if i == 2 and threading.current_thread() is worker:     # patch.object is process-wide
                    started.set()
                    release.wait(5)
                yield item

        def first():
            reader = open_reader(self.dir / "morv_tires.db")
            try:
                reports.journal_csv(reader, "2026-11-01", "2026-11-30", target)
            except Exception as e:       # noqa: BLE001 - surfaced by the assertion below
                errors.append(e)
            finally:
                reader.close()
                done.append("first")

        worker = threading.Thread(target=first)
        with patch.object(reports, "_journal_groups", slow):
            worker.start()
            self.assertTrue(started.wait(5))
            reports.journal_csv(self.con, "2026-11-01", "2026-11-30", target)      # finishes while the first waits
            done.append("second")
            release.set()
            worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual((errors, done), ([], ["second", "first"]))
        reports.to_csv(reports.journal(self.con, "2026-11-01", "2026-11-30", full=True), str(self.dir / "ref.csv"))
        self.assertEqual(Path(target).read_bytes(), (self.dir / "ref.csv").read_bytes())
        self.assertEqual([p.name for p in self.dir.glob("*.part")], [])

    def test_simultaneous_publishes_to_one_path_never_overlap(self):
        target = str(self.dir / "shared.csv")
        real_replace, inside, overlaps, errors = os.replace, [], [], []

        def windows_like(src, dst):                  # Windows refuses a replace that overlaps another on one target
            if inside:
                overlaps.append(1)
                raise PermissionError(13, "Access is denied")
            inside.append(1)
            try:
                time.sleep(0.1)
                real_replace(src, dst)
            finally:
                inside.clear()

        start = threading.Barrier(2)

        def run():
            reader = open_reader(self.dir / "morv_tires.db")
            try:
                start.wait(5)
                reports.journal_csv(reader, "2026-11-01", "2026-11-30", target)
            except Exception as e:       # noqa: BLE001 - surfaced by the assertion below
                errors.append(e)
            finally:
                reader.close()

        with patch.object(os, "replace", windows_like):
            threads = [threading.Thread(target=run) for _ in range(2)]
            [t.start() for t in threads]
            [t.join(15) for t in threads]
        self.assertEqual((errors, overlaps), ([], []))
        self.assertEqual(Path(target).read_bytes(), self.export(self.con, "ref.csv"))
        self.assertEqual([p.name for p in self.dir.glob("*.part")], [])

    def test_a_transient_sharing_denial_is_retried_and_the_file_is_complete(self):
        target = self.dir / "out.csv"
        target.write_bytes(b"old")
        real_replace, calls = os.replace, []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) <= 2:
                raise PermissionError(13, "Access is denied")
            real_replace(src, dst)

        with patch.object(reports, "_PUBLISH_WAIT", 0), patch.object(os, "replace", flaky):
            reports.journal_csv(self.con, "2026-11-01", "2026-11-30", str(target))
        self.assertEqual(len(calls), 3)
        self.assertEqual(target.read_bytes(), self.export(self.con, "ref.csv"))
        self.assertEqual([p.name for p in self.dir.glob("*.part")], [])

    def test_a_target_that_stays_locked_fails_after_bounded_tries_and_keeps_the_old_file(self):
        target = self.dir / "out.csv"
        target.write_bytes(b"old")
        calls = []

        def locked(src, dst):
            calls.append(1)
            raise PermissionError(13, "Access is denied")

        with patch.object(reports, "_PUBLISH_WAIT", 0), patch.object(os, "replace", locked):
            with self.assertRaises(PermissionError):
                reports.journal_csv(self.con, "2026-11-01", "2026-11-30", str(target))
        self.assertEqual(len(calls), reports._PUBLISH_TRIES)
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual([p.name for p in self.dir.glob("*.part")], [])
        self.assertFalse(self.con.in_transaction)

    def test_other_publish_errors_are_not_retried(self):
        target = self.dir / "out.csv"
        target.write_bytes(b"old")
        calls = []

        def full(src, dst):
            calls.append(1)
            raise OSError(28, "No space left on device")

        with patch.object(os, "replace", full):
            with self.assertRaises(OSError):
                reports.journal_csv(self.con, "2026-11-01", "2026-11-30", str(target))
        self.assertEqual((len(calls), target.read_bytes()), (1, b"old"))
        self.assertEqual([p.name for p in self.dir.glob("*.part")], [])

    def test_a_target_held_open_by_a_reader_keeps_its_old_bytes_on_failure(self):
        if os.name != "nt":
            self.skipTest("only Windows refuses to replace an open file")
        target = self.dir / "out.csv"
        target.write_bytes(b"old")
        with open(target, "rb"), patch.object(reports, "_PUBLISH_WAIT", 0):
            with self.assertRaises(PermissionError):
                reports.journal_csv(self.con, "2026-11-01", "2026-11-30", str(target))
        self.assertEqual(target.read_bytes(), b"old")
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
