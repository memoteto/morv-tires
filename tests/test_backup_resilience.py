"""A killed process, a full disk or a failing copy never costs the day's earlier backup.

Windows is not run here. What CI must confirm on Windows: the child is killed with os._exit, which stands in
for TerminateProcess; deleting a superseded copy that another program holds open is only logged; the audit
hook reports renames made through Path.replace as os.rename events.
"""
import errno
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from morv.infra import backup, backup_job, customers, settings, vault
from morv.infra.db.connection import open_db
from tests import test_backup_closing, test_backup_crypto

ROOT = Path(__file__).resolve().parent.parent

# Runs the closing backup and dies at the Nth write-side event under the data or flash folder.
# Files that are half written at that moment are torn in two first, as a real kill mid-write would leave them.
KILL_CHILD = """
import os, sys
from datetime import datetime, timedelta
from pathlib import Path
from morv.infra import backup, settings
from morv.infra.db.connection import open_db

data, flash = Path(os.environ["MORV_DATA_DIR"]), Path(os.environ["MORV_FLASH"])
kill_at = int(sys.argv[1])
roots = tuple(os.path.normcase(str(p.resolve())) for p in (data, flash))
WATCHED = {"os.rename", "os.remove", "os.rmdir", "shutil.copyfile"}
armed, count = False, 0


def inside(path):
    try:
        return os.path.normcase(str(Path(os.fsdecode(path)).resolve())).startswith(roots)
    except (TypeError, ValueError, OSError):
        return False


def tear():
    for folder in (data / "backups", flash, data / "tmp"):
        for p in folder.rglob("*"):
            if p.is_file() and (".part" in p.name or ".snapshot" in p.name):
                try:
                    with open(p, "r+b") as f:
                        f.truncate(p.stat().st_size // 2)
                except OSError:
                    pass


def hook(event, args):
    global count
    if not armed:
        return
    if event == "open":
        path, mode, flags = args
        writes = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            mode is None and isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        hit = bool(writes) and inside(path)
    elif event in WATCHED:
        hit = any(inside(a) for a in args[:2] if isinstance(a, (str, bytes, os.PathLike)))
    elif event == "sqlite3.connect":
        hit = inside(args[0])
    else:
        return
    if not hit:
        return
    count += 1
    if kill_at and count == kill_at:
        tear()
        os._exit(17)


sys.addaudithook(hook)
con = open_db(data / "morv_tires.db")
settings.put(con, "backup.usb_dir", str(flash))
settings.put(con, "backup.last_usb_at", (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"))
settings.put(con, "backup.last_test_at", (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S"))
armed = True
backup.run_scheduled(con, "admin", closing=True)
print("EVENTS", count)
"""


def _fingerprint(path: Path) -> tuple:
    return (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())


