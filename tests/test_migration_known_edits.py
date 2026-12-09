"""Check that the one merged migration edited after merge is tolerated and nothing else is."""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.infra.db import migrator

OLD_0032 = "4dd9c02873e350f6d160df5b85f7ea4823d05a546a954de3ce1d589762ef10c5"


class KnownEditedMigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = sqlite3.connect(Path(self.tmp.name) / "t.db", isolation_level=None)
        self.addCleanup(self.con.close)
        self.con.execute("PRAGMA foreign_keys=ON")
        migrator.migrate(self.con)

    def set_checksum(self, version, value):
        self.con.execute("UPDATE schema_migrations SET checksum=? WHERE version=?", (value, version))

    def test_database_that_applied_the_pre_fix_0032_opens(self):
        self.set_checksum(32, OLD_0032)
        self.assertEqual(migrator.pending(self.con), [])

    def test_other_checksums_for_0032_are_still_refused(self):
        self.set_checksum(32, "0" * 64)
        with self.assertRaises(migrator.MigrationError):
            migrator.pending(self.con)

    def test_the_old_0032_checksum_is_not_accepted_for_another_version(self):
        self.set_checksum(33, OLD_0032)
        with self.assertRaises(migrator.MigrationError):
            migrator.pending(self.con)

    def test_edited_current_file_is_still_refused(self):
        folder = Path(self.tmp.name) / "m"
        shutil.copytree(migrator.MIGRATIONS_DIR, folder)
        path = folder / "0032_purchase_return_settlement.sql"
        path.write_text(path.read_text() + "\n-- tamper\n")
        with self.assertRaises(migrator.MigrationError):
            migrator.pending(self.con, migrator.load_migrations(folder))


if __name__ == "__main__":
    unittest.main()
