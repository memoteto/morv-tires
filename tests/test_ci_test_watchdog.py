"""Verify real watchdog stack capture, fatal exit evidence and bounded parent timeout."""
import json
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
    os.abort()
if mode == "timeout":
    time.sleep(60)
else:
    time.sleep(0.5)
watchdog.close()
os._exit(1)
"""


class WatchdogTest(unittest.TestCase):
    def run_child(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code = observe([sys.executable, "-c", CHILD, mode],
                           root / "evidence", root / "manifest.json",
                           stall_seconds=0.15, timeout=5)
            path = next((root / "evidence").glob("*/process.json"))
            summary = json.loads(path.read_text(encoding="utf-8"))
            stacks = (path.parent / "thread-stacks.log").read_text(
                encoding="utf-8", errors="replace")
            self.assertNotEqual(code, 0)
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
        self.assertEqual(summary["child_returncode"], 1)
        self.assertIn("Timeout (", stacks)

    def test_aborted_child_retains_fatal_evidence(self):
        summary, stacks = self.run_child("abort")
        self.assertEqual(summary["watchdog"]["status"], "fatal-or-signal-exit")
        self.assertTrue(summary["watchdog"]["fatal_marker"])
        self.assertIn('File "<string>"', stacks)
