"""Verify consolidated diagnostic evidence without changing observer exit decisions."""
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.ci_diagnostic_report import MAX_UI_REPORTS, build_report
from tools.ci_process_observer import observe
from tools.ci_shards import outcome_counts

SHARD = {"platform": "ubuntu-latest", "index": 0, "count": 5}
CI = {"GITHUB_SHA": "synthetic-sha", "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2"}
CHILD = """
import json
import os
import sys
from pathlib import Path
from tools.ci_process_observer import checkpoint

report, mode = sys.argv[1:]
checkpoint("shard_started")
if mode == "missing":
    os._exit(1)
success = mode == "success"
checkpoint("tests_finished", success=success, started=1)
Path(report).write_text(json.dumps({
    "platform": "ubuntu-latest", "index": 0, "count": 5,
    "success": success, "selected_ids": ["test"], "started_ids": ["test"],
    "outcomes": {"failures": int(not success), "failure_ids": [] if success else ["test"]}
}), encoding="utf-8")
checkpoint("manifest_written")
checkpoint("before_exit", requested_exit=int(not success))
os._exit(int(not success))
"""


class DiagnosticReportTest(unittest.TestCase):
    def run_child(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "manifest.json"
            code = observe([sys.executable, "-c", CHILD, str(manifest), mode],
                           root / "evidence", manifest, shard=SHARD)
            folder = next((root / "evidence").glob("shard-*"))
            process = json.loads((folder / "process.json").read_text(encoding="utf-8"))
            diagnostic = folder / "diagnostic.json"
            report = json.loads(diagnostic.read_text(encoding="utf-8")) if diagnostic.exists() else None
            self.assertEqual(code, 0 if mode == "success" else 1)
            self.assertEqual(code, process["observer_exit"])
            return process, report

    def test_real_success_failure_and_missing_manifest(self):
        for mode in ("success", "failure", "missing"):
            with self.subTest(mode=mode):
                process, report = self.run_child(mode)
                self.assertEqual(report["process"], process)
                self.assertEqual(report["shard"], SHARD)
                self.assertEqual(report["root_cause"]["status"], "not-determined")
                self.assertEqual(report["shell_exit"]["status"], "not-yet-observed")
                self.assertTrue(report["local_evidence"]["process.json"])
                self.assertEqual(report["outcome"], "observer-reported-success" if mode == "success"
                                 else "observer-reported-failure")
                self.assertEqual(report["test_outcomes"]["status"],
                                 "missing" if mode == "missing" else "recorded")
                if mode == "failure":
                    self.assertEqual(report["test_outcomes"]["counts"]["failure_ids"], ["test"])

    def test_report_error_does_not_modify_existing_exit_gate(self):
        with patch("tools.ci_diagnostic_report.write_report", side_effect=OSError("unavailable")):
            for mode in ("success", "failure", "missing"):
                with self.subTest(mode=mode):
                    _, report = self.run_child(mode)
                    self.assertIsNone(report)

    def test_ui_identity_and_missing_screenshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, attempt in (("current", "2"), ("stale", "1")):
                folder = root / name
                folder.mkdir()
                data = {"commit": "synthetic-sha", "run_id": "123", "run_attempt": attempt,
                        "test": "synthetic.test", "capture_status": "captured",
                        "windows": [{"screenshot": "window.png"}, {"screenshot": "missing.png"},
                                    {"screenshot": "../outside.png"}]}
                (folder / "failure.json").write_text(json.dumps(data), encoding="utf-8")
                (folder / "window.png").write_bytes(b"synthetic")
            process = {"observer_exit": 1, "classification": "consistent", "manifest": {"present": False}}
            report = build_report(root, root / "manifest.json", process, {"ci": CI}, SHARD, root)
            indexed = {x["path"]: x for x in report["ui_evidence"]["reports"]}
            self.assertEqual(indexed["current/failure.json"]["status"], "indexed")
            self.assertEqual(indexed["current/failure.json"]["screenshots"], ["current/window.png"])
            self.assertEqual(indexed["stale/failure.json"]["status"], "identity-mismatch")
            self.assertNotIn("screenshots", indexed["stale/failure.json"])
            self.assertEqual(report["expected_ci_artifact_names"]["process"],
                             "process-evidence-ubuntu-latest-0-attempt-2")

    def test_missing_and_invalid_evidence_remains_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "manifest.json"
            process = {"observer_exit": 1, "classification": "consistent",
                       "manifest": {"present": True, "sha256": "wrong"}}
            manifest.write_text("{}", encoding="utf-8")
            report = build_report(root, manifest, process, {"ci": CI}, SHARD, root / "missing")
            self.assertEqual(report["test_outcomes"]["status"], "digest-mismatch")
            self.assertEqual(report["ui_evidence"]["status"], "no-report-found")
            manifest.write_text(json.dumps({"platform": "windows-latest", "index": 0, "count": 5}),
                                encoding="utf-8")
            process["manifest"]["sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
            report = build_report(root, manifest, process, {"ci": CI}, SHARD)
            self.assertEqual(report["test_outcomes"]["status"], "shard-mismatch")
            self.assertEqual(report["ui_evidence"]["status"], "not-configured")
            self.assertFalse(report["local_evidence"]["thread-stacks.log"])

    def test_ui_index_is_bounded_and_invalid_json_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index in range(MAX_UI_REPORTS + 1):
                folder = root / str(index)
                folder.mkdir()
                (folder / "failure.json").write_text("broken", encoding="utf-8")
            process = {"observer_exit": 1, "classification": "consistent", "manifest": {"present": False}}
            report = build_report(root, root / "manifest.json", process, {}, SHARD, root)
            self.assertTrue(report["ui_evidence"]["truncated"])
            self.assertEqual(len(report["ui_evidence"]["reports"]), MAX_UI_REPORTS)
            self.assertTrue(all(x["status"] == "unreadable" for x in report["ui_evidence"]["reports"]))

    def test_result_outcomes_preserve_failure_error_and_skip_counts(self):
        class Cases(unittest.TestCase):
            def test_failed(self):
                self.fail("synthetic failure")

            def test_error(self):
                raise ValueError("synthetic error")

            @unittest.skip("synthetic skip")
            def test_skip(self):
                pass

            @unittest.expectedFailure
            def test_unexpected_success(self):
                pass

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Cases)
        result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
        counts = outcome_counts(result)
        self.assertEqual(counts["failures"], 1)
        self.assertEqual(counts["errors"], 1)
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(counts["unexpected_successes"], 1)
        self.assertTrue(counts["failure_ids"][0].endswith(".test_failed"))
        self.assertTrue(counts["error_ids"][0].endswith(".test_error"))
        self.assertFalse(result.wasSuccessful())
