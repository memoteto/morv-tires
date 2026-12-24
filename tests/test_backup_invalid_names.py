"""A backup file whose name holds an impossible date is never raised on, ranked, renamed or deleted."""
from pathlib import Path
from unittest import mock

from morv.infra import backup, settings
from tests import test_backup_crypto
from tests.qt_app import require_qt


class InvalidDateNameTest(test_backup_crypto._Device):
    BAD = "morv_tires_20261399_000000_1_daily.mtb"

    def _plant(self, name=None) -> Path:
        path = self.dir / "backups" / (name or self.BAD)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"a file somebody put here; it may be the only copy of something")
        return path

    def test_a_name_with_no_real_date_does_not_stop_the_listing(self):
        bad = self._plant()
        good = backup.create_backup(self.con, "manual").path
        self.assertEqual([good], [b.path for b in backup.list_backups()])
        self.assertEqual([bad], backup.invalid_named_backups())

    def test_the_schedule_and_retention_run_and_leave_the_file_alone(self):
        bad = self._plant()
        before = bad.read_bytes()
        lines = backup.run_scheduled(self.con)
        self.assertIn("نسخة يومية", lines)
        self.assertEqual([], backup.prune())
        self.assertTrue(bad.exists())
        self.assertEqual(before, bad.read_bytes(), "never rewritten")
        self.assertEqual([self.BAD], sorted(p.name for p in (self.dir / "backups").glob("*1399*")), "never renamed")

    def test_the_health_check_names_the_file_once(self):
        self._plant()
        backup.run_scheduled(self.con)
        with mock.patch.object(backup, "off_device_state", return_value=("ok", "")):
            level, text = backup.health(self.con)
        self.assertEqual("warn", level)
        self.assertEqual(1, text.count(self.BAD))
        self.assertIn("ملف نسخة باسم غير صالح", text)

    def test_an_earlier_warning_does_not_hide_the_file_name(self):
        self._plant()
        backup.run_scheduled(self.con)
        level, text = backup.health(self.con)                      # nothing is mocked: no flash, no restore test yet
        self.assertEqual("warn", level)
        self.assertIn("ملف نسخة باسم غير صالح", text)
        self.assertIn(self.BAD, text)
        self.assertIn("لا توجد نسخة خارج الجهاز", text, "the other warning is still told")

    def test_two_such_files_are_still_one_line(self):
        self._plant()
        self._plant("morv_tires_20260230_120000_2_manual.mtb")
        backup.run_scheduled(self.con)
        with mock.patch.object(backup, "off_device_state", return_value=("ok", "")):
            level, text = backup.health(self.con)
        self.assertEqual("warn", level)
        self.assertEqual(1, text.count("ملف نسخة باسم غير صالح"))
        self.assertIn("غيره", text)

    def test_a_clean_folder_is_not_flagged(self):
        backup.run_scheduled(self.con)
        with mock.patch.object(backup, "off_device_state", return_value=("ok", "")):
            self.assertEqual("ok", backup.health(self.con)[0])

    def test_an_external_folder_with_such_a_file_does_not_break_the_copy_or_the_test(self):
        usb = self.dir / "usb"
        usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(usb))
        (usb / self.BAD).write_bytes(b"x")
        lines = backup.run_scheduled(self.con)               # copies to the flash and tests the copy found there
        self.assertIn("نسخة على الفلاشة", lines)
        self.assertIn("اختبار استعادة من الفلاشة: نجح", lines)
        self.assertEqual(1, len(backup.list_backups(usb)))
        self.assertTrue((usb / self.BAD).exists())


@require_qt()
class InvalidDateNameListTest(test_backup_crypto._Device):
    def test_the_backup_list_of_the_settings_page_loads(self):
        from morv.ui.models import BackupsModel
        (self.dir / "backups").mkdir(exist_ok=True)
        (self.dir / "backups" / InvalidDateNameTest.BAD).write_bytes(b"x")
        good = backup.create_backup(self.con, "manual").path
        model = BackupsModel()
        model.reload()
        self.assertEqual([good], [b.path for b in model.items])
