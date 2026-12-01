"""Check temporary attachment isolation, failure cleanup and real central PDF rendering."""
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.core.whatsapp import WhatsAppError
from morv.infra.whatsapp_attachments import temporary_pdf
from tests.qt_app import get_app, require_qt


def fake_pdf(path):
    Path(path).write_bytes(b"%PDF-1.4\nexample\n%%EOF\n")


class TemporaryAttachmentTest(unittest.TestCase):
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
