"""Check that parallel UI audit collection rejects missing, mixed or duplicated evidence."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import ui_audit_parallel as audit


class ParallelAuditTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.parts = self.root / "parts"
        self.out = self.root / "out"
        self.sha = "a" * 40
        for name in audit.PARTS:
            folder = self.parts / (audit.PREFIX + name)
            folder.mkdir(parents=True)
            (folder / audit.MANIFEST).write_text(json.dumps({"part": name, "checkout_sha": self.sha}),
                                                 encoding="utf-8")
            if name in audit.SIZES:
                report = {"platform": "offscreen", "source_sha256": "same",
                          "screen": list(audit.SIZES[name]),
                          "pages": {f"page_{name}": {}}, "dialogs": {}}
                (folder / f"report_{name}.json").write_text(json.dumps(report), encoding="utf-8")
                (folder / f"page_{name}.png").write_bytes(b"example")
            else:
                for filename in ("document-benchmark.json", "reports_benchmark.json"):
                    (folder / filename).write_text("[]", encoding="utf-8")
                for sub in ("rfq", "w7", "print"):
                    (folder / sub).mkdir()
                    (folder / sub / "sample.png").write_bytes(b"example")

    def folder(self, part):
        return self.parts / (audit.PREFIX + part)

    def collect(self):
        with patch.object(audit.ui_audit, "validate_capture_report") as validate, \
                patch.object(audit.ui_audit, "summary", return_value="summary"):
            audit.collect(self.parts, self.out, self.sha)
            self.assertEqual(validate.call_count, len(audit.SIZES))

    def test_complete_parts_keep_original_report_shape_and_images(self):
        self.collect()
        report = json.loads((self.out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(set(report["screens"]), set(audit.SIZES))
        self.assertEqual(set(report["pages"]), {f"page_{name}" for name in audit.SIZES})
        self.assertTrue((self.out / "rfq/sample.png").is_file())
        self.assertFalse((self.out / audit.MANIFEST).exists())

    def test_failed_part_preserves_partial_images_but_cannot_pass(self):
        (self.folder("1366x768") / audit.MANIFEST).unlink()
        with self.assertRaisesRegex(RuntimeError, "missing or invalid success manifest"):
            self.collect()
        self.assertTrue((self.out / "page_1366x768.png").is_file())
        self.assertFalse((self.out / "report.json").exists())

    def test_wrong_checkout_cannot_pass(self):
        (self.folder("samples") / audit.MANIFEST).write_text(
            json.dumps({"part": "samples", "checkout_sha": "other"}), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "wrong part or checkout"):
            self.collect()

    def test_duplicate_evidence_cannot_overwrite(self):
        (self.folder("samples") / "page_1366x768.png").write_bytes(b"duplicate")
        with self.assertRaisesRegex(RuntimeError, "duplicate evidence"):
            self.collect()
        self.assertEqual((self.out / "page_1366x768.png").read_bytes(), b"example")

    def test_missing_size_cannot_pass(self):
        self.folder("1920x1080").rename(self.root / "absent")
        with self.assertRaisesRegex(RuntimeError, "missing part"):
            self.collect()

    def test_missing_sample_cannot_pass(self):
        (self.folder("samples") / "reports_benchmark.json").unlink()
        with self.assertRaisesRegex(RuntimeError, "missing sample evidence"):
            self.collect()

    def test_focus_repeats_all_iterations_and_reports_any_failure(self):
        with patch.object(audit, "child_env", return_value={}), \
                patch.object(audit.subprocess, "run") as run:
            run.side_effect = [type("Result", (), {"returncode": code})() for code in (0, 1, 0)]
            self.assertEqual(audit.focus(self.out, "1366x768", "light", 3), 1)
            self.assertEqual(run.call_count, 3)
