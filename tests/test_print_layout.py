"""Printed sale layout: tax basis, totals order, hidden zero rows, adjacent totals, continuation header."""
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


def _sale(**kw):
    from morv.infra.sale_view import SaleLineView, SaleView
    base = dict(id=1, number="S-2026-000154", customer_name="أحمد محمود", sale_date="2026-11-23",
                subtotal=2000, line_discount=0, invoice_discount=0, total=2000, odometer=None,
                vehicle_plate="", payments=(("cash", 2000, 2000, None),),
                lines=(SaleLineView(1, "إطار", 2, 1000, 0, 0, 2000),), returned=0, returns=(),
                recorded_at="2026-11-23 10:00:00")
    base.update(kw)
    return SaleView(**base)


def _taxed(**kw):
    from morv.infra.sale_view import SaleLineView
    line = SaleLineView(1, "إطار", 1, 1000, 0, 0, 1000, "standard", 1400, 123, True)
    base = dict(tax_enabled=True, prices_tax_inclusive=True, tax_total=123, lines=(line,), subtotal=1000,
                total=1000, payments=(("cash", 1000, 1000, None),))
    base.update(kw)
    return _sale(**base)


def _labels(doc):
    return [label for label, _ in doc.totals], [label for label, _ in doc.payment_details]


@require_qt()
class SaleDocumentFiguresTest(unittest.TestCase):
    def setUp(self):
        get_app()

    def test_a_tax_invoice_states_whether_prices_include_tax(self):
        from morv.ui import printing
        info = dict(printing.sale_document(_taxed(), _shop()).info)
        self.assertEqual("شامل الضريبة", info["أسعار الأصناف"])
        info = dict(printing.sale_document(_taxed(prices_tax_inclusive=False), _shop()).info)
        self.assertEqual("غير شامل الضريبة", info["أسعار الأصناف"])
        self.assertNotIn("أسعار الأصناف", dict(printing.sale_document(_sale(), _shop()).info))

    def test_a_zero_discount_row_is_hidden_with_or_without_tax(self):
        from morv.ui import printing
        for sale in (_sale(), _taxed()):
            totals, _ = _labels(printing.sale_document(sale, _shop()))
            self.assertNotIn("الخصم", totals)
        totals, _ = _labels(printing.sale_document(_sale(invoice_discount=100, total=1900), _shop()))
        self.assertIn("الخصم", totals)

    def test_tax_totals_run_before_discount_then_base_then_vat_then_final(self):
        from morv.ui import printing
        sale = _taxed(invoice_discount=100, total=900, tax_total=110)
        totals, _ = _labels(printing.sale_document(sale, _shop()))
        self.assertEqual(["الإجمالي قبل الخصم", "الخصم", "الإجمالي قبل الضريبة", "ضريبة القيمة المضافة",
                          "الإجمالي شامل القيمة المضافة"], totals)

    def test_paid_then_remaining_then_old_goods_then_the_methods(self):
        from morv.ui import printing
        old = (("battery", "بطارية قديمة", 1, 300),)
        _, payments = _labels(printing.sale_document(
            _sale(payments=(("cash", 1700, 1700, None),), old_goods=old), _shop()))
        self.assertEqual(["المبلغ المسدد", "المتبقي عند الفاتورة", "قديم مستلم (من المستحق)", "نقدي"], payments)
        _, payments = _labels(printing.sale_document(
            _sale(payments=(("cash", 1200, 1200, None), ("credit", 800, None, None))), _shop()))
        self.assertEqual(["المبلغ المسدد", "المتبقي عند الفاتورة"], payments[:2])
        doc = printing.sale_document(_sale(payments=(("cash", 1200, 1200, None), ("credit", 800, None, None))),
                                     _shop())
        self.assertEqual("12.00", dict(doc.payment_details)["المبلغ المسدد"])
        self.assertEqual("8.00", dict(doc.payment_details)["المتبقي عند الفاتورة"])

    def test_a_plain_cash_sale_shows_paid_and_zero_remaining_but_no_old_goods(self):
        from morv.ui import printing
        _, payments = _labels(printing.sale_document(_sale(), _shop()))
        self.assertEqual(["المبلغ المسدد", "المتبقي عند الفاتورة"], payments)


