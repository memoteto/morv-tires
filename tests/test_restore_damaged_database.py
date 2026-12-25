"""Restoring a damaged shop database before login: verified copy, kept original, atomic swap, rollback."""
import errno
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from morv.core import security
from morv.infra import backup, customers, keystore, users, vault
from morv.infra.db.bootstrap import open_main_db
from tests import test_backup_crypto
from tests.test_backup_crypto import PW

ROOT = Path(__file__).resolve().parent.parent
PLAIN_FULL = "مساحة"
KILL_AT_SWAP = """
import os, sys
from pathlib import Path
from morv.infra import backup

data = Path(os.environ["MORV_DATA_DIR"])
real = os.replace


def replace(src, dst):
    if str(dst).endswith("morv_tires.db"):
        os._exit(17)
    return real(src, dst)


os.replace = replace
backup.restore_damaged(data / "morv_tires.db", sys.argv[1], sys.argv[2])
"""


def digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class DamagedRestoreBase(test_backup_crypto._Device):
    def setUp(self):
        super().setUp()
        customers.create(self.con, self.admin, customers.Customer(None, "Fake Before", "01099990001"))
        self.source = backup.create_backup(self.con, "manual").path
        customers.create(self.con, self.admin, customers.Customer(None, "Fake After", "01099990002"))
        self.con.close()
        self.live = self.dir / "morv_tires.db"
        self.device_key = keystore.load_dek()

    def damage_header(self):
        raw = self.live.read_bytes()
        self.live.write_bytes(b"\x00" * 200 + raw[200:])

    def damage_page(self):
        con = sqlite3.connect(self.live)
        root = con.execute("SELECT rootpage FROM sqlite_master WHERE name='customers'").fetchone()[0]
        size = con.execute("PRAGMA page_size").fetchone()[0]
        con.close()
        raw = bytearray(self.live.read_bytes())
        raw[(root - 1) * size:root * size] = b"\xff" * size
        self.live.write_bytes(bytes(raw))

    def snapshot(self):
        """Every file of the data folder; SQLite's own -wal and -shm are compared only where a test wrote them."""
        return {p.name: digest(p) for p in self.dir.iterdir()
                if p.is_file() and p.name != "morv.lock" and not p.name.endswith(("-shm", "-wal"))}

    def write_logs(self):
        self.logs = {}
        for suffix, data in (("-wal", b"wal of the damaged data"), ("-shm", b"shm")):
            path = Path(str(self.live) + suffix)
            path.write_bytes(data)
            self.logs[path] = data

    def assert_original_intact(self, before):
        now = self.snapshot()
        for name, value in before.items():
            self.assertEqual(value, now.get(name), f"{name} is as it was")
        self.assertEqual([], list(self.dir.glob("morv_tires.db.restore-new*")))
        self.assertEqual([], list(self.dir.glob("*.restore-aside")))
        self.assertIsNotNone(backup.database_damage(self.live), "the next start still offers the restore")
        self.assertEqual(self.device_key, keystore.load_dek())
        for path, data in getattr(self, "logs", {}).items():
            self.assertEqual(data, path.read_bytes(), f"{path.name} is as it was")

    def customers(self):
        con = sqlite3.connect(self.live)
        try:
            return sorted(r[0] for r in con.execute("SELECT name FROM customers"))
        finally:
            con.close()


class DiagnosisTest(DamagedRestoreBase):
    def test_a_whole_database_is_not_damaged(self):
        self.assertIsNone(backup.database_damage(self.live))

    def test_a_missing_or_empty_file_is_not_a_damaged_database(self):
        self.assertIsNone(backup.database_damage(self.dir / "nothing.db"))
        empty = self.dir / "empty.db"
        empty.write_bytes(b"")
        self.assertIsNone(backup.database_damage(empty))

    def test_a_database_of_another_program_is_not_ours_to_replace(self):
        other = self.dir / "other.db"
        raw = sqlite3.connect(other)
        raw.execute("CREATE TABLE t (a)")
        raw.commit()
        raw.close()
        self.assertIsNone(backup.database_damage(other))

    def test_a_ruined_header_and_a_ruined_page_are_both_damage(self):
        self.damage_header()
        self.assertIsNotNone(backup.database_damage(self.live))
        shutil.copy(self.source, self.dir / "keep.mtb")
        vault.open_vault(self.source, self.live, secret=PW)
        self.assertIsNone(backup.database_damage(self.live))
        self.damage_page()
        self.assertIsNotNone(backup.database_damage(self.live))


