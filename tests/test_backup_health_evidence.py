"""Regression contracts for truthful backup status on disposable encrypted copies."""
import os
import statistics
import time
from unittest import mock

from morv.infra import backup, backup_status, settings
from tests import test_backup_crypto


class BackupHealthEvidenceTest(test_backup_crypto._Device):
    def setUp(self):
        previous = os.environ.get("MORV_DATA_DIR")
        super().setUp()
        self.addCleanup(self._restore_env, previous)
        self.usb = self.dir / "usb"
        self.usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(self.usb))
        self.local = backup.create_backup(self.con, "manual")
        self.external = backup.copy_to_usb(self.con)
        self.assertTrue(backup.restore_test(self.con, self.external.path, self.local.sha256).ok)
        self.assertEqual(backup._sha256(self.local.path), backup._sha256(self.external.path))
        drive = mock.patch.object(backup, "same_drive_as_data", return_value=False)
        drive.start()
        self.addCleanup(drive.stop)
        self.assertEqual(backup_status.snapshot(self.con).level, "ok")

    @staticmethod
    def _restore_env(previous):
        if previous is not None:
            os.environ["MORV_DATA_DIR"] = previous

    def _snapshot(self, case):
        before = tuple(self.con.iterdump())
        state = backup_status.snapshot(self.con)
        self.assertEqual(tuple(self.con.iterdump()), before, "Status check must not write to the database")
        print(f"GO02_B2 {case}: level={state.level!r}", flush=True)
        return state

    def test_both_copies_deleted_is_not_green(self):
        self.local.path.unlink()
        self.external.path.unlink()
        self.assertEqual(backup.list_backups(), [])
        self.assertEqual(backup.list_backups(self.usb), [])
        self.assertNotEqual(self._snapshot("both_deleted").level, "ok")

    def test_external_copy_deleted_from_connected_folder_is_not_green(self):
        self.external.path.unlink()
        self.assertTrue(self.usb.is_dir())
        self.assertTrue(backup.restore_test(self.con, self.local.path, self.local.sha256).ok)
        self.assertNotEqual(self._snapshot("external_deleted").level, "ok")

    def test_local_copy_deleted_with_external_present_is_not_green(self):
        self.local.path.unlink()
        self.assertTrue(backup.restore_test(self.con, self.external.path, self.external.sha256).ok)
        self.assertNotEqual(self._snapshot("local_deleted").level, "ok")

    def test_real_authentication_failure_is_not_green(self):
        raw = self.external.path.read_bytes()
        self.external.path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        previous_success = settings.get(self.con, "backup.last_test_at", "")
        self.assertFalse(backup.restore_test(self.con, self.external.path).ok)
        self.assertEqual(settings.get(self.con, "backup.last_test_at", ""), previous_success)
        self.assertEqual(self.con.execute(
            "SELECT status FROM backup_runs WHERE action='restore_test' ORDER BY id DESC LIMIT 1"
        ).fetchone(), ("failed",))
        self.assertNotEqual(self._snapshot("failed_restore").level, "ok")

    def test_successful_recopy_and_restore_recovers_green(self):
        raw = self.external.path.read_bytes()
        self.external.path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        self.assertFalse(backup.restore_test(self.con, self.external.path).ok)
        copied = backup.copy_to_usb(self.con)
        self.assertTrue(backup.restore_test(self.con, copied.path, self.local.sha256).ok)
        self.assertEqual(self._snapshot("recovered").level, "ok")

    def test_unavailable_folder_observation(self):
        # Renaming a disposable directory simulates absence, not actual USB removal.
        self.usb.rename(self.dir / "usb-offline")
        self.assertFalse(backup.usb_available(self.con))
        self.assertEqual(self._snapshot("folder_unavailable").level, "warn")
        self.assertEqual(backup.off_device_state(self.con)[0], "warn")

    def test_external_destination_changed_to_empty_folder_is_not_green(self):
        other = self.dir / "new-usb"
        other.mkdir()
        settings.put(self.con, "backup.usb_dir", str(other))
        self.assertEqual(self._snapshot("destination_changed").level, "danger")

    def test_truncated_external_copy_is_detected_without_restore(self):
        with self.external.path.open("r+b") as out:
            out.truncate(128)
        self.assertEqual(self._snapshot("external_truncated").level, "danger")

    def test_wrong_secret_reports_failed_test_not_proven_corruption(self):
        self.assertFalse(backup.restore_test(self.con, self.external.path, secret="incorrect-password").ok)
        state = self._snapshot("wrong_secret")
        self.assertEqual(state.level, "danger")
        self.assertTrue(any("فشل آخر اختبار استعادة" in line for line in state.lines))
        self.assertFalse(any("تالف" in line for line in state.lines))
        self.assertTrue(backup.restore_test(self.con, self.external.path, self.local.sha256).ok)
        self.assertEqual(self._snapshot("correct_secret_recovery").level, "ok")

    def test_healthy_snapshot_measurement_and_no_full_hash(self):
        samples = []
        with mock.patch.object(backup, "_sha256", wraps=backup._sha256) as sha:
            for _ in range(20):
                start = time.perf_counter()
                state = backup_status.snapshot(self.con)
                samples.append((time.perf_counter() - start) * 1000)
                self.assertEqual(state.level, "ok")
            self.assertEqual(sha.call_count, 0, "Periodic status must not hash whole files")
        print(f"GO02_B2 healthy_snapshot size={self.local.size_bytes} "
              f"median_ms={statistics.median(samples):.3f} max_ms={max(samples):.3f}", flush=True)
