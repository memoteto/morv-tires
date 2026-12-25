"""Print output paths: a job is confirmed or refused, markup stays text, and a roll is as long as its content."""
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import get_app, own_widget, require_qt


def _shop(**kw):
    from morv.infra.shop import Shop
    base = dict(name="مورف للإطارات", activity="إطارات وبطاريات", phone="01000000000", address="المنصورة",
                hours="السبت - الخميس 9 ص - 10 م", thanks="شكرًا لتعاملكم", paper="a4")
    base.update(kw)
    return Shop(**base)


def _doc(rows=3, **kw):
    from morv.ui.print_doc import Document, Line
    base = dict(
        title="فاتورة بيع", number="S-2026-000154", date="2026-11-22",
        info=[("العميل", "أحمد محمود")],
        lines=[Line(f"إطار ميشلان رقم {n}", "205/55R16", "2", 645000, 1290000) for n in range(rows)],
        totals=[("الإجمالي", "12,900.00"), ("الصافي", "12,900.00 ج.م")])
    base.update(kw)
    return Document(**base)


def _plain(text_document) -> str:
    return re.sub("[\u202a-\u202e\u200e\u200f]", "", text_document.toPlainText()).replace("\u00a0", " ")


def _pages(path) -> int:
    return len(re.findall(rb"/Type\s*/Page\b", Path(path).read_bytes()))


@require_qt()
class PrinterJobConfirmationTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": str(self.tmp)}))

    def printer(self):
        from PySide6.QtPrintSupport import QPrinter
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(self.tmp / "job.pdf"))
        return printer

    def test_a_refused_next_page_is_a_failed_job_not_a_printed_one(self):
        from PySide6.QtPrintSupport import QPrinter
        from morv.ui import print_doc
        with patch.object(QPrinter, "newPage", return_value=False):
            with self.assertRaises(OSError):
                print_doc.to_printer(_shop(), _doc(rows=60), self.printer(), print_doc.SHAPES["a4"])

    def test_a_job_the_device_could_not_finish_is_a_failed_job(self):
        from PySide6.QtGui import QPainter
        from morv.ui import print_doc
        class Unfinished(QPainter):
            def end(self):
                super().end()
                return False

        with patch.object(print_doc, "QPainter", Unfinished):
            with self.assertRaises(OSError):
                print_doc.to_printer(_shop(), _doc(), self.printer(), print_doc.SHAPES["a4"])

    def test_a_printer_left_in_error_is_a_failed_job(self):
        from PySide6.QtPrintSupport import QPrinter
        from morv.ui import print_doc
        with patch.object(QPrinter, "printerState", return_value=QPrinter.PrinterState.Error):
            with self.assertRaises(OSError):
                print_doc.to_printer(_shop(), _doc(), self.printer(), print_doc.SHAPES["a4"])

    def test_a_pdf_that_cannot_be_written_raises_and_leaves_no_file(self):
        from morv.ui import print_doc
        target = self.tmp / "missing-folder" / "x.pdf"
        with self.assertRaises(OSError):
            print_doc.write_pdf(_shop(), _doc(), str(target))
        self.assertFalse(target.exists())

    def test_the_preview_print_button_keeps_its_label_and_the_error_goes_to_the_notice(self):
        from morv.ui import printing
        preview = own_widget(self, printing.PrintPreview(None, _shop(), _doc()))
        label = preview.print_btn.text()
        with patch.object(printing, "send", side_effect=printing.PrintError("لا توجد طابعة")):
            preview._print()
        self.assertEqual(label, preview.print_btn.text())
        self.assertIn("لا توجد طابعة", preview.notice.text())
        self.assertFalse(preview.printed)

    def test_a_sent_job_is_reported_as_sent_to_the_printer_never_as_printed(self):
        from morv.ui import printing
        preview = own_widget(self, printing.PrintPreview(None, _shop(), _doc()))
        preview.close_after_print = False
        with patch.object(printing, "send", return_value="Test printer"):
            preview._print()
        self.assertTrue(preview.printed)
        self.assertNotIn("تمت طباعة", preview.notice.text())
        self.assertIn("الطابعة", preview.notice.text())