@require_qt()
class SheetAndRollLayoutTest(unittest.TestCase):
    def setUp(self):
        get_app()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": str(self.tmp)}))

    def doc(self, **kw):
        from morv.ui import printing
        return printing.sale_document(_taxed(**kw), _shop())

    def test_price_and_quantity_sit_centred_under_their_headings_and_amounts_never_split(self):
        from morv.ui import print_doc
        html = print_doc._lines_table(self.doc(), print_doc.SHAPES["a4"])
        cells = re.findall(r"<td align='(\w+)' dir='ltr' style='padding:4px(;white-space:nowrap)?'>([^<]*)</td>",
                           html)
        by_text = {text: (align, bool(nowrap)) for align, nowrap, text in cells}
        self.assertEqual(("center", True), by_text["10.00"])
        self.assertEqual(("center", True), by_text["1"])
        self.assertTrue(by_text["1.23"][1], "a tax amount may not wrap")

    def test_a_zero_adjustment_prints_as_a_dash_in_the_tax_columns(self):
        from morv.ui import print_doc
        html = print_doc._lines_table(self.doc(), print_doc.SHAPES["a4"])
        self.assertIn(">—<", html)
        self.assertNotIn(">0.00<", html)

    def test_the_totals_block_is_as_wide_as_its_content_not_half_the_page(self):
        from morv.ui import print_doc
        shape = print_doc.SHAPES["a4"]
        html = print_doc._totals_block(self.doc(), shape)
        box = int(re.search(r"<td width='(\d+)'><table", html).group(1))
        self.assertLess(box, print_doc.content_px(shape)[0] * 0.55)

    def test_a_roll_hides_a_zero_discount_and_stacks_a_long_value_under_its_label(self):
        from morv.ui import print_doc
        long_name = "شركة النيل الكبرى للنقل والتوزيع وخدمات الأسطول فرع المنصورة الجديدة"
        doc = self.doc(customer_name=long_name)
        html = print_doc.body_html(_shop(), doc, print_doc.SHAPES["r58"])
        self.assertNotIn(">الخصم<", html)
        self.assertNotIn("الخصم</td>", html.replace("الإجمالي قبل الخصم</td>", ""))
        self.assertRegex(html, r"<div dir='rtl' style='color:#4B5563;font-size:[\d.]+pt'>العميل</div>"
                               r"<div dir='rtl' style='font-size:[\d.]+pt'>" + long_name)

    def test_a_long_sheet_carries_a_compact_header_and_page_x_of_y_on_each_continuation_page(self):
        from morv.ui import print_doc, printing
        from morv.infra.sale_view import SaleLineView
        lines = tuple(SaleLineView(n, f"صنف رقم {n}", 1, 100, 0, 0, 100) for n in range(1, 90))
        doc = printing.sale_document(_sale(lines=lines, subtotal=8900, total=8900,
                                           payments=(("cash", 8900, 8900, None),)), _shop())
        shape = print_doc.SHAPES["a4"]
        width, height = print_doc.content_px(shape)
        body, _foot, body_h = print_doc._page_documents(_shop(), doc, shape, width, height)
        head = print_doc._continuation_head(_shop(), doc, shape, width)
        text = head.toPlainText()
        for part in ("فاتورة بيع", doc.number, "مورف للإطارات"):
            self.assertIn(part, text)
        pages = body.pageCount()
        self.assertGreater(pages, 1)
        self.assertLessEqual(body_h + head.size().height(), height)
        self.assertIn("<thead>", print_doc._lines_table(doc, shape))
        first = print_doc.preview_image(_shop(), doc, shape, page_index=0)
        second = print_doc.preview_image(_shop(), doc, shape, page_index=1)

        def ink_rows(image, rows):
            return sum(1 for y in range(rows) for x in range(0, image.width(), 2)
                       if image.pixelColor(x, y).lightness() < 200)
        self.assertGreater(ink_rows(second, int(head.size().height())), 50)
        self.assertGreater(ink_rows(first, 40), 50)

    def test_the_totals_block_never_splits_across_pages_on_a4_or_a5(self):
        from PySide6.QtGui import QTextDocument
        from morv.infra.sale_view import SaleLineView
        from morv.ui import print_doc, printing

        def line(n, taxed):
            return (SaleLineView(n, f"صنف رقم {n}", 1, 100, 0, 0, 100, "standard", 1400, 12, True) if taxed
                    else SaleLineView(n, f"صنف رقم {n}", 1, 100, 0, 0, 100))

        def pages_of_totals(doc, shape):
            width, height = print_doc.content_px(shape)
            body, _foot, body_h = print_doc._page_documents(_shop(), doc, shape, width, height)
            layout, pages = body.documentLayout(), set()
            labels = [label for label, _ in doc.totals] + [label for label, _ in doc.payment_details]
            for label in labels:
                cursor = body.find(label, body.characterCount() - 1, QTextDocument.FindFlag.FindBackward)
                rect = layout.blockBoundingRect(cursor.block())
                pages.update((int(rect.top() // body_h), int((rect.bottom() - 0.5) // body_h)))
            return pages, body.pageCount()

        checked = 0
        for key in ("a4", "a5"):
            shape = print_doc.SHAPES[key]
            for taxed in (True, False):
                for count in range(1, 66):
                    base = _taxed if taxed else _sale
                    sale = base(lines=tuple(line(n, taxed) for n in range(1, count + 1)), subtotal=100 * count,
                                total=100 * count, payments=(("cash", 100 * count, 100 * count, None),))
                    pages, total = pages_of_totals(printing.sale_document(sale, _shop()), shape)
                    self.assertEqual(len(pages), 1, (key, taxed, count, sorted(pages), total))
                    checked += total > 1
        self.assertGreater(checked, 20)                  # many multi-page cases were really exercised


@require_qt()
class ReportPageFooterTest(unittest.TestCase):
    def setUp(self):
        get_app()

    def test_every_report_page_names_its_document_and_the_page_in_the_same_words_as_a_sheet(self):
        from PySide6.QtGui import QTextDocument
        from morv.infra.reports import MONEY, TEXT, Table
        from morv.ui import report_export
        html = report_export._footer_html("2026-12-01 10:00", "مدير", 2, 3, "بيان فاتورة شراء P-2026-000007")
        doc = QTextDocument()
        doc.setHtml(html)
        text = re.sub("[\u202a-\u202e\u200e\u200f]", "", doc.toPlainText())
        self.assertIn("بيان فاتورة شراء P-2026-000007", text)
        self.assertIn("صفحة 2 من 3", text)
        table = Table("t", "بيان فاتورة شراء P-2026-000007", "", ("البيان", "المبلغ"), (TEXT, MONEY),
                      tuple(("line", (f"بند {n}", n)) for n in range(200)))
        shop = _shop()
        layouts = list(report_export._layout_parts(table, shop, "2026-12-01 10:00", "", 700, 900))
        self.assertTrue(layouts and layouts[0].pages > 1)
        with patch.object(report_export, "_footer_html", wraps=report_export._footer_html) as footer:
            report_export.preview_image(table, shop=shop, printed_at="2026-12-01 10:00", page_index=1)
        self.assertTrue(all(call.args[4] == table.title for call in footer.call_args_list))


@require_qt()
class EarlierPrintFixesStayFixedTest(unittest.TestCase):
    """Regression guards for a8-3, a8-4 and a8-6 of the documents audit."""

    def setUp(self):
        get_app()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": str(self.tmp)}))

    def test_shop_text_with_angle_brackets_prints_as_typed(self):
        from morv.ui import print_doc
        shop = _shop(policy="<14 يومًا بشرط إحضار الفاتورة", thanks="شكرًا <3", show_policy=True)
        for key in ("a4", "r80"):
            text = print_doc.render(shop, print_doc.sample_document(), print_doc.SHAPES[key]).toPlainText()
            self.assertIn("<14 يومًا بشرط إحضار الفاتورة", text.replace("\u202a", "").replace("\u202c", ""), key)
            self.assertIn("شكرًا <3", text, key)

    def test_an_untaxed_discounted_line_shows_quantity_times_price_not_a_mixed_figure(self):
        from morv.infra.sale_view import SaleLineView
        from morv.ui import printing
        line = SaleLineView(1, "إطار", 2, 500, 100, 0, 900)
        doc = printing.sale_document(_sale(lines=(line,), subtotal=1000, line_discount=100, total=900,
                                           payments=(("cash", 900, 900, None),)), _shop())
        self.assertEqual(1000, doc.lines[0].total)
        totals = dict(doc.totals)
        self.assertEqual("10.00", totals["الإجمالي"])
        self.assertEqual("1.00", totals["الخصم"])

    def test_a_party_name_with_markup_is_plain_text_in_the_confirmation_and_the_party_line(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        from morv.ui.modal import Confirm
        from morv.ui.widgets import muted
        from tests.qt_app import own_widget
        name = "<b>شركة</b> <img src='file:///etc/hostname'>"
        box = own_widget(self, Confirm("تأكيد", f"إرسال إلى {name}؟"))
        labels = [w for w in box.findChildren(QLabel) if name in w.text()]
        self.assertTrue(labels)
        self.assertTrue(all(w.textFormat() == Qt.TextFormat.PlainText for w in labels))
        self.assertEqual(Qt.TextFormat.PlainText, muted(name, plain=True).textFormat())


if __name__ == "__main__":
    unittest.main()
