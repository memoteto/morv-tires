"""Retention: restore-safety copies are kept to 20 and the last good one stays; a day holds one slot."""
import errno
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from morv.infra import backup, customers, vault
from morv.infra.db.connection import open_db
from tests import test_backup_crypto
from tests.test_backup_crypto import PW


def _fake(folder: Path, when: datetime, kind: str, serial: int = 0, content: bytes = b"x") -> Path:
    path = folder / f"morv_tires_{when:%Y%m%d_%H%M%S}_{serial:06d}_{kind}.mtb"
    path.write_bytes(content)
    return path


class SafetyRetentionTest(test_backup_crypto._Device):
    def _names_in(self, path: Path) -> set[str]:
        out = self.dir / "peek.db"
        vault.open_vault(path, out, secret=PW)
        peek = sqlite3.connect(out)
        try:
            return {r[0] for r in peek.execute("SELECT name FROM customers")}
        finally:
            peek.close()
            for f in (out, Path(f"{out}-wal"), Path(f"{out}-shm")):
                f.unlink(missing_ok=True)

    def _folder(self, name="folder") -> Path:
        folder = self.dir / name
        folder.mkdir()
        return folder

    def test_six_restores_in_a_row_leave_the_only_copy_of_the_latest_work(self):
        source = backup.create_backup(self.con, "manual").path
        customers.create(self.con, self.admin, customers.Customer(None, "Fake Latest Work", "01099990001"))
        dek = backup.device_dek(self.con)
        db = self.dir / "morv_tires.db"
        self.con.close()
        for _ in range(6):
            backup.restore_file(db, source, dek=dek, by=self.admin)
        self.con = open_db(db)
        backup.run_scheduled(self.con)                      # the next daily, with its retention
        safety = [b for b in backup.list_backups() if b.kind == "safety"]
        self.assertEqual(6, len(safety), "a restore-safety copy is not removed after only six restores")
        self.assertTrue(any("Fake Latest Work" in self._names_in(b.path) for b in safety),
                        "the work the first restore replaced must still be recoverable")

    def test_safety_copies_are_kept_to_twenty_and_other_kinds_to_five(self):
        folder = self._folder()
        now = datetime.now().replace(microsecond=0)
        for i in range(25):
            _fake(folder, now - timedelta(days=40 + i), "safety", i)
        for kind in ("manual", "pre_migration"):
            for i in range(8):
                _fake(folder, now - timedelta(days=40 + i), kind, i)
        _fake(folder, now - timedelta(days=1), "daily")           # newer than every safety copy
        backup.prune(folder)
        kept = backup.list_backups(folder)
        for kind, count in (("safety", backup.KEEP_SAFETY), ("manual", backup.KEEP_OTHER),
                            ("pre_migration", backup.KEEP_OTHER)):
            self.assertEqual(count, len([b for b in kept if b.kind == kind]), kind)
        self.assertEqual(20, backup.KEEP_SAFETY)
        newest = sorted((b.at for b in kept if b.kind == "safety"), reverse=True)
        self.assertEqual(now - timedelta(days=40), newest[0], "the newest safety copies are the ones kept")

    def test_the_newest_safety_copy_is_never_removed_whatever_the_cap(self):
        folder = self._folder()
        now = datetime.now().replace(microsecond=0)
        for i in range(3):
            _fake(folder, now - timedelta(days=10 + i), "safety", i)
        _fake(folder, now - timedelta(days=1), "daily")
        with mock.patch.object(backup, "KEEP_SAFETY", 0):
            backup.prune(folder)
        left = [b for b in backup.list_backups(folder) if b.kind == "safety"]
        self.assertEqual([now - timedelta(days=10)], [b.at for b in left])

    def test_the_newest_copy_that_reads_back_whole_is_kept_when_a_newer_one_is_damaged(self):
        for _ in range(3):
            backup.create_backup(self.con, "safety")
        backup.create_backup(self.con, "daily")                    # newer than the safety copies' second
        copies = [b for b in backup.list_backups() if b.kind == "safety"]    # newest first
        newest, middle, oldest = copies
        newest.path.write_bytes(b"torn by a bad disk")
        with mock.patch.object(backup, "KEEP_SAFETY", 1):
            backup.prune(dek=backup.device_dek(self.con))
        left = {b.path for b in backup.list_backups() if b.kind == "safety"}
        self.assertEqual({newest.path, middle.path}, left,
                         "the damaged newest stays by the cap and the newest good one is not lost with the oldest")
        self.assertTrue(vault.opens_with(middle.path, backup.device_dek(self.con)))

    def test_safety_copies_newer_than_every_other_backup_stay_until_a_newer_one_exists(self):
        folder = self._folder()
        now = datetime.now().replace(microsecond=0)
        _fake(folder, now - timedelta(days=3), "daily")
        for i in range(4):
            _fake(folder, now - timedelta(days=2, hours=i), "safety", i)
        with mock.patch.object(backup, "KEEP_SAFETY", 2):
            backup.prune(folder)
            self.assertEqual(4, len([b for b in backup.list_backups(folder) if b.kind == "safety"]),
                             "no other backup holds what these hold")
            _fake(folder, now - timedelta(days=1), "daily")        # now a newer backup exists
            backup.prune(folder)
        self.assertEqual(2, len([b for b in backup.list_backups(folder) if b.kind == "safety"]))


class DailySlotTest(test_backup_crypto._Device):
    def test_two_copies_of_one_day_do_not_cost_an_older_day(self):
        folder = self.dir / "folder"
        folder.mkdir()
        start = datetime(2026, 3, 1, 9, 0, 0)
        for day in range(14):
            _fake(folder, start + timedelta(days=day), "daily")
        _fake(folder, start + timedelta(days=4, hours=8), "daily", 1)     # a second copy of the fifth day
        backup.prune(folder)
        days = sorted({b.at.date() for b in backup.list_backups(folder)})
        self.assertEqual(14, len(days), "the oldest of the fourteen days must still be there")
        self.assertEqual(15, len(backup.list_backups(folder)))

    def test_a_copy_that_cannot_be_deleted_does_not_stop_the_rest_of_the_retention(self):
        folder = self.dir / "folder"
        folder.mkdir()
        start = datetime(2026, 3, 1, 9, 0, 0)
        files = [_fake(folder, start + timedelta(days=day), "manual", day) for day in range(8)]
        real_unlink = Path.unlink

        def held(path, *a, **k):
            if path == files[0]:
                raise PermissionError(errno.EACCES, "in use by another program")
            return real_unlink(path, *a, **k)

        with mock.patch.object(Path, "unlink", held), mock.patch.object(backup.log, "warning"):
            removed = backup.prune(folder)
        self.assertEqual(sorted(files[1:3]), sorted(removed), "the others go; the held one waits for the next run")
        self.assertTrue(files[0].exists())