@require_qt()
class RollLengthTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": str(self.tmp)}))

    def test_a_long_roll_document_is_one_page_as_long_as_its_content(self):
        from morv.ui import print_doc
        for key in ("r80", "r58"):
            path = self.tmp / f"{key}.pdf"
            print_doc.write_pdf(_shop(), _doc(rows=40), str(path), key)
            self.assertEqual(1, _pages(path), key)

    def test_preview_and_pdf_agree_on_the_roll_length(self):
        from morv.ui import print_doc
        for key in ("r80", "r58"):
            shape = print_doc.SHAPES[key]
            height_px = print_doc.roll_height_px(_shop(), _doc(rows=40), shape)
            preview = print_doc.preview_image(_shop(), _doc(rows=40), shape)
            self.assertEqual(preview.height(), height_px, key)
            layout = print_doc.page_layout(shape, print_doc.roll_height_mm(height_px, shape))
            paint = layout.paintRectPixels(96)
            self.assertAlmostEqual(height_px, paint.height(), delta=1, msg=key)

    def test_a_short_roll_is_not_padded_to_a_full_sheet(self):
        from morv.ui import print_doc
        shape = print_doc.SHAPES["r80"]
        short = print_doc.roll_height_px(_shop(), _doc(rows=1), shape)
        self.assertLess(short * 25.4 / 96, 150)

    def test_a_sheet_keeps_its_fixed_page(self):
        from morv.ui import print_doc
        path = self.tmp / "a4.pdf"
        print_doc.write_pdf(_shop(), _doc(rows=3), str(path), "a4")
        self.assertEqual(1, _pages(path))

    def test_working_hours_print_once_on_a_roll(self):
        from morv.ui import print_doc
        shop = _shop(show_hours=True)
        html = print_doc.body_html(shop, _doc(), print_doc.SHAPES["r80"])
        self.assertEqual(1, html.count("السبت"), "the hours line repeats on the roll")


@require_qt()
class UserTextStaysTextTest(unittest.TestCase):
    EVIL = "<img src='file:///etc/hostname'> & <b>غامق</b>"

    def setUp(self):
        self.app = get_app()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": str(self.tmp)}))

    def document(self):
        from morv.ui.print_doc import Document, Line
        evil = self.EVIL
        return Document(title="عنوان " + evil, number="N-" + evil, date="D-" + evil,
                        info=[("العميل", evil)], lines=[Line(evil, evil, evil, 100, 100)],
                        totals=[("إجمالي " + evil, "1.00 " + evil)],
                        payment_details=[("مرجع " + evil, evil)], remarks=evil, note=evil)

    def test_no_shape_turns_user_text_into_markup(self):
        from morv.ui import print_doc
        for key, shape in print_doc.SHAPES.items():
            html = print_doc.document_html(_shop(), self.document(), shape)
            self.assertNotIn("<img src='file", html, key)
            self.assertNotIn("<b>غامق", html, key)
            text = _plain(print_doc.render(_shop(), self.document(), shape))
            self.assertGreaterEqual(text.count("<img src='file:///etc/hostname'>"), 8, key)

    def test_an_rfq_subtitle_is_plain_text(self):
        from morv.infra.reports import MONEY, TEXT
        from morv.infra.rfq_documents import SupplierDocument
        from morv.ui import print_doc, rfq_print_document
        table = SupplierDocument(
            "email_supplier_offer", "تأكيد بيانات عرض R-1", self.EVIL,
            ("م", "الصنف", "الكمية", "السعر", "الإجمالي", "ملاحظة"),
            (TEXT, TEXT, TEXT, MONEY, MONEY, TEXT), (("line", ("1", "صنف", "1", 100, 100, "ملاحظة")),),
            document_date="2026-12-01")
        doc = rfq_print_document.document(table)
        html = print_doc.document_html(_shop(), doc, print_doc.SHAPES["a4"])
        self.assertNotIn("<img src='file", html)
        self.assertIn(self.EVIL, _plain(print_doc.render(_shop(), doc, print_doc.SHAPES["a4"])))


if __name__ == "__main__":
    unittest.main()
