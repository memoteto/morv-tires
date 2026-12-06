"""Regression contracts for safe publication of encrypted off-device backups."""
import errno
import os
import shutil
from pathlib import Path
from unittest import mock

from morv.infra import backup, settings
from tests import test_backup_crypto


class ExternalCopySafetyTest(test_backup_crypto._Device):
    def setUp(self):
        previous = os.environ.get("MORV_DATA_DIR")
        super().setUp()
        self.addCleanup(self._restore_env, previous)
        self.usb = self.dir / "usb"
        self.usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(self.usb))
        self.local = backup.create_backup(self.con, "manual")
        self.external = backup.copy_to_usb(self.con)
        self.original = self.external.path.read_bytes()
        self.assertEqual(self.original, self.local.path.read_bytes())
        self.assertTrue(backup.restore_test(self.con, self.external.path).ok)
        self.last_usb = settings.get(self.con, "backup.last_usb_at", "")

    @staticmethod
    def _restore_env(previous):
        if previous is not None:
            os.environ["MORV_DATA_DIR"] = previous

    def _assert_preserved(self):
        self.assertEqual(self.local.path.read_bytes(), self.original, "Local backup changed")
        self.assertEqual(settings.get(self.con, "backup.last_usb_at", ""), self.last_usb)
        self.assertEqual(self.con.execute(
            "SELECT status FROM backup_runs WHERE action='usb_copy' ORDER BY id DESC LIMIT 1"
        ).fetchone(), ("failed",))
        self.assertTrue(self.external.path.is_file(), "Previously verified external copy was deleted")
        self.assertEqual(backup._sha256(self.external.path), self.local.sha256,
                         "Previously verified external copy was overwritten")
        self.assertTrue(backup.restore_test(self.con, self.external.path, self.local.sha256).ok)
        self.assertEqual(list(self.usb.iterdir()), [self.external.path], "Temporary copy was not removed")

    def test_disk_full_after_partial_write_preserves_previous_copy(self):
        def interrupted(src, dst, *args, **kwargs):
            self.assertEqual(Path(src), self.local.path)
            with open(src, "rb") as inp, open(dst, "wb") as out:
                out.write(inp.read(128))
                out.flush()
                os.fsync(out.fileno())
            raise OSError(errno.ENOSPC, "injected disk full")

        with mock.patch.object(backup.shutil, "copy2", interrupted):
            with self.assertRaises(backup.BackupError):
                backup.copy_to_usb(self.con)
        self._assert_preserved()

    def test_hash_mismatch_preserves_previous_copy(self):
        real_copy = shutil.copy2

        def corrupt(src, dst, *args, **kwargs):
            result = real_copy(src, dst, *args, **kwargs)
            with open(dst, "r+b") as out:
                out.seek(-1, os.SEEK_END)
                tail = out.read(1)
                out.seek(-1, os.SEEK_END)
                out.write(bytes([tail[0] ^ 1]))
            return result

        with mock.patch.object(backup.shutil, "copy2", corrupt):
            with self.assertRaises(backup.BackupError):
                backup.copy_to_usb(self.con)
        self._assert_preserved()

    def test_replace_failure_preserves_previous_copy(self):
        def refuse(src, dst):
            self.assertEqual(Path(dst), self.external.path)
            self.assertEqual(Path(src).parent, self.external.path.parent)
            self.assertNotEqual(Path(src), self.external.path)
            self.assertEqual(backup._sha256(Path(src)), self.local.sha256)
            raise OSError(errno.EACCES, "injected publication failure")

        with mock.patch.object(backup.os, "replace", side_effect=refuse) as replace:
            with self.assertRaises(backup.BackupError):
                backup.copy_to_usb(self.con)
            replace.assert_called_once()
        self._assert_preserved()

    def test_file_sync_failure_preserves_previous_copy(self):
        with mock.patch.object(backup, "_fsync", side_effect=OSError(errno.EIO, "injected sync failure")) as sync:
            with self.assertRaises(backup.BackupError):
                backup.copy_to_usb(self.con)
            sync.assert_called_once()
            self.assertNotEqual(Path(sync.call_args.args[0]), self.external.path)
        self._assert_preserved()

    def test_repeat_success_retains_exact_bytes_and_recoverability(self):
        result = backup.copy_to_usb(self.con)
        self.assertTrue(result.ok)
        self.assertEqual(result.path, self.external.path)
        self.assertEqual(result.sha256, self.local.sha256)
        self.assertEqual(result.path.read_bytes(), self.original)
        self.assertTrue(backup.restore_test(self.con, result.path, self.local.sha256).ok)
        self.assertEqual(list(self.usb.iterdir()), [result.path])
