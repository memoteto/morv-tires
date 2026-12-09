"""Sealed backup files are private to the owner on POSIX, like the database and the device key."""
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path

from morv.core import security
from morv.infra import backup, users
from morv.infra.db.bootstrap import open_main_db


@unittest.skipUnless(os.name == "posix", "POSIX permission bits")
class BackupFileModeTest(unittest.TestCase):
    def test_sealed_backup_is_not_readable_by_group_or_others(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        os.environ["MORV_DATA_DIR"] = str(folder)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        con = open_main_db(folder / "morv_tires.db")
        self.addCleanup(con.close)
        users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
        backup.setup_encryption(con, "Morv-Tires-2026", security.new_recovery_key())
        old = os.umask(0o022)
        try:
            result = backup.create_backup(con, "manual")
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(os.stat(result.path).st_mode) & 0o077, 0)
