"""Review fixes: the printer's accepted paper must match, essential totals print at zero, columns centre."""
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import get_app, require_qt


def _shop(**kw):
    from morv.infra.shop import Shop
    base = dict(name="مورف للإطارات", phone="01000000000", address="المنصورة", paper="a4")
    base.update(kw)
    return Shop(**base)


def _doc():
    from morv.ui.print_doc import Document, Line
    return Document(title="فاتورة بيع", number="S-1", date="2026-11-22", info=[("العميل", "أحمد")],
                    lines=[Line("إطار", "", "2", 1000, 2000)], totals=[("الصافي", "20.00 ج.م")])


@require_qt()
class AcceptedPaperTest(unittest.TestCase):
    def setUp(self):
        get_app()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": str(self.tmp)}))
        self.out = self.tmp / "job.pdf"

    def printer(self, behaviour):
        from PySide6.QtPrintSupport import QPrinter
        from morv.ui import print_doc

        class Device(QPrinter):
            def setPageLayout(self, layout):
                return behaviour(self, layout, super().setPageLayout)

        device = Device(QPrinter.PrinterMode.HighResolution)
        device.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        device.setOutputFileName(str(self.out))
        self.print_doc = print_doc
        return device

    def test_a_refused_page_layout_fails_before_any_job_starts(self):
        from morv.ui import print_doc
        device = self.printer(lambda _p, _l, _set: False)
        with self.assertRaises(print_doc.PrintFailure):
            print_doc.to_printer(_shop(), _doc(), device, print_doc.SHAPES["a4"])
        self.assertFalse(self.out.exists(), "no job may start on a paper the printer refused")

    def test_a_printer_that_swaps_in_another_size_is_refused(self):
        from morv.ui import print_doc

        def other_size(_printer, _layout, set_layout):
            return set_layout(print_doc.page_layout(print_doc.SHAPES["a5"]))

        device = self.printer(other_size)
        with self.assertRaises(print_doc.PrintFailure) as caught:
            print_doc.to_printer(_shop(), _doc(), device, print_doc.SHAPES["a4"])
        self.assertIn("مقاس", str(caught.exception))
        self.assertFalse(self.out.exists())

    def test_a_sheet_the_printer_accepts_prints(self):
        from morv.ui import print_doc
        device = self.printer(lambda _p, layout, set_layout: set_layout(layout))
        print_doc.to_printer(_shop(), _doc(), device, print_doc.SHAPES["a4"])
        self.assertTrue(self.out.exists())

    def test_a_roll_refused_its_custom_length_prints_on_the_standard_roll_page(self):
        from morv.ui import print_doc
        shape = print_doc.SHAPES["r80"]

        def only_standard(_printer, layout, set_layout):
            height = layout.fullRect(layout.Unit.Millimeter).height()
            return set_layout(layout) if abs(height - shape.height_mm) < 1 else False

        device = self.printer(only_standard)
        print_doc.to_printer(_shop(), _doc(), device, shape)
        self.assertTrue(self.out.exists())

    def test_a_roll_whose_width_the_printer_changes_is_refused(self):
        from morv.ui import print_doc
        shape = print_doc.SHAPES["r58"]

        def wider(_printer, _layout, set_layout):
            return set_layout(print_doc.page_layout(print_doc.SHAPES["r80"]))

        device = self.printer(wider)
        with self.assertRaises(print_doc.PrintFailure):
            print_doc.to_printer(_shop(), _doc(), device, shape)
        self.assertFalse(self.out.exists())


def _sale(**kw):
    from morv.infra.sale_view import SaleLineView, SaleView
    base = dict(id=1, number="S-2026-000154", customer_name="أحمد", sale_date="2026-11-23", subtotal=2000,
                line_discount=0, invoice_discount=0, total=2000, odometer=None, vehicle_plate="",
                payments=(("cash", 2000, 2000, None),),
                lines=(SaleLineView(1, "إطار", 2, 1000, 0, 0, 2000),), returned=0, returns=(),
                recorded_at="2026-11-23 10:00:00")
    base.update(kw)
    return SaleView(**base)


