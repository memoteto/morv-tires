"""Capture Python thread stacks and the last shard progress without changing test outcomes."""
import faulthandler
import json
import os
import time
from pathlib import Path


class TestWatchdog:
    def __init__(self, folder, stall_seconds):
        self.folder = folder
        self.stall_seconds = stall_seconds
        self.stream = (folder / "thread-stacks.log").open("w", encoding="utf-8")
        faulthandler.enable(file=self.stream, all_threads=True)

    @classmethod
    def from_environment(cls):
        folder = os.getenv("MORV_TEST_WATCHDOG_DIR")
        if not folder:
            return None
        return cls(Path(folder), float(os.environ["MORV_TEST_STALL_SECONDS"]))

    def progress(self, phase, test_id=None):
        faulthandler.cancel_dump_traceback_later()
        event = {"phase": phase, "test": test_id, "pid": os.getpid(),
                 "monotonic_ns": time.monotonic_ns()}
        # Replace atomically so the parent can read the last complete record after a crash.
        temp = self.folder / "progress.tmp"
        temp.write_text(json.dumps(event), encoding="utf-8")
        temp.replace(self.folder / "progress.json")
        self.stream.write("PROGRESS " + json.dumps(event) + "\n")
        self.stream.flush()
        faulthandler.dump_traceback_later(self.stall_seconds, repeat=False, file=self.stream)

    def close(self):
        faulthandler.cancel_dump_traceback_later()
        faulthandler.disable()
        self.stream.close()


def collect_watchdog_evidence(folder, timed_out, returncode):
    progress = folder / "progress.json"
    stacks = folder / "thread-stacks.log"
    last_progress = None
    if progress.is_file():
        try:
            last_progress = json.loads(progress.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    raw = stacks.read_bytes() if stacks.is_file() else b""
    stalls = raw.count(b"Timeout (")
    fatal = b"Fatal Python error:" in raw or b"Windows fatal exception:" in raw
    native_code = returncode < 0 or returncode > 0x7FFFFFFF
    if timed_out:
        status = "observer-timeout"
    elif fatal or native_code:
        status = "fatal-or-signal-exit"
    elif stalls:
        status = "stall-observed"
    elif last_progress is None:
        status = "no-progress-evidence"
    else:
        status = "no-stall-observed"
    return {"status": status, "last_progress": last_progress, "stall_dumps": stalls,
            "fatal_marker": fatal, "stack_bytes": len(raw), "native_exit_code": native_code}
