"""Persistent EIR cache: codec validation, store faults, worker preparation, trimming and process lifecycle."""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.core import eir, eir_codec
from morv.infra import eir_cache, eir_worker, instance_lock, schedule_cache
from tests import test_interest_review_cache as rcache

ROOT = Path(__file__).resolve().parent.parent
ROWS = [("2026-02-01", 110000), ("2026-03-03", 110000), ("2026-04-02", 110000)]
INPUTS = (300000, "2026-01-01", ROWS)


def stored(schedule=None):
    return eir_codec.encode(schedule or eir.calculate(*INPUTS))


class CodecTest(unittest.TestCase):
    def test_round_trip_equals_the_computed_schedule(self):
        schedule = eir.calculate(*INPUTS)
        body, digest = eir_codec.encode(schedule)
        self.assertEqual(eir_codec.decode(body, digest, *INPUTS), schedule)

    def test_every_field_of_the_stored_body_is_validated(self):
        body, _ = stored()
        parts = json.loads(body)
        edits = {
            "version": lambda p: p.__setitem__(0, 2),
            "contract date": lambda p: p.__setitem__(1, "2026-01-02"),
            "financed": lambda p: p.__setitem__(2, 300001),
            "markup": lambda p: p.__setitem__(3, p[3] + 1),
            "rate text": lambda p: p.__setitem__(4, "nan"),
            "rate negative": lambda p: p.__setitem__(4, "-0.1"),
            "rate off": lambda p: p.__setitem__(4, str(Decimal_plus(p[4]))),
            "rate type": lambda p: p.__setitem__(4, 0.1),
            "amount": lambda p: p[5][0].__setitem__(1, 110001),
            "due date": lambda p: p[5][0].__setitem__(0, "2026-2-1"),
            "interest": lambda p: p[5][0].__setitem__(2, p[5][0][2] + 1),
            "principal float": lambda p: p[5][0].__setitem__(3, float(p[5][0][3])),
            "bool int": lambda p: p[5][0].__setitem__(4, True),
            "closing": lambda p: p[5][1].__setitem__(4, p[5][1][4] + 1),
            "month sum": lambda p: p[6][0].__setitem__(1, p[6][0][1] + 1),
            "month order": lambda p: p[6].reverse(),
            "month format": lambda p: p[6][0].__setitem__(0, "2026-1"),
            "dropped cash flow": lambda p: p[5].pop(),
        }
        for name, edit in edits.items():
            with self.subTest(name):
                changed = json.loads(body)
                edit(changed)
                forged = json.dumps(changed, separators=(",", ":")).encode()
                with self.assertRaises(eir_codec.CorruptSchedule):
                    eir_codec.decode(forged, hashlib.sha256(forged).digest(), *INPUTS)
        self.assertEqual(json.loads(body), parts)

    def forged(self, edit):
        changed = json.loads(stored()[0])
        edit(changed)
        body = json.dumps(changed, separators=(",", ":")).encode()
        return body, hashlib.sha256(body).digest()

    def test_the_monthly_split_is_checked_month_by_month_not_only_in_total(self):
        def shift(p):
            p[6][0][1] += 1
            p[6][1][1] -= 1
        def merge_a_month(p):
            gone = p[6].pop(1)
            p[6][0][1] += gone[1]
        for name, edit in {"one piaster moved": shift, "month merged into the previous": merge_a_month}.items():
            with self.subTest(name), self.assertRaises(eir_codec.CorruptSchedule):
                eir_codec.decode(*self.forged(edit), *INPUTS)

    def test_periods_must_cover_the_contract_span_exactly(self):
        for name, edit in {"extra later month": lambda p: p[6].append(["2027-12", 0]),
                           "labels shifted back": lambda p: [m.__setitem__(0, f"{int(m[0][:4]) - 1}{m[0][4:]}") for m in p[6]],
                           "first month dropped": lambda p: p[6].pop(0)}.items():
            with self.subTest(name), self.assertRaises(eir_codec.CorruptSchedule):
                eir_codec.decode(*self.forged(edit), *INPUTS)

    def test_structurally_short_records_are_corrupt_never_an_index_error(self):
        edits = {"empty cash flow": lambda p: p[5].__setitem__(0, []), "short cash flow": lambda p: p[5].__setitem__(1, [1]),
                 "scalar cash flow": lambda p: p[5].__setitem__(0, 7), "empty month": lambda p: p[6].__setitem__(0, []),
                 "null month": lambda p: p[6].__setitem__(0, None), "short body": lambda p: p.pop(),
                 "dict body": lambda p: p.clear(), "no cash flows": lambda p: p.__setitem__(5, []),
                 "cash flows not a list": lambda p: p.__setitem__(5, 5), "months not a list": lambda p: p.__setitem__(6, None)}
        for name, edit in edits.items():
            with self.subTest(name), self.assertRaises(eir_codec.CorruptSchedule):
                eir_codec.decode(*self.forged(edit), *INPUTS)
        for raw in (b"{}", b"[]", b"null", b"7", b'"x"'):
            with self.subTest(raw), self.assertRaises(eir_codec.CorruptSchedule):
                eir_codec.decode(raw, hashlib.sha256(raw).digest(), *INPUTS)

    def test_digest_size_and_input_mismatches_are_refused(self):
        body, digest = stored()
        for args in ((body[:-1], digest), (body, digest[:-1] + b"x"), (b"x" * (eir_codec.MAX_BODY + 1), digest)):
            with self.subTest(len(args[0])), self.assertRaises(eir_codec.CorruptSchedule):
                eir_codec.decode(*args, *INPUTS)
        with self.assertRaises(eir_codec.CorruptSchedule):
            eir_codec.decode(body, digest, 300000, "2026-01-01", ROWS[:2] + [("2026-04-02", 110001)])

    def test_key_depends_on_every_input_and_the_version(self):
        base = eir_codec.schedule_key(*INPUTS)
        self.assertEqual(base, eir_codec.schedule_key(*INPUTS))
        for other in ((300001, "2026-01-01", ROWS), (300000, "2026-01-02", ROWS), (300000, "2026-01-01", ROWS[:2])):
            self.assertNotEqual(base, eir_codec.schedule_key(*other))
        with patch.object(eir_codec, "VERSION", eir_codec.VERSION + 1):
            self.assertNotEqual(base, eir_codec.schedule_key(*INPUTS))

    def test_body_holds_only_dates_and_integers(self):
        body, _ = stored()
        self.assertRegex(body.decode("ascii"), r'^[\[\]\d",.\-:]+$')


