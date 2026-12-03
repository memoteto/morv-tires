"""Exercise the complete CI diagnostic chain with isolated, deliberate subprocess faults."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import require_qt
from tools.ci_shards import verify_manifests

ROOT = Path(__file__).resolve().parent.parent
PLATFORM = "windows-latest" if sys.platform == "win32" else "ubuntu-latest"
SHARD = {"platform": PLATFORM, "index": 0, "count": 1}
CASE_ID = "tests.diag07_synthetic.Case.runTest"
UI_CASE_ID = "tests.test_ui_diag07_synthetic.Case.runTest"

CHILD = r"""
import argparse
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.ci_process_observer import CHECKPOINT_ENV
from tools.ci_shards import run_shard

mode, platform, manifest_path = sys.argv[1:]
manifest = Path(manifest_path)

class Case(unittest.TestCase):
    def runTest(self):
        if mode == "abort":
            if os.name == "posix":
                import resource
                resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            os.abort()
        if mode == "timeout":
            time.sleep(60)
        if mode == "pressure":
            memory = bytearray(16 * 1024 * 1024)
            memory[::4096] = b"x" * (len(memory) // 4096)
            until = time.process_time() + 0.3
            while time.process_time() < until:
                pass
            time.sleep(0.8)
            self.assertEqual(memory[0], ord("x"))
        if mode == "ui":
            from PySide6.QtWidgets import QApplication, QTableWidget, QVBoxLayout, QWidget
            self.app = QApplication([])
            self.window = QWidget()
            self.addCleanup(self.window.close)
            layout = QVBoxLayout(self.window)
            layout.addWidget(QTableWidget(3, 2))
            self.window.resize(480, 300)
            self.window.show()
            self.app.processEvents()
            QApplication.setActiveWindow(self.window)
            self.fail("synthetic UI assertion")
        if mode == "bad-ui-evidence":
            folder = Path(os.environ["MORV_UI_FAILURE_DIR"]) / "broken"
            folder.mkdir(parents=True)
            (folder / "failure.json").write_text("{broken", encoding="utf-8")
        if mode in ("failure", "bad-ui-evidence"):
            self.fail("synthetic ordinary assertion")

Case.__module__ = "tests.test_ui_diag07_synthetic" if mode == "ui" else "tests.diag07_synthetic"
suite = unittest.TestSuite([Case()])
args = argparse.Namespace(platform=platform, count=1, index=0, report=manifest)
if mode == "bad-checkpoints":
    Path(os.environ[CHECKPOINT_ENV]).write_text("{broken\n", encoding="utf-8")
real_exit = os._exit

def injected_exit(code):
    if code != 0:
        real_exit(code)
    if mode == "unexpected-exit":
        real_exit(7)
    if mode == "bad-manifest":
        manifest.write_text("{broken", encoding="utf-8")
    if mode == "missing-manifest":
        manifest.unlink()
    real_exit(code)

# Only this isolated child substitutes discovery and injects an exit/evidence fault.
with patch.object(unittest.defaultTestLoader, "discover", return_value=suite):
    with patch("tools.ci_shards.os._exit", side_effect=injected_exit):
        run_shard(args)
"""

OBSERVER = r"""
import os
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch
from tools.ci_process_observer import observe

child, mode, platform, root_path = sys.argv[1:]
root = Path(root_path)
manifest = root / "shard-report.json"
ui = root / "ui-failures"
os.environ["MORV_UI_FAILURE_DIR"] = str(ui)
child_mode = "failure" if mode in ("report-error", "metrics-error") else mode
fault = {
    "report-error": "tools.ci_diagnostic_report.write_report",
    "metrics-error": "tools.ci_resource_sampler.read_process_metrics",
}.get(mode)
with patch(fault, side_effect=OSError("synthetic unavailable")) if fault else nullcontext():
    code = observe([sys.executable, "-c", child, child_mode, platform, str(manifest)],
                   root / "process-evidence", manifest, stall_seconds=0.5,
                   timeout=8 if mode == "timeout" else 15, sample_seconds=0.1,
                   shard={"platform": platform, "index": 0, "count": 1}, ui_root=ui)
sys.exit(code)
"""


class DiagnosticsEndToEndTest(unittest.TestCase):
    def run_case(self, mode, expected_exit):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", MORV_DATA_DIR=str(root / "data"),
                   GITHUB_SHA="diag07-synthetic", GITHUB_RUN_ID="diag07-run", GITHUB_RUN_ATTEMPT="1")
        completed = subprocess.run([sys.executable, "-c", OBSERVER, CHILD, mode, PLATFORM, str(root)],
                                   cwd=ROOT, env=env, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=30, check=False)
        output = completed.stdout + completed.stderr
        self.assertEqual(completed.returncode, expected_exit, output)
        folders = list((root / "process-evidence").glob("shard-*"))
        self.assertEqual(len(folders), 1, output)
        folder = folders[0]
        process = json.loads((folder / "process.json").read_text(encoding="utf-8"))
        self.assertEqual(process["observer_exit"], expected_exit)
        target = folder / "diagnostic.json"
        report = None
        if mode != "report-error":
            self.assertTrue(target.is_file(), output)
            report = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(report["process"], process)
            self.assertEqual(report["shard"], SHARD)
            self.assertEqual(report["outcome"],
                             "observer-reported-success" if expected_exit == 0 else "observer-reported-failure")
            self.assertEqual(report["root_cause"]["status"], "not-determined")
            self.assertEqual(report["shell_exit"]["status"], "not-yet-observed")
            self.assertIn("MORV_DIAGNOSTIC ", output)
            self.assertNotIn("MORV_DIAGNOSTIC_UNAVAILABLE", output)
        else:
            self.assertFalse(target.exists(), output)
            self.assertIn("MORV_DIAGNOSTIC_UNAVAILABLE OSError", output)
        return root, folder, process, report

    def validated(self, mode, process):
        print("MORV_DIAG07_VALIDATED " + json.dumps({
            "scenario": mode, "observer_exit": process["observer_exit"],
            "classification": process["classification"],
            "watchdog": process["watchdog"]["status"],
            "resources": process["resources"]["status"],
        }), flush=True)

    def test_success_with_real_cpu_and_resident_memory_pressure(self):
        root, folder, process, report = self.run_case("pressure", 0)
        manifest = json.loads((root / "shard-report.json").read_text(encoding="utf-8"))
        self.assertEqual(verify_manifests([manifest], 1, PLATFORM), 1)
        self.assertEqual(report["test_outcomes"]["counts"]["failures"], 0)
        self.assertEqual(report["test_outcomes"]["counts"]["errors"], 0)
        self.assertEqual(process["classification"], "consistent")
        self.assertEqual(process["watchdog"]["status"], "stall-observed")
        samples = [json.loads(line) for line in
                   (folder / "resources.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(samples), process["resources"]["sample_count"])
        self.assertGreaterEqual(len(samples), 2)
        self.assertTrue(any(x["rss_bytes"] >= 16 * 1024 * 1024
                            and x["last_progress"] and x["last_progress"]["test"] == CASE_ID
                            for x in samples))
        self.assertGreaterEqual(process["resources"]["last_cpu_time_ns"], 250_000_000)
        self.assertGreater(process["resources"]["sampled_peak_cpu_percent_one_core"], 0)
        self.validated("pressure", process)

    def test_real_assertion_failure_is_preserved(self):
        root, _, process, report = self.run_case("failure", 1)
        self.assertEqual(process["classification"], "consistent")
        self.assertEqual(process["child_returncode"], 1)
        self.assertEqual(report["test_outcomes"]["status"], "recorded")
        counts = report["test_outcomes"]["counts"]
        self.assertEqual(counts["failure_ids"], [CASE_ID])
        self.assertEqual(counts["failures"], 1)
        self.assertEqual(counts["errors"], 0)
        manifest = json.loads((root / "shard-report.json").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            verify_manifests([manifest], 1, PLATFORM)
        self.validated("failure", process)

    @require_qt()
    def test_real_qt_failure_produces_indexed_geometry_and_png(self):
        root, _, process, report = self.run_case("ui", 1)
        self.assertEqual(report["test_outcomes"]["counts"]["failure_ids"], [UI_CASE_ID])
        entries = report["ui_evidence"]["reports"]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["status"], "indexed")
        self.assertEqual(entry["test"], UI_CASE_ID)
        self.assertEqual(entry["failure_type"], "AssertionError")
        self.assertEqual(entry["capture_status"], "captured")
        self.assertEqual(len(entry["screenshots"]), 1)
        raw = json.loads((root / "ui-failures" / entry["path"]).read_text(encoding="utf-8"))
        window = raw["windows"][0]
        self.assertEqual(window["geometry"][2:], [480, 300])
        self.assertEqual(window["tables"][0]["rows"], 3)
        self.assertEqual(window["tables"][0]["columns"], 2)
        png = root / "ui-failures" / entry["screenshots"][0]
        self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.validated("ui", process)

    def test_fatal_abort_and_timeout_preserve_partial_evidence(self):
        expected_abort = 3 if sys.platform == "win32" else 1
        for mode, code in (("abort", expected_abort), ("timeout", 1)):
            with self.subTest(mode=mode):
                _, folder, process, report = self.run_case(mode, code)
                watchdog = process["watchdog"]
                self.assertEqual(watchdog["last_progress"]["test"], CASE_ID)
                self.assertFalse(process["checkpoints_complete"])
                self.assertFalse(process["manifest"]["present"])
                self.assertEqual(report["test_outcomes"]["status"], "missing")
                stacks = (folder / "thread-stacks.log").read_text(encoding="utf-8", errors="replace")
                self.assertIn('File "<string>"', stacks)
                if mode == "abort":
                    self.assertEqual(process["child_returncode"], 3 if sys.platform == "win32" else -signal.SIGABRT)
                    self.assertEqual(process["classification"], "missing-or-invalid-checkpoints")
                    self.assertEqual(watchdog["status"], "fatal-or-signal-exit")
                    self.assertTrue(watchdog["fatal_marker"])
                else:
                    self.assertEqual(process["classification"], "observer-timeout")
                    self.assertEqual(watchdog["status"], "observer-timeout")
                    self.assertGreaterEqual(watchdog["stall_dumps"], 1)
                    self.assertGreaterEqual(process["resources"]["sample_count"], 2)
                self.validated(mode, process)

    def test_inconsistent_exit_and_corrupt_or_missing_evidence_fail_closed(self):
        scenarios = (
            ("unexpected-exit", 7, 7, "requested-observed-mismatch"),
            ("bad-manifest", 1, 0, "invalid-manifest"),
            ("missing-manifest", 1, 0, "invalid-manifest"),
            ("bad-checkpoints", 1, 0, "missing-or-invalid-checkpoints"),
        )
        for mode, exit_code, child_code, classification in scenarios:
            with self.subTest(mode=mode):
                _, _, process, report = self.run_case(mode, exit_code)
                self.assertEqual(process["child_returncode"], child_code)
                self.assertEqual(process["classification"], classification)
                self.assertEqual(report["outcome"], "observer-reported-failure")
                if mode == "bad-manifest":
                    self.assertTrue(process["manifest"]["invalid"])
                    self.assertEqual(report["test_outcomes"]["status"], "unreadable")
                elif mode == "missing-manifest":
                    self.assertEqual(report["test_outcomes"]["status"], "missing")
                elif mode == "bad-checkpoints":
                    self.assertFalse(process["checkpoints_complete"])
                    self.assertTrue(process["manifest"]["success"])
                else:
                    self.assertEqual(process["requested_exit"], 0)
                    self.assertTrue(process["manifest"]["success"])
                self.validated(mode, process)

    def test_diagnostic_failures_never_mask_original_test_failure(self):
        for mode in ("report-error", "metrics-error", "bad-ui-evidence"):
            with self.subTest(mode=mode):
                _, _, process, report = self.run_case(mode, 1)
                self.assertEqual(process["child_returncode"], 1)
                self.assertEqual(process["classification"], "consistent")
                self.assertFalse(process["manifest"]["success"])
                if mode == "report-error":
                    self.assertIsNone(report)
                else:
                    self.assertEqual(report["test_outcomes"]["counts"]["failure_ids"], [CASE_ID])
                    if mode == "metrics-error":
                        self.assertEqual(process["resources"]["status"], "unavailable")
                        self.assertGreater(process["resources"]["error_count"], 0)
                    else:
                        self.assertEqual(len(report["ui_evidence"]["reports"]), 1)
                        self.assertEqual(report["ui_evidence"]["reports"][0]["status"], "unreadable")
                self.validated(mode, process)
