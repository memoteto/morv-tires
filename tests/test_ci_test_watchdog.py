"""Verify real watchdog stack capture, fatal exit evidence and bounded parent timeout."""
import json
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.ci_process_observer import observe


CHILD = """
import os
import sys
import time
from tools.ci_process_observer import checkpoint
from tools.ci_test_watchdog import TestWatchdog

watchdog = TestWatchdog.from_environment()
checkpoint("shard_started")
watchdog.progress("test", "synthetic.blocked")
mode = sys.argv[1]
if mode == "abort":
    if os.name == "posix":
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.abort()
if mode == "timeout":
    time.sleep(60)
else:
    time.sleep(0.5)
watchdog.close()
if mode == "slow":
    import json
    from pathlib import Path
    checkpoint("tests_finished", success=True, started=1)
    Path(sys.argv[2]).write_text(json.dumps({"success": True, "selected_ids": ["test"],
                                           "started_ids": ["test"]}), encoding="utf-8")
    checkpoint("manifest_written")
    checkpoint("before_exit", requested_exit=0)
    os._exit(0)
os._exit(1)
"""


class WatchdogTest(unittest.TestCase):
    def run_child(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code = observe([sys.executable, "-c", CHILD, mode, str(root / "manifest.json")],
                           root / "evidence", root / "manifest.json",
                           stall_seconds=0.15, timeout=5)
            path = next((root / "evidence").glob("*/process.json"))
            summary = json.loads(path.read_text(encoding="utf-8"))
            stacks = (path.parent / "thread-stacks.log").read_text(
                encoding="utf-8", errors="replace")
            expected = {"abort": 3 if sys.platform == "win32" else 1, "slow": 0, "timeout": 1}
            self.assertEqual(code, expected[mode])
            self.assertEqual(summary["observer_exit"], code)
            self.assertEqual(summary["watchdog"]["last_progress"]["test"], "synthetic.blocked")
            return summary, stacks

    def test_blocked_child_is_terminated_and_stack_preserved(self):
        summary, stacks = self.run_child("timeout")
        self.assertEqual(summary["classification"], "observer-timeout")
        self.assertEqual(summary["watchdog"]["status"], "observer-timeout")
        self.assertGreaterEqual(summary["watchdog"]["stall_dumps"], 1)
        self.assertIn("Timeout (", stacks)
        self.assertIn('File "<string>"', stacks)

    def test_slow_child_can_continue_without_timeout(self):
        summary, stacks = self.run_child("slow")
        self.assertEqual(summary["watchdog"]["status"], "stall-observed")
        self.assertEqual(summary["child_returncode"], 0)
        self.assertEqual(summary["classification"], "consistent")
        self.assertIn("Timeout (", stacks)

    def test_aborted_child_retains_fatal_evidence(self):
        summary, stacks = self.run_child("abort")
        # Windows CRT abort exits with 3; POSIX exposes the terminating signal.
        self.assertEqual(summary["child_returncode"], 3 if sys.platform == "win32" else -signal.SIGABRT)
        self.assertEqual(summary["classification"], "missing-or-invalid-checkpoints")
        self.assertFalse(summary["checkpoints_complete"])
        self.assertFalse(summary["manifest"]["present"])
        self.assertEqual(summary["watchdog"]["status"], "fatal-or-signal-exit")
        self.assertTrue(summary["watchdog"]["fatal_marker"])
        self.assertIn('File "<string>"', stacks)


CONTENTION_CHILD = r"""
import json
import sys
import time
from pathlib import Path
from tools.ci_test_watchdog import TestWatchdog

folder, label = sys.argv[1:]
errors = []
completed = 0
watchdog = TestWatchdog(Path(folder), 60)
started = time.perf_counter_ns()
try:
    for index in range(20):
        try:
            watchdog.progress("test", f"synthetic.{label}.{index}")
            completed += 1
        except OSError as error:
            errors.append({"type": type(error).__name__, "errno": error.errno,
                           "winerror": getattr(error, "winerror", None)})
finally:
    watchdog.close()
print(json.dumps({"label": label, "attempts": 20, "completed": completed,
                  "errors": errors, "elapsed_ns": time.perf_counter_ns() - started}), flush=True)
sys.exit(int(bool(errors)))
"""


class ProgressContentionTest(unittest.TestCase):
    def test_progress_survives_an_open_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            target = folder / "progress.json"

            def measure(label):
                result = subprocess.run([sys.executable, "-c", CONTENTION_CHILD, tmp, label],
                                        capture_output=True, text=True, encoding="utf-8",
                                        errors="replace", timeout=20, check=False)
                self.assertTrue(result.stdout.strip(), result.stderr)
                data = json.loads(result.stdout)
                data["exit"] = result.returncode
                return data

            before = measure("unlocked-before")
            self.assertEqual(before["completed"], 20, before)
            self.assertEqual(before["exit"], 0, before)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["test"],
                             "synthetic.unlocked-before.19")
            # Hold the same ordinary read handle used by Path.read_text in the live sampler.
            # The writer runs in an independent process; no simulated filesystem exception.
            with target.open("r", encoding="utf-8") as reader:
                self.assertEqual(json.load(reader)["test"], "synthetic.unlocked-before.19")
                locked = measure("reader-held")
            after = measure("unlocked-after")
            measurements = [before, locked, after]
            print("MORV_PROGRESS_CONTENTION " + json.dumps(measurements), flush=True)
            self.assertEqual(after["completed"], 20, measurements)
            self.assertEqual(after["exit"], 0, measurements)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["test"],
                             "synthetic.unlocked-after.19")
            self.assertEqual(locked["completed"], 20, measurements)
            self.assertEqual(locked["errors"], [], measurements)
            self.assertEqual(locked["exit"], 0, measurements)
