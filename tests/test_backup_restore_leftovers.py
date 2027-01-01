"""Plaintext left by a killed restore or restore test is swept by the next scheduled run."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from morv.infra import backup, vault
from morv.infra.db.connection import open_db
from tests import test_backup_crypto

ROOT = Path(__file__).resolve().parent.parent

KILLED_RESTORE = """
import os, sys
from pathlib import Path
from morv.infra import backup, users
from morv.infra.db.bootstrap import open_main_db

db = Path(os.environ["MORV_DATA_DIR"]) / "morv_tires.db"
con = open_main_db(db)
admin = users.login(con, "admin", "Admin12345")
con.close()

def die(*args, **kwargs):
    os._exit(17)

backup._protect_restored_consents = die
backup.restore_file(db, sys.argv[1], secret=sys.argv[2], by=admin)
"""

KILLED_RESTORE_TEST = """
import os, sys
from pathlib import Path
from morv.infra import backup
from morv.infra.db.connection import open_db

con = open_db(Path(os.environ["MORV_DATA_DIR"]) / "morv_tires.db")

def die(path):
    os._exit(17)

backup.verify_db_file = die
backup.restore_test(con, sys.argv[1])
"""


class RestoreLeftoverTest(test_backup_crypto._Device):
    def setUp(self):
        super().setUp()
        self.scratch = self.dir / "scratch"
        self.scratch.mkdir()
        self.db = self.dir / "morv_tires.db"
        env = mock.patch.dict(os.environ, {"TMPDIR": str(self.scratch), "TMP": str(self.scratch),
                                           "TEMP": str(self.scratch)})
        cached = mock.patch.object(tempfile, "tempdir", str(self.scratch))
        for patcher in (env, cached):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.source = backup.create_backup(self.con, "manual").path

    def _kill_child(self, code, *args):
        env = dict(os.environ, MORV_DATA_DIR=str(self.dir), QT_QPA_PLATFORM="offscreen")
        result = subprocess.run([sys.executable, "-c", code, *args], env=env, cwd=ROOT,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(17, result.returncode, result.stderr)

    def _staged(self):
        return sorted(p.name for p in self.dir.glob("morv_tires.db.restore-new*"))

    def _scratch_folders(self):
        return sorted(p.name for p in self.scratch.glob("morv_restore_test_*"))

    def test_a_killed_restore_leaves_no_readable_database_after_the_next_scheduled_run(self):
        self._kill_child(KILLED_RESTORE, str(self.source), test_backup_crypto.PW)
        self.assertIn("morv_tires.db.restore-new", self._staged(), "the kill must leave the staged copy")
        lines = backup.run_scheduled(self.con)
        self.assertEqual([], self._staged())
        self.assertTrue(any(line.startswith("تنظيف ملفات مؤقتة") for line in lines), lines)
        self.assertEqual("ok", self.con.execute("PRAGMA integrity_check").fetchone()[0])
        self.assertTrue(self.source.exists(), "the backup the restore read must stay")

    def test_a_killed_restore_test_leaves_no_readable_database_after_the_next_scheduled_run(self):
        self._kill_child(KILLED_RESTORE_TEST, str(self.source))
        self.assertEqual(1, len(self._scratch_folders()), "the kill must leave the scratch folder")
        backup.run_scheduled(self.con)
        self.assertEqual([], self._scratch_folders())
        self.assertTrue(self.source.exists(), "the backup the test read must stay")

    def test_a_sweep_during_a_running_restore_spares_its_staged_files(self):
        real = backup._protect_restored_consents
        swept = []

        def sweep_while_staged(staged):
            real(staged)
            con = open_db(self.db)
            try:
                swept.extend(backup._sweep_restore_leftovers(con))
            finally:
                con.close()
            self.assertTrue(staged.exists(), "a running restore must keep its staged database")

        self.con.close()                         # Windows cannot replace a database that is open
        with mock.patch.object(backup, "_protect_restored_consents", sweep_while_staged):
            backup.restore_file(self.db, self.source, secret=test_backup_crypto.PW, by=self.admin)
        self.assertEqual([], swept)
        self.assertEqual([], self._staged())

    def test_a_sweep_during_a_restore_test_spares_its_scratch_folder(self):
        real = backup.verify_db_file
        swept = []

        def sweep_while_decrypted(path):
            result = real(path)
            swept.extend(backup._sweep_restore_leftovers(self.con))
            self.assertTrue(Path(path).exists(), "a running test must keep its decrypted copy")
            return result

        with mock.patch.object(backup, "verify_db_file", sweep_while_decrypted):
            self.assertTrue(backup.restore_test(self.con, self.source).ok)
        self.assertEqual([], swept)
        self.assertEqual([], self._scratch_folders())

    def test_the_sweep_takes_only_this_shops_scratch_folders_and_known_files(self):
        mine = backup._restore_test_prefix(str(self.db))
        other = backup._restore_test_prefix(str(self.dir / "other-shop" / "morv_tires.db"))
        own_dead = self.scratch / (mine + "abcd1234")
        own_with_stranger = self.scratch / (mine + "wxyz5678")
        other_shop_live = self.scratch / (other + "abcd1234")
        legacy_unkeyed = self.scratch / "morv_restore_test_abcd1234"
        for folder in (own_dead, own_with_stranger, other_shop_live, legacy_unkeyed):
            folder.mkdir()
            (folder / "test.db").write_bytes(b"decrypted copy")
        (own_dead / "test.db.part").write_bytes(b"half written")
        (own_with_stranger / "notes.txt").write_text("not ours", encoding="utf-8")
        removed = backup._sweep_restore_leftovers(self.con)
        self.assertEqual([own_dead], removed)
        for kept in (own_with_stranger, other_shop_live, legacy_unkeyed):
            self.assertTrue((kept / "test.db").exists(), f"{kept.name} is not a sweepable leftover")

    def test_the_sweep_never_takes_the_live_database_or_any_kept_copy(self):
        backups = self.dir / "backups"
        kept = [self.db, self.dir / "device.key", self.source,
                backups / "damaged_20261220_090000_000000_morv_tires.db",
                backups / "morv_tires_20261220_090000_000001_safety.mtb"]
        for path in kept[3:]:
            path.write_bytes(b"the only copy of a damaged database")
        (self.dir / "morv_tires.db.restore-new").write_bytes(b"staged")
        (self.dir / "morv_tires.db.restore-new.part").write_bytes(b"half")
        (self.dir / "morv_tires.db.restore-new-wal").write_bytes(b"")
        (self.dir / "morv_tires.db.restore-new-shm").write_bytes(b"")
        before = {p: p.read_bytes() for p in kept}
        removed = backup._sweep_restore_leftovers(self.con)
        self.assertEqual(4, len(removed))
        self.assertEqual([], self._staged())
        for path, content in before.items():
            self.assertEqual(content, path.read_bytes(), f"{path.name} must be untouched")

    def test_a_failed_restore_and_a_failed_restore_test_release_their_claims(self):
        broken = self.dir / "broken.mtb"
        broken.write_bytes(b"not a backup")
        claimed = set(backup._in_flight)
        with self.assertRaises(vault.VaultError):
            backup.restore_file(self.db, broken, secret=test_backup_crypto.PW, by=self.admin)
        self.assertEqual(claimed, backup._in_flight)
        self.assertFalse(backup.restore_test(self.con, broken, secret=test_backup_crypto.PW).ok)
        self.assertEqual(claimed, backup._in_flight)
        self.assertEqual([], self._scratch_folders())
        self.assertEqual([], self._staged())
