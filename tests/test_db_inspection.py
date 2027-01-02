"""Prove cold database admission leaves untrusted files alone and sees committed WAL rows."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from morv import APP_ID
from morv.app import main
from morv.infra import backup, eir_cache, paths
from morv.infra.db import connection as db
from morv.infra.db.bootstrap import open_main_db


def snapshot(folder):
    def state(p):
        stat = p.stat()
        return stat.st_mode, stat.st_uid, stat.st_gid, p.read_bytes() if p.is_file() else None
    return {p.name: state(p) for p in (folder, *folder.iterdir())}


class ColdDatabaseTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / paths.DB_FILE
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": str(self.folder)}))

    def wal(self, product):
        # Materialize a quiescent crash image with the identity committed only in WAL.
        with tempfile.TemporaryDirectory() as source:
            seed = Path(source) / "seed.db"
            with closing(sqlite3.connect(seed, isolation_level=None)) as con:
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("PRAGMA wal_autocheckpoint=0")
                con.execute("CREATE TABLE app_meta(k TEXT PRIMARY KEY, v TEXT)")
                con.execute("INSERT INTO app_meta VALUES ('app_id',?)", (product,))
                con.execute("INSERT INTO app_meta VALUES ('marker','saved')")
                for suffix in ("", "-wal", "-shm"):
                    Path(str(self.path) + suffix).write_bytes(Path(str(seed) + suffix).read_bytes())

    def test_foreign_wal_is_never_recovered_or_hardened(self):
        self.wal("another")
        original = snapshot(self.folder)
        self.assertEqual(db.read_app_id(self.path), "another")
        self.assertFalse(db._is_empty(self.path))
        self.assertIsNone(backup.database_damage(self.path))
        self.assertFalse(backup.verify_db_file(self.path)[0])
        for method in (open_main_db, db.open_reader, eir_cache.open_writer):
            with self.subTest(method=method.__name__), self.assertRaises(db.UnsafeDatabase):
                method(self.path)
        with self.assertRaises(backup.BackupError):
            backup.restore_file(self.path, self.folder / "unused.db")
        self.assertEqual(original, snapshot(self.folder))

    def test_cold_foreign_without_sidecars(self):
        with closing(sqlite3.connect(self.path)) as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("CREATE TABLE foreign_data(n)")
        before = snapshot(self.folder)
        with self.assertRaises(db.UnsafeDatabase):
            open_main_db()
        self.assertEqual(snapshot(self.folder), before)

    def test_identity_and_commit_in_wal_are_visible(self):
        self.wal(APP_ID)
        before = snapshot(self.folder)
        self.assertEqual(db.read_app_id(self.path), APP_ID)
        self.assertEqual(snapshot(self.folder), before)
        with closing(db.open_db(self.path)) as con:
            self.assertEqual(con.execute("SELECT v FROM app_meta WHERE k='marker'").fetchone(), ("saved",))
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_no_copy_during_active_shop_reads(self):
        with closing(open_main_db(self.path)), patch.object(db.shutil, "copyfileobj", side_effect=AssertionError):
            with closing(db.open_reader(self.path)) as reader:
                self.assertEqual(reader.execute("SELECT v FROM app_meta WHERE k='app_id'").fetchone(), (APP_ID,))

    def test_permission_error_is_not_a_migration_hint(self):
        with patch.object(main, "_startup_error", return_value=1) as shown:
            main._cannot_open([], PermissionError("synthetic.db-wal"))
        self.assertIn("synthetic.db-wal", shown.call_args.args[-1])
        self.assertNotIn("إصدار", shown.call_args.args[-1])
