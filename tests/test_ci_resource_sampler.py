"""Verify real child CPU and memory samples, bounded capture and unchanged exit decisions."""
import json
import os
import sys
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

from tools.ci_process_observer import observe
from tools.ci_resource_sampler import ResourceSampler, read_process_metrics

CHILD = """
import json
import os
import sys
import time
from pathlib import Path
from tools.ci_process_observer import checkpoint
from tools.ci_test_watchdog import TestWatchdog

manifest, mode = sys.argv[1:]
watchdog = TestWatchdog.from_environment()
checkpoint("shard_started")
watchdog.progress("test", "synthetic.resources")
memory = bytearray(8 * 1024 * 1024)
memory[::4096] = b"x" * (len(memory) // 4096)
until = time.process_time() + 0.15
while time.process_time() < until:
    pass
time.sleep(60 if mode == "timeout" else 0.4)
watchdog.close()
success = mode == "success"
checkpoint("tests_finished", success=success, started=1)
Path(manifest).write_text(json.dumps({"success": success, "selected_ids": ["test"],
                                    "started_ids": ["test"]}), encoding="utf-8")
checkpoint("manifest_written")
checkpoint("before_exit", requested_exit=int(not success))
os._exit(int(not success))
"""


class ResourceSamplerTest(unittest.TestCase):
    def run_child(self, mode, timeout=10):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "report.json"
            code = observe([sys.executable, "-c", CHILD, str(manifest), mode],
                           root / "evidence", manifest, stall_seconds=0.2,
                           timeout=timeout, sample_seconds=0.05)
            path = next((root / "evidence").glob("*/process.json"))
            summary = json.loads(path.read_text(encoding="utf-8"))
            samples = path.parent / "resources.jsonl"
            records = [json.loads(line) for line in samples.read_text(encoding="utf-8").splitlines()] if (
                samples.exists()) else []
            self.assertEqual(code, summary["observer_exit"])
            self.assertEqual(code, 0 if mode == "success" else 1)
            return summary, records

    def test_platform_counters_for_live_process(self):
        cpu, rss = read_process_metrics(os.getpid())
        self.assertGreaterEqual(cpu, 0)
        self.assertGreater(rss, 0)

    def test_real_success_records_resource_and_progress_evidence(self):
        summary, samples = self.run_child("success")
        resources = summary["resources"]
        self.assertEqual(summary["classification"], "consistent")
        self.assertGreaterEqual(len(samples), 2)
        self.assertEqual(resources["sample_count"], len(samples))
        self.assertEqual(resources["sampled_peak_rss_bytes"], max(x["rss_bytes"] for x in samples))
        self.assertEqual(resources["last_cpu_time_ns"], samples[-1]["cpu_time_ns"])
        self.assertTrue(all(x["pid"] == summary["child_pid"] for x in samples))
        self.assertTrue(any(x["last_progress"] and x["last_progress"]["test"] == "synthetic.resources"
                            for x in samples))
        self.assertGreater(samples[-1]["cpu_time_ns"], 0)
        self.assertTrue(all(a["cpu_time_ns"] <= b["cpu_time_ns"] for a, b in pairwise(samples)))
        self.assertTrue(all(a["monotonic_ns"] < b["monotonic_ns"] for a, b in pairwise(samples)))

    def test_optional_measurement_failure_does_not_hide_child_failure(self):
        with patch("tools.ci_resource_sampler.read_process_metrics", side_effect=OSError("unavailable")):
            for mode in ("success", "failure"):
                with self.subTest(mode=mode):
                    summary, samples = self.run_child(mode)
                    self.assertEqual(summary["classification"], "consistent")
                    self.assertEqual(summary["resources"]["status"], "unavailable")
                    self.assertGreater(summary["resources"]["error_count"], 0)
                    self.assertFalse(samples)

    def test_timeout_retains_samples_and_failure(self):
        summary, samples = self.run_child("timeout", timeout=3)
        self.assertEqual(summary["classification"], "observer-timeout")
        self.assertEqual(summary["watchdog"]["status"], "observer-timeout")
        self.assertTrue(samples)

    def test_limit_does_not_change_success(self):
        with patch("tools.ci_resource_sampler.MAX_SAMPLES", 2):
            summary, samples = self.run_child("success")
        self.assertLessEqual(len(samples), 2)
        self.assertEqual(summary["resources"]["attempt_count"], 2)
        self.assertTrue(summary["resources"]["limit_reached"])

    def test_invalid_intervals_are_rejected(self):
        for interval, timeout in ((0, 5), (5, 5), (1, None), (float("nan"), 5)):
            with self.subTest(interval=interval, timeout=timeout):
                with self.assertRaises(ValueError):
                    ResourceSampler(Path("."), interval, timeout)