class RestoreDamagedTest(DamagedRestoreBase):
    def test_a_whole_database_is_refused_and_untouched(self):
        before = self.snapshot()
        with self.assertRaises(backup.BackupError):
            backup.restore_damaged(self.live, self.source, PW)
        self.assertEqual(before, self.snapshot())

    def test_restore_with_the_password_keeps_the_damaged_file_and_swaps_atomically(self):
        for damage in (self.damage_header, self.damage_page):
            with self.subTest(damage=damage.__name__):
                if damage is self.damage_page:
                    vault.open_vault(self.source, self.live, secret=PW)
                damage()
                wal = Path(str(self.live) + "-wal")
                wal.write_bytes(b"fake wal of the damaged data")
                damaged = self.live.read_bytes()
                kept = backup.restore_damaged(self.live, self.source, PW)
                self.assertEqual(damaged, kept.read_bytes(), "the damaged file is kept byte for byte")
                self.assertEqual(b"fake wal of the damaged data",
                                 Path(str(kept) + "-wal").read_bytes(), "and so is its log")
                self.assertFalse(wal.exists())
                self.assertIsNone(backup.database_damage(self.live))
                self.assertEqual(["Fake Before"], self.customers())
                self.assertEqual([], list(self.dir.glob("*.restore-*")))
                con = sqlite3.connect(self.live)
                row = con.execute("SELECT user_id, action, detail FROM audit_log "
                                  "WHERE action='backup.restore'").fetchone()
                con.close()
                self.assertIsNone(row[0])
                self.assertIn(kept.name, row[2])
                self.assertEqual(self.device_key, keystore.load_dek())
                self.assertTrue(backup.verify_db_file(self.live)[0])
                for p in (self.dir / "backups").glob("damaged_*"):
                    p.unlink()

    def test_restore_with_the_recovery_key(self):
        self.damage_header()
        backup.restore_damaged(self.live, self.source, self.rk)
        self.assertEqual(["Fake Before"], self.customers())

    def test_a_plain_copy_is_refused_before_login_whatever_the_secret(self):
        plain = self.dir / "plain.db"
        vault.open_vault(self.source, plain, secret=PW)
        self.damage_header()
        before = self.snapshot()
        for secret in ("", PW):
            with self.assertRaises(backup.BackupError) as raised:
                backup.restore_damaged(self.live, plain, secret)
            self.assertEqual(backup.PLAIN_REFUSED, str(raised.exception))
        self.assertEqual(before, self.snapshot())
        self.assertEqual([], list((self.dir / "backups").glob("damaged_*")))

    def test_a_readable_database_that_fails_its_checks_needs_no_logged_in_user(self):
        self.damage_page()
        backup.restore_damaged(self.live, self.source, PW)
        self.assertEqual(["Fake Before"], self.customers())

    def _refused(self, source, secret, error=(backup.BackupError, vault.VaultError)):
        self.damage_header()
        self.write_logs()
        before = self.snapshot()
        with self.assertRaises(error) as raised:
            backup.restore_damaged(self.live, source, secret)
        self.assert_original_intact(before)
        self.assertEqual([], list((self.dir / "backups").glob("damaged_*")), "nothing was kept: nothing changed")
        return raised.exception

    def test_a_wrong_password_changes_nothing(self):
        self._refused(self.source, "Wrong-Password-1")

    def test_a_wrong_recovery_key_changes_nothing(self):
        self._refused(self.source, security.new_recovery_key())

    def test_no_secret_for_an_encrypted_copy_changes_nothing(self):
        self._refused(self.source, "")

    def test_a_tampered_copy_changes_nothing(self):
        bad = self.dir / "tampered.mtb"
        raw = bytearray(self.source.read_bytes())
        raw[len(raw) // 2] ^= 1
        bad.write_bytes(bytes(raw))
        self._refused(bad, PW)

    def test_a_truncated_copy_changes_nothing(self):
        bad = self.dir / "cut.mtb"
        raw = self.source.read_bytes()
        bad.write_bytes(raw[: len(raw) // 2])
        self._refused(bad, PW)

    def test_a_copy_that_is_not_a_database_changes_nothing(self):
        bad = self.dir / "junk.mtb"
        bad.write_bytes(b"not a database" * 50)
        self._refused(bad, PW)

    def test_a_copy_of_another_shop_changes_nothing(self):
        other = Path(tempfile.mkdtemp())
        mine = os.environ["MORV_DATA_DIR"]
        try:
            os.environ["MORV_DATA_DIR"] = str(other)
            con = open_main_db(other / "morv_tires.db")
            users.create_user(con, None, "admin", "x", "Admin12345", "manager")
            backup.setup_encryption(con, "Other-Shop-Pass-9", security.new_recovery_key())
            foreign = backup.create_backup(con, "manual").path
            con.close()
        finally:
            os.environ["MORV_DATA_DIR"] = mine
        kept = self.dir / "foreign.mtb"
        shutil.copy(foreign, kept)
        shutil.rmtree(other, ignore_errors=True)
        error = self._refused(kept, "Other-Shop-Pass-9")
        self.assertIn("محلًّا آخر", str(error))

    def test_without_a_device_key_the_live_keyring_still_tells_another_shop_apart(self):
        other = Path(tempfile.mkdtemp())
        mine = os.environ["MORV_DATA_DIR"]
        try:
            os.environ["MORV_DATA_DIR"] = str(other)
            con = open_main_db(other / "morv_tires.db")
            users.create_user(con, None, "admin", "x", "Admin12345", "manager")
            backup.setup_encryption(con, "Other-Shop-Pass-9", security.new_recovery_key())
            foreign = backup.create_backup(con, "manual").path
            con.close()
        finally:
            os.environ["MORV_DATA_DIR"] = mine
        kept = self.dir / "foreign.mtb"
        shutil.copy(foreign, kept)
        shutil.rmtree(other, ignore_errors=True)
        keystore.forget_dek()
        self.damage_page()
        before = self.snapshot()
        with self.assertRaises(backup.BackupError) as raised:
            backup.restore_damaged(self.live, kept, "Other-Shop-Pass-9")
        self.assertIn("محلًّا آخر", str(raised.exception))
        self.assertEqual(before, self.snapshot())

    def test_without_a_device_key_and_a_readable_live_keyring_the_identity_is_matched_silently(self):
        keystore.forget_dek()
        self.damage_page()
        backup.restore_damaged(self.live, self.source, PW)
        self.assertEqual(["Fake Before"], self.customers())
        self.assertNotIn("هوية المحل", self.restore_audit_detail())

    def test_an_unmatched_identity_is_refused_until_the_user_confirms_it(self):
        keystore.forget_dek()
        self.damage_header()
        before = self.snapshot()
        with self.assertRaises(backup.IdentityUnmatched) as raised:
            backup.restore_damaged(self.live, self.source, PW)
        self.assertIn("تعذّر التأكد", str(raised.exception))
        self.assertEqual(before, self.snapshot())
        self.assertEqual([], list((self.dir / "backups").glob("damaged_*")))

    def test_a_wrong_secret_is_still_a_plain_refusal_when_the_identity_is_unmatched(self):
        keystore.forget_dek()
        self.damage_header()
        before = self.snapshot()
        with self.assertRaises(Exception) as raised:
            backup.restore_damaged(self.live, self.source, "Wrong-Pass-123", identity_confirmed=True)
        self.assertNotIsInstance(raised.exception, backup.IdentityUnmatched)
        self.assertEqual(before, self.snapshot())

    def test_a_confirmed_unmatched_identity_restores_keeps_the_original_and_notes_it(self):
        keystore.forget_dek()
        self.damage_header()
        damaged = self.live.read_bytes()
        backup.restore_damaged(self.live, self.source, PW, identity_confirmed=True)
        self.assertEqual(self.device_key, keystore.load_dek())
        self.assertEqual(["Fake Before"], self.customers())
        kept = [p for p in (self.dir / "backups").glob("damaged_*") if p.suffix == ".db"]
        self.assertEqual([damaged], [p.read_bytes() for p in kept])
        self.assertIn("لم تُطابَق هوية المحل", self.restore_audit_detail())

    def test_a_confirmation_never_lets_another_shops_copy_through(self):
        keystore.forget_dek()
        self.damage_page()
        with mock.patch.object(backup, "_shop_fingerprint", return_value="0" * 16):
            with self.assertRaises(backup.BackupError) as raised:
                backup.restore_damaged(self.live, self.source, PW, identity_confirmed=True)
        self.assertIn("محلًّا آخر", str(raised.exception))

    def restore_audit_detail(self):
        con = sqlite3.connect(self.live)
        try:
            return con.execute("SELECT detail FROM audit_log WHERE action='backup.restore'").fetchone()[0]
        finally:
            con.close()

    def test_a_full_disk_while_staging_is_refused_in_plain_words(self):
        self.damage_header()
        before = self.snapshot()
        full = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch.object(vault.private_files, "open_output", side_effect=full):
            with self.assertRaises(backup.BackupError) as raised:
                backup.restore_damaged(self.live, self.source, PW)
        self.assertIn(PLAIN_FULL, str(raised.exception))
        self.assertNotIn("Errno", str(raised.exception))
        self.assert_original_intact(before)

    def test_a_full_disk_while_keeping_the_damaged_file_is_refused_and_nothing_stays_half_done(self):
        self.damage_header()
        before = self.snapshot()
        real = backup.private_files.copy_plain

        def full(src, dst, **kw):
            if "damaged_" in Path(dst).name:
                Path(dst).write_bytes(b"half")
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(src, dst, **kw)

        with mock.patch.object(backup.private_files, "copy_plain", full):
            with self.assertRaises(backup.BackupError) as raised:
                backup.restore_damaged(self.live, self.source, PW)
        self.assertIn(PLAIN_FULL, str(raised.exception))
        self.assert_original_intact(before)
        self.assertEqual([], list((self.dir / "backups").glob("damaged_*")))

    def test_an_interrupted_copy_leaves_the_original_and_no_half_file(self):
        self.damage_header()
        before = self.snapshot()
        real = vault.private_files.open_output

        class Cut:
            def __init__(self, handle):
                self.handle = handle

            def __enter__(self):
                self.handle.__enter__()
                return self

            def __exit__(self, *a):
                return self.handle.__exit__(*a)

            def write(self, data):
                self.handle.write(data[: len(data) // 2])
                raise KeyboardInterrupt

            def __getattr__(self, name):
                return getattr(self.handle, name)

        with mock.patch.object(vault.private_files, "open_output", lambda p, *a, **k: Cut(real(p, *a, **k))):
            with self.assertRaises(KeyboardInterrupt):
                backup.restore_damaged(self.live, self.source, PW)
        self.assert_original_intact(before)

    def _fails_after(self, target, name):
        self.damage_header()
        self.write_logs()
        before = self.snapshot()
        with mock.patch.object(target, name, side_effect=RuntimeError("simulated failure")):
            with self.assertRaises(RuntimeError):
                backup.restore_damaged(self.live, self.source, PW)
        self.assert_original_intact(before)
        for suffix in ("-wal", "-shm"):
            self.assertTrue(Path(str(self.live) + suffix).exists(), f"the {suffix} file is back where it was")
        for p in (self.dir / "backups").glob("damaged_*"):
            p.unlink()
        backup.restore_damaged(self.live, self.source, PW)
        self.assertEqual(["Fake Before"], self.customers(), "and the restore can simply be run again")

    def test_an_exception_after_each_step_leaves_the_original_whole(self):
        steps = (("open_vault", vault), ("verify_db_file", backup), ("_protect_restored_consents", backup),
                 ("_protect_restored_email", backup), ("_keep_damaged", backup), ("_record_recovery", backup),
                 ("_fsync", backup))
        for name, target in steps:
            with self.subTest(step=name):
                self._fails_after(target, name)
                for p in (self.dir / "backups").glob("damaged_*"):
                    p.unlink()
                self.damage_header()

    def test_a_failed_swap_rolls_the_log_files_back(self):
        self.damage_header()
        self.write_logs()
        wal = Path(str(self.live) + "-wal")
        before = self.snapshot()
        real = os.replace

        def replace(src, dst):
            if str(dst) == str(self.live):
                raise PermissionError(errno.EACCES, "held open by another program")
            return real(src, dst)

        with mock.patch.object(os, "replace", replace):
            with self.assertRaises(backup.BackupError):
                backup.restore_damaged(self.live, self.source, PW)
        self.assert_original_intact(before)
        self.assertEqual(b"wal of the damaged data", wal.read_bytes())

    def test_a_power_cut_at_the_swap_leaves_the_original_and_the_restore_can_be_repeated(self):
        self.damage_header()
        wal = Path(str(self.live) + "-wal")
        wal.write_bytes(b"wal of the damaged data")
        env = dict(os.environ, MORV_DATA_DIR=str(self.dir), QT_QPA_PLATFORM="offscreen")
        done = subprocess.run([sys.executable, "-c", KILL_AT_SWAP, str(self.source), PW], env=env, cwd=ROOT,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(17, done.returncode, done.stderr)
        self.assertEqual("rolled_back", backup.recover_interrupted_restore(self.live), "start-up undoes the swap")
        self.assertIsNotNone(backup.database_damage(self.live), "still damaged, so the next start offers the dialog")
        self.assertEqual(b"wal of the damaged data", wal.read_bytes(), "the log is back beside the original")
        backup.restore_damaged(self.live, self.source, PW)
        self.assertEqual(["Fake Before"], self.customers())
        self.assertEqual([], list(self.dir.glob("*.restore-*")), "the restore cleans what the cut left")


class KeptCopyVerificationTest(DamagedRestoreBase):
    def _tear_first(self, count):
        real, seen = backup._sha256, []

        def torn(path):
            if "damaged_" in Path(path).name:
                seen.append(path)
                if len(seen) <= count:
                    return "torn"
            return real(path)

        return mock.patch.object(backup, "_sha256", torn)

    def test_a_kept_copy_that_does_not_verify_is_retried_once_and_both_stay(self):
        self.damage_header()
        with self._tear_first(1):
            kept = backup.restore_damaged(self.live, self.source, PW)
        self.assertEqual(["Fake Before"], self.customers())
        files = list((self.dir / "backups").glob("damaged_*morv_tires.db"))
        self.assertEqual(2, len(files), "the unverified one stays for diagnosis")
        self.assertIn(kept, files)

    def test_two_copies_that_do_not_verify_stop_the_restore(self):
        self.damage_header()
        before = self.snapshot()
        with self._tear_first(99):
            with self.assertRaises(backup.BackupError) as raised:
                backup.restore_damaged(self.live, self.source, PW)
        self.assertEqual(backup._SAFETY_UNVERIFIED, str(raised.exception))
        self.assert_original_intact(before)
        self.assertEqual(2, len(list((self.dir / "backups").glob("damaged_*morv_tires.db"))))


class AsideSweepTest(DamagedRestoreBase):
    def test_log_files_a_cut_off_restore_set_aside_are_swept_at_a_healthy_start(self):
        aside = Path(str(self.live) + "-wal.restore-aside")
        aside.write_bytes(b"old log")
        con = open_main_db(self.live)
        try:
            removed = backup._sweep_restore_leftovers(con)
        finally:
            con.close()
        self.assertIn(aside, removed)
        self.assertFalse(aside.exists())
