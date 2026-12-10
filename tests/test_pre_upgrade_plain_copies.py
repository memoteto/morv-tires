"""Unencrypted pre-upgrade copies never outlive a later successful upgrade."""
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from morv.infra import users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import MigrationError, load_migrations, migrate


def _plain_copies(folder: Path) -> list[str]:
    return sorted(p.name for p in (folder / "backups").glob("*pre_migration*") if p.suffix != ".mtb")


class PlainPreUpgradeCopyTest(unittest.TestCase):
    def test_leftover_from_a_failed_upgrade_is_removed_after_the_next_successful_one(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"MORV_DATA_DIR": tmp}):
            folder = Path(tmp)
            db = folder / "morv_tires.db"
            with closing(open_db(db, create=True)) as con:
                migrate(con, load_migrations()[:60])
                users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")

            def failing_migrate(con, migrations=None, before_apply=None):
                before_apply()
                raise MigrationError("forced failure after the safety copy")

            with patch("morv.infra.db.bootstrap.migrate", failing_migrate), self.assertRaises(MigrationError):
                open_main_db(db)
            self.assertTrue(_plain_copies(folder), "the failed upgrade keeps its plain copy for recovery")
            open_main_db(db).close()
            self.assertEqual(_plain_copies(folder), [])