class KillMatrixTest(test_backup_crypto._Device):
    """Kills the closing backup at every write-side step; after each, the day's copies are whole."""

    def setUp(self):
        super().setUp()
        self.assertIn("نسخة يومية", backup.run_scheduled(self.con))
        customers.create(self.con, self.admin, customers.Customer(None, "Fake Afternoon Customer", "01099990001"))
        self.con.close()
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.pristine = self.base / "pristine"
        shutil.copytree(self.dir, self.pristine)
        self.morning = next((self.pristine / "backups").glob("*.mtb")).name
        self.morning_print = _fingerprint(self.pristine / "backups" / self.morning)
        self.con = open_db(self.dir / "morv_tires.db")        # the base class closes it again

    def _run(self, kill_at: int):
        case = self.base / f"case{kill_at}"
        shutil.copytree(self.pristine, case)
        (case / "flash").mkdir()
        (case / "tmp").mkdir()
        env = dict(os.environ, MORV_DATA_DIR=str(case), MORV_FLASH=str(case / "flash"), QT_QPA_PLATFORM="offscreen",
                   TMPDIR=str(case / "tmp"), TMP=str(case / "tmp"), TEMP=str(case / "tmp"))
        result = subprocess.run([sys.executable, "-c", KILL_CHILD, str(kill_at)], env=env, cwd=ROOT,
                                capture_output=True, text=True, timeout=120)
        return case, result

    def _published(self, folder: Path):
        return sorted(p for p in folder.glob("*.mtb"))

    def _temp_files(self, case: Path):
        found = [p.name for p in (case / "backups").iterdir() if backup._TEMP_NAME.match(p.name)]
        found += [p.name for p in (case / "flash").iterdir() if p.name.startswith(".")]
        found += [p.name for p in case.glob("morv_tires.db.restore-new*")]
        found += [p.name for p in (case / "tmp").glob("morv_restore_test_*")]
        return sorted(found)

    def _check_after_kill(self, case: Path, k: int) -> str:
        dek = backup.device_dek(self.con)
        mine = self._published(case / "backups")
        self.assertTrue(mine, f"kill {k}: no daily is left at all")
        for path in mine + self._published(case / "flash"):
            self.assertTrue(vault.opens_with(path, dek), f"kill {k}: {path.name} is published but does not read back")
        morning = case / "backups" / self.morning
        if morning.exists():
            self.assertEqual(self.morning_print, _fingerprint(morning), f"kill {k}: the morning copy was touched")
        live = open_db(case / "morv_tires.db")
        try:
            self.assertEqual("ok", live.execute("PRAGMA integrity_check").fetchone()[0], f"kill {k}")
            self.assertEqual(1, live.execute("SELECT count(*) FROM customers WHERE name=?",
                                             ("Fake Afternoon Customer",)).fetchone()[0], f"kill {k}: live work lost")
        finally:
            live.close()
        names = {p.name for p in mine}
        if names == {self.morning}:
            return "morning_only"
        return "new_only" if self.morning not in names else "both"

    def _recover(self, case: Path, k: int) -> None:
        con = open_db(case / "morv_tires.db")
        try:
            backup.run_scheduled(con)                               # the next start
            self.assertEqual([], self._temp_files(case), f"kill {k}: the next start must sweep the leftovers")
            backup.run_scheduled(con, closing=True)                # and the next closing settles the day
            self.assertTrue(backup._daily_is_current(con, backup.datetime.now().date()),
                            f"kill {k}: the day's copy must hold the shop as it is")
            dek = backup.device_dek(con)
            today = [b for b in backup.list_backups(case / "backups") if b.kind == "daily"]
            self.assertLessEqual(len(today), 2, f"kill {k}")
            for b in today + backup.list_backups(case / "flash"):
                self.assertTrue(vault.opens_with(b.path, dek), f"kill {k}: {b.path.name}")
            self.assertEqual([], self._temp_files(case), f"kill {k}")
        finally:
            con.close()

    def test_every_kill_point_leaves_the_morning_copy_or_its_replacement_whole(self):
        case, counted = self._run(0)
        self.assertEqual(0, counted.returncode, counted.stderr)
        total = int(counted.stdout.split("EVENTS")[1])
        self.assertGreater(total, 20, "the closing flow should have many write-side steps")
        seen = set()
        for k in range(1, total + 1):
            case, result = self._run(k)
            self.assertEqual(17, result.returncode, f"kill {k} did not happen: {result.stderr}")
            with mock.patch.dict(os.environ, {"MORV_DATA_DIR": str(case), "TMPDIR": str(case / "tmp")}), \
                    mock.patch.object(tempfile, "tempdir", str(case / "tmp")):
                seen.add(self._check_after_kill(case, k))
                self._recover(case, k)
        self.assertEqual({"morning_only", "both", "new_only"}, seen,
                         "the matrix must pass through before, during and after the replacement")


