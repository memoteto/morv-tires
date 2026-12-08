"""Check temporary attachment isolation, failure cleanup and real central PDF rendering."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.core.whatsapp import WhatsAppError
from morv.infra.whatsapp_attachments import cleanup_abandoned_pdfs, temporary_pdf
from tests.qt_app import get_app, require_qt


def fake_pdf(path):
    Path(path).write_bytes(b"%PDF-1.4\nexample\n%%EOF\n")


def isolated_staging(test):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    folder = Path(tmp.name)
    temp = folder / "temp"
    temp.mkdir()
    env = patch.dict(os.environ, {"MORV_DATA_DIR": str(folder / "data"), "TMPDIR": str(temp),
                                  "TMP": str(temp), "TEMP": str(temp)})
    env.start()
    test.addCleanup(env.stop)
    cached = patch.object(tempfile, "tempdir", str(temp))
    cached.start()
    test.addCleanup(cached.stop)
    return folder


class TemporaryAttachmentTest(unittest.TestCase):
    def setUp(self):
        self.folder = isolated_staging(self)

    def _crash(self):
        code = """
import os
from pathlib import Path
from morv.infra.whatsapp_attachments import temporary_pdf
with temporary_pdf("CRASH", lambda p: Path(p).write_bytes(b"%PDF-1.4\\nexample\\n%%EOF\\n")) as p:
    print(p, flush=True)
    os._exit(17)
"""
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30,
                                cwd=Path(__file__).resolve().parent.parent)
        self.assertEqual(result.returncode, 17, result.stderr)
        path = Path(result.stdout.strip())
        self.assertEqual(path.read_bytes(), b"%PDF-1.4\nexample\n%%EOF\n")
        return path

    def test_crashed_process_pdf_is_removed_by_real_startup_before_db_open(self):
        orphan = self._crash()
        saved = self.folder / "customer-owned.pdf"
        fake_pdf(saved)
        unrelated = self.folder / "temp" / "morv-wa-unrelated"
        unrelated.mkdir()
        fake_pdf(unrelated / "invoice-OTHER.pdf")
        code = """
from unittest.mock import patch
from morv.app.main import main
with patch("morv.infra.logs.setup_logging"), patch(
        "morv.infra.db.bootstrap.open_main_db", side_effect=SystemExit(23)):
    main(["morv"])
