"""A restore swaps the live database only after a faithful safety copy of it is read back; one retry."""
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

# Restores a backup over the live data and dies when a safety copy is read back: the first time, or on the
# retry (argv[3] == "retry", the first read-back then reports a copy that does not verify).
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
reads = []


def dying(path, dek):
    if str(path).endswith("_safety.mtb"):
        reads.append(1)
        if sys.argv[3] != "retry":
            os._exit(17)
        if len(reads) == 1:
            return False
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

    def _sealed_names(self, path: Path) -> list[str]:
        out = self.dir / "peek.db"
        vault.open_vault(path, out, secret=PW)
        try:
            return self._names(out)
        finally:
            out.unlink(missing_ok=True)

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

    def _fail_first_read_back(self):
        real, seen = vault.opens_with, []

        def opens(path, dek):
            if str(path).endswith("_safety.mtb"):
                seen.append(path)
                return len(seen) > 1 and real(path, dek)
            return real(path, dek)

        return mock.patch.object(vault, "opens_with", opens)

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
        self.assertEqual(2, len(self._safety_files()), "both safety files are kept for diagnosis")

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
        self.assertEqual(2, len(self._safety_files()))

    def test_the_first_safety_copy_failing_makes_one_fresh_copy_and_the_restore_goes_on(self):
        with self._fail_first_read_back():
            safety = self._restore()
        self.assertEqual(["Fake Before"], self._names(self.live))
        self.assertEqual(2, len(self._safety_files()), "the unverified one stays for diagnosis")
        self.assertTrue(vault.opens_with(safety, keystore.load_dek()), "the verified second copy is the one reported")
        self.assertIn(safety, self._safety_files())
        self.assertEqual(["Fake After", "Fake Before"], self._sealed_names(safety), "it holds the data it replaced")

    def test_the_restore_can_be_retried_once_the_copy_can_be_verified(self):
        real = vault.opens_with
        with mock.patch.object(vault, "opens_with",
                               lambda path, dek: False if str(path).endswith("_safety.mtb") else real(path, dek)):
            with self.assertRaises(backup.BackupError):
                self._restore()
        safety = self._restore()
        self.assertEqual(["Fake Before"], self._names(self.live))
        self.assertTrue(vault.opens_with(safety, keystore.load_dek()))
        self.assertEqual(3, len(self._safety_files()), "the two kept files are not touched by the retry")

    def _plain_source(self) -> Path:
        plain = self.dir / "plain-source.db"
        vault.open_vault(self.source, plain, secret=PW)
        return plain

    def _broken_live_link(self) -> None:
        raw = sqlite3.connect(self.live)                    # foreign keys are off here: a live database that fails its own checks
        raw.execute("INSERT INTO user_permissions (user_id, perm, allowed) VALUES (999, 'ghost.perm', 1)")
        raw.commit()
        raw.close()

    def test_a_plain_safety_copy_that_is_not_a_faithful_copy_stops_the_restore_too(self):
        real = backup.private_files.copy_plain

        def torn(src, dst, **kw):
            real(src, dst, **kw)
            if "_safety" in Path(dst).name:
                raw = Path(dst).read_bytes()
                Path(dst).write_bytes(raw[: len(raw) // 2])

        with mock.patch.object(backup.private_files, "copy_plain", torn):
            with self.assertRaises(backup.BackupError) as raised:
                backup.restore_file(self.live, self._plain_source(), by=self.admin)
        self.assertEqual(UNVERIFIED, str(raised.exception))
        self._assert_untouched()
        self.assertEqual(2, len(list((self.dir / "backups").glob("*_safety.db"))))

    def test_a_live_database_that_fails_its_own_checks_is_still_restored_from_a_plain_backup(self):
        self._broken_live_link()
        self.assertFalse(backup.verify_db_file(self.live)[0], "the live data really fail the integrity check")
        safety = backup.restore_file(self.live, self._plain_source(), by=self.admin)
        self.assertEqual(["Fake Before"], self._names(self.live))
        self.assertEqual(1, len(list((self.dir / "backups").glob("*_safety.db"))), "no retry was needed")
        self.assertEqual([], sorted(p.name for p in (self.dir / "backups").glob("*safety*-*")),
                         "reading the copy back leaves no -shm or -wal behind")
        con = sqlite3.connect(safety)
        try:
            self.assertEqual(1, con.execute("SELECT count(*) FROM user_permissions WHERE perm='ghost.perm'").fetchone()[0])
        finally:
            con.close()

    def test_a_live_database_that_fails_its_own_checks_is_still_restored_from_an_encrypted_backup(self):
        self._broken_live_link()
        self._restore()
        self.assertEqual(["Fake Before"], self._names(self.live))
        self.assertEqual(1, len(self._safety_files()))

    def _kill_restore(self, when: str) -> None:
        env = dict(os.environ, MORV_DATA_DIR=str(self.dir), QT_QPA_PLATFORM="offscreen")
        done = subprocess.run([sys.executable, "-c", KILL_CHILD, str(self.source), PW, when], env=env, cwd=ROOT,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(17, done.returncode, done.stderr)
        self._assert_untouched(killed=True)

    def _next_start_then_restore_again(self, kept: int) -> None:
        con = open_db(self.live)
        try:
            backup.run_scheduled(con)                              # the next start sweeps what a kill leaves
        finally:
            con.close()
        self.assertEqual([], list(self.dir.glob("morv_tires.db.restore-new*")))
        self.assertEqual(kept, len(self._safety_files()), "the safety copies survive the sweep")
        self.assertEqual([], sorted(p.name for p in (self.dir / "backups").iterdir() if backup._TEMP_NAME.match(p.name)))
        self._restore()                                            # and the restore can simply be run again
        self.assertEqual(["Fake Before"], self._names(self.live))

    def test_a_kill_while_the_safety_copy_is_read_back_leaves_the_live_data_alone(self):
        self._kill_restore("first")
        self.assertEqual(1, len(self._safety_files()))
        self.assertTrue(vault.opens_with(self._safety_files()[0], keystore.load_dek()), "it is whole: the kill came later")
        self._next_start_then_restore_again(1)

    def test_a_kill_during_the_retry_leaves_the_live_data_alone_and_the_next_start_recovers(self):
        self._kill_restore("retry")
        self.assertEqual(2, len(self._safety_files()), "the unverified copy and the one being read back")
        self._next_start_then_restore_again(2)
