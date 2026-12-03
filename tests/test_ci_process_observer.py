"""Exercise real subprocess exit observation and the fail-closed diagnostic gate."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.ci_process_observer import CHECKPOINT_ENV, checkpoint, observe


CHILD = """
import json
import os
import sys
from pathlib import Path
from tools.ci_process_observer import checkpoint
manifest, requested, actual, missing = sys.argv[1:]
requested, actual = int(requested), int(actual)
checkpoint("shard_started")
success = requested == 0
checkpoint("tests_finished", success=success, started=1)
Path(manifest).write_text(json.dumps({
    "success": success, "selected_ids": ["test"], "started_ids": ["test"]
}), encoding="utf-8")
checkpoint("manifest_written")
if missing == "no":
    checkpoint("before_exit", requested_exit=requested)
os._exit(actual)
"""


class ProcessObserverTest(unittest.TestCase):
    def run_child(self, requested, actual, missing=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / "shard-report.json"
            evidence = root / "evidence"
            code = observe([sys.executable, "-c", CHILD, str(report), str(requested), str(actual),
                            "yes" if missing else "no"], evidence, report)
            summary_path = next(evidence.glob("*/process.json"))
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertTrue((summary_path.parent / "environment.json").is_file())
            self.assertEqual(summary["child_returncode"], actual)
            self.assertEqual(summary["observer_exit"], code)
            self.assertEqual(summary["manifest"]["selected_count"], 1)
            self.assertEqual(len(summary["manifest"]["sha256"]), 64)
            return code, summary

    def test_real_success_and_failure(self):
        for expected in (0, 1):
            with self.subTest(expected=expected):
                code, summary = self.run_child(expected, expected)
                self.assertEqual(code, expected)
                self.assertEqual(summary["classification"], "consistent")
                self.assertTrue(summary["checkpoints_complete"])

    def test_successful_manifest_cannot_hide_nonzero_process_exit(self):
        code, summary = self.run_child(0, 1)
        self.assertEqual(code, 1)
        self.assertEqual(summary["requested_exit"], 0)
        self.assertEqual(summary["classification"], "requested-observed-mismatch")

    def test_zero_process_exit_cannot_hide_failure_or_missing_evidence(self):
        for requested, missing in ((1, False), (0, True)):
            with self.subTest(requested=requested, missing=missing):
                code, summary = self.run_child(requested, 0, missing)
                self.assertEqual(code, 1)
                self.assertNotEqual(summary["classification"], "consistent")

    def test_checkpoint_is_opt_in_and_child_environment_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp) / "outer.jsonl"
            with patch.dict(os.environ, {CHECKPOINT_ENV: ""}):
                checkpoint("disabled")
            self.assertFalse(outer.exists())
            with patch.dict(os.environ, {CHECKPOINT_ENV: str(outer)}):
                self.run_child(0, 0)
            self.assertFalse(outer.exists())

    def test_actual_observer_cli_rejects_stale_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / "report.json"
            report.write_text("{}", encoding="utf-8")
            script = Path(__file__).resolve().parent.parent / "tools" / "ci_process_observer.py"
            process = subprocess.run([sys.executable, str(script), "--platform", "ubuntu-latest",
                                      "--count", "5", "--index", "0", "--report", str(report),
                                      "--evidence", str(root / "evidence")],
                                     capture_output=True, text=True, check=False)
            self.assertNotEqual(process.returncode, 0)
            self.assertIn("existing shard manifest", process.stderr)
