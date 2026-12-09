"""Regression tests for private database files and plaintext backup staging."""
import os
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from morv.infra import backup, paths, private_files, vault
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import UnsafeDatabase, open_db
from tests import test_backup_crypto


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


@unittest.skipUnless(os.name == "posix", "POSIX permissions, not Windows ACLs")
class PrivateDatabaseTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "shop"
        self.enterContext(mock.patch.dict(os.environ, {"MORV_DATA_DIR": str(self.data)}))
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)

    def test_dedicated_folders_existing_db_and_live_wal_are_private(self):
        self.data.mkdir(mode=0o755)
        self.assertEqual(mode(paths.data_dir()), 0o700)
        self.assertEqual(mode(paths.backups_dir()), 0o700)
        self.assertEqual(mode(paths.logs_dir()), 0o700)
        db = paths.db_path()
        con = open_main_db()
        try:
            con.execute("CREATE TABLE privacy_probe (value TEXT)")
            con.execute("INSERT INTO privacy_probe VALUES ('synthetic')")
            for suffix in ("", "-wal", "-shm"):
                self.assertEqual(mode(Path(str(db) + suffix)), 0o600)
            expected = tuple(con.iterdump())
        finally:
            con.close()
        db.chmod(0o644)
        self.data.chmod(0o755)
        con = open_main_db()
        try:
            self.assertEqual(mode(self.data), 0o700)
            self.assertEqual(mode(db), 0o600)
            self.assertEqual(tuple(con.iterdump()), expected)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            con.close()

    def test_foreign_db_and_unrelated_links_are_not_modified(self):
        foreign = self.root / "foreign.db"
        with sqlite3.connect(foreign) as con:
            con.execute("CREATE TABLE unrelated (x)")
        con.close()
        foreign.chmod(0o644)
        original = foreign.read_bytes()
        with self.assertRaises(UnsafeDatabase):
            open_db(foreign)
        self.assertEqual(mode(foreign), 0o644)
        self.assertEqual(foreign.read_bytes(), original)
        link = self.root / "link"
        link.symlink_to(foreign)
        with self.assertRaises(OSError):
            with private_files.open_output(link) as stream:
                stream.write(b"not allowed")
        hard = self.root / "hard"
        os.link(foreign, hard)
        with self.assertRaises(PermissionError):
            private_files.restrict_existing(hard)
        with self.assertRaises(PermissionError):
            with private_files.open_output(hard) as stream:
                stream.write(b"not allowed")
        self.assertEqual(foreign.read_bytes(), original)
        self.assertEqual(mode(foreign), 0o644)

    def test_plain_backup_and_restore_do_not_inherit_permissive_modes(self):
        con = open_main_db()
        outside = self.root / "exports"
        outside.mkdir(mode=0o755)
        try:
            original = backup.create_backup(con, "manual", dest_dir=outside, plain=True)
        finally:
            con.close()
        self.assertTrue(original.ok)
        self.assertEqual(mode(original.path), 0o600)
        self.assertEqual(mode(outside), 0o755)
        original.path.chmod(0o644)
        target = self.data / "restored.db"
        backup.restore_file(target, original.path)
        self.assertEqual(mode(target), 0o600)
        self.assertEqual(mode(original.path), 0o644)
        self.assertTrue(backup.verify_db_file(target)[0])
        self.assertFalse(Path(str(target) + ".restore-new").exists())

    def test_general_temporary_folder_is_not_restricted_by_override(self):
        folder = Path(tempfile.gettempdir())
        before = mode(folder)
        with mock.patch.dict(os.environ, {"MORV_DATA_DIR": str(folder)}):
            with self.assertRaises(PermissionError):
                paths.data_dir()
        self.assertEqual(mode(folder), before)


@unittest.skipUnless(os.name == "posix", "POSIX permissions, not Windows ACLs")
class PrivateEncryptedBackupTest(test_backup_crypto._Device):
    def test_external_encrypted_backup_uses_private_local_snapshot_and_recovers(self):
        outside = self.dir / "exports"
        outside.mkdir(mode=0o755)
        outside.chmod(0o755)
        actual_snapshot = backup._snapshot
        observed = []

        def check_snapshot(con, target):
            actual_snapshot(con, target)
            observed.append(target)
            self.assertEqual(target.parent, paths.backups_dir())
            self.assertEqual(mode(target), 0o600)
            self.assertEqual(mode(target.parent), 0o700)

        with mock.patch.object(backup, "_snapshot", check_snapshot):
            result = backup.create_backup(self.con, "manual", dest_dir=outside)
        self.assertTrue(result.ok)
        self.assertEqual(len(observed), 1)
        self.assertEqual(list(outside.iterdir()), [result.path])
        self.assertEqual(mode(outside), 0o755)
        self.assertFalse(observed[0].exists())
        self.assertFalse(any(paths.backups_dir().glob("*.snapshot*")))
        key = self.dir / "device.key"
        self.assertEqual(mode(key), 0o600)
        for secret in (test_backup_crypto.PW, self.rk):
            target = self.dir / "recovered.db"
            vault.open_vault(result.path, target, secret=secret)
            self.assertEqual(mode(target), 0o600)
            self.assertTrue(backup.verify_db_file(target)[0])
        self.assertTrue(backup.restore_test(self.con, result.path, secret=self.rk).ok)