class FullDiskTest(test_backup_closing._Closing):
    """A disk that fills at each step of the closing backup leaves the earlier copy whole and says so."""

    def _closing_with(self, fault, expected: str):
        morning = self._morning()
        before = _fingerprint(morning.path)
        self._work("Fake Work After The Morning")
        with fault, mock.patch.object(backup.log, "warning"):
            lines = backup.run_scheduled(self.con, closing=True)
        self.assertNotIn("نسخة الإغلاق", lines)
        self.assertEqual([morning.path], [b.path for b in self._dailies()], "no new copy may be published")
        self.assertEqual(before, _fingerprint(morning.path))
        self.assertTrue(vault.opens_with(morning.path, backup.device_dek(self.con)))
        self.assertEqual([], self._leftovers(), "no half-made file may be left as a copy")
        level, text = backup.health(self.con)
        self.assertEqual("danger", level)
        self.assertIn(expected, text)
        for raw in ("No space", "Errno", "OSError", "database or disk"):
            self.assertNotIn(raw, text)

    def test_the_snapshot_cannot_be_written(self):
        fault = mock.patch.object(backup, "_snapshot", side_effect=sqlite3.OperationalError("database or disk is full"))
        self._closing_with(fault, backup.CLOSING_DISK_FULL)

    def test_the_encrypted_copy_runs_out_of_room_mid_write(self):
        real_open = open

        def flaky(path, *a, **k):
            f = real_open(path, *a, **k)
            return test_backup_crypto._FlakyWriter(f, 3) if str(path).endswith(".part") else f

        self._closing_with(mock.patch("builtins.open", flaky), backup.CLOSING_DISK_FULL)

    def test_the_encrypted_copy_cannot_be_flushed_to_disk(self):
        fault = mock.patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "No space left on device"))
        self._closing_with(fault, backup.CLOSING_DISK_FULL)

    def test_the_finished_copy_cannot_be_renamed_into_place(self):
        real_replace = Path.replace

        def full(path, target):
            if str(target).endswith("_daily.mtb"):
                raise OSError(errno.ENOSPC, "No space left on device")
            return real_replace(path, target)

        self._closing_with(mock.patch.object(Path, "replace", full), backup.CLOSING_DISK_FULL)

    def test_the_new_copy_fails_its_own_check(self):
        fault = mock.patch.object(backup, "verify_db_file", return_value=(False, "فحص السلامة فشل: raw detail"))
        self._closing_with(fault, backup.CLOSING_FAILED)

    def test_the_new_copy_does_not_read_back(self):
        self._closing_with(mock.patch.object(vault, "opens_with", return_value=False), backup.CLOSING_FAILED)

    def test_a_mark_that_cannot_be_read_still_gets_the_shop_its_copy(self):
        morning = self._morning()
        self._work("Fake Work After The Morning")
        with mock.patch.object(backup, "_data_mark", side_effect=sqlite3.OperationalError("database is locked")), \
                mock.patch.object(backup.log, "warning"):
            lines = backup.run_scheduled(self.con, closing=True)
        self.assertIn("نسخة الإغلاق", lines, "when it cannot be told whether the shop changed, the copy is taken")
        now = self._dailies()
        self.assertEqual(1, len(now))
        self.assertNotEqual(morning.path, now[0].path)
        self.assertTrue(vault.opens_with(now[0].path, backup.device_dek(self.con)))
        self.assertNotEqual("danger", backup.health(self.con)[0])

    def test_an_unexpected_error_inside_the_daily_step_is_reported_by_the_real_job(self):
        morning = self._morning()
        before = _fingerprint(morning.path)
        with mock.patch.object(backup, "_daily_step", side_effect=RuntimeError("internal detail")), \
                mock.patch.object(backup_job.log, "warning"):
            job = backup_job.ClosingBackup("admin", limit=10)
            job.start()
            while not job.wait(0.02):
                pass
        self.assertFalse(job.timed_out)
        self.assertEqual(before, _fingerprint(morning.path))
        level, text = backup.health(self.con)
        self.assertEqual("danger", level)
        self.assertIn(backup.CLOSING_FAILED, text)
        self.assertNotIn("internal detail", text)


class FlashFailureTest(test_backup_closing._Closing):
    """The off-device copy fails at each of its steps: the older flash copy stays, nothing half-made is left."""

    def _flash_failing(self, fault):
        self._morning()
        usb = self.dir / "usb"
        usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(usb))
        self.assertIn("نسخة على الفلاشة", backup.run_scheduled(self.con))
        kept = {p.name: _fingerprint(p) for p in usb.glob("*.mtb")}
        self._work("Fake Work After The Morning")
        settings.put(self.con, "backup.last_usb_at", (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"))
        with fault, mock.patch.object(backup.log, "warning"):
            lines = backup.run_scheduled(self.con, closing=True)
        self.assertTrue(any(line.startswith("فشل النسخ إلى الفلاشة") for line in lines), lines)
        self.assertIn("نسخة الإغلاق", lines, "the local copy is still made")
        self.assertEqual(kept, {p.name: _fingerprint(p) for p in usb.glob("*.mtb")}, "the old flash copy is untouched")
        self.assertEqual([], sorted(p.name for p in usb.iterdir() if p.name.startswith(".")), "no staged half copy")
        self.assertEqual([], sorted(p.name for p in (self.dir / "usb-staging").glob("*.json")), "no stale record")
        with mock.patch.object(backup, "same_drive_as_data", return_value=False):
            level, text = backup.off_device_state(self.con)
        self.assertEqual("warn", level)
        self.assertEqual(backup._USB_FAILED, text)

    def test_the_flash_is_full_while_copying(self):
        self._flash_failing(mock.patch.object(backup.shutil, "copy2", side_effect=OSError(errno.ENOSPC, "No space left")))

    def test_the_flash_refuses_the_final_rename(self):
        real_replace = os.replace

        def refuse(src, dst):
            if "usb" in str(dst):
                raise OSError(errno.ENOSPC, "No space left")
            return real_replace(src, dst)

        self._flash_failing(mock.patch.object(os, "replace", refuse))

    def test_the_flash_is_pulled_out_after_the_copy_started(self):
        def vanish(src, dst):
            raise OSError(errno.EIO, "The device is not ready")

        self._flash_failing(mock.patch.object(backup.shutil, "copy2", vanish))