"""
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30,
                                cwd=Path(__file__).resolve().parent.parent)
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertFalse(orphan.exists(), "ABANDONED PDF SURVIVED PROCESS RESTART")
        self.assertFalse(orphan.parent.exists())
        self.assertEqual(saved.read_bytes(), b"%PDF-1.4\nexample\n%%EOF\n")
        self.assertTrue((unrelated / "invoice-OTHER.pdf").is_file())
        self.assertEqual(cleanup_abandoned_pdfs(), 0)

    def test_startup_denied_instance_lock_leaves_live_staging_intact(self):
        from morv.app.main import main

        with temporary_pdf("LIVE", fake_pdf) as path:
            with patch("morv.infra.logs.setup_logging"), \
                    patch("morv.infra.instance_lock.acquire", return_value=False), \
                    patch("morv.app.main._startup_error", return_value=1):
                self.assertEqual(main(["morv"]), 1)
            self.assertTrue(path.is_file())

    def test_different_shop_cleanup_never_removes_active_preview(self):
        with temporary_pdf("LIVE", fake_pdf) as path:
            with patch.dict(os.environ, {"MORV_DATA_DIR": str(self.folder / "other-data")}):
                self.assertEqual(cleanup_abandoned_pdfs(), 0)
            self.assertTrue(path.is_file())

    def test_cleanup_removes_only_recognized_private_preview_contents(self):
        orphan = self._crash()
        root = orphan.parent.parent
        unknown = root / ("preview-" + "a" * 32)
        unknown.mkdir(mode=0o700)
        keep = unknown / "keep.txt"
        keep.write_text("do not delete", encoding="utf-8")
        other = root / "unrecognized"
        other.mkdir()
        fake_pdf(other / "invoice-OTHER.pdf")
        with self.assertRaises(WhatsAppError):
            cleanup_abandoned_pdfs()
        self.assertFalse(orphan.parent.exists())
        self.assertEqual(keep.read_text(encoding="utf-8"), "do not delete")
        self.assertTrue((other / "invoice-OTHER.pdf").is_file())

    def test_non_directory_staging_root_is_refused_without_overwriting(self):
        with temporary_pdf("FIRST", fake_pdf) as path:
            root = path.parent.parent
        root.rmdir()
        root.write_text("preserve", encoding="utf-8")
        with self.assertRaises(WhatsAppError):
            cleanup_abandoned_pdfs()
        with self.assertRaises(WhatsAppError):
            with temporary_pdf("SECOND", fake_pdf):
                self.fail("Untrusted staging root accepted")
        self.assertEqual(root.read_text(encoding="utf-8"), "preserve")

    @unittest.skipUnless(os.name == "posix", "symlink creation is not generally permitted on Windows")
    def test_symlink_staging_root_is_not_followed(self):
        with temporary_pdf("FIRST", fake_pdf) as path:
            root = path.parent.parent
        root.rmdir()
        outside = self.folder / "outside"
        outside.mkdir(mode=0o700)
        known = outside / ("preview-" + "b" * 32)
        known.mkdir(mode=0o700)
        fake_pdf(known / "invoice-KEEP.pdf")
        root.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(WhatsAppError):
            cleanup_abandoned_pdfs()
        with self.assertRaises(WhatsAppError):
            with temporary_pdf("SECOND", fake_pdf):
                self.fail("Symlink staging root accepted")
        self.assertTrue((known / "invoice-KEEP.pdf").is_file())
        self.assertTrue(root.is_symlink())

    def test_unique_safe_paths_and_scoped_cleanup(self):
        with temporary_pdf("../../CON?name", fake_pdf) as first:
            self.assertEqual(first.suffix, ".pdf")
            self.assertTrue(first.is_file())
            self.assertNotIn("..", first.name)
            self.assertNotIn("?", first.name)
            with temporary_pdf("../../CON?name", fake_pdf) as second:
                self.assertNotEqual(first.parent, second.parent)
                self.assertTrue(first.is_file())
            self.assertFalse(second.parent.exists())
            self.assertTrue(first.exists())
        self.assertFalse(first.parent.exists())

    def test_failure_or_cancel_removes_only_its_owned_directory(self):
        created = []

        def incomplete(path):
            created.append(Path(path))
            Path(path).write_bytes(b"%PDF-1.4\n")

        with self.assertRaises(WhatsAppError):
            with temporary_pdf("S-1", incomplete):
                self.fail("Incomplete PDF became available")
        self.assertFalse(created[0].parent.exists())
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            with temporary_pdf("S-2", fake_pdf) as path:
                raise RuntimeError("cancelled")
        self.assertFalse(path.parent.exists())

    def test_missing_and_failed_writer_are_refused(self):
        with self.assertRaises(WhatsAppError):
            with temporary_pdf("S-1", lambda path: None):
                self.fail("Missing PDF became available")
        created = []

        def failed(path):
            created.append(Path(path))
            Path(path).write_bytes(b"partial")
            raise OSError("write failed")

        with self.assertRaises(WhatsAppError):
            with temporary_pdf("S-2", failed):
                self.fail("Failed PDF became available")
        self.assertFalse(created[0].parent.exists())


@require_qt()
class QtAttachmentTest(unittest.TestCase):
    def setUp(self):
        isolated_staging(self)

    def test_sale_attachment_uses_a4_central_renderer_for_multiple_pages(self):
        from morv.infra.shop import Shop
        from morv.infra.sale_view import SaleLineView, SaleView
        from morv.infra.whatsapp_documents import SalePreview
        from morv.ui import print_doc, printing, whatsapp_documents

        get_app()
        lines = tuple(SaleLineView(i, "صنف تجريبي", 1, 10000, 0, 0, 10000)
                      for i in range(1, 121))
        sale = SaleView(id=1, number="S-TEST-001", customer_name="عميل تجريبي", sale_date="2026-11-30",
                        subtotal=1200000, line_discount=0, invoice_discount=0, total=1200000,
                        odometer=None, vehicle_plate="", payments=(("cash", 1200000, 1200000, None),),
                        lines=lines, returned=0, returns=())
        shop = Shop(name="متجر تجريبي", phone="01000000099", paper="r80")
        prepared = SalePreview(1, "+201000000011", sale, shop, "معاينة")
        with patch.object(whatsapp_documents, "prepare_sale_preview", return_value=prepared):
            with whatsapp_documents.sale_attachment(None, None, 1, 1, "01000000011") as (preview, doc, path):
                self.assertEqual(preview, prepared)
                self.assertEqual(doc, printing.sale_document(sale, shop))
                self.assertGreater(print_doc.preview_page_count(shop, doc, print_doc.SHAPES["a4"]), 1)
                pdf = path.read_bytes()
                self.assertGreater(len(re.findall(rb"/Type\s*/Page\b", pdf)), 1)
                self.assertTrue(pdf.startswith(b"%PDF-"))
                self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        self.assertFalse(path.parent.exists())
