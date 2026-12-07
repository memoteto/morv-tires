"""Check protected startup, restoration and single ownership of activation state."""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from morv.core.licensing import LicenseError
from morv.infra import backup, settings
from morv.infra.db import migrator
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_db
from morv.infra.license_gate import LicenseGate, owned_gate
from tests import test_license_state
from tests.test_licensing import DAY, START


class ProtectedStartupTest(unittest.TestCase):
    def setUp(self):
        self.clock = test_license_state.LicenseStateTest()
        self.clock.setUp()
        self.addCleanup(self.clock.doCleanups)
        self.gate = LicenseGate(self.clock.store)
        self.gate.activate(self.clock.token(days=1))
        self.root = self.clock.path.parent.parent
        self.live = self.root / "shop" / "shop.db"
        self.live.parent.mkdir()
        env = patch.dict(os.environ, {"MORV_DATA_DIR": str(self.live.parent)})
        env.start()
        self.addCleanup(env.stop)

    def expire(self):
        self.clock.wall = START + DAY
        self.clock.tick = DAY * 1_000_000_000

    def snapshot(self, path):
        with closing(sqlite3.connect(path)) as con:
            return list(con.iterdump())

    def test_active_startup_and_expired_reopen_of_current_schema(self):
        with closing(open_main_db(self.live, license_gate=self.gate)) as con:
            self.assertEqual(migrator.current_version(con), len(migrator.load_migrations()))
            settings.put(con, "license.test.marker", "original")
        before = self.snapshot(self.live)
        self.expire()
        with closing(open_main_db(self.live, license_gate=self.gate)) as con:
            self.assertEqual(settings.get(con, "license.test.marker"), "original")
            with self.assertRaises(sqlite3.DatabaseError):
                settings.put(con, "license.test.marker", "changed")
        self.assertEqual(self.snapshot(self.live), before)

    def test_expired_startup_does_not_create_or_upgrade(self):
        migrations = migrator.load_migrations()
        with closing(open_db(self.live, create=True)) as con:
            migrator.migrate(con, migrations[:-1])
        before = self.snapshot(self.live)
        self.expire()
        with self.assertRaises(LicenseError):
            open_main_db(self.live, license_gate=self.gate)
        self.assertEqual(self.snapshot(self.live), before)
        self.assertFalse((self.live.parent / "backups").exists())
        missing = self.root / "missing.db"
        with self.assertRaises(LicenseError):
            open_main_db(missing, license_gate=self.gate)
        self.assertFalse(missing.exists())

    def prepare_restore(self):
        source = self.root / "copy.db"
        for path, value in ((self.live, "live"), (source, "backup")):
            with closing(open_main_db(path)) as con:
                settings.put(con, "license.test.marker", value)
        return source

    def test_restore_denied_before_staging_when_expired(self):
        source = self.prepare_restore()
        before = self.live.read_bytes()
        original = source.read_bytes()
        self.expire()
        with self.assertRaises(backup.BackupError):
            backup.restore_file(self.live, source, license_gate=self.gate)
        self.assertEqual(self.live.read_bytes(), before)
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse(self.live.with_name(self.live.name + ".restore-new").exists())

    def test_expiry_during_restore_validation_preserves_both_files(self):
        source = self.prepare_restore()
        before = self.live.read_bytes()
        original = source.read_bytes()
        protect = backup._protect_restored_email

        def finish_validation(staged):
            protect(staged)
            self.expire()

        with patch.object(backup, "_protect_restored_email", side_effect=finish_validation):
            with self.assertRaises(backup.BackupError):
                backup.restore_file(self.live, source, license_gate=self.gate)
        self.assertEqual(self.live.read_bytes(), before)
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse(self.live.with_name(self.live.name + ".restore-new").exists())

    def test_active_restore_keeps_license_separate(self):
        source = self.prepare_restore()
        original = source.read_bytes()
        token = self.clock.path.read_bytes()
        backup.restore_file(self.live, source, license_gate=self.gate)
        with closing(open_main_db(self.live, license_gate=self.gate)) as con:
            self.assertEqual(settings.get(con, "license.test.marker"), "backup")
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(self.clock.path.read_bytes(), token)


class ActivationOwnershipTest(unittest.TestCase):
    def test_another_process_cannot_own_activation_for_a_different_shop(self):
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, XDG_CONFIG_HOME=folder, LOCALAPPDATA=folder,
                       MORV_DATA_DIR=str(Path(folder) / "other-shop"))
            child = (
                "from morv.infra.license_gate import owned_gate\n"
                "from morv.core.licensing import LicenseError\n"
                "try:\n"
                "    with owned_gate(bytes(32)):\n"
                "        print('acquired')\n"
                "except LicenseError:\n"
                "    print('refused')\n"
            )
            with patch.dict(os.environ, dict(XDG_CONFIG_HOME=folder, LOCALAPPDATA=folder,
                                             MORV_DATA_DIR=str(Path(folder) / "first-shop"))):
                with owned_gate(bytes(32)):
                    result = subprocess.run([sys.executable, "-c", child], env=env,
                                            capture_output=True, text=True, timeout=20, check=True)
                    self.assertEqual(result.stdout.strip(), "refused")
                result = subprocess.run([sys.executable, "-c", child], env=env,
                                        capture_output=True, text=True, timeout=20, check=True)
                self.assertEqual(result.stdout.strip(), "acquired")
