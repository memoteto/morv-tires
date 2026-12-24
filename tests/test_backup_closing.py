"""Closing backup: a changed shop gets a fresh verified daily; a failure leaves the old copy whole."""
import errno
import hashlib
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from morv.infra import backup, backup_job, customers, settings, users, vault
from tests import test_backup_crypto, test_ui_phase1
from tests.qt_app import own_widget, require_qt
from tests.test_backup_crypto import PW


def _digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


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
    def test_a_shop_that_worked_since_the_morning_copy_gets_a_fresh_daily_at_closing(self):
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

    def test_a_shop_that_did_not_change_takes_no_closing_copy(self):
        morning = self._morning()
        self.assertNotIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        self.assertEqual([morning.path], [b.path for b in self._dailies()])

    def test_signing_in_alone_is_not_work(self):
        morning = self._morning()
        users.login(self.con, "admin", "Admin12345")          # writes a login audit row and nothing else
        self.assertNotIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        self.assertEqual([morning.path], [b.path for b in self._dailies()])

    def test_the_closing_copy_is_not_repeated_until_there_is_new_work(self):
        self._morning()
        self._work("Fake One")
        self.assertIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        self.assertNotIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        self._work("Fake Two")
        self.assertIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        self.assertEqual(1, len(self._dailies()))
        self.assertTrue({"Fake One", "Fake Two"} <= self._names_in(self._dailies()[0].path))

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

    def test_a_copy_made_before_marks_existed_is_refreshed_once(self):
        morning = self._morning()
        header = {k: v for k, v in vault.read_header(morning.path).items() if k != "mark"}
        with mock.patch.object(vault, "read_header", return_value=header):
            self.assertIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))
        self.assertNotIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True))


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
        self.assertNotIn("نسخة الإغلاق", backup.run_scheduled(self.con, closing=True), "nothing new since")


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

    def test_a_flash_already_copied_today_is_not_copied_again_at_closing(self):
        self._morning()
        usb = self._flash()
        self.assertIn("نسخة على الفلاشة", backup.run_scheduled(self.con))
        kept = {p.name: _digest(p) for p in usb.glob("*.mtb")}
        self._work("Fake Work After The Morning")
        lines = backup.run_scheduled(self.con, closing=True)
        self.assertIn("نسخة الإغلاق", lines)
        self.assertNotIn("نسخة على الفلاشة", lines, "the flash is copied once a day, as the manual says")
        self.assertEqual(kept, {p.name: _digest(p) for p in usb.glob("*.mtb")})

    def test_a_copy_that_failed_verification_never_reaches_the_flash(self):
        morning = self._morning()
        self._work("Fake Work After The Morning")
        usb = self._flash()
        with mock.patch.object(vault, "opens_with", return_value=False), mock.patch.object(backup.log, "warning"):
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
        settings.put(self.con, "backup.last_usb_at", (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"))
        with mock.patch.object(backup.shutil, "copy2", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            lines = backup.run_scheduled(self.con, closing=True)
        self.assertTrue(any(line.startswith("فشل النسخ إلى الفلاشة") for line in lines), lines)
        self.assertEqual(kept, {p.name: _digest(p) for p in usb.glob("*.mtb")}, "the earlier flash copy is untouched")
        self.assertEqual([], sorted(p.name for p in usb.iterdir() if p.name.startswith(".")), "no staged half copy")
        with mock.patch.object(backup, "same_drive_as_data", return_value=False):
            level, text = backup.off_device_state(self.con)
        self.assertEqual("warn", level)
        self.assertNotIn("No space", text)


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

    def test_closing_the_window_takes_the_copy_a_changed_shop_is_owed(self):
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

    def test_closing_a_window_nothing_was_done_in_takes_no_copy(self):
        w = self._window()
        backup.run_scheduled(self.con)
        before = [b.path for b in self._dailies()]
        w.close()
        self.assertEqual(before, [b.path for b in self._dailies()])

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