@require_qt()
class EssentialTotalsAtZeroTest(unittest.TestCase):
    def setUp(self):
        get_app()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": str(self.tmp)}))

    def test_paid_and_remaining_always_print_on_a_sale_even_at_zero(self):
        from morv.ui import printing
        doc = printing.sale_document(_sale(), _shop())
        self.assertEqual("20.00", dict(doc.payment_details)["المبلغ المسدد"])
        self.assertEqual("0.00", dict(doc.payment_details)["المتبقي عند الفاتورة"])
        credit = printing.sale_document(_sale(payments=(("credit", 2000, None, None),)), _shop())
        self.assertEqual("0.00", dict(credit.payment_details)["المبلغ المسدد"])
        self.assertEqual("20.00", dict(credit.payment_details)["المتبقي عند الفاتورة"])

    def test_old_goods_stay_optional_and_absent_when_there_are_none(self):
        from morv.ui import printing
        labels = [label for label, _ in printing.sale_document(_sale(), _shop()).payment_details]
        self.assertFalse([label for label in labels if "قديم" in label])

    def test_a_free_line_prints_its_zero_price_and_amount_not_a_dash(self):
        from morv.infra.sale_view import SaleLineView
        from morv.ui import print_doc, printing
        free = SaleLineView(1, "هدية", 1, 0, 0, 0, 0, "standard", 1400, 0, True)
        doc = printing.sale_document(_sale(lines=(free,), subtotal=0, total=0, tax_enabled=True,
                                           prices_tax_inclusive=True, tax_total=0,
                                           payments=(("cash", 0, 0, None),)), _shop())
        html = print_doc._lines_table(doc, print_doc.SHAPES["a4"])
        cells = re.findall(r"<td [^>]*>([^<]*)</td>", html)
        self.assertEqual(2, cells.count("0.00"), "price and line amount are essential: they print at zero")
        self.assertEqual(2, cells.count("—"), "only the optional discount and tax columns dash")
        totals = dict(doc.totals)
        self.assertIn("ضريبة القيمة المضافة", totals)
        self.assertEqual("0.00 ج.م", totals["الإجمالي شامل القيمة المضافة"])


@require_qt()
class CentredColumnsTest(unittest.TestCase):
    def setUp(self):
        get_app()

    def centred_cells(self, table):
        from morv.ui import report_export
        html = report_export.table_html(table, shop=_shop())
        body = html.split("</thead>")[1]
        rows = re.findall(r"<tr>(.*?)</tr>", body)
        return [re.findall(r"<td [^>]*align='(\w+)'", row) for row in rows]

    def test_a_purchase_statement_centres_dot_quantity_and_unit_price(self):
        from morv.infra import reports
        table = reports.Table(
            "email_purchase", "بيان فاتورة شراء P-1", "", ("الصنف / البيان", "DOT", "الكمية", "سعر الوحدة",
                                                           "الخصم", "المبلغ"),
            (reports.TEXT, reports.CODE, reports.CODE, reports.MONEY, reports.MONEY, reports.MONEY),
            (("line", ("إطار", "0125", "4", 100000, None, 400000)),), centered=(1, 2, 3))
        aligns = self.centred_cells(table)[0]
        # cells are emitted right to left: amount, discount, price, qty, dot, name
        self.assertEqual(["left", "left", "center", "center", "center", "right"], aligns)

    def test_a_text_column_declared_centred_centres_too(self):
        from morv.infra import reports
        table = reports.Table("t", "مرتجع", "", ("الصنف", "الكمية"), (reports.TEXT, reports.TEXT),
                              (("line", ("إطار", "3")),), centered=(1,))
        self.assertEqual(["center", "right"], self.centred_cells(table)[0])

    def test_the_return_document_centres_its_reference_and_quantity_columns(self):
        from types import SimpleNamespace
        from morv.ui import whatsapp_documents
        item = SimpleNamespace(name="إطار", invoice="P-1", dot="0125", quantity=2, value=2000)
        doc = SimpleNamespace(kind="purchase_return", state="", party_name="مورد", day="2026-11-01",
                              invoice="", contract="", credit_note="", items=(item,), amount=2000, tax=0,
                              number="PR-1", refunds=(), old_goods_handling=None, old_goods_value=0,
                              credit_reduced=0, markup=0, installments_cancelled=0)
        table = whatsapp_documents.return_table(doc)
        self.assertEqual((1, 2), table.centered)
        # cells are emitted right to left: amount, quantity, reference, name
        self.assertEqual(["left", "center", "center", "right"], self.centred_cells(table)[0])


if __name__ == "__main__":
    unittest.main()
