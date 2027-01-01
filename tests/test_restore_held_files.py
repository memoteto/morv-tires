"""A restore that meets a file another program holds fails cleanly, keeps the original, and can be retried."""
import ctypes
import errno
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from morv.infra import backup, private_files
from tests.test_backup_crypto import PW
from tests.test_restore_damaged_database import DamagedRestoreBase, digest

WINDOWS = sys.platform == "win32"
NO_SHARING = "needs Windows: only it can hold a file open without delete or rename sharing"


def refuse(match):
    """An os.replace that fails like a held file for the steps `match` selects."""
    real = os.replace

    def replace(src, dst):
        if match(Path(src), Path(dst)):
            raise PermissionError(errno.EACCES, "held by another program", str(dst))
        return real(src, dst)

    return mock.patch.object(os, "replace", replace)


class HeldFilesBase(DamagedRestoreBase):
    def setUp(self):
        super().setUp()
        self.damage_header()
        self.write_logs()
        self.wal = Path(str(self.live) + "-wal")
        self.shm = Path(str(self.live) + "-shm")
        self.before = self.snapshot()

    def assert_failed_cleanly(self, error):
        self.assertEqual(backup.RESTORE_HELD, str(error), "a plain Arabic message, not an OS error text")
        self.assert_original_intact(self.before)
        self.assertEqual([], list(self.dir.glob("*.restore-intent*")), "no note of a half-made swap")
        self.assertEqual([], list((self.dir / "backups").glob("damaged_*.part")))

    def assert_retry_succeeds(self):
        for p in (self.dir / "backups").glob("damaged_*"):
            p.unlink()
        backup.restore_damaged(self.live, self.source, PW)
        self.assertEqual(["Fake Before"], self.customers())
        self.assertTrue(backup.verify_db_file(self.live)[0])


class HeldFileLogicTest(HeldFilesBase):
    """The same logic on any platform: the held step is simulated by a PermissionError."""

    def attempt(self):
        with self.assertRaises(backup.BackupError) as raised:
            backup.restore_damaged(self.live, self.source, PW)
        return raised.exception

    def test_a_held_database_file_at_the_start(self):
        real = open

        def held(path, *args, **kwargs):
            if Path(path) == self.live:
                raise PermissionError(errno.EACCES, "held", str(path))
            return real(path, *args, **kwargs)

        with mock.patch.object(backup, "database_damage", return_value=None), \
                mock.patch.object(backup, "open", held, create=True):
            with self.assertRaises(backup.BackupError) as raised:
                backup.restore_damaged(self.live, self.source, PW)
        self.assertEqual(backup.RESTORE_HELD, str(raised.exception))
        self.assert_original_intact(self.before)
        self.assert_retry_succeeds()

    def test_a_hold_at_the_damaged_copy_step(self):
        real = private_files.copy_plain

        def copy(src, dst, **kw):
            if "damaged_" in Path(dst).name:
                Path(dst).write_bytes(b"half")
                raise PermissionError(errno.EACCES, "held", str(src))
            return real(src, dst, **kw)

        with mock.patch.object(backup.private_files, "copy_plain", copy):
            error = self.attempt()
        self.assert_failed_cleanly(error)
        self.assertEqual([], list((self.dir / "backups").glob("damaged_*")), "no half copy is left")
        self.assert_retry_succeeds()

    def test_a_hold_when_the_swap_note_is_written(self):
        with refuse(lambda src, dst: dst.name.endswith(".restore-intent")):
            error = self.attempt()
        self.assert_failed_cleanly(error)
        self.assert_retry_succeeds()

    def test_a_hold_on_the_log_when_it_is_set_aside(self):
        with refuse(lambda src, dst: dst.name == "morv_tires.db-wal.restore-aside"):
            error = self.attempt()
        self.assert_failed_cleanly(error)
        self.assert_retry_succeeds()

    def test_a_hold_on_the_second_log_after_the_first_was_set_aside_puts_the_first_back(self):
        with refuse(lambda src, dst: dst.name == "morv_tires.db-shm.restore-aside"):
            error = self.attempt()
        self.assert_failed_cleanly(error)
        self.assertEqual(b"wal of the damaged data", self.wal.read_bytes())
        self.assert_retry_succeeds()

    def test_a_hold_on_the_database_file_at_the_swap(self):
        with refuse(lambda src, dst: dst == self.live):
            error = self.attempt()
        self.assert_failed_cleanly(error)
        self.assert_retry_succeeds()

    def test_a_hold_that_also_blocks_the_undo_leaves_a_note_and_the_next_start_puts_everything_back(self):
        with refuse(lambda src, dst: dst == self.live or dst.name in ("morv_tires.db-wal", "morv_tires.db-shm")):
            error = self.attempt()
        self.assertEqual(backup.SWAP_PENDING, str(error))
        self.assertTrue(backup._intent_path(self.live).exists())
        self.assertEqual("rolled_back", backup.recover_interrupted_restore(self.live))
        self.assert_original_intact(self.before)
        self.assert_retry_succeeds()


