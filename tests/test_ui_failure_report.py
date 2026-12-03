"""Verify central failure capture without changing unittest outcomes or widget lifetimes."""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import get_app, require_qt
from tools.ci_shards import TrackingResult


def _run(case):
    return unittest.TextTestRunner(stream=io.StringIO(), resultclass=TrackingResult).run(case)


class FailureTrackingTest(unittest.TestCase):
    def test_only_unexpected_ui_failures_are_captured(self):
        class Cases(unittest.TestCase):
            def test_failure(self):
                self.fail("original assertion")

            def test_error(self):
                raise ValueError("original error")

            def test_subtest(self):
                with self.subTest(n=1):
                    self.fail("original subtest")
                with self.subTest(n=2):
                    self.fail("second subtest")

            def test_success(self):
                pass

            @unittest.expectedFailure
            def test_expected_failure(self):
                self.fail("expected")

            @unittest.skip("skip")
            def test_skip(self):
                pass

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Cases)
        with patch.dict(os.environ, {"MORV_UI_FAILURE_DIR": "unused"}):
            with patch("tests.ui_failure_report.capture_ui_failure") as capture:
                result = _run(suite)
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(len(result.failures), 3)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(len(result.expectedFailures), 1)
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(len(result.started), 6)
        self.assertEqual(capture.call_count, 4)
        self.assertEqual(sorted(call.args[2] for call in capture.call_args_list),
                         ["AssertionError", "AssertionError", "AssertionError", "ValueError"])

    def test_disabled_or_broken_capture_does_not_change_failure(self):
        class Broken(unittest.TestCase):
            def runTest(self):
                self.fail("original failure")

        for enabled in ("", "unused"):
            with self.subTest(enabled=enabled):
                with patch.dict(os.environ, {"MORV_UI_FAILURE_DIR": enabled}):
                    with patch("tests.ui_failure_report.capture_ui_failure",
                               side_effect=OSError("capture broken")) as capture:
                        result = _run(Broken())
                self.assertFalse(result.wasSuccessful())
                self.assertIn("original failure", result.failures[0][1])
                self.assertEqual(len(result.errors), 0)
                self.assertEqual(capture.call_count, int(bool(enabled)))


@require_qt()
class RealQtFailureTrackingTest(unittest.TestCase):
    def test_reports_visible_window_and_table_before_cleanup(self):
        from PySide6.QtWidgets import QApplication, QTableWidget, QVBoxLayout, QWidget
        from morv.ui.widgets import dispose

        app = get_app()

        class DiagnosticWindow(QWidget):
            pass

        class Broken(unittest.TestCase):
            def runTest(self):
                window = DiagnosticWindow()
                self.addCleanup(dispose, window, app)
                layout = QVBoxLayout(window)
                layout.addWidget(QTableWidget(3, 2))
                window.resize(480, 300)
                window.show()
                app.processEvents()
                QApplication.setActiveWindow(window)
                self.fail("synthetic UI assertion")

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"MORV_UI_FAILURE_DIR": tmp}):
                result = _run(Broken())
            self.assertFalse(result.wasSuccessful())
            self.assertEqual(len(result.failures), 1)
            reports = list(Path(tmp).glob("*/failure.json"))
            self.assertEqual(len(reports), 1)
            report = json.loads(reports[0].read_text(encoding="utf-8"))
            self.assertEqual(report["failure_type"], "AssertionError")
            self.assertEqual(report["capture_status"], "captured")
            window = next(w for w in report["windows"] if w["class"] == "DiagnosticWindow")
            self.assertEqual(window["geometry"][2:], [480, 300])
            self.assertEqual(window["tables"][0]["rows"], 3)
            self.assertEqual(window["tables"][0]["columns"], 2)
            png = reports[0].parent / window["screenshot"]
            self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
