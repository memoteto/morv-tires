"""Restore permission is enforced in the data layer and the restore is recorded in the restored database."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock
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

    def test_the_normal_restore_is_unchanged_by_the_damaged_database_path(self):
        import inspect
        self.assertFalse(inspect.signature(backup.restore_file).parameters["recovery"].default)
        before = self.db.read_bytes()
        with self.assertRaisesRegex(backup.BackupError, "صلاحية"):
            backup.restore_file(self.db, self.backup, secret=PW, by=self.cashier)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(list((self.dir / "backups").glob("*_safety*")), [])
        self.assertEqual(list((self.dir / "backups").glob("damaged_*")), [])
        backup.restore_file(self.db, self.backup, secret=PW, by=self.admin)
        self.assertNotIn("later", self._names())
        self.assertTrue(list((self.dir / "backups").glob("*_safety*")))
        self.assertEqual(list((self.dir / "backups").glob("damaged_*")), [])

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


class RestoreGuardEdgeTest(RestorePermissionTest):
    def test_locked_database_fails_closed_for_an_anonymous_restore(self):
        err = sqlite3.OperationalError("database is locked")
        with mock.patch.object(backup.sqlite3, "connect", side_effect=err):
            with self.assertRaises(backup.BackupError):
                backup._require_restore_permission(self.db, None)

    def test_unreadable_corrupt_database_still_allows_recovery(self):
        self.db.write_bytes(b"not a database" * 100)
        backup.restore_file(self.db, self.backup, secret=PW)
        self.assertIn("karim", self._names())

    def test_restore_row_carries_the_user_id(self):
        backup.restore_file(self.db, self.backup, secret=PW, by=self.admin)
        con = sqlite3.connect(self.db)
        try:
            uid = con.execute("SELECT user_id FROM audit_log WHERE action='backup.restore'").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(uid, self.admin.id)

    def test_restorer_missing_from_the_restored_data_leaves_no_dangling_user_and_backups_still_work(self):
        con = open_main_db(self.db)
        newer = users.create_user(con, self.admin, "newer", "مدير أحدث", "Newer12345", "manager")
        con.close()
        backup.restore_file(self.db, self.backup, secret=PW, by=newer)
        con = open_main_db(self.db)
        try:
            row = con.execute("SELECT user_id, username FROM audit_log WHERE action='backup.restore'").fetchone()
            self.assertEqual(row, (None, "newer"))
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertTrue(backup.create_backup(con, "daily").ok)
        finally:
            con.close()

    def test_failed_audit_write_is_reported_after_the_restore_completed(self):
        with mock.patch.object(backup.users_db, "audit", side_effect=sqlite3.OperationalError("boom")):
            with self.assertRaises(backup.RestoreRecordError):
                backup.restore_file(self.db, self.backup, secret=PW, by=self.admin)
        self.assertNotIn("later", self._names())
