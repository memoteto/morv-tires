"""Every temp-file cleanup leaves each kind of recoverable data exactly as it was."""
import hashlib
import os
import tempfile
from pathlib import Path
from unittest import mock

from morv.infra import backup, customers, keystore, settings, vault
from tests import test_backup_crypto


def _fingerprint(path: Path) -> tuple:
    return (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())


class CleanupProtectionTest(test_backup_crypto._Device):
    """Plants every kind of leftover next to every kind of recoverable file, then runs every cleanup."""

    def setUp(self):
        super().setUp()
        self.backups = self.dir / "backups"
        self.usb = self.dir / "usb"
        self.usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(self.usb))
        self.scratch = self.dir / "scratch"
        self.scratch.mkdir()
        env = mock.patch.dict(os.environ, {"TMPDIR": str(self.scratch), "TMP": str(self.scratch),
                                           "TEMP": str(self.scratch)})
        cached = mock.patch.object(tempfile, "tempdir", str(self.scratch))
        for patcher in (env, cached):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.db = self.dir / "morv_tires.db"
        customers.create(self.con, self.admin, customers.Customer(None, "Fake Live Work", "01099990001"))
        self.leftovers = self._plant_leftovers()

    def _plant_leftovers(self) -> list[Path]:
        stem = "morv_tires_20261101_120000_000001_daily.mtb"
        planted = [self.backups / f"{stem}{suffix}"
                   for suffix in (".part", ".part.part", ".snapshot", ".snapshot-wal", ".snapshot-shm", ".snapshot-journal")]
        planted += [self.dir / f"morv_tires.db.restore-new{suffix}" for suffix in ("", ".part", "-wal", "-shm", "-journal")]
        for path in planted:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"a leftover of a process that was killed")
        folder = self.scratch / (backup._restore_test_prefix(str(self.db)) + "abcd1234")
        folder.mkdir()
        (folder / "test.db").write_bytes(b"decrypted copy")
        record, staged = backup._reserve_usb_stage(self.usb / "morv_tires_20261101_120000_000009_daily.mtb")
        return planted + [folder, staged, record]

    def _sweep_everything(self) -> None:
        backup.sweep_leftovers()
        backup.sweep_leftovers(self.usb)
        backup._sweep_restore_leftovers(self.con)
        backup._sweep_usb_stages(self.con)
        backup.run_scheduled(self.con)

    def _protect(self, paths: list[Path]) -> None:
        before = {p: _fingerprint(p) for p in paths}
        self._sweep_everything()
        for path, print_ in before.items():
            self.assertTrue(path.exists(), f"{path.name} was removed by a cleanup")
            self.assertEqual(print_, _fingerprint(path), f"{path.name} was changed by a cleanup")

    def test_the_cleanups_really_remove_what_they_are_for(self):
        self._sweep_everything()
        for path in self.leftovers:
            self.assertFalse(path.exists(), f"{path.name} should have been cleaned: the tests below prove nothing otherwise")

    def test_the_live_database_and_the_work_still_in_its_wal_survive(self):
        wal = Path(f"{self.db}-wal")
        self.assertGreater(wal.stat().st_size, 0, "the test needs committed work that only the WAL holds")
        size = wal.stat().st_size
        self._sweep_everything()
        self.assertTrue(self.db.exists() and wal.exists(), "neither the database nor its WAL may be cleaned")
        self.assertGreaterEqual(wal.stat().st_size, size)
        self.assertEqual("ok", self.con.execute("PRAGMA integrity_check").fetchone()[0])
        self.assertEqual(1, self.con.execute("SELECT count(*) FROM customers WHERE name='Fake Live Work'").fetchone()[0])

    def test_kept_daily_manual_and_pre_migration_copies_survive(self):
        kept = [backup.create_backup(self.con, kind).path for kind in ("daily", "manual", "pre_migration")]
        self._protect(kept)
        for path in kept:
            self.assertTrue(vault.opens_with(path, backup.device_dek(self.con)))

    def test_a_restore_safety_copy_survives(self):
        safety = backup.create_backup(self.con, "safety").path
        self._protect([safety])
        self.assertTrue(vault.opens_with(safety, backup.device_dek(self.con)))

    def test_a_damaged_database_kept_by_a_restore_survives(self):
        damaged = [self.backups / f"damaged_20261220_090000_000000_morv_tires.db{suffix}" for suffix in ("", "-wal", "-shm")]
        for path in damaged:
            path.write_bytes(b"the only copy of a database that failed its check " + path.suffix.encode())
        self._protect(damaged)

    def test_the_device_key_survives(self):
        key = keystore.key_path()
        self.assertTrue(key.exists())
        self._protect([key])
        self.assertIsNotNone(keystore.load_dek())

    def test_files_on_the_flash_survive_including_ones_that_only_look_like_leftovers(self):
        copied = backup.create_backup(self.con, "daily").path
        kept_copy = self.usb / copied.name
        kept_copy.write_bytes(copied.read_bytes())
        strangers = [self.usb / "notes.txt", self.usb / ".hidden.part", self.usb / "morv_tires_whatever.mtb.part",
                     self.usb / f".{copied.name}.00000000000000000000000000000000.part"]
        for path in strangers:
            path.write_bytes(b"the owner's own file")
        self._protect([kept_copy, *strangers])

    def test_files_in_the_backup_folder_that_only_look_like_leftovers_survive(self):
        strangers = [self.backups / name for name in
                     ("notes.txt", "random.part", "morv_tires_whatever.mtb.snapshot",
                      "morv_tires_20261101_120000_000001_daily.mtb.bak", "morv_tires_20261101_120000_000001_daily.mtb.old",
                      "damaged_20261101_120000_000001_morv_tires.db.part")]
        for path in strangers:
            path.write_bytes(b"not a leftover of this program")
        self._protect(strangers)

    def test_a_temp_folder_with_our_name_that_holds_anything_else_survives(self):
        folder = self.scratch / (backup._restore_test_prefix(str(self.db)) + "zzzz9999")
        folder.mkdir()
        ours, stranger = folder / "test.db", folder / "owner-notes.txt"
        ours.write_bytes(b"decrypted copy")
        stranger.write_bytes(b"a file of someone else")
        self._protect([ours, stranger])

    def test_a_claimed_temp_file_survives_every_cleanup(self):
        claimed = self.backups / "morv_tires_20261102_120000_000002_daily.mtb.part"
        claimed.write_bytes(b"a backup being written right now")
        backup._in_flight.add(claimed.resolve())
        self.addCleanup(backup._in_flight.discard, claimed.resolve())
        self._protect([claimed])

    def test_the_sidecars_of_a_snapshot_being_taken_survive_a_cleanup_that_runs_meanwhile(self):
        real = vault.seal
        seen = []

        def seal_after_a_sweep(plain, out, dek, ring, meta):
            sidecars = [Path(f"{plain}{suffix}") for suffix in ("-wal", "-shm", "-journal")]
            for path in sidecars:
                path.write_bytes(b"a snapshot that is still being written")
            backup.sweep_leftovers()
            seen.extend(path.exists() for path in sidecars)
            return real(plain, out, dek, ring, meta)

        with mock.patch.object(vault, "seal", seal_after_a_sweep):
            self.assertTrue(backup.create_backup(self.con, "manual").ok)
        self.assertEqual([True, True, True], seen)
        self.assertEqual([], sorted(p.name for p in self.backups.iterdir() if backup._TEMP_NAME.match(p.name)))
