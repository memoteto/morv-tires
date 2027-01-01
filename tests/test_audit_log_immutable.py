"""The audit trail rejects UPDATE and DELETE at the database level."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.infra import users
from morv.infra.db.bootstrap import open_main_db


class AuditLogImmutableTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "a.db")
        users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_rows_cannot_be_changed_or_removed(self):
        before = self.con.execute("SELECT count(*), max(id) FROM audit_log").fetchone()
        self.assertGreater(before[0], 0)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "لا يُعدَّل"):
            self.con.execute("UPDATE audit_log SET detail='x'")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "لا يُحذف"):
            self.con.execute("DELETE FROM audit_log")
        self.assertEqual(self.con.execute("SELECT count(*), max(id) FROM audit_log").fetchone(), before)

    def test_new_rows_can_still_be_appended(self):
        users.audit(self.con, None, "login.failed", "user", None, "x")
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='login.failed'").fetchone()[0], 1)
