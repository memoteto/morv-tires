"""Capture Python thread stacks and the last shard progress without changing test outcomes."""
import faulthandler
import json
import os
import time
from pathlib import Path


MAX_PROGRESS_TAIL = 256 * 1024


def read_last_progress(folder, pid=None):
    # A reader never locks a path that the writer must rename or truncate.
    try:
        with (folder / "progress.jsonl").open("rb") as stream:
            end = stream.seek(0, os.SEEK_END)
            start = max(0, end - MAX_PROGRESS_TAIL)
            stream.seek(start)
            raw = stream.read(end - start)
    except OSError:
        return None
    # A crash may leave an unfinished final line; only newline-terminated records count.
    lines = raw.split(b"\n")[:-1]
    if start:
        lines = lines[1:]
    for line in reversed(lines):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if (isinstance(event, dict) and isinstance(event.get("phase"), str)
                and (event.get("test") is None or isinstance(event["test"], str))
                and type(event.get("pid")) is int and event["pid"] > 0
                and type(event.get("monotonic_ns")) is int and event["monotonic_ns"] >= 0
                and (pid is None or event["pid"] == pid)):
            return event
    return None


def _write_snapshot(folder, event):
    # This compatibility snapshot is published only when the writer has stopped.
    (folder / "progress.json").write_text(json.dumps(event), encoding="utf-8")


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
        # Append complete records; ordinary Windows readers can coexist with the writer.
        record = json.dumps(event)
        with (self.folder / "progress.jsonl").open("a", encoding="utf-8", newline="\n") as journal:
            journal.write(record + "\n")
        self.stream.write("PROGRESS " + record + "\n")
        self.stream.flush()
        faulthandler.dump_traceback_later(self.stall_seconds, repeat=False, file=self.stream)

    def close(self):
        faulthandler.cancel_dump_traceback_later()
        faulthandler.disable()
        self.stream.close()
        event = read_last_progress(self.folder, os.getpid())
        if event is not None:
            _write_snapshot(self.folder, event)


def collect_watchdog_evidence(folder, timed_out, returncode):
    stacks = folder / "thread-stacks.log"
    last_progress = read_last_progress(folder)
    snapshot_error = None
    if last_progress is not None:
        try:
            _write_snapshot(folder, last_progress)
        except OSError as error:
            snapshot_error = type(error).__name__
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
            "fatal_marker": fatal, "stack_bytes": len(raw), "native_exit_code": native_code,
            "snapshot_error": snapshot_error}
