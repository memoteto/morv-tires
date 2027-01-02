"""Closing backup: every closing takes a fresh verified daily; a failure leaves the old copy whole."""
import errno
import hashlib
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from morv.core import security
from morv.infra import backup, backup_job, backup_status, customers, settings, vault
from tests import test_backup_crypto, test_ui_phase1
from tests.qt_app import own_widget, require_qt
from tests.test_backup_crypto import PW


def _digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _program_ends(*args, **kwargs):
    raise SystemExit                    # a thread that ends this way writes nothing more, like a program that exits


class _Closing(test_backup_crypto._Device):
    def _work(self, name: str) -> None:
        self._n = getattr(self, "_n", 0) + 1
        customers.create(self.con, self.admin, customers.Customer(None, name, f"0109999{self._n:04d}"))

    def _dailies(self):
        return [b for b in backup.list_backups() if b.kind == "daily"]

    def _names_in(self, path: Path) -> set[str]:
        out = self.dir / "peek.db"
        vault.open_vault(path, out, secret=PW)
        peek = sqlite3.connect(out)
        try:
            return {r[0] for r in peek.execute("SELECT name FROM customers")}
        finally:
            peek.close()
            for f in (out, Path(f"{out}-wal"), Path(f"{out}-shm")):
                f.unlink(missing_ok=True)

    def _leftovers(self):
        return sorted(p.name for p in (self.dir / "backups").iterdir() if backup._TEMP_NAME.match(p.name))

    def _morning(self):
        self.assertIn("نسخة يومية", backup.run_scheduled(self.con))
        return self._dailies()[0]


class ClosingRefreshTest(_Closing):
    def test_closing_replaces_the_morning_daily_with_a_fresh_one_that_holds_the_afternoon_work(self):
        morning = self._morning()
        self._work("Fake Afternoon Customer")
        lines = backup.run_scheduled(self.con, closing=True)
        self.assertIn("نسخة الإغلاق", lines)
        now = self._dailies()
        self.assertEqual(1, len(now), "the fresh copy replaces the day's daily, it does not add one")
        self.assertNotEqual(morning.path, now[0].path)
        self.assertFalse(morning.path.exists())
        self.assertIn("Fake Afternoon Customer", self._names_in(now[0].path))
        self.assertTrue(vault.opens_with(now[0].path, backup.device_dek(self.con)))

    def test_closing_takes_a_fresh_copy_even_when_nothing_changed(self):
        morning = self._morning()
        self.assertIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        now = self._dailies()
        self.assertEqual(1, len(now), "the fresh copy replaces the day's daily, it does not add one")
        self.assertNotEqual(morning.path, now[0].path)
        self.assertFalse(morning.path.exists())
        self.assertTrue(vault.opens_with(now[0].path, backup.device_dek(self.con)))

    def test_every_closing_of_the_day_replaces_the_copy_and_the_day_keeps_one_daily(self):
        self._morning()
        seen = []
        for name in ("Fake One", "Fake Two", None):
            if name:
                self._work(name)
            self.assertIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
            self.assertEqual(1, len(self._dailies()))
            seen.append(self._dailies()[0].path)
        self.assertEqual(3, len(set(seen)), "each closing makes a new file")
        self.assertTrue({"Fake One", "Fake Two"} <= self._names_in(seen[-1]))

    def test_the_retention_window_keeps_every_earlier_day(self):
        folder = self.dir / "backups"
        folder.mkdir(exist_ok=True)
        for age in range(1, backup.KEEP_DAILY):
            when = datetime.now() - timedelta(days=age)
            (folder / f"morv_tires_{when:%Y%m%d_%H%M%S}_000000_daily.mtb").write_bytes(b"x")
        self._morning()
        self.assertEqual(backup.KEEP_DAILY, len(self._dailies()))
        self._work("Fake Late Work")
        backup.run_scheduled(self.con, closing=True)
        self.assertEqual(backup.KEEP_DAILY, len(self._dailies()), "replacing today's copy must not cost another day")

    def test_the_first_copy_of_the_day_at_closing_is_the_ordinary_daily(self):
        lines = backup.run_scheduled(self.con, closing=True)
        self.assertIn("نسخة يومية", lines)
        self.assertEqual(1, len(self._dailies()))