def _hold(path: Path, share: int):
    """Opens `path` the way a scanner does, refusing the sharing named by `share` (0 = none)."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                   ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    handle = kernel.CreateFileW(str(path), 0x80000000, share, None, 3, 0x80, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise OSError(ctypes.get_last_error(), "cannot hold the test file")
    return kernel, handle


@unittest.skipUnless(WINDOWS, NO_SHARING)
class HeldFileWindowsTest(HeldFilesBase):
    """Real handles: another open of the file with no delete or rename sharing, taken at the chosen step."""
    FILE_SHARE_READ = 1

    def setUp(self):
        super().setUp()
        self.handles = []
        self.addCleanup(self.release)

    def hold(self, path, share):
        self.handles.append(_hold(path, share))

    def release(self):
        while self.handles:
            kernel, handle = self.handles.pop()
            kernel.CloseHandle(ctypes.c_void_p(handle))

    def after(self, owner, name, action):
        real = getattr(owner, name)

        def wrapped(*args, **kwargs):
            result = real(*args, **kwargs)
            action()
            return result

        return mock.patch.object(owner, name, wrapped)

    def run_held(self, patcher):
        with patcher:
            with self.assertRaises(backup.BackupError) as raised:
                backup.restore_damaged(self.live, self.source, PW)
        self.release()
        self.assert_failed_cleanly(raised.exception)
        self.assertEqual(digest(self.live), self.before[self.live.name])
        self.assert_retry_succeeds()

    def test_the_database_held_without_sharing_before_anything_starts(self):
        self.hold(self.live, 0)
        with self.assertRaises(backup.BackupError) as raised:
            backup.restore_damaged(self.live, self.source, PW)
        self.release()
        self.assertEqual(backup.RESTORE_HELD, str(raised.exception))
        self.assert_original_intact(self.before)
        self.assert_retry_succeeds()

    def test_the_database_held_when_the_damaged_copy_is_made(self):
        real = private_files.copy_plain

        def copy(src, dst, **kw):
            if "damaged_" in Path(dst).name and Path(src) == self.live:
                self.hold(self.live, 0)
            return real(src, dst, **kw)

        self.run_held(mock.patch.object(backup.private_files, "copy_plain", copy))

    def test_the_log_held_when_it_is_set_aside(self):
        self.run_held(self.after(backup, "_record_recovery", lambda: self.hold(self.wal, 0)))

    def test_the_second_log_held_when_it_is_set_aside(self):
        self.run_held(self.after(backup, "_record_recovery", lambda: self.hold(self.shm, 0)))

    def test_the_database_held_for_reading_only_when_the_file_is_swapped_in(self):
        self.run_held(self.after(backup, "_record_recovery", lambda: self.hold(self.live, self.FILE_SHARE_READ)))


if __name__ == "__main__":
    unittest.main()
