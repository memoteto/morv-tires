"""A backup dated after the current time must not stop, hide or stand in for the next backups."""
import datetime as real
from unittest import mock

from morv.infra import backup, settings
from tests import test_backup_crypto


class _Clock(real.datetime):
    stopped_at = real.datetime(2026, 12, 20, 9, 0, 0)

    @classmethod
    def now(cls, tz=None):
        return cls(*cls.stopped_at.timetuple()[:6])


class FutureDatedBackupTest(test_backup_crypto._Device):
    def setUp(self):
        super().setUp()
        self.at(2026, 12, 20, 9)
        for patcher in (mock.patch.object(backup, "datetime", _Clock),
                        mock.patch.object(backup, "same_drive_as_data", return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def at(*when):
        _Clock.stopped_at = real.datetime(*when)

    def _flash(self):
        usb = self.dir / "usb"
        usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(usb))
        return usb

    def _fake(self, folder, stamp, kind="daily"):
        path = folder / f"morv_tires_{stamp}_000000_{kind}.mtb"
        path.write_bytes(b"x")
        return path

    def test_the_next_daily_backup_is_taken_after_a_session_with_the_clock_ahead(self):
        self.at(2027, 12, 21, 9)
        self.assertIn("نسخة يومية", backup.run_scheduled(self.con))
        wrong_clock_backup = backup.list_backups()[0].path
        self.at(2026, 12, 22, 9)                           # the clock was corrected
        self.assertIn("نسخة يومية", backup.run_scheduled(self.con))
        self.assertEqual("2026-12-22 09:00:00", settings.get(self.con, "backup.last_daily_at"))
        self.assertTrue(wrong_clock_backup.exists(), "a future-dated backup must not be deleted")

    def test_the_light_is_not_green_while_the_last_backup_is_dated_in_the_future(self):
        self._flash()
        backup.run_scheduled(self.con)
        self.assertEqual("ok", backup.health(self.con)[0])
        settings.put(self.con, "backup.last_ok_at", "2027-12-21 09:00:00")
        self.assertEqual("danger", backup.health(self.con)[0])

    def test_a_flash_copy_stamped_in_the_future_is_not_a_recent_copy(self):
        self._flash()
        backup.run_scheduled(self.con)
        self.assertEqual("ok", backup.off_device_state(self.con)[0])
        settings.put(self.con, "backup.last_usb_at", "2027-12-21 09:00:00")
        self.assertEqual("danger", backup.off_device_state(self.con)[0])

    def test_a_flash_copy_stamped_later_today_does_not_skip_todays_copy(self):
        self._flash()
        backup.run_scheduled(self.con)
        settings.put(self.con, "backup.last_usb_at", "2026-12-20 23:00:00")
        self.assertIn("نسخة على الفلاشة", backup.run_scheduled(self.con))

    def test_the_weekly_restore_test_is_due_when_its_last_stamp_is_in_the_future(self):
        backup.run_scheduled(self.con)
        settings.put(self.con, "backup.last_test_at", "2027-12-21 09:00:00")
        self.at(2026, 12, 21, 9)
        lines = backup.run_scheduled(self.con)
        self.assertTrue(any(line.startswith("اختبار استعادة") for line in lines), lines)

    def test_copy_to_flash_takes_the_newest_backup_not_one_dated_in_the_future(self):
        usb = self._flash()
        self.at(2027, 12, 21, 9)
        stale = backup.create_backup(self.con, "daily").path
        self.at(2026, 12, 22, 9)
        newest = backup.create_backup(self.con, "manual").path
        copied = backup.copy_to_usb(self.con)
        self.assertEqual(newest.name, copied.path.name)
        self.assertEqual([newest.name], sorted(p.name for p in usb.glob("*.mtb")))
        self.assertTrue(stale.exists() and newest.exists(), "nothing may be deleted or renamed")

    def test_the_restore_test_reads_the_newest_dated_copy_on_the_device(self):
        self.at(2027, 12, 21, 9)
        backup.create_backup(self.con, "daily")
        self.at(2026, 12, 22, 9)
        newest = backup.create_backup(self.con, "manual").path
        info, where = backup._test_target(self.con)
        self.assertEqual((newest.name, "الجهاز"), (info.path.name, where))

    def test_the_restore_test_reads_the_newest_dated_copy_on_the_flash(self):
        usb = self._flash()
        self.at(2026, 12, 22, 9)
        newest = backup.create_backup(self.con, "manual").path
        backup.copy_to_usb(self.con)
        (usb / "morv_tires_20271221_090000_000000_daily.mtb").write_bytes(b"not a backup")
        info, where = backup._test_target(self.con)
        self.assertEqual((newest.name, "الفلاشة"), (info.path.name, where))

    def test_retention_neither_ranks_nor_deletes_a_backup_dated_in_the_future(self):
        self.at(2026, 12, 22, 9)
        plain, mixed = self.dir / "plain", self.dir / "mixed"
        plain.mkdir()
        mixed.mkdir()
        for day in range(20):
            when = real.datetime(2026, 12, 22, 9) - real.timedelta(days=day)
            stamp = when.strftime("%Y%m%d_%H%M%S")
            self._fake(plain, stamp)
            self._fake(mixed, stamp)
        future = [self._fake(mixed, f"2027010{day}_090000") for day in range(1, 6)]
        self.assertEqual(sorted(p.name for p in backup.prune(plain)),
                         sorted(p.name for p in backup.prune(mixed)))
        self.assertTrue(all(p.exists() for p in future), "a future-dated backup must be kept")
