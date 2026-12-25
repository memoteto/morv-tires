"""A killed process, a full disk or a failing copy never costs the day's earlier backup.

Windows is not run here. What CI must confirm on Windows: the child is killed with os._exit, which stands in
for TerminateProcess; deleting a superseded copy that another program holds open is only logged; the audit
hook reports renames made through Path.replace as os.rename events; a flash pulled out mid-copy is simulated
by moving its folder away (no handle is open then), so a real pull-out is still to be tried by hand.
"""
import errno
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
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
                    if p.name.endswith(".snapshot"):       # SQLite's rollback journal of the interrupted write
                        Path(str(p) + "-journal").write_bytes(b"journal")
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
settings.put(con, "backup.last_test_at", (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S"))
armed = True
backup.run_scheduled(con, "admin", closing=True)
print("EVENTS", count)
"""


def _fingerprint(path: Path) -> tuple:
    return (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())


class KillMatrixTest(test_backup_closing._Closing):
    """Kills the closing backup at every write-side step; after each, the day's copies are whole."""

    def setUp(self):
        super().setUp()
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.flash0 = self.base / "flash0"
        self.flash0.mkdir()
        settings.put(self.con, "backup.usb_dir", str(self.flash0))
        morning = backup.run_scheduled(self.con)                  # the morning: a daily and its flash copy
        self.assertIn("نسخة يومية", morning)
        self.assertIn("نسخة على الفلاشة", morning)
        customers.create(self.con, self.admin, customers.Customer(None, "Fake Afternoon Customer", "01099990001"))
        self.con.close()
        self.pristine = self.base / "pristine"
        shutil.copytree(self.dir, self.pristine)
        self.morning = next((self.pristine / "backups").glob("*.mtb")).name
        self.morning_print = _fingerprint(self.pristine / "backups" / self.morning)
        self.assertEqual(self.morning_print, _fingerprint(self.flash0 / self.morning))
        self.con = open_db(self.dir / "morv_tires.db")        # the base class closes it again

    def _run(self, kill_at: int):
        case = self.base / f"case{kill_at}"
        shutil.copytree(self.pristine, case)
        shutil.copytree(self.flash0, case / "flash")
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
        # A record whose half copy was never created is kept by design (the flash may just be absent)
        found += [r.name for r in (case / "usb-staging").glob("*.json")
                  if (case / "flash" / json.loads(r.read_text(encoding="utf-8"))["name"]).exists()]
        found += [p.name for p in case.glob("morv_tires.db.restore-new*")]
        found += [p.name for p in (case / "tmp").glob("morv_restore_test_*")]
        return sorted(found)

    def _check_after_kill(self, case: Path, k: int) -> tuple[str, str]:
        dek = backup.device_dek(self.con)
        mine = self._published(case / "backups")
        flash = self._published(case / "flash")
        self.assertTrue(mine, f"kill {k}: no daily is left at all")
        self.assertTrue(flash, f"kill {k}: the flash is left without a copy")
        for path in mine + flash:
            self.assertTrue(vault.opens_with(path, dek), f"kill {k}: {path.name} is published but does not read back")
        for folder in (case / "backups", case / "flash"):
            morning = folder / self.morning
            if morning.exists():
                self.assertEqual(self.morning_print, _fingerprint(morning), f"kill {k}: the morning copy was touched")
        live = open_db(case / "morv_tires.db")
        try:
            self.assertEqual("ok", live.execute("PRAGMA integrity_check").fetchone()[0], f"kill {k}")
            self.assertEqual(1, live.execute("SELECT count(*) FROM customers WHERE name=?",
                                             ("Fake Afternoon Customer",)).fetchone()[0], f"kill {k}: live work lost")
        finally:
            live.close()
        names, on_flash = {p.name for p in mine}, {p.name for p in flash}
        self.assertLessEqual(on_flash - {self.morning}, names, f"kill {k}: the flash got a copy that is not published")
        return self._state(names), self._state(on_flash)

    def _state(self, names: set[str]) -> str:
        if names == {self.morning}:
            return "morning_only"
        return "new_only" if self.morning not in names else "both"

    def _recover(self, case: Path, k: int) -> None:
        con = open_db(case / "morv_tires.db")
        try:
            backup.run_scheduled(con)                               # the next start
            self.assertEqual([], self._temp_files(case), f"kill {k}: the next start must sweep the leftovers")
            backup.run_scheduled(con, closing=True)                # and the next closing settles the day
            dek = backup.device_dek(con)
            today = self._dailies()                                 # newest first
            self.assertIn("Fake Afternoon Customer", self._names_in(today[0].path),
                          f"kill {k}: the day's newest copy must hold the shop as it is")
            self.assertLessEqual(len(today), 2, f"kill {k}")
            flash = [b for b in backup.list_backups(case / "flash") if b.kind == "daily"]
            for b in today + flash:
                self.assertTrue(vault.opens_with(b.path, dek), f"kill {k}: {b.path.name}")
            self.assertEqual([today[0].path.name], [b.path.name for b in flash],
                             f"kill {k}: the next closing leaves the flash with the day's newest copy only")
            self.assertEqual([], self._temp_files(case), f"kill {k}")
        finally:
            con.close()

    def test_every_kill_point_leaves_the_morning_copy_or_its_replacement_whole(self):
        case, counted = self._run(0)
        self.assertEqual(0, counted.returncode, counted.stderr)
        total = int(counted.stdout.split("EVENTS")[1])
        self.assertGreater(total, 20, "the closing flow should have many write-side steps")
        seen_here, seen_flash = set(), set()
        for k in range(1, total + 1):
            case, result = self._run(k)
            self.assertEqual(17, result.returncode, f"kill {k} did not happen: {result.stderr}")
            with mock.patch.dict(os.environ, {"MORV_DATA_DIR": str(case), "TMPDIR": str(case / "tmp")}), \
                    mock.patch.object(tempfile, "tempdir", str(case / "tmp")):
                here, flash = self._check_after_kill(case, k)
                seen_here.add(here)
                seen_flash.add(flash)
                self._recover(case, k)
        states = {"morning_only", "both", "new_only"}
        self.assertEqual(states, seen_here, "the matrix must pass through before, during and after the replacement")
        self.assertEqual(states, seen_flash, "and the same on the flash")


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

    def _flash_with_the_morning_copy(self):
        self._morning()
        usb = self.dir / "usb"
        usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(usb))
        self.assertIn("نسخة على الفلاشة", backup.run_scheduled(self.con))
        self._work("Fake Work After The Morning")
        return usb, {p.name: _fingerprint(p) for p in usb.glob("*.mtb")}

    def _off_device(self):
        with mock.patch.object(backup, "same_drive_as_data", return_value=False):
            return backup.off_device_state(self.con)

    def _hidden(self, folder: Path) -> list[str]:
        return sorted(p.name for p in folder.iterdir() if p.name.startswith("."))

    def _records(self) -> list[str]:
        return sorted(p.name for p in (self.dir / "usb-staging").glob("*.json"))

    def _flash_failing(self, fault):
        usb, kept = self._flash_with_the_morning_copy()
        with fault, mock.patch.object(backup.log, "warning"):
            lines = backup.run_scheduled(self.con, closing=True)
        self.assertTrue(any(line.startswith("فشل النسخ إلى الفلاشة") for line in lines), lines)
        self.assertIn("نسخة الإغلاق", lines, "the local copy is still made")
        self.assertEqual(kept, {p.name: _fingerprint(p) for p in usb.glob("*.mtb")}, "the old flash copy is untouched")
        self.assertEqual([], self._hidden(usb), "no staged half copy")
        self.assertEqual([], self._records(), "no stale record")
        self.assertEqual(("warn", backup._USB_FAILED), self._off_device())
        self.assertTrue(vault.opens_with(self._dailies()[0].path, backup.device_dek(self.con)))

    def test_the_flash_is_full_while_copying(self):
        self._flash_failing(mock.patch.object(backup.shutil, "copy2", side_effect=OSError(errno.ENOSPC, "No space left")))

    def test_the_flash_fills_up_with_half_of_the_copy_written(self):
        def half_then_full(src, dst):
            Path(dst).write_bytes(Path(src).read_bytes()[:2000])
            raise OSError(errno.ENOSPC, "No space left on device")

        self._flash_failing(mock.patch.object(backup.shutil, "copy2", half_then_full))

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

    def test_the_copy_on_the_flash_does_not_open(self):
        usb = self.dir / "usb"
        real = vault.opens_with
        unreadable_on_flash = lambda path, dek: False if Path(path).parent == usb else real(path, dek)  # noqa: E731
        self._flash_failing(mock.patch.object(vault, "opens_with", unreadable_on_flash))

    def test_the_flash_keeps_a_torn_copy(self):
        real_copy2 = shutil.copy2

        def torn(src, dst):
            real_copy2(src, dst)
            raw = Path(dst).read_bytes()
            Path(dst).write_bytes(raw[: len(raw) // 2])

        self._flash_failing(mock.patch.object(backup.shutil, "copy2", torn))

    def test_the_flash_returns_other_bytes_than_were_written(self):
        real_copy2 = shutil.copy2

        def flipped(src, dst):
            real_copy2(src, dst)
            raw = bytearray(Path(dst).read_bytes())
            raw[len(raw) // 2] ^= 0xFF
            Path(dst).write_bytes(bytes(raw))

        self._flash_failing(mock.patch.object(backup.shutil, "copy2", flipped))

    def test_the_flash_is_pulled_out_mid_copy_and_plugged_back_later(self):
        usb, kept = self._flash_with_the_morning_copy()
        away = self.dir / "usb-away"

        def pulled(src, dst):
            Path(dst).write_bytes(Path(src).read_bytes()[:2000])
            usb.rename(away)                    # the half copy is closed: nothing holds the folder
            raise OSError(errno.EIO, "The device is not ready")

        with mock.patch.object(backup.shutil, "copy2", pulled), mock.patch.object(backup.log, "warning"):
            lines = backup.run_scheduled(self.con, closing=True)
        self.assertTrue(any(line.startswith("فشل النسخ إلى الفلاشة") for line in lines), lines)
        self.assertIn("نسخة الإغلاق", lines)
        self.assertEqual("warn", self._off_device()[0], "the folder is gone: the owner is told")
        self.assertEqual(kept, {p.name: _fingerprint(p) for p in away.glob("*.mtb")}, "the old flash copy is untouched")
        self.assertEqual(1, len(self._records()), "the half copy on the absent flash is still owned by a record")
        away.rename(usb)                        # plugged back with the half copy still inside
        self.assertEqual(1, len(self._hidden(usb)))
        self.assertEqual(kept, {p.name: _fingerprint(p) for p in usb.glob("*.mtb")})
        self.assertEqual(("warn", backup._USB_FAILED), self._off_device())
        lines = backup.run_scheduled(self.con)
        self.assertTrue(any("تنظيف" in line for line in lines), "the next start sweeps it")
        self.assertIn("نسخة على الفلاشة", lines, "and retries the copy that failed")
        self.assertEqual([], self._hidden(usb))
        self.assertEqual([], self._records())
        retried = self._dailies()[0]
        self.assertEqual({**kept, retried.path.name: _fingerprint(retried.path)},
                         {p.name: _fingerprint(p) for p in usb.glob("*.mtb")}, "the old flash copy is untouched")
        self.assertEqual(("ok", ""), self._off_device())
        lines = backup.run_scheduled(self.con, closing=True)
        self.assertIn("نسخة على الفلاشة", lines)
        newest = self._dailies()[0]
        self.assertEqual([newest.path.name], sorted(p.name for p in usb.glob("*.mtb")))
        self.assertEqual(("ok", ""), self._off_device())

    def test_the_superseded_flash_copy_is_held_open_by_another_program(self):
        usb, kept = self._flash_with_the_morning_copy()
        old = usb / next(iter(kept))
        real_unlink = Path.unlink

        def held(path, *args, **kwargs):
            if path == old:
                raise PermissionError(errno.EACCES, "The process cannot access the file")
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", held), mock.patch.object(backup.log, "warning"):
            lines = backup.run_scheduled(self.con, closing=True)
        self.assertIn("نسخة على الفلاشة", lines)
        newest = self._dailies()[0]
        self.assertEqual(sorted([old.name, newest.path.name]), sorted(p.name for p in usb.glob("*.mtb")),
                         "a second copy of the day is harmless")
        self.assertEqual(kept[old.name], _fingerprint(old))
        self.assertTrue(vault.opens_with(usb / newest.path.name, backup.device_dek(self.con)))
        self.assertEqual(("ok", ""), self._off_device(), "the copy itself succeeded")
        self._work("Fake Work Later")
        self.assertIn("نسخة على الفلاشة", backup.run_scheduled(self.con, closing=True))
        self.assertEqual([self._dailies()[0].path.name], sorted(p.name for p in usb.glob("*.mtb")),
                         "the next closing drops both superseded copies once it can")