class ClosingFailureTest(_Closing):
    def _failing(self, make_error):
        """Fails the new copy the way a disk would, once the morning copy exists."""
        morning = self._morning()
        before = _digest(morning.path)
        self._work("Fake Work After The Morning")
        with mock.patch.object(vault, "seal", side_effect=make_error), \
                mock.patch.object(backup.log, "warning"):
            lines = backup.run_scheduled(self.con, closing=True)
        return morning, before, lines

    def _assert_old_copy_whole(self, morning, before):
        self.assertEqual([morning.path], [b.path for b in self._dailies()])
        self.assertEqual(before, _digest(morning.path), "the earlier daily must be untouched")
        self.assertTrue(vault.opens_with(morning.path, backup.device_dek(self.con)))
        self.assertEqual([], self._leftovers(), "no half-made file may stay behind")

    def test_a_full_disk_leaves_the_morning_copy_whole_and_says_so_plainly(self):
        morning, before, lines = self._failing(OSError(errno.ENOSPC, "No space left on device"))
        self.assertTrue(any(line.startswith("فشلت النسخة اليومية") for line in lines), lines)
        self._assert_old_copy_whole(morning, before)
        level, text = backup.health(self.con)
        self.assertEqual("danger", level)
        self.assertIn(backup.CLOSING_DISK_FULL, text)
        for raw in ("No space", "Errno", "28", "OSError"):
            self.assertNotIn(raw, text, "the alert must not carry the raw error")

    def test_any_other_failure_is_reported_plainly_too(self):
        morning, before, _ = self._failing(vault.VaultError("secret internal detail"))
        self._assert_old_copy_whole(morning, before)
        level, text = backup.health(self.con)
        self.assertEqual("danger", level)
        self.assertIn(backup.CLOSING_FAILED, text)
        self.assertNotIn("secret internal detail", text)

    def test_a_copy_that_does_not_read_back_is_never_published(self):
        morning = self._morning()
        before = _digest(morning.path)
        self._work("Fake Work After The Morning")
        with mock.patch.object(vault, "opens_with", return_value=False), mock.patch.object(backup.log, "warning"):
            backup.run_scheduled(self.con, closing=True)
        self._assert_old_copy_whole(morning, before)
        self.assertEqual("danger", backup.health(self.con)[0])

    def test_a_failed_closing_is_retried_by_the_next_one_and_the_alert_clears(self):
        morning, before, _ = self._failing(OSError(errno.ENOSPC, "No space left on device"))
        self.assertEqual("danger", backup.health(self.con)[0])
        self.assertIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        self.assertNotEqual("danger", backup.health(self.con)[0])
        self.assertEqual(1, len(self._dailies()))

    def _failed_closing(self):
        morning = self._morning()
        self._work("Fake Work After The Morning")
        with mock.patch.object(vault, "seal", side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                mock.patch.object(backup.log, "warning"):
            backup.run_scheduled(self.con, closing=True)
        self.assertEqual("danger", backup.health(self.con)[0])
        return morning

    def _assert_retried_at_start(self, morning):
        lines = backup.run_scheduled(self.con)             # the program is started again the same day
        self.assertIn("نسخة الإغلاق", lines)
        self.assertNotEqual("danger", backup.health(self.con)[0])
        now = self._dailies()
        self.assertEqual(1, len(now), "the retried copy replaces the day's daily, it does not add one")
        self.assertNotEqual(morning.path, now[0].path)
        self.assertFalse(morning.path.exists())
        self.assertIn("Fake Work After The Morning", self._names_in(now[0].path))
        self.assertNotIn("نسخة الإغلاق", backup.run_scheduled(self.con), "a retry that worked is not repeated")
        self.assertEqual(1, len(self._dailies()))

    def test_a_failed_closing_is_retried_at_the_next_start_of_the_same_day(self):
        morning = self._failed_closing()
        self._assert_retried_at_start(morning)

    def test_a_failure_row_that_cannot_be_written_still_leaves_the_retry_marker(self):
        self._morning()
        self._work("Fake Work After The Morning")
        with mock.patch.object(backup, "_record_run", side_effect=sqlite3.OperationalError("locked")):
            with self.assertRaises(sqlite3.OperationalError):
                backup.record_closing_failure(self.con)
        self.assertTrue(settings.get(self.con, backup._CLOSING_FAILED_AT, ""))

    def _failed_rows(self):
        return self.con.execute("SELECT count(*) FROM backup_runs WHERE status='failed'").fetchone()[0]

    def test_an_interrupted_failure_note_keeps_the_retry_marker(self):
        self._morning()
        with mock.patch.object(backup, "_record_run", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                backup.record_closing_failure(self.con)
        self.assertTrue(settings.get(self.con, backup._CLOSING_FAILED_AT, ""))
        self.assertFalse(self.con.in_transaction)

    def test_a_failure_note_writes_the_marker_and_its_row(self):
        self._morning()
        rows = self._failed_rows()
        backup.record_closing_failure(self.con)
        self.assertTrue(settings.get(self.con, backup._CLOSING_FAILED_AT, ""))
        self.assertEqual(rows + 1, self._failed_rows())

    def test_a_failed_closing_copy_interrupted_while_noting_its_row_keeps_the_retry_marker(self):
        morning = self._morning()
        self._work("Fake Work After The Morning")
        with mock.patch.object(vault, "seal", side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                mock.patch.object(backup, "_record_run", side_effect=SystemExit), \
                mock.patch.object(backup.log, "warning"):
            with self.assertRaises(SystemExit):
                backup.run_scheduled(self.con, closing=True)
        self.assertTrue(settings.get(self.con, backup._CLOSING_FAILED_AT, ""))
        self._assert_retried_at_start(morning)

    def _cut_closing_at(self, owner, name, only_key=None):
        """The program ends inside the closing copy at one step; the next start must still retake it."""
        morning = self._morning()
        self._work("Fake Work After The Morning")
        real = getattr(owner, name)

        def cut(*args, **kwargs):
            if only_key is not None and args[1:2] != (only_key,):
                return real(*args, **kwargs)
            raise SystemExit

        with mock.patch.object(owner, name, cut), mock.patch.object(backup.log, "warning"):
            with self.assertRaises(SystemExit):
                backup.run_scheduled(self.con, closing=True)
        self.assertTrue(settings.get(self.con, backup._CLOSING_FAILED_AT, ""))
        lines = backup.run_scheduled(self.con)
        self.assertIn("نسخة الإغلاق", lines)
        newest = self._dailies()[0]
        self.assertIn("Fake Work After The Morning", self._names_in(newest.path))
        self.assertNotEqual(morning.path, newest.path)
        self.assertEqual("", settings.get(self.con, backup._CLOSING_FAILED_AT, ""))

    def test_a_closing_cut_off_before_the_snapshot_is_retried(self):
        self._cut_closing_at(backup, "_snapshot")

    def test_a_closing_cut_off_while_sealing_is_retried(self):
        self._cut_closing_at(vault, "seal")

    def test_a_closing_cut_off_after_the_copy_was_published_is_retried(self):
        self._cut_closing_at(backup, "_record")

    def test_a_closing_cut_off_before_the_day_is_marked_done_is_retried(self):
        self._cut_closing_at(backup, "_put_backup_status", "backup.last_daily_at")

    def test_a_retry_that_fails_again_is_tried_again_at_the_next_start(self):
        morning = self._failed_closing()
        with mock.patch.object(vault, "seal", side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                mock.patch.object(backup.log, "warning"):
            lines = backup.run_scheduled(self.con)
        self.assertTrue(any(line.startswith("فشلت النسخة اليومية") for line in lines), lines)
        self.assertEqual("danger", backup.health(self.con)[0])
        self.assertEqual([morning.path], [b.path for b in self._dailies()])
        self._assert_retried_at_start(morning)

    def test_a_closing_cut_off_at_its_limit_is_retried_at_the_next_start(self):
        morning = self._morning()
        self._work("Fake Work After The Morning")
        release = threading.Event()
        self.addCleanup(ClosingJobTest._join_job, self)
        self.addCleanup(release.set)

        def stuck(con, username=None, *, closing=False, settled=None):
            release.wait(20)
            return []

        with mock.patch.object(backup, "run_scheduled", stuck):
            job = backup_job.ClosingBackup("admin", limit=0.2)
            job.start()
            began = time.monotonic()
            while not job.wait(0.02):
                self.assertLess(time.monotonic() - began, 5)
        self.assertEqual("danger", backup.health(self.con)[0])
        self._assert_retried_at_start(morning)

    def test_a_closing_job_that_crashed_is_retried_at_the_next_start(self):
        morning = self._morning()
        self._work("Fake Work After The Morning")
        with mock.patch.object(backup, "run_scheduled", side_effect=RuntimeError("boom internal detail")), \
                mock.patch.object(backup_job.log, "warning"):
            job = backup_job.ClosingBackup("admin", limit=5)
            job.start()
            job._done.wait(5)
        self.assertEqual("danger", backup.health(self.con)[0])
        self._assert_retried_at_start(morning)

    def test_a_start_after_a_good_closing_takes_no_second_copy(self):
        self._morning()
        self.assertIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        kept = [b.path for b in self._dailies()]
        lines = backup.run_scheduled(self.con)
        self.assertNotIn("نسخة الإغلاق", lines)
        self.assertNotIn("نسخة يومية", lines)
        self.assertEqual(kept, [b.path for b in self._dailies()])

    def test_an_old_copy_that_cannot_be_deleted_is_harmless(self):
        morning = self._morning()
        self._work("Fake Work After The Morning")
        real_unlink = Path.unlink

        def held(path, *a, **k):
            if path == morning.path:
                raise PermissionError(errno.EACCES, "in use by another program")
            return real_unlink(path, *a, **k)

        with mock.patch.object(Path, "unlink", held), mock.patch.object(backup.log, "warning"):
            self.assertIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        self.assertEqual(2, len(self._dailies()), "both copies stay; neither is lost")
        for b in self._dailies():
            self.assertTrue(vault.opens_with(b.path, backup.device_dek(self.con)))
        self.assertIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        self.assertEqual(1, len(self._dailies()), "the next closing drops both superseded copies once it can")


class ClosingFlashTest(_Closing):
    def _flash(self):
        usb = self.dir / "usb"
        usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(usb))
        return usb

    def test_a_flash_plugged_in_only_at_closing_gets_the_fresh_verified_copy(self):
        self._morning()
        self._work("Fake Work After The Morning")
        usb = self._flash()
        lines = backup.run_scheduled(self.con, closing=True)
        self.assertIn("نسخة الإغلاق", lines)
        self.assertIn("نسخة على الفلاشة", lines)
        newest = self._dailies()[0]
        copied = usb / newest.path.name
        self.assertEqual(_digest(newest.path), _digest(copied))
        self.assertTrue(vault.opens_with(copied, backup.device_dek(self.con)))
        self.assertIn("Fake Work After The Morning", self._names_in(copied))

    def test_a_flash_holding_the_morning_copy_is_updated_at_closing(self):
        morning = self._morning()
        usb = self._flash()
        self.assertIn("نسخة على الفلاشة", backup.run_scheduled(self.con))
        self.assertEqual([morning.path.name], sorted(p.name for p in usb.glob("*.mtb")))
        self._work("Fake Work After The Morning")
        lines = backup.run_scheduled(self.con, closing=True)
        self.assertIn("نسخة الإغلاق", lines)
        self.assertIn("نسخة على الفلاشة", lines)
        newest = self._dailies()[0]
        self.assertEqual([newest.path.name], sorted(p.name for p in usb.glob("*.mtb")),
                         "the flash holds the day's one daily: the closing copy")
        self.assertEqual(_digest(newest.path), _digest(usb / newest.path.name))
        self.assertTrue(vault.opens_with(usb / newest.path.name, backup.device_dek(self.con)))
        self.assertIn("Fake Work After The Morning", self._names_in(usb / newest.path.name))
        self.assertEqual([], sorted(p.name for p in usb.iterdir() if p.name.startswith(".")), "no staged file left")

    def test_only_the_same_day_daily_on_the_flash_is_replaced(self):
        self._morning()
        usb = self._flash()
        backup.run_scheduled(self.con)
        yesterday = datetime.now() - timedelta(days=1)
        kept = {
            f"morv_tires_{yesterday:%Y%m%d_%H%M%S}_000001_daily.mtb": b"yesterday's daily",
            f"morv_tires_{datetime.now():%Y%m%d_%H%M%S}_000002_manual.mtb": b"a manual copy of today",
            "notes.txt": b"the owner's own file",
            "morv_tires_20261399_000000_1_daily.mtb": b"a name with no real date",
        }
        for name, content in kept.items():
            (usb / name).write_bytes(content)
        self._work("Fake Work After The Morning")
        backup.run_scheduled(self.con, closing=True)
        for name, content in kept.items():
            self.assertEqual(content, (usb / name).read_bytes(), f"{name} must stay as it was")
        today = [b for b in backup.list_backups(usb) if b.kind == "daily" and b.at.date() == datetime.now().date()]
        self.assertEqual([self._dailies()[0].path.name], [b.path.name for b in today], "only the closing copy is left")

    def test_a_same_day_flash_file_that_is_not_ours_is_never_removed(self):
        morning = self._morning()
        usb = self._flash()
        backup.run_scheduled(self.con)
        day = f"{datetime.now():%Y%m%d}"
        garbage = usb / f"morv_tires_{day}_000001_000001_daily.mtb"
        garbage.write_bytes(b"MORVBK1\nnot a copy of this shop" * 100)
        other_dek, other_ring = vault.new_keyring("Other-Shop-Pass-2026", security.new_recovery_key())
        plain = self.dir / "other-shop.db"
        plain.write_bytes(b"SQLite format 3\0" + b"x" * 4000)
        foreign = usb / f"morv_tires_{day}_000002_000002_daily.mtb"
        vault.seal(plain, foreign, other_dek, other_ring, {"kind": "daily"})
        planted = {p_: p_.read_bytes() for p_ in (garbage, foreign)}
        self._work("Fake Work After The Morning")
        self.assertIn("نسخة على الفلاشة", backup.run_scheduled(self.con, closing=True))
        for path, content in planted.items():
            self.assertEqual(content, path.read_bytes(), f"{path.name} is not ours: it must stay as it was")
        self.assertFalse((usb / morning.path.name).exists(), "the shop's own morning copy is still replaced")
        self.assertTrue((usb / self._dailies()[0].path.name).exists())

    def test_the_flash_copy_is_read_back_before_the_rename_and_the_old_one_goes_last(self):
        morning = self._morning()
        usb = self._flash()
        backup.run_scheduled(self.con)
        old = usb / morning.path.name
        self._work("Fake Work After The Morning")
        events = []
        real_opens, real_replace, real_unlink = vault.opens_with, backup.os.replace, Path.unlink

        def opens(path, dek):
            if Path(path).parent == usb:
                events.append(("read back", Path(path).name.endswith(".part")))
            return real_opens(path, dek)

        def replace(src, dst, **kw):
            if Path(dst).parent == usb:
                events.append(("rename", old.exists()))
            return real_replace(src, dst, **kw)

        def unlink(path, *a, **kw):
            if Path(path) == old:
                events.append(("remove old", any(p.name != old.name for p in usb.glob("*.mtb"))))
            return real_unlink(path, *a, **kw)

        with mock.patch.object(vault, "opens_with", opens), mock.patch.object(backup.os, "replace", replace), \
                mock.patch.object(Path, "unlink", unlink):
            backup.run_scheduled(self.con, closing=True)
        self.assertEqual([("read back", True), ("rename", True), ("remove old", True)],
                         [e for e in events if e[0] != "read back" or e[1]],
                         "verify the staged file, rename it in, only then remove the old copy")

    def test_a_same_day_flash_file_newer_than_the_copy_is_never_removed(self):
        morning = self._morning()
        usb = self._flash()
        newer = usb / f"morv_tires_{morning.at:%Y%m%d_%H%M%S}_999999_daily.mtb"
        newer.write_bytes(b"a later daily of the same day")
        with mock.patch.object(vault, "seal", side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                mock.patch.object(backup.log, "warning"):
            backup.run_scheduled(self.con, closing=True)           # the local copy fails; the flash gets the morning one
        self.assertEqual(b"a later daily of the same day", newer.read_bytes())
        self.assertTrue((usb / morning.path.name).exists())

    def test_the_ordinary_scheduled_run_still_copies_to_the_flash_once_a_day(self):
        self._morning()
        usb = self._flash()
        self.assertIn("نسخة على الفلاشة", backup.run_scheduled(self.con))
        kept = {p.name: _digest(p) for p in usb.glob("*.mtb")}
        self.assertNotIn("نسخة على الفلاشة", backup.run_scheduled(self.con))
        self.assertEqual(kept, {p.name: _digest(p) for p in usb.glob("*.mtb")})

    def test_a_copy_that_failed_verification_never_reaches_the_flash(self):
        morning = self._morning()
        self._work("Fake Work After The Morning")
        usb = self._flash()
        real = vault.opens_with
        # The copy just written (still a part file) fails its read-back; copies already published open as usual
        local_fails = lambda path, dek: (  # noqa: E731
            False if Path(path).parent == self.dir / "backups" and Path(path).name.endswith(".part") else real(path, dek))
        with mock.patch.object(vault, "opens_with", local_fails), mock.patch.object(backup.log, "warning"):
            lines = backup.run_scheduled(self.con, closing=True)
        self.assertNotIn("نسخة الإغلاق", lines)
        self.assertEqual([morning.path.name], sorted(p.name for p in usb.glob("*.mtb")),
                         "only the verified morning copy may be carried off the machine")
        self.assertEqual([], sorted(p.name for p in usb.iterdir() if p.name.startswith(".")))

    def test_a_failed_flash_copy_is_shown_by_the_health_check_and_leaves_the_old_flash_copy(self):
        self._morning()
        usb = self._flash()
        self.assertIn("نسخة على الفلاشة", backup.run_scheduled(self.con))
        kept = {p.name: _digest(p) for p in usb.glob("*.mtb")}
        self._work("Fake Work After The Morning")
        with mock.patch.object(backup.shutil, "copy2", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            lines = backup.run_scheduled(self.con, closing=True)
        self.assertTrue(any(line.startswith("فشل النسخ إلى الفلاشة") for line in lines), lines)
        self.assertEqual(kept, {p.name: _digest(p) for p in usb.glob("*.mtb")}, "the earlier flash copy is untouched")
        self.assertEqual([], sorted(p.name for p in usb.iterdir() if p.name.startswith(".")), "no staged half copy")
        with mock.patch.object(backup, "same_drive_as_data", return_value=False):
            level, text = backup.off_device_state(self.con)
        self.assertEqual("warn", level)
        self.assertNotIn("No space", text)


class ClosingFlashFailureTest(_Closing):
    def setUp(self):
        super().setUp()
        drive = mock.patch.object(backup, "same_drive_as_data", return_value=False)
        drive.start()
        self.addCleanup(drive.stop)
        self.usb = self.dir / "usb"
        self.usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(self.usb))
        self.addCleanup(ClosingJobTest._join_job, self)

    def _morning_on_flash(self):
        self._morning()                                     # the first start of the day also copies to the flash
        self.assertEqual(("ok", ""), backup.off_device_state(self.con))
        self.assertEqual(1, len(list(self.usb.glob("*.mtb"))))

    def _assert_shown_as_failed(self):
        self.assertEqual(("warn", backup._USB_FAILED), backup.off_device_state(self.con))
        self.assertEqual("warn", backup.health(self.con)[0])
        lines = backup_status.snapshot(self.con).lines
        self.assertIn("النسخ الخارجي: " + backup._USB_FAILED, lines)
        self.assertNotIn("النسخ الخارجي: النسخة المسجّلة موجودة", lines)

    def _hold(self, then):
        """A stand-in that stays inside the closing job until released; `then` says how it goes on."""
        entered, release = threading.Event(), threading.Event()

        def held(*args, **kwargs):
            entered.set()
            release.wait(20)
            return then(*args, **kwargs)

        self.addCleanup(release.set)
        return entered, release, held

    def _closing_cut_off_in(self, entered):
        job = backup_job.ClosingBackup("admin", limit=30)
        job.start()
        self.assertTrue(entered.wait(10), "the job must reach the step under test")
        job._limit = 0.0                                    # the limit ends while that step is still running
        began = time.monotonic()
        while not job.wait(0.02):
            self.assertLess(time.monotonic() - began, 5, "the wait must end by itself")
        self.assertTrue(job.timed_out)
        return job

    def test_a_failed_flash_copy_at_closing_is_retried_at_the_next_start(self):
        self._morning_on_flash()
        self._work("Fake Work After The Morning")
        with mock.patch.object(backup.shutil, "copy2", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            lines = backup.run_scheduled(self.con, closing=True)
        self.assertTrue(any(line.startswith("فشل النسخ إلى الفلاشة") for line in lines), lines)
        self._assert_shown_as_failed()
        lines = backup.run_scheduled(self.con)                     # the program is started again the same day
        self.assertIn("نسخة على الفلاشة", lines)
        self.assertEqual(("ok", ""), backup.off_device_state(self.con))
        newest = self._dailies()[0]
        self.assertEqual(_digest(newest.path), _digest(self.usb / newest.path.name))
        self.assertNotIn("نسخة على الفلاشة", backup.run_scheduled(self.con), "a retry that worked is not repeated")

    def test_a_closing_retaken_at_the_next_start_also_refreshes_the_flash(self):
        self._morning_on_flash()
        self._work("Fake Work After The Morning")
        with mock.patch.object(vault, "seal", side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                mock.patch.object(backup.log, "warning"):
            backup.run_scheduled(self.con, closing=True)       # the local copy fails; the flash gets the morning one again
        lines = backup.run_scheduled(self.con)                  # the program is started again the same day
        self.assertIn("نسخة الإغلاق", lines)
        self.assertIn("نسخة على الفلاشة", lines)
        newest = self._dailies()[0]
        self.assertEqual(_digest(newest.path), _digest(self.usb / newest.path.name))
        self.assertEqual(1, len(list(self.usb.glob("*.mtb"))), "the flash keeps one copy of the day")

    def test_a_flash_retry_that_fails_again_is_tried_again_at_the_next_start(self):
        self._morning_on_flash()
        with mock.patch.object(backup.shutil, "copy2", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            backup.run_scheduled(self.con, closing=True)
            lines = backup.run_scheduled(self.con)
        self.assertTrue(any(line.startswith("فشل النسخ إلى الفلاشة") for line in lines), lines)
        self._assert_shown_as_failed()
        self.assertIn("نسخة على الفلاشة", backup.run_scheduled(self.con))
        self.assertEqual(("ok", ""), backup.off_device_state(self.con))

    def test_the_closing_limit_ending_during_the_flash_copy_goes_on_record_and_is_retried(self):
        self._morning_on_flash()
        self._work("Fake Work After The Morning")
        entered, release, held = self._hold(_program_ends)
        with mock.patch.object(backup.shutil, "copy2", held), \
                mock.patch.object(threading, "excepthook", lambda args: None):
            job = self._closing_cut_off_in(entered)
            self._assert_shown_as_failed()
            release.set()                                   # the program is gone: the copy never finishes
            self.assertTrue(job._done.wait(10))
        self._assert_shown_as_failed()
        lines = backup.run_scheduled(self.con)              # the next start
        self.assertIn("نسخة على الفلاشة", lines)
        self.assertEqual(("ok", ""), backup.off_device_state(self.con))
        newest = self._dailies()[0]
        self.assertEqual(_digest(newest.path), _digest(self.usb / newest.path.name))

    def test_a_flash_copy_that_still_finishes_after_the_limit_is_not_left_marked_failed(self):
        self._morning_on_flash()
        self._work("Fake Work After The Morning")
        real = backup.shutil.copy2
        entered, release, held = self._hold(real)
        with mock.patch.object(backup.shutil, "copy2", held):
            job = self._closing_cut_off_in(entered)
            self._assert_shown_as_failed()
            release.set()
            self.assertTrue(job._done.wait(10))
        self.assertEqual(("ok", ""), backup.off_device_state(self.con))
        newest = self._dailies()[0]
        self.assertEqual(_digest(newest.path), _digest(self.usb / newest.path.name))

    def test_a_job_still_testing_the_restore_at_the_limit_does_not_blame_the_flash(self):
        self._morning_on_flash()
        self._work("Fake Work After The Morning")
        settings.put(self.con, "backup.last_test_at", "")           # the restore test is due after the flash copy
        entered, release, held = self._hold(lambda *a, **k: backup.BackupResult(True, None, 0, "", ""))
        with mock.patch.object(backup, "restore_test", held):
            job = self._closing_cut_off_in(entered)
            self.assertEqual(("ok", ""), backup.off_device_state(self.con), "the flash copy was whole already")
            release.set()
            self.assertTrue(job._done.wait(10))


class ClosingJobTest(_Closing):
    def _blocked(self, settle: bool):
        release = threading.Event()
        self.addCleanup(self._join_job)
        self.addCleanup(release.set)

        def stuck(con, username=None, *, closing=False, settled=None):
            if settle and settled is not None:
                settled.set()
            release.wait(20)
            return []

        return mock.patch.object(backup, "run_scheduled", stuck)

    def _join_job(self):
        for thread in threading.enumerate():
            if thread.name == "closing-backup":
                thread.join(10)

    def _wait_out(self, job):
        began = time.monotonic()
        while not job.wait(0.02):
            self.assertLess(time.monotonic() - began, 5, "the wait must end by itself")
        return time.monotonic() - began

    def test_the_wait_for_a_stuck_backup_ends_at_the_limit_and_goes_on_record(self):
        self._morning()
        with self._blocked(settle=False):
            job = backup_job.ClosingBackup("admin", limit=0.3)
            job.start()
            waited = self._wait_out(job)
        self.assertTrue(job.timed_out)
        self.assertGreaterEqual(waited, 0.3)
        self.assertLess(waited, 3)
        level, text = backup.health(self.con)
        self.assertEqual("danger", level)
        self.assertIn(backup.CLOSING_LATE, text)

    def test_a_backup_that_was_already_decided_is_not_called_late(self):
        self._morning()
        with self._blocked(settle=True):
            job = backup_job.ClosingBackup("admin", limit=0.3)
            job.start()
            self._wait_out(job)
        self.assertTrue(job.timed_out)
        self.assertNotEqual("danger", backup.health(self.con)[0], "the copy was safe; only later steps ran long")

    def test_an_unexpected_error_in_the_job_is_reported_plainly(self):
        self._morning()
        with mock.patch.object(backup, "run_scheduled", side_effect=RuntimeError("boom internal detail")), \
                mock.patch.object(backup_job.log, "warning"):
            job = backup_job.ClosingBackup("admin", limit=5)
            job.start()
            self._wait_out(job)
        self.assertFalse(job.timed_out)
        level, text = backup.health(self.con)
        self.assertEqual("danger", level)
        self.assertIn(backup.CLOSING_FAILED, text)
        self.assertNotIn("boom", text)

    def test_the_job_uses_a_connection_of_its_own_and_returns_the_scheduled_lines(self):
        self._morning()
        self._work("Fake Work After The Morning")
        job = backup_job.ClosingBackup("admin", limit=30)
        job.start()
        self._wait_out(job)
        self.assertIn("نسخة الإغلاق", job.lines)
        self.assertFalse(job.timed_out)


@require_qt()
class WindowCloseTest(test_ui_phase1._Base):
    def _window(self):
        from morv.ui.shell import MainWindow
        self.make_admin()
        w = own_widget(self, MainWindow(self.session(), self.app))
        w.health_timer.stop()
        return w

    def _dailies(self):
        from morv.infra import backup as engine
        return [b for b in engine.list_backups() if b.kind == "daily"]

    def _names_in(self, path):
        out = self.tmp / "peek.db"
        vault.open_vault(path, out, secret=test_ui_phase1.PW_BACKUP)
        peek = sqlite3.connect(out)
        try:
            return {r[0] for r in peek.execute("SELECT name FROM customers")}
        finally:
            peek.close()
            for f in (out, Path(f"{out}-wal"), Path(f"{out}-shm")):
                f.unlink(missing_ok=True)

    def test_closing_the_window_takes_a_fresh_copy_that_holds_the_afternoon_work(self):
        w = self._window()
        backup.run_scheduled(self.con)                         # the copy made soon after signing in
        before = self._dailies()
        customers.create(self.con, self.admin, customers.Customer(None, "Fake Customer Of The Afternoon", "01099990001"))
        w.close()
        after = self._dailies()
        self.assertEqual(1, len(after))
        self.assertNotEqual(before[0].path, after[0].path)
        self.assertIn("Fake Customer Of The Afternoon", self._names_in(after[0].path))

    def test_the_window_starts_its_closing_backup_through_the_name_the_shell_exposes(self):
        from morv.ui import shell
        w = self._window()
        with mock.patch.object(shell, "BackupRunner") as runner:
            runner.return_value.wait.return_value = True
            w.close()
        runner.return_value.start.assert_called_once()

    def test_closing_a_window_nothing_was_done_in_still_takes_a_fresh_copy(self):
        w = self._window()
        backup.run_scheduled(self.con)
        before = [b.path for b in self._dailies()]
        w.close()
        after = [b.path for b in self._dailies()]
        self.assertEqual(1, len(after))
        self.assertNotEqual(before, after)

    def test_closing_stops_session_timers_and_detaches_layout_filters_before_backup(self):
        from PySide6.QtCore import QEvent, QTimer
        from morv.ui import shell
        w = self._window()
        w.health_timer.start()
        self.assertTrue(w.alert_feed.timer.isActive())
        active = []

        def observe():
            self.app.sendEvent(w.side, QEvent(QEvent.Type.FontChange))
            self.app.sendEvent(w._topbar, QEvent(QEvent.Type.LayoutRequest))
            active.append([timer for timer in w.findChildren(QTimer) if timer.isActive()])

        with mock.patch.object(shell, "BackupRunner") as runner:
            runner.return_value.start.side_effect = observe
            runner.return_value.wait.return_value = True
            self.assertTrue(w.close())
        self.assertEqual([[]], active)

    def test_declining_logout_preserves_the_startup_timer_and_the_live_session(self):
        w = self._window()
        w.startup_timer.start(1500)
        w.session.on_logout = mock.Mock()
        with mock.patch.object(w, "confirm_leave", return_value=False):
            w.logout()
        w.session.on_logout.assert_not_called()
        self.assertTrue(w.startup_timer.isActive() and w.alert_feed.timer.isActive())
        self.assertFalse(w._closing)

    def test_stalled_startup_copy_vetoes_logout_before_any_draft_is_touched(self):
        from morv.ui import shell
        w = self._window()
        w.startup_backup = mock.Mock()
        w.startup_backup.wait.return_value = False
        w.session.on_logout = mock.Mock()
        with mock.patch.object(shell, "time") as clock, mock.patch.object(shell, "info") as warning, \
                mock.patch.object(w, "confirm_leave") as confirm:
            clock.monotonic.side_effect = [0, 31]
            w.logout()
        warning.assert_called_once()
        w.session.on_logout.assert_not_called()
        confirm.assert_not_called()
        self.assertTrue(w.isEnabled() and w.alert_feed.timer.isActive())
        self.assertFalse(w._closing)

    def test_nothing_in_the_window_can_act_while_it_waits_for_the_closing_backup(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui import shell
        w = self._window()
        w.session.on_logout = mock.Mock()
        polls, seen = [], []

        class Poked:
            def __init__(self, *a, **k):
                pass

            def start(self):
                pass

            def wait(self, seconds=0):
                polls.append(1)
                if len(polls) == 1:                    # the owner clicks around while the copy is being made
                    w.session_panel.logout_button.click()
                    QTest.keyClick(w, Qt.Key.Key_L, Qt.KeyboardModifier.ControlModifier)
                    QTest.keyClick(w, Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier)
                    seen.append(w.isEnabled())
                return len(polls) >= 3

        with mock.patch.object(shell, "BackupRunner", Poked):
            w.close()
        w.session.on_logout.assert_not_called()
        self.assertEqual([False], seen, "the window is inert while it waits")
        self.assertEqual(3, len(polls), "a second close must not start another wait")

    def test_a_stuck_backup_cannot_keep_the_window_open(self):
        w = self._window()
        backup.run_scheduled(self.con)
        release = threading.Event()

        def stuck(con, username=None, *, closing=False, settled=None):
            release.wait(20)
            return []

        def join_job():
            for thread in threading.enumerate():
                if thread.name == "closing-backup":
                    thread.join(10)

        self.addCleanup(join_job)
        self.addCleanup(release.set)
        with mock.patch.object(backup, "run_scheduled", stuck), \
                mock.patch.object(backup_job, "CLOSING_LIMIT_SECONDS", 0.4):
            began = time.monotonic()
            w.close()
            waited = time.monotonic() - began
        self.assertLess(waited, 5, "closing must not wait without an end")
        level, text = backup.health(self.con)
        self.assertEqual("danger", level)
        self.assertIn(backup.CLOSING_LATE, text)