def Decimal_plus(text):
    from decimal import Decimal
    return Decimal(text) * Decimal("1.01")


class StoreFaultTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="morv_eir_"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.path = self.folder / "eir.db"
        self.key = INPUTS

    def fill(self, con):
        body, digest = stored()
        eir_cache.store_many(con, [(eir_codec.schedule_key(*INPUTS), body, digest)], "2026-12-05")

    def test_absent_file_is_a_plain_miss(self):
        store = eir_cache.Store(self.path)
        self.assertIsNone(store.get(self.key))
        self.assertFalse(store.disabled)

    def test_enable_survives_a_file_in_place_of_the_cache_directory(self):
        blocked = self.folder / "cache"
        blocked.write_bytes(b"keep")
        with patch.dict(os.environ, {"MORV_DATA_DIR": str(self.folder)}), \
                patch.object(eir_cache, "STORE", None), patch.object(schedule_cache.SHARED, "store", None):
            eir_cache.enable()
            self.assertIsNone(eir_cache.STORE)
            self.assertIsNone(schedule_cache.SHARED.store)
            self.assertEqual(blocked.read_bytes(), b"keep")
            blocked.unlink()
            try:
                eir_cache.enable()
                self.assertIsNotNone(eir_cache.STORE)
                self.assertIs(schedule_cache.SHARED.store, eir_cache.STORE)
                self.assertEqual(eir_cache.STORE.path, blocked / "eir.db")
            finally:
                eir_cache.disable()

    def test_enable_survives_permission_denied(self):
        with patch.object(eir_cache, "cache_path", side_effect=PermissionError("denied")), \
                patch.object(eir_cache, "STORE", None), patch.object(schedule_cache.SHARED, "store", None):
            eir_cache.enable()
            self.assertIsNone(eir_cache.STORE)
            self.assertIsNone(schedule_cache.SHARED.store)

    def test_permission_denied_checking_file_is_a_temporary_miss(self):
        store = eir_cache.Store(self.path)
        with patch.object(Path, "exists", side_effect=PermissionError("denied")):
            self.assertIsNone(store.get(self.key))
        self.assertFalse(store.disabled)
        self.assertEqual(store.rejected, 0)

    def test_hit_after_the_writer_stored_it(self):
        con = eir_cache.open_writer(self.path)
        self.addCleanup(con.close)
        self.fill(con)
        store = eir_cache.Store(self.path)
        self.addCleanup(store.close)
        self.assertEqual(store.get(self.key), eir.calculate(*INPUTS))
        self.assertEqual(store.get((1, 2)), None)           # malformed key: a miss, not a crash

    def test_damaged_record_is_a_miss_and_does_not_switch_the_store_off(self):
        con = eir_cache.open_writer(self.path)
        self.addCleanup(con.close)
        self.fill(con)
        con.execute("UPDATE eir_schedules SET body = replace(body, '110000', '110001')")
        store = eir_cache.Store(self.path)
        self.addCleanup(store.close)
        self.assertIsNone(store.get(self.key))
        self.assertEqual((store.rejected, store.disabled), (1, False))

    def test_a_structurally_short_record_is_a_miss_that_falls_back_to_direct_computation(self):
        con = eir_cache.open_writer(self.path)
        self.addCleanup(con.close)
        body = json.dumps([eir_codec.VERSION, "2026-01-01", 300000, 30000, "0.1", [[]], []]).encode()
        eir_cache.store_many(con, [(eir_codec.schedule_key(*INPUTS), body, hashlib.sha256(body).digest())])
        store = eir_cache.Store(self.path)
        self.addCleanup(store.close)
        memo = schedule_cache.ScheduleCache(store=store)
        self.assertIsNone(memo.get(self.key))
        self.assertEqual((store.rejected, store.disabled), (1, False))
        with patch.object(store, "_connection", side_effect=IndexError("unexpected")):
            self.assertIsNone(store.get(self.key))

    def test_transient_access_errors_never_disable_the_store(self):
        store = eir_cache.Store(self.path)
        self.path.write_bytes(b"")
        for message in ("database is locked", "database table is locked", "unable to open database file"):
            with self.subTest(message), patch.object(store, "_connection", side_effect=sqlite3.OperationalError(message)):
                self.assertIsNone(store.get(self.key))
                self.assertFalse(store.disabled)

    def test_a_damaged_file_disables_reads_and_is_quarantined_and_rebuilt_by_the_writer(self):
        self.path.write_bytes(b"this is not a sqlite database at all" * 40)
        store = eir_cache.Store(self.path)
        self.assertIsNone(store.get(self.key))
        self.assertTrue(store.disabled)
        con = eir_cache.open_writer(self.path)
        self.addCleanup(con.close)
        self.assertEqual(con.execute("SELECT count(*) FROM eir_schedules").fetchone()[0], 0)
        self.assertEqual(len(list(self.folder.glob("eir.corrupt-*"))), 1)

    def test_quarantined_copies_are_limited(self):
        for _ in range(eir_cache.KEEP_CORRUPT + 3):
            self.path.write_bytes(b"garbage" * 100)
            eir_cache.quarantine(self.path)
            time.sleep(0.002)
        self.assertEqual(len(list(self.folder.glob("eir.corrupt-*"))), eir_cache.KEEP_CORRUPT)

    def test_schema_version_change_clears_old_entries(self):
        con = eir_cache.open_writer(self.path)
        self.fill(con)
        con.close()
        with patch.object(eir_codec, "VERSION", eir_codec.VERSION + 1):
            con = eir_cache.open_writer(self.path)
            self.addCleanup(con.close)
            self.assertEqual(con.execute("SELECT count(*) FROM eir_schedules").fetchone()[0], 0)

    @unittest.skipIf(sys.platform.startswith("win"), "POSIX modes")
    def test_file_and_folder_are_private_to_the_user(self):
        con = eir_cache.open_writer(self.path)
        self.addCleanup(con.close)
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)


class TrimTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="morv_eir_trim_"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.path = self.folder / "eir.db"
        self.con = eir_cache.open_writer(self.path)
        self.addCleanup(self.con.close)

    def put(self, n, used):
        body, digest = stored()
        key = n.to_bytes(32, "big")
        eir_cache.store_many(self.con, [(key, body, digest)], used)
        return key

    def count(self):
        return self.con.execute("SELECT count(*) FROM eir_schedules").fetchone()[0]

    def test_old_unused_entries_go_and_live_or_recent_ones_stay(self):
        old, live_old, recent = self.put(1, "2026-10-01"), self.put(2, "2026-10-01"), self.put(3, "2026-12-01")
        removed = eir_cache.trim(self.con, {live_old}, "2026-12-05", path=self.path)
        self.assertEqual(removed, 1)
        keys = {k for (k,) in self.con.execute("SELECT k FROM eir_schedules")}
        self.assertEqual(keys, {live_old, recent})
        self.assertNotIn(old, keys)

    def test_row_cap_removes_the_least_recently_used(self):
        for n in range(6):
            self.put(n, f"2026-12-0{n + 1}")
        eir_cache.trim(self.con, set(), "2026-12-06", max_rows=4, path=self.path)
        self.assertEqual(self.count(), 4)
        self.assertEqual(self.con.execute("SELECT min(used) FROM eir_schedules").fetchone()[0], "2026-12-03")

    def test_byte_cap_counts_the_wal_and_quarantined_files(self):
        for n in range(200):
            self.put(n, "2026-12-05")
        (self.folder / "eir.corrupt-x.db").write_bytes(b"0" * 50_000)
        self.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = eir_cache.total_bytes(self.path)
        self.assertGreater(before, 50_000)
        eir_cache.trim(self.con, set(), "2026-12-05", max_bytes=before // 2, path=self.path)
        self.assertLessEqual(eir_cache.total_bytes(self.path), before // 2)

    def test_quarantined_copies_go_before_live_rows_when_over_the_byte_cap(self):
        for n in range(20):
            self.put(n, "2026-12-05")
        (self.folder / "eir.corrupt-big.db").write_bytes(b"0" * 300_000)
        self.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        eir_cache.trim(self.con, set(), "2026-12-05", max_bytes=100_000, path=self.path)
        self.assertEqual(self.count(), 20)
        self.assertEqual(list(self.folder.glob("eir.corrupt-*")), [])
        self.assertLessEqual(eir_cache.total_bytes(self.path), 100_000)


class WorkerTest(unittest.TestCase):
    setUp = rcache.ReviewCacheEquivalenceTest.setUp
    contract = rcache.ReviewCacheEquivalenceTest.contract

    def prepare(self):
        self.data = Path(tempfile.mkdtemp(prefix="morv_eir_data_"))
        self.addCleanup(shutil.rmtree, self.data, True)
        patcher = patch.dict(os.environ, {"MORV_DATA_DIR": str(self.data)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(instance_lock.release_all)
        self.db = self.folder / "test.db"
        self.cache = self.data / "cache" / "eir.db"

    def work(self):
        instance_lock.release_all()         # the lock is held until the process ends, as in production
        return eir_worker.run(once=True, db=self.db)

    def entries(self):
        con = sqlite3.connect(self.cache)
        try:
            return con.execute("SELECT count(*) FROM eir_schedules").fetchone()[0]
        finally:
            con.close()

    def test_prepares_every_contract_once_and_never_recomputes_valid_entries(self):
        self.prepare()
        self.assertEqual(self.work(), 0)
        self.assertEqual(self.entries(), len(self.contracts))
        with patch.object(eir, "calculate", wraps=eir.calculate) as calculate:
            self.assertEqual(self.work(), 0)
            self.assertEqual(calculate.call_count, 0)

    def test_stored_schedules_equal_the_computed_ones_and_reports_use_them(self):
        self.prepare()
        self.work()
        store = eir_cache.Store(self.cache)
        self.addCleanup(store.close)
        for cid, financed, start in self.con.execute("SELECT id, financed, contract_date FROM installment_contracts"):
            rows = self.con.execute("SELECT due_date, amount FROM installment_rows WHERE contract_id=? ORDER BY no",
                                    (cid,)).fetchall()
            self.assertEqual(store.get((financed, start, tuple(rows))), eir.calculate(financed, start, rows))
        memo = schedule_cache.ScheduleCache(store=store)
        expected = rcache.R.review(self.con, "2025-12-31", schedule_cache={})
        with patch.object(eir, "calculate", side_effect=AssertionError("computed")):
            self.assertEqual(rcache.R.review(self.con, "2025-12-31", schedule_cache=memo), expected)

    def test_reports_compute_directly_when_cache_cannot_be_enabled(self):
        self.prepare()
        self.cache.parent.write_bytes(b"keep")
        memo = schedule_cache.ScheduleCache()
        with patch.object(eir_cache, "STORE", None), patch.object(schedule_cache, "SHARED", memo):
            eir_cache.enable()
            self.assertIsNone(memo.store)
            expected = rcache.R.review(self.con, "2025-12-31", schedule_cache={})
            with patch.object(eir, "calculate", wraps=eir.calculate) as calculate:
                self.assertEqual(rcache.R.review(self.con, "2025-12-31", schedule_cache=memo), expected)
                self.assertGreater(calculate.call_count, 0)

    def test_a_damaged_entry_is_healed_and_only_it_is_recomputed(self):
        self.prepare()
        self.work()
        con = sqlite3.connect(self.cache)
        con.execute("UPDATE eir_schedules SET body = replace(body, '1', '2') WHERE k = "
                    "(SELECT min(k) FROM eir_schedules)")
        con.commit()
        con.close()
        with patch.object(eir, "calculate", wraps=eir.calculate) as calculate:
            self.work()
            self.assertEqual(calculate.call_count, 1)

    def test_caps_keep_applying_in_a_long_running_worker(self):
        self.prepare()
        instance_lock.release_all()
        cycles = []

        def idle(seconds, parent):
            cycles.append(1)
            for _ in range(3):
                self.contract(1500)             # new contracts keep arriving while the worker idles

        def alive(pid):
            return len(cycles) < 4

        with patch.object(eir_cache, "MAX_ROWS", 5), patch.object(eir_worker, "_sleep", idle), \
                patch.object(eir_worker, "_alive", alive):
            self.assertEqual(eir_worker.run(parent=os.getpid(), poll=0, db=self.db), 0)
        self.assertGreater(len(self.contracts) + 3 * len(cycles), 5)
        self.assertLessEqual(self.entries(), 5)
        self.assertEqual(eir_cache.total_bytes(self.cache), self.cache.stat().st_size)     # no WAL left behind

    def test_a_second_worker_does_nothing_while_one_holds_the_lock(self):
        self.prepare()
        self.assertTrue(instance_lock.acquire(eir_cache.cache_dir(), name="eir-worker.lock"))
        self.assertEqual(eir_worker.run(once=True, db=self.db), 0)
        self.assertFalse(self.cache.exists())

    def test_posting_still_computes_directly_and_ignores_the_cache(self):
        self.prepare()
        schedule_cache.SHARED.store = type("Boom", (), {"get": lambda self, key: (_ for _ in ()).throw(AssertionError)})()
        self.addCleanup(setattr, schedule_cache.SHARED, "store", None)
        with patch.object(eir, "calculate", wraps=eir.calculate) as calculate:
            self.recognise(self.contracts[0], "2025-07", "2025-07-31")
            self.assertGreaterEqual(calculate.call_count, 1)

    recognise = rcache.ReviewCacheEquivalenceTest.recognise

    def test_a_corrupt_cache_file_is_quarantined_by_the_worker(self):
        self.prepare()
        self.cache.parent.mkdir(exist_ok=True)
        self.cache.write_bytes(b"not a database" * 50)
        self.assertEqual(self.work(), 0)
        self.assertEqual(self.entries(), len(self.contracts))
        self.assertEqual(len(list(self.cache.parent.glob("eir.corrupt-*"))), 1)


class ProcessTest(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix="morv_eir_proc_"))
        self.addCleanup(shutil.rmtree, self.data, True)
        self.env = {**os.environ, "MORV_DATA_DIR": str(self.data), "PYTHONUTF8": "1"}

    def launch(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "run.py"), *args], env=self.env, cwd=ROOT,
                              capture_output=True, timeout=60)

    def test_the_helper_flag_runs_before_the_instance_lock_migrations_and_qt(self):
        result = self.launch("--eir-prepare", "--once")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in self.data.rglob("*") if p.is_file()), ["eir-worker.lock"])

    def test_an_orphaned_helper_exits_by_itself(self):
        done = subprocess.Popen([sys.executable, "-c", "pass"])
        done.wait()
        result = self.launch("--eir-prepare", f"--parent={done.pid}")
        self.assertEqual(result.returncode, 0)

    def test_controller_starts_and_stops_the_helper_and_frees_its_lock(self):
        from morv.infra.db.bootstrap import open_main_db
        with patch.dict(os.environ, self.env):
            open_main_db(self.data / "morv_tires.db").close()
            preparer = eir_worker.Preparer([sys.executable, str(ROOT / "run.py")])
            self.assertTrue(preparer.start())
            time.sleep(1.0)
            self.assertTrue(preparer.running)
            process = preparer.process
            preparer.stop()
            self.assertIsNotNone(process.poll())
            self.assertFalse(preparer.running)
            self.assertTrue(instance_lock.acquire(self.data / "cache", name="eir-worker.lock"))
            instance_lock.release_all()

    def test_stop_is_safe_when_never_started_and_when_called_twice(self):
        preparer = eir_worker.Preparer([sys.executable, str(ROOT / "run.py")])
        preparer.stop()
        preparer.stop()

    def test_restore_and_logout_stop_the_helper_before_the_database_closes(self):
        source = (ROOT / "morv/app/main.py").read_text(encoding="utf-8")
        restore = source[source.index("def do_restore"):source.index("def do_logout")]
        self.assertLess(restore.index("_restore_allowed("), restore.index('state["eir"].stop()'))
        self.assertLess(restore.index('state["eir"].stop()'), restore.index('state["con"].close()'))
        self.assertLess(restore.rindex('state["eir"].start()'), restore.index("return\n", restore.index("except")) + 10)
        logout = source[source.index("def do_logout"):source.index("def show_login")]
        self.assertIn('state["eir"].stop()', logout)
        self.assertLess(source.index('state["eir"].stop()', source.index("app.exec()")),
                        source.index('state["con"].close()', source.index("app.exec()")))
        self.assertTrue(re.search(r'if EIR_PREPARE in argv\[1:\]', source))
        self.assertLess(source.index("EIR_PREPARE in argv[1:]"), source.index("instance_lock.acquire"))
        self.assertLess(source.index("EIR_PREPARE in argv[1:]"), source.index("open_main_db("))


if __name__ == "__main__":
    unittest.main()
