"""Regression tests for safe cleanup of interrupted external backup staging files."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from morv.infra import backup, settings
from tests import test_backup_crypto


CHILD = """
import os
import sys
import time
from pathlib import Path
from morv.infra import backup
from morv.infra.db.connection import open_db

def partial(src, dst, *args, **kwargs):
    with open(src, "rb") as inp, open(dst, "wb") as out:
        out.write(inp.read(128))
        out.flush()
        os.fsync(out.fileno())
    Path(sys.argv[2]).write_text(str(dst), encoding="utf-8")
    if sys.argv[3] == "active":
        deadline = time.monotonic() + 60
        while not Path(sys.argv[4]).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not Path(dst).is_file():
            os._exit(74)
    os._exit(73)

backup.shutil.copy2 = partial
backup.copy_to_usb(open_db(sys.argv[1]))
raise AssertionError("expected child exit")
"""


class ExternalStageCleanupTest(test_backup_crypto._Device):
    def setUp(self):
        previous = os.environ.get("MORV_DATA_DIR")
        super().setUp()
        if previous is not None:
            self.addCleanup(os.environ.__setitem__, "MORV_DATA_DIR", previous)
        self.usb = self.dir / "usb"
        self.usb.mkdir()
        settings.put(self.con, "backup.usb_dir", str(self.usb))
        self.local = backup.create_backup(self.con, "manual")
        self.external = backup.copy_to_usb(self.con)
        self.assertTrue(backup.restore_test(self.con, self.external.path, self.local.sha256).ok)
        settings.put(self.con, "backup.last_daily_at", backup._now_s())
        self.marker = self.dir / "staged-path.txt"
        self.release = self.dir / "release-child"
        self.foreign = self.usb / f".{self.external.path.name}.unknown-owner.part"
        self.foreign.write_bytes(b"foreign temporary file")
        self.notes = self.usb / "notes.part"
        self.notes.write_bytes(b"user file")

    def start_child(self, mode):
        proc = subprocess.Popen(
            [sys.executable, "-c", CHILD, str(self.dir / "morv_tires.db"),
             str(self.marker), mode, str(self.release)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.stop_child, proc)
        deadline = time.monotonic() + 30
        while not self.marker.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(self.marker.exists(), "child never reached partial write")
        # The marker is tiny; wait for its complete contents before inspecting the staged file.
        raw = self.marker.read_text(encoding="utf-8")
        while not raw and time.monotonic() < deadline:
            time.sleep(0.02)
            raw = self.marker.read_text(encoding="utf-8")
        staged = Path(raw)
        self.assertEqual(staged.parent.resolve(), self.usb.resolve())
        self.assertEqual(staged.suffix, ".part")
        self.assertEqual(staged.stat().st_size, 128)
        return proc, staged

    @staticmethod
    def stop_child(proc):
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=15)

    def finish_child(self, proc):
        out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 73, out + err)

    def assert_preserved(self):
        self.assertEqual(backup._sha256(self.external.path), self.local.sha256)
        self.assertEqual(backup._sha256(self.local.path), self.local.sha256)
        self.assertEqual(self.foreign.read_bytes(), b"foreign temporary file")
        self.assertEqual(self.notes.read_bytes(), b"user file")

    def test_scheduler_cleans_only_owned_abandoned_stage(self):
        proc, staged = self.start_child("exit")
        self.finish_child(proc)
        self.assertTrue(staged.exists())
        backup.run_scheduled(self.con)
        self.assert_preserved()
        print(f"GO02_B4 abandoned_after_scheduled={staged.exists()}", flush=True)
        self.assertFalse(staged.exists(), "Owned interrupted stage must be removed on next scheduled run")

    def test_active_stage_is_not_removed_then_is_cleaned_after_exit(self):
        proc, staged = self.start_child("active")
        backup.run_scheduled(self.con)
        self.assertTrue(staged.exists(), "Scheduled cleanup must not delete an active writer's stage")
        self.assertEqual(staged.stat().st_size, 128)
        self.assert_preserved()
        self.release.touch()
        self.finish_child(proc)
        backup.run_scheduled(self.con)
        self.assert_preserved()
        print(f"GO02_B4 active_then_exited_remaining={staged.exists()}", flush=True)
        self.assertFalse(staged.exists())

    def test_untrusted_record_cannot_delete_published_or_unrelated_files(self):
        records = self.dir / "usb-staging"
        records.mkdir(exist_ok=True)
        for i, name in enumerate((self.external.path.name, self.notes.name, "../morv_tires.db")):
            record = records / f"{i:032x}.json"
            record.write_text(json.dumps({"folder": str(self.usb.resolve()), "name": name}), encoding="utf-8")
        backup.run_scheduled(self.con)
        self.assert_preserved()
        self.assertTrue((self.dir / "morv_tires.db").is_file())

    def test_unavailable_destination_defers_cleanup_until_it_returns(self):
        proc, staged = self.start_child("exit")
        self.finish_child(proc)
        offline = self.dir / "offline"
        self.usb.rename(offline)
        backup.run_scheduled(self.con)
        self.assertTrue((offline / staged.name).exists())
        self.usb.mkdir()
        backup.run_scheduled(self.con)
        self.assertTrue((offline / staged.name).exists())
        self.usb.rmdir()
        offline.rename(self.usb)
        backup.run_scheduled(self.con)
        self.assert_preserved()
        print(f"GO02_B4 reconnected_remaining={staged.exists()}", flush=True)
        self.assertFalse(staged.exists())
