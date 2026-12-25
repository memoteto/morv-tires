"""Old audit rows naming a user absent from the data never block backups or upgrades, and stay as written."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core import security
from morv.infra import backup, users
from morv.infra.db import migrator
from morv.infra.db.bootstrap import open_main_db

PW = "Morv-Tires-2026"


class DanglingAuditRowsTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.db = self.dir / "morv_tires.db"
        self.con = open_main_db(self.db)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        backup.setup_encryption(self.con, PW, security.new_recovery_key())
        self._raw_dangling(7, "ghost")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def _raw_dangling(self, user_id, name):
        raw = sqlite3.connect(self.db)                      # foreign keys are off: how a pre-#477 restore wrote it
        raw.execute("INSERT INTO audit_log (user_id, username, action, detail) VALUES (?,?,'backup.restore','old')",
                    (user_id, name))
        raw.commit()
        raw.close()

    def _audit_rows(self):
        return self.con.execute("SELECT id, at, user_id, username, action, entity, entity_id, detail "
                                "FROM audit_log ORDER BY id").fetchall()

    def test_the_data_really_have_a_broken_link(self):
        self.assertEqual("audit_log", self.con.execute("PRAGMA foreign_key_check").fetchone()[0])

    def test_a_backup_is_taken_and_the_rows_are_untouched(self):
        before = self._audit_rows()
        result = backup.create_backup(self.con, "manual")
        self.assertTrue(result.ok)
        again = backup.create_backup(self.con, "daily")
        self.assertTrue(again.ok)
        self.assertEqual(before, self._audit_rows())
        self.assertEqual(1, self.con.execute("SELECT count(*) FROM audit_log WHERE username='ghost'").fetchone()[0],
                         "no row was added, copied, relinked or removed")

    def test_the_next_upgrade_is_not_refused(self):
        mig = migrator.load_migrations()
        extra = migrator.Migration(len(mig) + 1, "future_step", "CREATE TABLE future_step (id INTEGER PRIMARY KEY);",
                                   "0" * 64)
        self.assertEqual([len(mig) + 1], migrator.migrate(self.con, [*mig, extra]))

    def test_another_broken_link_is_still_refused(self):
        raw = sqlite3.connect(self.db)
        raw.execute("INSERT INTO user_permissions (user_id, perm, allowed) VALUES (99, 'x.y', 1)")
        raw.commit()
        raw.close()
        with self.assertRaises(backup.BackupError):
            backup.create_backup(self.con, "manual")

    def test_the_health_check_reports_the_rows_without_changing_them(self):
        backup.create_backup(self.con, "manual")
        before = self._audit_rows()
        level, text = backup.health(self.con)
        self.assertIn("سجل العمليات", text)
        self.assertEqual("warn", level)
        self.assertEqual(before, self._audit_rows())
        self.assertEqual(1, backup.dangling_audit_rows(self.con))

    def test_a_clean_shop_reports_none(self):
        clean = Path(tempfile.mkdtemp())
        try:
            con = open_main_db(clean / "morv_tires.db")
            self.assertEqual(0, backup.dangling_audit_rows(con))
            con.close()
        finally:
            shutil.rmtree(clean, ignore_errors=True)
