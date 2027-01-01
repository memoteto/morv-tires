"""Backup gaps found by deliberate-error testing: day cadence, health after a failure, flash, bad snapshot."""
import errno
from datetime import datetime, timedelta
from unittest import mock

from morv.infra import backup, settings, vault
from tests.test_backup_crypto import _Device


class BackupGapsTest(_Device):
    def test_the_daily_copy_is_taken_on_every_new_day_not_every_second_day(self):
        self.assertIn("نسخة يومية", backup.run_scheduled(self.con))
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        settings.put(self.con, "backup.last_daily_at", yesterday)
        self.assertIn("نسخة يومية", backup.run_scheduled(self.con))
        self.assertNotIn("نسخة يومية", backup.run_scheduled(self.con), "the same day gets one daily only")

    def test_a_failed_manual_copy_is_reported_even_after_an_earlier_good_one(self):
        backup.create_backup(self.con, "manual")
        self.assertNotEqual("danger", backup.health(self.con)[0])
        with mock.patch.object(vault, "seal", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            with self.assertRaises(backup.BackupError):
                backup.create_backup(self.con, "manual")
        level, text = backup.health(self.con)
        self.assertEqual("danger", level)
        self.assertIn("فشلت آخر نسخة احتياطية", text)

    def test_a_plain_copy_is_never_moved_to_the_flash(self):
        usb = self.dir / "usb"
        usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(usb))
        plain = backup.create_backup(self.con, "manual", plain=True)
        self.assertNotEqual(plain.path.suffix, vault.EXT)
        with self.assertRaisesRegex(backup.BackupError, "غير مشفّرة"):
            backup.copy_to_usb(self.con)
        self.assertEqual([], list(usb.iterdir()))

    def test_a_snapshot_that_fails_its_check_is_not_published_as_a_backup(self):
        with mock.patch.object(backup, "verify_db_file", return_value=(False, "فحص السلامة فشل: وهمي")):
            with self.assertRaisesRegex(backup.BackupError, "وهمي"):
                backup.create_backup(self.con, "manual")
        self.assertEqual([], backup.list_backups())
