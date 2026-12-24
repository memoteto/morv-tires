"""A restore swaps the live database only after the safety copy of it has been read back whole."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest import mock

from morv.infra import backup, customers, keystore, vault
from morv.infra.db.connection import open_db
from tests import test_backup_crypto
from tests.test_backup_crypto import PW

ROOT = Path(__file__).resolve().parent.parent

UNVERIFIED = "تعذّر التحقق من نسخة الأمان التي حُفظت قبل الاستعادة؛ بقيت للفحص في مجلد النسخ"

# Restores a backup over the live data and dies the moment the safety copy is about to be read back.
KILL_CHILD = """
import os, sys
from pathlib import Path
from morv.infra import backup, users, vault
from morv.infra.db.connection import open_db

data, source = Path(os.environ["MORV_DATA_DIR"]), Path(sys.argv[1])
con = open_db(data / "morv_tires.db")
admin = users.login(con, "admin", "Admin12345")
con.close()
real = vault.opens_with


def dying(path, dek):
    if str(path).endswith("_safety.mtb"):
        os._exit(17)
    return real(path, dek)


vault.opens_with = dying
backup.restore_file(data / "morv_tires.db", source, secret=sys.argv[2], by=admin)
print("RESTORED")
"""


class RestoreSafetyCopyTest(test_backup_crypto._Device):
    def setUp(self):
        super().setUp()
        customers.create(self.con, self.admin, customers.Customer(None, "Fake Before", "01099990001"))
        self.source = backup.create_backup(self.con, "manual").path
        customers.create(self.con, self.admin, customers.Customer(None, "Fake After", "01099990002"))
        self.con.close()
        self.live = self.dir / "morv_tires.db"
        self.device_key = keystore.load_dek()

    def _names(self, path: Path) -> list[str]:
        con = sqlite3.connect(path)
        try:
            return sorted(r[0] for r in con.execute("SELECT name FROM customers"))
        finally:
            con.close()

    def _safety_files(self) -> list[Path]:
        return sorted((self.dir / "backups").glob("*_safety*"))

    def _assert_untouched(self, killed: bool = False):
        self.assertEqual(["Fake After", "Fake Before"], self._names(self.live), "the live data are as they were")
        con = sqlite3.connect(self.live)
        try:
            self.assertEqual("ok", con.execute("PRAGMA integrity_check").fetchone()[0])
            self.assertEqual(0, con.execute(
                "SELECT count(*) FROM audit_log WHERE action='backup.restore'").fetchone()[0])
        finally:
            con.close()
        if not killed:                                     # A killed process cannot clean up: the next start does
            self.assertEqual([], list(self.dir.glob("morv_tires.db.restore-new*")), "no half-made replacement is left")
        self.assertEqual(self.device_key, keystore.load_dek(), "the device key is as it was")

    def _restore(self, **kw):
        return backup.restore_file(self.live, self.source, secret=PW, by=self.admin, **kw)

    def test_a_restore_reads_the_safety_copy_back_before_it_swaps_the_live_data(self):
        events = []
        real_opens, real_replace = vault.opens_with, os.replace

        def opens(path, dek):
            events.append(("read back", Path(path).name))
            return real_opens(path, dek)

        def replace(src, dst):
            events.append(("swap", Path(dst).name))
            return real_replace(src, dst)

        with mock.patch.object(vault, "opens_with", opens), mock.patch.object(os, "replace", replace):
            safety = self._restore()
        self.assertEqual(["Fake Before"], self._names(self.live))
        self.assertTrue(safety.exists() and vault.opens_with(safety, keystore.load_dek()))
        read = events.index(("read back", safety.name))
        self.assertLess(read, events.index(("swap", "morv_tires.db")), events)

    def test_a_safety_copy_that_does_not_read_back_stops_the_restore(self):
        real = vault.opens_with
        with mock.patch.object(vault, "opens_with",
                               lambda path, dek: False if str(path).endswith("_safety.mtb") else real(path, dek)):
            with self.assertRaises(backup.BackupError) as raised:
                self._restore()
        self.assertEqual(UNVERIFIED, str(raised.exception))
        self._assert_untouched()
        self.assertEqual(1, len(self._safety_files()), "the safety file is kept for diagnosis")

    def test_a_torn_safety_copy_stops_the_restore_and_stays_for_diagnosis(self):
        real_seal = vault.seal

        def torn(plain, out, dek, ring, meta):
            real_seal(plain, out, dek, ring, meta)
            raw = Path(out).read_bytes()
            Path(out).write_bytes(raw[: len(raw) // 2])

        with mock.patch.object(vault, "seal", torn):
            with self.assertRaises(backup.BackupError) as raised:
                self._restore()
        self.assertEqual(UNVERIFIED, str(raised.exception))
        self._assert_untouched()
        self.assertEqual(1, len(self._safety_files()))

    def test_the_restore_can_be_retried_once_the_copy_can_be_verified(self):
        real = vault.opens_with
        with mock.patch.object(vault, "opens_with",
                               lambda path, dek: False if str(path).endswith("_safety.mtb") else real(path, dek)):
            with self.assertRaises(backup.BackupError):
                self._restore()
        safety = self._restore()
        self.assertEqual(["Fake Before"], self._names(self.live))
        self.assertTrue(vault.opens_with(safety, keystore.load_dek()))
        self.assertEqual(2, len(self._safety_files()), "the kept file is not touched by the retry")

    def test_a_plain_safety_copy_that_does_not_check_out_stops_the_restore_too(self):
        plain = self.dir / "plain-source.db"
        vault.open_vault(self.source, plain, secret=PW)
        real = backup.verify_db_file
        with mock.patch.object(backup, "verify_db_file",
                               lambda path: (False, "raw") if "_safety" in Path(path).name else real(path)):
            with self.assertRaises(backup.BackupError) as raised:
                backup.restore_file(self.live, plain, by=self.admin)
        self.assertEqual(UNVERIFIED, str(raised.exception))
        self._assert_untouched()
        self.assertEqual(1, len(list((self.dir / "backups").glob("*_safety.db"))))

    def test_a_kill_while_the_safety_copy_is_read_back_leaves_the_live_data_alone(self):
        env = dict(os.environ, MORV_DATA_DIR=str(self.dir), QT_QPA_PLATFORM="offscreen")
        done = subprocess.run([sys.executable, "-c", KILL_CHILD, str(self.source), PW], env=env, cwd=ROOT,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(17, done.returncode, done.stderr)
        self._assert_untouched(killed=True)
        self.assertEqual(1, len(self._safety_files()))
        self.assertTrue(vault.opens_with(self._safety_files()[0], keystore.load_dek()), "it is whole: the kill came later")
        con = open_db(self.live)
        try:
            backup.run_scheduled(con)                              # the next start sweeps what a kill leaves
        finally:
            con.close()
        self.assertEqual([], list(self.dir.glob("morv_tires.db.restore-new*")))
        self.assertEqual(1, len(self._safety_files()), "the safety copy survives the sweep")
        self._restore()                                            # and the restore can simply be run again
        self.assertEqual(["Fake Before"], self._names(self.live))
