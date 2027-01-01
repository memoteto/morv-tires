"""A restore stopped at any step of the swap ends as exactly the old database with its log, or the new one."""
import os
import subprocess
import sys
from pathlib import Path

from morv.infra import backup, customers
from morv.infra.db.bootstrap import open_main_db
from tests.test_backup_crypto import PW
from tests.test_restore_damaged_database import DamagedRestoreBase

ROOT = Path(__file__).resolve().parent.parent

CHILD = """
import os, sys
from pathlib import Path
from morv.infra import backup

data = Path(os.environ["MORV_DATA_DIR"]).resolve()
stop, count = int(sys.argv[2]), [0]


def tick():
    count[0] += 1
    if count[0] == stop:
        os._exit(17)


real_replace, real_dir, real_unlink = os.replace, backup._fsync_dir, Path.unlink


def replace(src, dst):
    tick()
    return real_replace(src, dst)


def fsync_dir(folder):
    tick()
    return real_dir(folder)


def unlink(self, *args, **kwargs):
    if data in Path(os.path.abspath(self)).parents:
        tick()
    return real_unlink(self, *args, **kwargs)


os.replace, backup._fsync_dir, Path.unlink = replace, fsync_dir, unlink
backup.restore_file(data / "morv_tires.db", sys.argv[1], secret=sys.argv[3], recovery=True)
print("EVENTS", count[0])
"""


class InterruptedSwapTest(DamagedRestoreBase):
    def setUp(self):
        super().setUp()
        con = open_main_db(self.live)
        con.execute("PRAGMA wal_autocheckpoint=0")
        customers.create(con, self.admin, customers.Customer(None, "Fake In Log", "01099990003"))
        wal = Path(str(self.live) + "-wal")
        self.old_db = self.live.read_bytes()            # the main file does not hold the newest row yet
        self.old_wal = wal.read_bytes()
        con.close()
        self.reset()

    def reset(self):
        for p in self.dir.glob("morv_tires.db*"):
            p.unlink()
        for p in (self.dir / "backups").glob("damaged_*"):
            p.unlink()
        self.live.write_bytes(self.old_db)
        Path(str(self.live) + "-wal").write_bytes(self.old_wal)

    def names(self):
        con = open_main_db(self.live)
        try:
            return sorted(r[0] for r in con.execute("SELECT name FROM customers"))
        finally:
            con.close()

    def stop_at(self, step):
        env = dict(os.environ, MORV_DATA_DIR=str(self.dir), QT_QPA_PLATFORM="offscreen")
        return subprocess.run([sys.executable, "-B", "-c", CHILD, str(self.source), str(step), PW], env=env,
                              cwd=ROOT, capture_output=True, text=True, timeout=120)

    def leftovers(self):
        return sorted(p.name for p in self.dir.glob("morv_tires.db*")
                      if p.name.endswith((".restore-aside", ".restore-intent")))

    def assert_old_or_new(self, step):
        backup.recover_interrupted_restore(self.live)
        self.assertEqual([], self.leftovers(), f"step {step}: nothing half-done is left")
        wal = Path(str(self.live) + "-wal")
        if self.live.read_bytes() == self.old_db:
            self.assertEqual(self.old_wal, wal.read_bytes(), f"step {step}: the old file keeps its own log")
            self.assertEqual(["Fake After", "Fake Before", "Fake In Log"], self.names(), f"step {step}")
        else:
            self.assertEqual([], [p.name for p in self.dir.glob("morv_tires.db-*")], f"step {step}: no old log beside it")
            self.assertEqual(["Fake Before"], self.names(), f"step {step}")
            self.assertTrue(backup.verify_db_file(self.live)[0], f"step {step}")

    def test_a_stop_at_every_step_of_the_swap_gives_the_old_database_or_the_new_one_never_a_mix(self):
        done = self.stop_at(-1)
        self.assertEqual(0, done.returncode, done.stderr)
        total = int(done.stdout.split("EVENTS")[1])
        self.assertGreater(total, 8)
        outcomes = set()
        for step in range(1, total + 1):
            self.reset()
            stopped = self.stop_at(step)
            self.assertEqual(17, stopped.returncode, f"step {step}: {stopped.stderr[-500:]}")
            self.assert_old_or_new(step)
            outcomes.add("old" if self.names() != ["Fake Before"] else "new")
        self.assertEqual({"old", "new"}, outcomes, "the stops cover both sides of the swap")

    def test_an_old_log_left_beside_the_new_file_is_removed_before_the_database_opens(self):
        done = self.stop_at(-1)
        self.assertEqual(0, done.returncode, done.stderr)
        new_digest = backup._sha256(self.live)
        Path(str(self.live) + "-wal").write_bytes(self.old_wal)         # what a stop right after the swap can leave
        backup._write_intent(self.live, new_digest, ["-wal"])
        self.assertEqual("completed", backup.recover_interrupted_restore(self.live))
        self.assertEqual([], [p.name for p in self.dir.glob("morv_tires.db-*")])
        self.assertEqual(["Fake Before"], self.names())

    def test_start_up_recovers_before_it_looks_at_the_database(self):
        self.stop_at(3)
        con = open_main_db(self.live)                                   # the shared opener recovers first
        con.close()
        self.assertEqual([], self.leftovers())

    def test_a_marker_that_cannot_be_read_stops_start_up_instead_of_guessing(self):
        backup._intent_path(self.live).write_text("{not json", encoding="utf-8")
        with self.assertRaises(backup.BackupError):
            backup.recover_interrupted_restore(self.live)
        self.assertEqual(self.old_db, self.live.read_bytes())


