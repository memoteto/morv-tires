"""Backup status snapshot: reuses the health engine, shows only verified facts, unknown is never green."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.core.text import ltr
from morv.infra import backup, backup_status
from morv.infra.db.bootstrap import open_main_db


class BackupStatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.con = open_main_db(self.tmp / "m.db")
        self.addCleanup(self.con.close)

    def test_unconfigured_backup_is_danger_with_reason_and_action(self):
        status = backup_status.snapshot(self.con)
        self.assertEqual(status.level, "danger")
        self.assertEqual(status.level, backup.health(self.con)[0])
        self.assertIn("النسخ الخارجي: " + backup.off_device_state(self.con)[1], status.lines)
        self.assertIn(backup_status.ACTION_TEXT, status.lines[-1])
        self.assertTrue(any(line.startswith("السبب: ") for line in status.lines))

    def test_ok_state_lists_last_copy_without_reason_or_action(self):
        with patch.object(backup, "health", return_value=("ok", "x")), \
                patch.object(backup, "off_device_state", return_value=("ok", "")), \
                patch.object(backup, "auto_summary", return_value=[]), \
                patch.object(backup_status.settings, "get", return_value="2026-11-30 21:05:09"):
            status = backup_status.snapshot(self.con)
        self.assertEqual(status.level, "ok")
        self.assertEqual(status.lines, ("حالة النسخ الاحتياطي: سليم", "آخر نسخة مسجّلة: " + ltr("2026-11-30 21:05"),
                                        "النسخ الخارجي: النسخة المسجّلة موجودة"))

    def test_warn_state_names_the_off_device_gap_once(self):
        with patch.object(backup, "health", return_value=("warn", "لا توجد نسخة خارج الجهاز")), \
                patch.object(backup, "off_device_state", return_value=("warn", "لا توجد نسخة خارج الجهاز")), \
                patch.object(backup_status.settings, "get", return_value=""):
            status = backup_status.snapshot(self.con)
        self.assertEqual(status.level, "warn")
        self.assertEqual(sum("لا توجد نسخة خارج الجهاز" in line for line in status.lines), 1)

    def test_failed_check_is_unknown_not_green(self):
        with patch.object(backup, "health", side_effect=RuntimeError("boom")):
            status = backup_status.snapshot(self.con)
        self.assertEqual((status.level, status.lines), (None, (backup_status.UNKNOWN_TEXT,)))


if __name__ == "__main__":
    unittest.main()
