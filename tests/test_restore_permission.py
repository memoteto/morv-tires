"""Restore permission is enforced in the data layer and the restore is recorded in the restored database."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core import security
from morv.infra import backup, users
from morv.infra.db.bootstrap import open_main_db

PW = "Morv-Tires-2026"


class RestorePermissionTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.db = self.dir / "morv_tires.db"
        self.con = open_main_db(self.db)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        backup.setup_encryption(self.con, PW, security.new_recovery_key())
        self.backup = Path(backup.create_backup(self.con, "manual").path)
        users.create_user(self.con, self.admin, "later", "لاحق", "Later12345", "cashier")
        self.con.close()

    def tearDown(self):
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def _names(self):
        con = sqlite3.connect(self.db)
        try:
            return {r[0] for r in con.execute("SELECT username FROM users")}
        finally:
            con.close()

    def test_user_without_permission_is_refused_and_database_untouched(self):
        before = self.db.read_bytes()
        with self.assertRaisesRegex(backup.BackupError, "صلاحية"):
            backup.restore_file(self.db, self.backup, secret=PW, by=self.cashier)
        self.assertEqual(self.db.read_bytes(), before)

    def test_anonymous_restore_over_a_database_with_users_is_refused(self):
        with self.assertRaisesRegex(backup.BackupError, "صلاحية"):
            backup.restore_file(self.db, self.backup, secret=PW)
        self.assertIn("later", self._names())

    def test_granted_user_restores_and_the_record_survives_in_the_restored_database(self):
        con = open_main_db(self.db)
        users.set_permission(con, self.admin, self.cashier.id, "backup.restore", True)
        con.close()
        backup.restore_file(self.db, self.backup, secret=PW, by=self.admin)
        self.assertNotIn("later", self._names())
        con = sqlite3.connect(self.db)
        try:
            row = con.execute("SELECT username, detail FROM audit_log WHERE action='backup.restore'").fetchone()
        finally:
            con.close()
        self.assertEqual(row[0], "admin")
        self.assertIn(self.backup.name, row[1])

    def test_new_device_without_users_may_restore_without_a_user(self):
        fresh = self.dir / "fresh" / "morv_tires.db"
        fresh.parent.mkdir()
        backup.restore_file(fresh, self.backup, secret=PW)
        self.assertTrue(fresh.exists())
