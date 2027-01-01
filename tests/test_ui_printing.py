"""Printing a saved invoice: the page carries the sale, and a printer failure never hides itself."""
import unittest

from tests.qt_app import get_app, require_qt


def _shop():
    from morv.infra.shop import Shop
    return Shop(name="عالم البطاريات", phone="01000000000", paper="a4")


def _sale(**kw):
    from morv.infra.sale_view import SaleLineView, SaleView
    base = dict(id=1, number="S-2026-000154", customer_name="أحمد محمود", sale_date="2026-11-23",
                subtotal=3750000, line_discount=0, invoice_discount=0, total=3750000,
                odometer=None, vehicle_plate="ق س ط 4826",
                payments=(("cash", 3750000, 3750000, None),),
                lines=(SaleLineView(1, "إطار ميشلان", 2, 645000, 0, 0, 1290000),
                       SaleLineView(2, "بطارية ACDelco", 1, 380000, 0, 0, 380000)),
                returned=0, returns=())
    base.update(kw)
    return SaleView(**base)


@require_qt()
class SaleDocumentTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()

    def test_shared_a4_identity_preserves_shop_and_document_policy(self):
        from dataclasses import replace
        from types import SimpleNamespace
        from unittest.mock import patch

        from morv.infra import shop
        from morv.ui import email_documents, print_doc, purchase_request_documents, rfq_print_document
        from morv.ui import sale_quote_documents

        kinds = ("sale", "sale_quote", "purchase_request", "supplier_offer", "supplier_award",
                 "customer_receipt", "installment_receipt", "customer_statement", "supplier_statement",
                 "sale_return", "purchase_return")
        for paper in shop.PAPERS:
            for policy in (False, True):
                branding = shop.Shop(name="Test shop", activity="Tires", phone="01000000000",
                                     phone2="01000000001", whatsapp="01000000002", address="Test address",
                                     hours="10-18", website="example.test", tax_registered=True,
                                     tax_id="12345", commercial_register="54321", thanks="Thanks",
                                     policy="Policy", paper=paper, printer="Test printer", show_policy=policy,
                                     show_logo=False, show_hours=False, show_whatsapp=False)
                original = replace(branding)
                expected = replace(branding, paper="a4", show_policy=False)
                with self.subTest(paper=paper, policy=policy):
                    result = print_doc.a4_identity(branding)
                    self.assertEqual(result, expected)
                    self.assertIsNot(result, branding)
                    self.assertEqual(rfq_print_document.identity(branding), expected)
                    with patch.object(shop, "load", return_value=branding):
                        self.assertEqual(sale_quote_documents._identity(None), expected)
                        self.assertEqual(purchase_request_documents.identity(None), expected)
                    for kind in kinds:
                        data = SimpleNamespace(ref=SimpleNamespace(kind=kind), shop=branding)
                        self.assertEqual(email_documents._identity(data),
                                         replace(branding, paper="a4", show_policy=kind == "sale" and policy))
                    self.assertEqual(branding, original)

    def test_installment_schedule_uses_saved_dates_and_includes_monthly_tax(self):
        from dataclasses import replace
        from morv.infra.installment_view import ContractView
        from morv.ui import print_doc, printing

        contract = ContractView(
            id=1, number="IC-2026-000001", sale_number="S-2026-000001",
            customer_name="عميل تجريبي", customer_mobile="", contract_date="2026-12-01",
            cash_price=100000, down=20000, financed=80000, rate_bp=1000,
            markup=8000, months=2, instalments_total=88000, contract_total=108000,
            national_id="", address="", work_place="", whatsapp_ok=0, guarantor_name="",
            rows=((1, "2027-01-01", 44000, 40000, 4000, 44000, 101),
                  (2, "2027-02-01", 44000, 40000, 4000, 0, 102)),
            interest_tax=203, tax_collection="monthly")
        doc = printing.installment_schedule_document(contract)
        self.assertEqual(doc.number, contract.number)
        self.assertEqual(doc.grid.rows, (("1", "2027-01-01", "441.01", "400.00", "40.00", "1.01", "441.02"),
                                         ("2", "2027-02-01", "441.02", "400.00", "40.00", "1.02", "0.00")))
        self.assertEqual(doc.totals[-1][1], "882.03 ج.م")
        signed = printing.installment_contract_document(replace(contract, clauses=("1. بند <خاص>",)))
        html = print_doc.body_html(_shop(), signed, print_doc.SHAPES["a4"])
        self.assertIn("1. بند &lt;خاص&gt;", html)
        self.assertNotIn("1. 1. بند", html)
        self.assertIn("توقيع المشتري", html)
        self.assertIn("الطرف الأول — البائع", html)
        self.assertIn("الطرف الثاني — المشتري", html)
        self.assertIn("توقيع البائع", html)
        self.assertNotIn("ختم المنشأة", html)
        self.assertIn(print_doc.BLUE, html)
        self.assertNotIn(print_doc.FILL, html)
        self.assertNotIn("border:1px", html)
        self.assertNotIn("توقيع الضامن", html)
        guaranteed = printing.installment_contract_document(replace(
            contract, guarantor_name="ضامن تجريبي", guarantor_nid="29001011201234"))
        guaranteed_html = print_doc.body_html(_shop(), guaranteed, print_doc.SHAPES["a4"])
        self.assertIn("توقيع الضامن", guaranteed_html)
        self.assertIn("29001011201234", guaranteed_html)
        self.assertIsNone(signed.grid)
        self.assertIsNone(signed.appendix)
        bundle = printing.installment_contract_document(contract, combined=True)
        self.assertEqual(bundle.appendix.grid, doc.grid)
        self.assertGreaterEqual(print_doc.preview_page_count(_shop(), bundle, print_doc.SHAPES["a4"]), 2)
        long_contract = replace(contract, clause_title="شروط خاصة", clauses=("بند طويل " * 100,) * 15)
        long_doc = printing.installment_contract_document(long_contract, combined=True)
        pages = print_doc.preview_page_count(_shop(), long_doc, print_doc.SHAPES["a4"])
        self.assertGreater(pages, 2)
        self.assertFalse(print_doc.preview_image(_shop(), long_doc, print_doc.SHAPES["a4"],
                                                page_index=pages - 1).isNull())
        self.assertEqual(signed.totals[-1][1], "1,082.03 ج.م")
        self.assertIn(("الثمن الإجمالي", "1,080.00 ج.م"), signed.totals)
        self.assertIn("إجمالي ما سيدفعه العميل", html)
        self.assertIn("الثمن وطريقة السداد", html)
        self.assertNotIn("جميع المبالغ بالجنيه المصري", html)
        self.assertIn(("القسط الشهري", "441.01 ج.م"), signed.info)
        self.assertIn(("الثمن النقدي (قيمة البضاعة)", "1,000.00 ج.م"), signed.totals)
        self.assertIn(("إجمالي عائد التقسيط", "80.00 ج.م"), signed.totals)
        self.assertIn(("إجمالي الأقساط", "882.03 ج.م"), signed.totals)
        for label in ("أصل المبلغ المموّل", "آخر استحقاق", "قيمة القسط الأخير"):
            self.assertNotIn(label, dict(signed.info + signed.totals))
        self.assertIn(print_doc._band(print_doc.BLUE, 1.4), html)
        identity = print_doc.a4_identity(replace(_shop(), paper="r80"))
        shape = printing.shape_for(identity)
        self.assertEqual(shape.key, "a4")
        self.assertEqual(print_doc.preview_page_count(identity, doc, shape), 1)
        self.assertFalse(print_doc.preview_image(identity, doc, shape).isNull())

        upfront = replace(contract, tax_collection="upfront",
                          rows=tuple((*r[:6], 0) for r in contract.rows))
        doc = printing.installment_schedule_document(upfront)
        self.assertEqual(len(doc.grid.headers), 6)
        self.assertEqual(doc.totals[-1][1], "880.00 ج.م")

    def test_receipt_uses_configured_paper_without_warranty_policy(self):
        from dataclasses import replace
        from morv.infra.installment_view import ReceiptDocument
        from morv.ui import print_doc, printing

        receipt = ReceiptDocument("installment_receipt", 1, "IP-2026-000001", 1, "عميل",
                                  "2026-12-10", "cash", 20000, "IC-2026-000001",
                                  ((1, "2027-01-10", 20000),))
        doc = printing.receipt_document(receipt)
        for paper in print_doc.SHAPES:
            branding = replace(_shop(), paper=paper, show_policy=True)
            identity = print_doc.receipt_identity(branding)
            self.assertEqual(identity.paper, paper)
            self.assertFalse(identity.show_policy)
            self.assertTrue(branding.show_policy)
            self.assertFalse(print_doc.preview_image(identity, doc, print_doc.SHAPES[paper]).isNull())
            self.assertIn("200.00", print_doc.body_html(identity, doc, print_doc.SHAPES[paper]))

    def test_agreement_uses_shared_branding_and_preserves_all_clauses(self):
        from morv.infra.installment_clauses import ClauseSet
        from morv.ui import print_doc, printing

        clauses = tuple(f"نص تجريبي للبند {i} لاختبار قياس التفاف النص ووضوح الطباعة "
                        "وتوزيع مساحة البيانات والتوقيعات في المستند المطبوع."
                        for i in range(1, 13))
        doc = printing.installment_contract_document(printing.sample_installment_contract(ClauseSet(clauses=clauses)))
        shape = print_doc.SHAPES["a4"]
        html = print_doc.body_html(_shop(), doc, shape)
        self.assertEqual(doc.agreement.clauses, clauses)
        self.assertNotIn(print_doc.FILL, html)
        self.assertIn(print_doc.BLUE, html)
        self.assertNotIn("ختم المنشأة", html)
        self.assertEqual(html.count(doc.title), 1)
        self.assertLess(html.index(doc.title), html.index(doc.number))
        self.assertIn("توقيع البائع", html)
        self.assertIn("توقيع المشتري", html)
        width, height = print_doc.content_px(shape)
        body, _, body_h = print_doc._page_documents(_shop(), doc, shape, width, height)
        self.assertGreater(body_h, 0)
        self.assertLessEqual(body.idealWidth(), width + 1)
        pages = print_doc.preview_page_count(_shop(), doc, shape)
        self.assertEqual(pages, 1)
        self.assertEqual(doc.agreement.heading, "شروط العقد")
        self.assertIn("الثمن وطريقة السداد", body.toPlainText())
        self.assertIn("شروط العقد", body.toPlainText())
        self.assertNotIn("جميع المبالغ بالجنيه المصري", body.toPlainText())
        cash = body.find("الثمن النقدي (قيمة البضاعة)")
        total = body.find("الثمن الإجمالي")
        self.assertFalse(cash.isNull())
        self.assertFalse(total.isNull())
        table = total.currentTable()
        self.assertIsNotNone(table)
        self.assertEqual(cash.currentTable().firstPosition(), table.firstPosition())
        self.assertEqual(table.rows(), len(doc.totals))

        def ink_rect(cell):
            block = cell.firstCursorPosition().block()
            layout = block.layout()
            self.assertEqual(layout.lineCount(), 1)
            rect = layout.lineAt(0).naturalTextRect()
            return rect.translated(body.documentLayout().blockBoundingRect(block).topLeft())

        right_edges = []
        for row in range(table.rows()):
            value_rect = ink_rect(table.cellAt(row, 0))
            label_rect = ink_rect(table.cellAt(row, 1))
            self.assertFalse(value_rect.isEmpty())
            self.assertFalse(label_rect.isEmpty())
            self.assertGreaterEqual(label_rect.left() - value_rect.right(), -2)
            right_edges.append(label_rect.right())
        self.assertLessEqual(max(right_edges) - min(right_edges), 2)
        cash_cell, total_cell = table.cellAt(cash), table.cellAt(total)
        cash_value = ink_rect(table.cellAt(cash_cell.row(), 0))
        total_value = ink_rect(table.cellAt(total_cell.row(), 0))
        total_label = ink_rect(total_cell)
        gap = total_label.left() - total_value.right()
        print(f"MORV-440-ALIGN cash_right={cash_value.right():.2f}, total_right={total_value.right():.2f}, "
              f"gap={gap:.2f}, width={width:.2f}", flush=True)
        self.assertAlmostEqual(cash_value.right(), total_value.right(), delta=2)
        self.assertGreaterEqual(gap, -2)
        self.assertAlmostEqual(ink_rect(cash_cell).right(), total_label.right(), delta=2)
        print(f"MORV-440-PRINT fixture: pages={pages}, body={body.size().height()}, limit={body_h}",
              flush=True)
        clause = body.find("نص تجريبي للبند")
        self.assertFalse(clause.isNull())
        size = clause.charFormat().fontPointSize()
        self.assertIn(size, print_doc.CLAUSE_FONT_SIZES)
        image = print_doc.preview_image(_shop(), doc, shape)
        self.assertFalse(image.isNull())
        self.assertTrue(any(
            image.pixelColor(x, y).blue() > image.pixelColor(x, y).red() + 40
            for y in range(0, image.height() // 4, 3)
            for x in range(0, image.width(), 3)
        ), "shared blue title or logo must survive rendering")

    def test_agreement_prints_saved_seller_not_current_identity(self):
        from dataclasses import replace
        from morv.infra import shop
        from morv.infra.installment_clauses import ClauseSet
        from morv.ui import print_doc, printing

        old = shop.Shop(name="اسم تجاري سابق", phone="01000000000", legal_kind="company",
                        legal_name="شركة محفوظة", company_form="شركة شخص واحد",
                        representative_name="مدير سابق", representative_role="مدير مفوض",
                        commercial_register="12345", whatsapp="01000000002", hours="ساعات سابقة")
        contract = replace(printing.sample_installment_contract(ClauseSet()), id=5,
                           seller=shop.identity_snapshot(old))
        doc = printing.installment_contract_document(contract)
        current = shop.Shop(name="هوية حالية مختلفة", phone="01000000001",
                            whatsapp="01000000003", hours="ساعات حالية")
        shape = print_doc.SHAPES["a4"]
        body = print_doc.render(current, doc, shape).toPlainText()
        for value in ("شركة محفوظة", "مدير سابق", "12345", "اسم تجاري سابق", "ساعات سابقة"):
            self.assertIn(value, body)
        self.assertNotIn("هوية حالية مختلفة", body)
        self.assertNotIn("ساعات حالية", body)
        width, height = print_doc.content_px(shape)
        _, foot, _ = print_doc._page_documents(current, doc, shape, width, height)
        self.assertIsNotNone(foot)
        self.assertIn("ساعات سابقة", foot.toPlainText())
        self.assertNotIn("ساعات حالية", foot.toPlainText())
        legacy = printing.installment_contract_document(replace(contract, seller=None))
        self.assertIn("لم تحفظ هويته", print_doc.render(current, legacy, shape).toPlainText())

    def test_contract_clause_size_is_bounded_and_single_page_has_no_number(self):
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from morv.infra.installment_clauses import ClauseSet
        from morv.ui import print_doc, printing

        shape = print_doc.SHAPES["a4"]
        width, height = print_doc.content_px(shape)
        short = printing.installment_contract_document(printing.sample_installment_contract(
            ClauseSet(clauses=("شرط تجريبي قصير",))))
        long = replace(short, agreement=replace(short.agreement,
                       clauses=("شرط تجريبي طويل " * 100,) * 15))
        with patch.object(print_doc, "_page_number_document", wraps=print_doc._page_number_document) as number:
            body, _, body_h = print_doc._page_documents(_shop(), short, shape, width, height)
            self.assertEqual(body.pageCount(), 1)
            self.assertEqual(body_h, height)
            self.assertEqual(body.find(short.agreement.clauses[0]).charFormat().fontPointSize(), 11)
            self.assertFalse(print_doc.preview_image(_shop(), short, shape).isNull())
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "single.pdf"
                print_doc.write_pdf(_shop(), short, str(path))
                self.assertTrue(path.read_bytes().startswith(b"%PDF-"))
            number.assert_not_called()
        body, _, body_h = print_doc._page_documents(_shop(), long, shape, width, height)
        self.assertGreater(body.pageCount(), 1)
        self.assertLess(body_h, height)
        self.assertEqual(body.find("شرط تجريبي طويل").charFormat().fontPointSize(), 10)
        self.assertEqual(body.toPlainText().count("شرط تجريبي طويل"), 1500)
        print(f"MORV-440-CLAUSES short=11pt long=10pt pages={body.pageCount()}", flush=True)

    def test_contract_keeps_its_saved_custom_clause_heading(self):
        from morv.infra.installment_clauses import ClauseSet
        from morv.ui import print_doc, printing

        saved = ClauseSet("عنوان خاص محفوظ", ("بند تجريبي",))
        doc = printing.installment_contract_document(printing.sample_installment_contract(saved))
        self.assertEqual(doc.agreement.heading, saved.title)
        self.assertIn(saved.title, print_doc.body_html(_shop(), doc, print_doc.SHAPES["a4"]))

    def test_contract_page_numbers_use_document_layout_at_printer_dpi(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from morv.infra.installment_clauses import ClauseSet
        from morv.ui import print_doc, printing

        contract = printing.sample_installment_contract(ClauseSet(clauses=("بند تجريبي",) * 24))
        doc = printing.installment_contract_document(contract, combined=True)
        shape = print_doc.SHAPES["a4"]
        width, height = print_doc.content_px(shape)
        # Both PDF and raster preview must use the same logical text layout.
        with patch.object(print_doc, "_page_number_document", wraps=print_doc._page_number_document) as numbering:
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "contract.pdf"
                print_doc.write_pdf(_shop(), doc, str(path))
                self.assertTrue(path.read_bytes().startswith(b"%PDF-"))
            pages = print_doc.preview_page_count(_shop(), doc, shape)
            self.assertGreaterEqual(pages, 2)
            self.assertGreaterEqual(numbering.call_count, pages)
            for index in range(pages):
                footer = print_doc._page_number_document(_shop(), doc, shape, width, index, pages)
                body, _, body_h = print_doc._page_documents(_shop(), doc, shape, width, height)
                self.assertEqual(body.pageCount(), pages)
                self.assertLessEqual(footer.size().height() + 2, height - body_h)
                self.assertIn(f"صفحة {index + 1} من {pages}", footer.toPlainText())
                self.assertFalse(print_doc.preview_image(_shop(), doc, shape, page_index=index).isNull())

    def test_every_page_of_a_long_invoice_carries_the_number_page_count_and_column_headings(self):
        from unittest.mock import patch
        from morv.infra.sale_view import SaleLineView
        from morv.ui import print_doc
        from morv.ui.printing import sale_document
        shape = print_doc.SHAPES["a4"]
        rows = tuple(SaleLineView(n, f"خدمة رقم {n}", 1, 10000, 0, 0, 10000) for n in range(1, 91))
        long_doc = sale_document(_sale(lines=rows, subtotal=900000, total=900000), _shop())
        short_doc = sale_document(_sale(), _shop())
        pages = print_doc.preview_page_count(_shop(), long_doc, shape)
        self.assertGreater(pages, 1)
        self.assertIn("<thead>", print_doc._lines_table(long_doc, shape))
        with patch.object(print_doc, "_page_number_document",
                          wraps=print_doc._page_number_document) as numbering:
            for index in range(pages):
                print_doc.preview_image(_shop(), long_doc, shape, page_index=index)
            self.assertGreaterEqual(numbering.call_count, pages)
            numbering.reset_mock()
            print_doc.preview_image(_shop(), short_doc, shape)
            numbering.assert_not_called()

    def test_the_page_carries_the_customer_the_vehicle_and_how_it_was_paid(self):
        from morv.ui.printing import sale_document
        doc = sale_document(_sale(), _shop())
        self.assertEqual("فاتورة بيع", doc.title)
        self.assertEqual("S-2026-000154", doc.number)
        self.assertIn(("العميل", "أحمد محمود"), doc.info)
        self.assertIn(("المركبة", "ق س ط 4826"), doc.info)
        self.assertIn(("طريقة الدفع", "نقدي"), doc.info)
        self.assertEqual([("المبلغ المسدد", "37,500.00"), ("المتبقي عند الفاتورة", "0.00")], doc.payment_details)
        self.assertNotIn("نقدي", dict(doc.info))
        self.assertEqual(2, len(doc.lines))
        self.assertEqual("إطار ميشلان", doc.lines[0].name)
        self.assertEqual(1290000, doc.lines[0].total)

    def test_a_discount_is_shown_or_the_customer_cannot_follow_the_arithmetic(self):
        from morv.ui.printing import sale_document
        plain = sale_document(_sale(), _shop())
        self.assertEqual(["الإجمالي", "الصافي"], [label for label, _v in plain.totals])
        cut = sale_document(_sale(invoice_discount=250000, total=3500000), _shop())
        self.assertEqual(["الإجمالي", "الخصم", "الصافي"], [label for label, _v in cut.totals])
        self.assertIn("2,500.00", dict(cut.totals)["الخصم"])

    def test_untaxed_lines_add_up_to_the_total_before_the_discount_row(self):
        from morv.infra.sale_view import SaleLineView
        from morv.ui.printing import sale_document
        lines = (SaleLineView(1, "إطار", 2, 50000, 5000, 10000, 85000),
                 SaleLineView(2, "بطارية", 1, 40000, 0, 0, 40000))
        doc = sale_document(_sale(lines=lines, subtotal=140000, line_discount=5000,
                                  invoice_discount=10000, total=125000), _shop())
        self.assertEqual([100000, 40000], [line.total for line in doc.lines])
        self.assertEqual(140000, sum(line.total for line in doc.lines))
        self.assertEqual(["الإجمالي", "الخصم", "الصافي"], [label for label, _v in doc.totals])

    def test_what_came_back_is_taken_off_the_net(self):
        from morv.ui.printing import sale_document
        doc = sale_document(_sale(returned=380000), _shop())
        self.assertIn(("المرتجع", "3,800.00"), doc.totals)
        self.assertEqual("33,700.00 ج.م", dict(doc.totals)["الصافي"])

    def test_vat_totals_and_per_line_treatments_on_all_paper_shapes(self):
        from morv.ui import print_doc
        from tools.print_samples import _vat_sale

        for inclusive in (True, False):
            doc = _vat_sale(inclusive)
            with self.subTest(inclusive=inclusive):
                self.assertNotIn("أساس السعر", dict(doc.info))
                self.assertEqual(doc.totals, [
                    ("الإجمالي قبل الخصم", "2,000.00"),
                    ("الخصم", "200.00"),
                    ("الإجمالي قبل الضريبة", "1,689.47" if inclusive else "1,800.00"),
                    ("ضريبة القيمة المضافة", "110.53" if inclusive else "126.00"),
                    ("الإجمالي شامل القيمة المضافة", "1,800.00 ج.م" if inclusive else "1,926.00 ج.م"),
                ])
                self.assertIn("ضريبة 14%", doc.lines[0].detail)
                self.assertEqual(doc.lines[0].discount, 10000)
                self.assertEqual(doc.lines[0].tax_amount, 11053 if inclusive else 12600)
                self.assertEqual(doc.lines[1].detail, "معفى")
                self.assertEqual(doc.lines[1].tax_amount, 0)
                for shape in print_doc.SHAPES.values():
                    with self.subTest(shape=shape.key):
                        rendered = print_doc.render(_shop(), doc, shape)
                        self.assertIn("ضريبة القيمة المضافة", rendered.toPlainText())
                        self.assertIn("الإجمالي قبل الضريبة", rendered.toPlainText())
                        self.assertIn("الإجمالي شامل القيمة المضافة", rendered.toPlainText())
                        self.assertIn("الضريبة", rendered.toPlainText())
                        image = print_doc.preview_image(_shop(), doc, shape)
                        self.assertFalse(image.isNull())

    def test_optional_invoice_identity_and_notes_are_in_document(self):
        from morv.ui.printing import sale_document
        sale = _sale(customer_mobile="01000000001", customer_address="المنصورة",
                     customer_tax_id="123456789", cashier_name="مدير",
                     recorded_at="2026-11-23 08:00:00", odometer=12000,
                     notes="تجربة <ملاحظة>")
        doc = sale_document(sale, _shop())
        for pair in (("الموبايل", "01000000001"), ("عنوان العميل", "المنصورة"),
                     ("رقم العميل الضريبي", "123456789"), ("الكاشير", "مدير"),
                     ("قراءة العداد", "12000"), ("طريقة الدفع", "نقدي")):
            self.assertIn(pair, doc.info)
        self.assertEqual("2026-11-23 08:00", doc.date)
        self.assertNotIn("وقت التسجيل", dict(doc.info))
        self.assertEqual([("المبلغ المسدد", "37,500.00"), ("المتبقي عند الفاتورة", "0.00")], doc.payment_details)
        self.assertEqual(doc.remarks, sale.notes)

    def test_payment_details_follow_total_on_all_paper_shapes(self):
        from morv.ui import print_doc
        from morv.ui.printing import sale_document

        sale = _sale(customer_mobile="01000000001", tax_enabled=True, tax_total=0,
                     payments=(("cash", 1000000, 1100000, None),
                               ("card", 2750000, None, "REF-123")))
        shop = _shop()
        shop.address = "المنصورة"
        shop.phone2 = "01222222222"
        doc = sale_document(sale, shop)
        self.assertEqual(doc.payment_details, [
            ("المبلغ المسدد", "37,500.00"), ("المتبقي عند الفاتورة", "0.00"),
            ("نقدي", "10,000.00"), ("المستلم نقدًا", "11,000.00"),
            ("الباقي للعميل", "1,000.00"), ("بطاقة", "27,500.00"),
            ("مرجع بطاقة", "REF-123"),
        ])
        self.assertEqual("نقدي + بطاقة", dict(doc.info)["طريقة الدفع"])
        for label, _value in doc.payment_details:
            self.assertNotIn(label, dict(doc.info))
        for shape in print_doc.SHAPES.values():
            with self.subTest(shape=shape.key):
                html = print_doc.body_html(shop, doc, shape)
                self.assertLess(html.index(shop.phone), html.index("العميل"))
                self.assertLess(html.index(shop.phone2), html.index("العميل"))
                self.assertEqual(1, html.count(shop.phone))
                self.assertEqual(1, html.count(shop.phone2))
                self.assertIn("01000000001", html)
                self.assertNotIn("أساس السعر", html)
                total = html.index("الإجمالي شامل القيمة المضافة")
                for label in ("المستلم نقدًا", "الباقي للعميل", "مرجع بطاقة"):
                    self.assertGreater(html.index(label), total)
                self.assertNotIn(shop.phone, print_doc.footer_html(
                    shop, shape, contact_in_header=True))
                self.assertFalse(print_doc.preview_image(shop, doc, shape).isNull())

    def test_cash_change_is_conditional_and_missing_customer_mobile_is_omitted(self):
        from morv.ui.printing import sale_document

        cash = sale_document(_sale(customer_name="عميل نقدي",
                                   payments=(("cash", 3750000, 3800000, None),)), _shop())
        self.assertNotIn("الموبايل", dict(cash.info))
        self.assertEqual(cash.payment_details, [
            ("المبلغ المسدد", "37,500.00"), ("المتبقي عند الفاتورة", "0.00"),
            ("المستلم نقدًا", "38,000.00"), ("الباقي للعميل", "500.00"),
        ])
        exact = sale_document(_sale(), _shop())
        self.assertEqual([("المبلغ المسدد", "37,500.00"), ("المتبقي عند الفاتورة", "0.00")], exact.payment_details)
        backdated = sale_document(_sale(recorded_at="2026-11-28 08:00:00"), _shop())
        self.assertEqual("2026-11-23", backdated.date)
        returned = sale_document(_sale(returned=380000), _shop())
        self.assertEqual([("المبلغ المسدد", "37,500.00"), ("المتبقي عند الفاتورة", "0.00"), ("نقدي", "37,500.00")], returned.payment_details)


    def test_print_preview_fits_single_sheet_and_can_zoom(self):
        from morv.ui.printing import PrintPreview, sale_document
        dlg = PrintPreview(None, _shop(), sale_document(_sale(), _shop()))
        self.addCleanup(dlg.deleteLater)
        dlg.show()
        self.addCleanup(dlg.close)
        for _ in range(5):
            self.app.processEvents()
        self.assertIsNone(dlg.scroll)
        self.assertTrue(dlg.table_mode)
        self.assertLessEqual(dlg._preferred_width, 1100)
        self.assertLessEqual(dlg._preferred_height, 1200)
        self.assertTrue(dlg.footer.isAncestorOf(dlg.print_btn))
        self.assertTrue(dlg.footer.isAncestorOf(dlg.zoom_btn))
        self.assertEqual(dlg.preview_area.verticalScrollBar().maximum(), 0)
        self.assertEqual(dlg.preview_area.horizontalScrollBar().maximum(), 0)
        self.assertTrue(dlg.print_btn.isVisible())
        self.assertLessEqual(dlg.height(), dlg.screen().availableGeometry().height())
        self.assertLessEqual(dlg.width(), dlg.screen().availableGeometry().width())
        self.assertGreater(dlg.page.pixmap().height(), 0)
        dlg.zoom_btn.click()
        for _ in range(5):
            self.app.processEvents()
        self.assertTrue(dlg.zoom_btn.isChecked())
        dlg.zoom_btn.click()
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(dlg.preview_area.verticalScrollBar().maximum(), 0)

    def test_shared_preview_zoom_icons_and_layout_in_both_themes(self):
        from PySide6.QtCore import QPoint, QRect, Qt
        from PySide6.QtGui import QIcon, QImage
        from PySide6.QtWidgets import QPushButton
        from morv.ui import icons, theme, tokens
        from morv.ui.printing import _PagedPreview
        from morv.ui.widgets import dispose
        from tools.ui_audit import _settle

        self.addCleanup(theme.apply, self.app)
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for pages, roll in ((1, False), (3, False), (1, True)):
                with self.subTest(dark=dark, pages=pages, roll=roll):
                    image = QImage(320 if roll else 600, 900, QImage.Format.Format_RGB32)
                    image.fill(0xFFFFFFFF)
                    dlg = _PagedPreview(None, "معاينة مستند", pages, lambda _index, image=image: image, roll=roll)
                    try:
                        dlg.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
                        dlg.add_document_menu("تحميل", "fa6-download", [
                            ("PDF", lambda: None, True, "fa6-file-pdf"),
                        ])
                        dlg.show()
                        _settle(self.app)
                        fit = dlg.size()
                        rendered = []
                        for checked, label, name in ((False, "تكبير", "fa6-expand"),
                                                     (True, "ملاءمة الصفحة", "fa6-compress"),
                                                     (False, "تكبير", "fa6-expand")):
                            if dlg.zoom_btn.isChecked() != checked:
                                dlg.zoom_btn.click()
                            _settle(self.app)
                            self.assertEqual(dlg.zoom_btn.isChecked(), checked)
                            self.assertEqual(dlg.zoom_btn.text(), label)
                            state = QIcon.State.On if checked else QIcon.State.Off
                            size = dlg.zoom_btn.iconSize()
                            glyph = dlg.zoom_btn.icon().pixmap(size, QIcon.Mode.Normal, state).toImage()
                            expected = icons.icon(name, tokens.ICON_MUTED, 18)
                            self.assertEqual(glyph, expected.pixmap(size, QIcon.Mode.Normal, state).toImage())
                            self.assertTrue(any(glyph.pixelColor(x, y).alpha()
                                                for x in range(glyph.width()) for y in range(glyph.height())))
                            rendered.append(glyph)
                            self.assertTrue(dlg.screen().availableGeometry().contains(dlg.frameGeometry()))
                            for button in dlg.footer.findChildren(QPushButton):
                                if button.isVisible():
                                    bounds = QRect(button.mapTo(dlg.footer, QPoint()), button.size())
                                    self.assertTrue(dlg.footer.rect().contains(bounds), button.text())
                                    self.assertTrue(button.visibleRegion().contains(button.rect()), button.text())
                            print("preview zoom:", dark, pages, roll, checked, dlg.size().toTuple(),
                                  dlg.zoom_btn.size().toTuple(), flush=True)
                        self.assertNotEqual(rendered[0], rendered[1])
                        self.assertEqual(rendered[0], rendered[2])
                        self.assertEqual(dlg.size(), fit)
                    finally:
                        dispose(dlg, self.app)

    def test_document_menu_keeps_native_actions_and_denied_callbacks(self):
        from PySide6.QtGui import QImage
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QPushButton
        from morv.ui import theme
        from morv.ui.printing import _PagedPreview
        from tests.qt_app import own_widget

        self.addCleanup(theme.apply, self.app)
        image = QImage(600, 350, QImage.Format.Format_RGB32)
        image.fill(0xFFFFFFFF)
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            dlg = own_widget(self, _PagedPreview(None, "معاينة مستند", 1, lambda _index: image))
            dlg.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            hits = []
            button, actions = dlg.add_document_menu("تحميل", "fa6-download", [
                ("PDF", lambda hits=hits: hits.append("pdf"), True, "fa6-file-pdf"),
                ("PNG", lambda hits=hits: hits.append("png"), False, "fa6-image"),
            ])
            dlg.show()
            self.app.processEvents()
            self.assertTrue(button.isVisible())
            self.assertTrue(dlg.footer.isAncestorOf(button))
            self.assertEqual([a.text() for a in button.menu().actions()], ["PDF", "PNG"])
            self.assertTrue(all(not a.icon().isNull() for a in actions.values()))
            self.assertFalse(actions["PNG"].isEnabled())
            self.assertFalse(any(b.text() in ("PDF", "PNG") for b in dlg.findChildren(QPushButton)))
            actions["PDF"].trigger()
            self.assertEqual(hits, ["pdf"])
            actions["PDF"].setVisible(False)
            self.assertFalse(button.isEnabled())
            actions["PNG"].setVisible(False)
            self.assertTrue(button.isHidden())
            dlg.close()

    def test_preview_compact_window_and_shared_footer(self):
        from PySide6.QtCore import QPoint, QRect, Qt
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QPushButton
        from morv.ui import theme, tokens
        from morv.ui.printing import _PagedPreview

        self.addCleanup(theme.apply, self.app)
        image = QImage(1200, 350, QImage.Format.Format_RGB32)
        image.fill(0xFFFFFFFF)
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            dlg = _PagedPreview(None, "معاينة مستند تجريبي", 1, lambda _index: image)
            try:
                dlg.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
                actions = []
                clicks = []
                for text in ("حفظ صورة", "PDF", "واتساب", "البريد", "نسخة داخلية"):
                    action = QPushButton(text)
                    action.clicked.connect(lambda _checked=False, text=text, clicks=clicks: clicks.append(text))
                    dlg.add_footer_widget(action)
                    actions.append(action)
                dlg.show()
                for _ in range(10):
                    self.app.processEvents()
                available = dlg.screen().availableGeometry()
                limit = tokens.LAYOUT
                max_w = min(limit["print_preview_width"], available.width() - limit["modal_screen_margin_x"])
                max_h = min(limit["print_preview_height"], available.height() - limit["modal_screen_margin_y"])
                fit = dlg.size()
                print("preview compact:", dark, "screen", available.size().toTuple(),
                      "window", fit.toTuple(), "page", dlg.page.size().toTuple(),
                      "viewport", dlg.preview_area.viewport().size().toTuple(), flush=True)
                self.assertLessEqual(fit.width(), max_w)
                self.assertLess(fit.height(), max_h)
                self.assertTrue(dlg.close_btn.isVisible())
                self.assertFalse(any(b.isVisible() and b.text() == "إغلاق"
                                     for b in dlg.findChildren(QPushButton)))
                self.assertTrue(dlg.footer.isAncestorOf(dlg.zoom_btn))
                self.assertTrue(dlg.zoom_btn.isVisible())
                self.assertFalse(dlg.previous_btn.isVisible())
                self.assertFalse(dlg.next_btn.isVisible())
                self.assertFalse(dlg.page_number.isVisible())
                self.assertEqual(dlg.preview_area.horizontalScrollBar().maximum(), 0)
                self.assertEqual(dlg.preview_area.verticalScrollBar().maximum(), 0)
                for action in actions:
                    self.assertTrue(action.isVisible())
                    self.assertTrue(dlg.footer.rect().contains(
                        QRect(action.mapTo(dlg.footer, QPoint()), action.size())))
                    action.click()
                self.assertEqual(clicks, [action.text() for action in actions])
                dlg.zoom_btn.click()
                for _ in range(10):
                    self.app.processEvents()
                self.assertTrue(dlg.zoom_btn.isChecked())
                self.assertGreaterEqual(dlg.width(), fit.width())
                self.assertGreaterEqual(dlg.height(), fit.height())
                dlg.zoom_btn.click()
                for _ in range(10):
                    self.app.processEvents()
                print("preview restored:", dark, "expected", fit.toTuple(),
                      "actual", dlg.size().toTuple(), "viewport",
                      dlg.preview_area.viewport().size().toTuple(), flush=True)
                self.assertEqual(dlg.size(), fit)

                dlg.replace_pages(3, lambda _index: image)
                for _ in range(10):
                    self.app.processEvents()
                self.assertTrue(dlg.footer.isAncestorOf(dlg.next_btn))
                self.assertTrue(dlg.previous_btn.isVisible())
                self.assertTrue(dlg.next_btn.isVisible())
                self.assertTrue(dlg.page_number.isVisible())
                dlg.next_btn.click()
                dlg.next_btn.click()
                self.assertEqual(dlg.page_index, 2)
                self.assertFalse(dlg.next_btn.isEnabled())
                dlg.previous_btn.click()
                self.assertEqual(dlg.page_index, 1)
                dlg.replace_pages(1, lambda _index: image)
                for _ in range(10):
                    self.app.processEvents()
                self.assertEqual(dlg.page_index, 0)
                self.assertFalse(dlg.next_btn.isVisible())
                self.assertFalse(dlg.previous_btn.isVisible())
                self.assertFalse(dlg.page_number.isVisible())
                dlg.close_btn.click()
                self.assertFalse(dlg.isVisible())
            finally:
                from morv.ui.widgets import dispose
                dispose(dlg, self.app)

    def test_multi_page_preview_can_reach_last_sheet(self):
        from morv.ui.printing import PrintPreview, sale_document
        sale = _sale(lines=_sale().lines * 80)
        dlg = PrintPreview(None, _shop(), sale_document(sale, _shop()))
        self.addCleanup(dlg.deleteLater)
        dlg.show()
        self.addCleanup(dlg.close)
        self.app.processEvents()
        self.assertGreater(dlg.page_count, 1)
        self.assertTrue(dlg.next_btn.isEnabled())
        dlg.next_btn.click()
        self.assertEqual(dlg.page_index, 1)
        dlg._show_page(dlg.page_count - 1)
        self.assertFalse(dlg.next_btn.isEnabled())
        self.assertTrue(dlg.previous_btn.isEnabled())

    def test_the_paper_follows_the_shop_setting(self):
        from morv.ui.printing import shape_for
        self.assertEqual("a4", shape_for(_shop()).key)
        self.assertEqual("r80", shape_for(_shop_with("r80")).key)
        self.assertEqual("a4", shape_for(_shop_with("nonsense")).key, "an unknown paper falls back")

    def test_large_report_render_keeps_gui_events_and_authorization_on_gui_thread(self):
        from threading import Event, get_ident
        from unittest.mock import Mock, patch

        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QWidget
        from morv.infra.reports import Table, TEXT
        from morv.ui import printing, workers
        from tests.qt_app import own_widget

        owner = own_widget(self, QWidget())
        owner.show()
        table = Table("test", "تقرير كبير", "", ("البيان",), (TEXT,),
                      (("line", ("بيان",)),) * printing._REPORT_BACKGROUND_ROWS)
        gui = get_ident()
        released = Event()
        called = []

        def authorize():
            called.append(get_ident())

        def work():
            if not released.wait(3):
                raise AssertionError("GUI event loop did not advance during render")
            return get_ident()

        with patch.object(workers, "SYNC", False):
            QTimer.singleShot(40, released.set)
            worker = printing.render_report(owner, table, work, authorize=authorize)
            self.assertNotEqual(worker, gui)
            self.assertEqual(called, [gui])
            stale = Mock(side_effect=ValueError("تغير التقرير"))
            never = Mock()
            with self.assertRaisesRegex(ValueError, "تغير التقرير"):
                printing.render_report(owner, table, never, authorize=stale)
            never.assert_not_called()

            def fail():
                raise OSError("render failed")

            with self.assertRaisesRegex(printing.PrintError, "render failed"):
                printing.render_report(owner, table, fail)
            self.assertEqual(printing.render_report(owner, table, lambda: 42), 42)

    def test_render_yield_only_pauses_the_background_thread(self):
        from threading import get_ident
        from unittest.mock import patch

        from PySide6.QtWidgets import QWidget
        from morv.infra.reports import Table, TEXT
        from morv.ui import printing, report_export, workers
        from tests.qt_app import own_widget

        owner = own_widget(self, QWidget())
        owner.show()
        table = Table("test", "تقرير", "", ("البيان",), (TEXT,),
                      (("line", ("بيان",)),) * printing._REPORT_BACKGROUND_ROWS)
        gui = get_ident()
        observed = []
        actual_sleep = report_export.sleep

        def record(seconds):
            observed.append((get_ident(), seconds))
            actual_sleep(seconds)

        with patch.object(report_export, "sleep", record), patch.object(workers, "SYNC", False):
            report_export._yield_render_thread()
            self.assertEqual(observed, [])

            def work():
                report_export._yield_render_thread()
                return get_ident()

            worker = printing.render_report(owner, table, work)
            self.assertNotEqual(worker, gui)
            self.assertEqual(observed, [(worker, report_export._RENDER_YIELD_SECONDS)])
            self.assertEqual(report_export._RENDER_YIELD_SECONDS, 0.001)

    def test_print_rechecks_live_authorization_after_background_layout(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from threading import get_ident
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from PySide6.QtPrintSupport import QPrinter
        from PySide6.QtWidgets import QWidget
        from morv.infra.reports import Table, TEXT
        from morv.ui import printing, report_export, workers
        from tests.qt_app import own_widget

        owner = own_widget(self, QWidget())
        owner.notice = SimpleNamespace(show_message=Mock())
        owner.show()
        table = Table("test", "تقرير", "", ("البيان",), (TEXT,),
                      (("line", ("بيان",)),) * printing._REPORT_BACKGROUND_ROWS)
        gui = get_ident()
        calls = []
        state = {"laid_out": False, "deny": True}

        def review():
            self.assertEqual(get_ident(), gui)
            calls.append(state["laid_out"])
            if state["laid_out"] and state["deny"]:
                raise ValueError("سحبت صلاحية التقرير")

        original_layout = report_export._layout_parts

        def layout(*args, **kwargs):
            self.assertNotEqual(get_ident(), gui)
            yield from original_layout(*args, **kwargs)
            state["laid_out"] = True

        actions = printing.ReviewedReportActions(owner, table, _shop(), "2026-12-01 10:00", "", review)
        with TemporaryDirectory() as folder, patch.object(workers, "SYNC", False), patch.object(
                report_export, "_layout_parts", layout):
            path = Path(folder) / "denied.pdf"
            printer = QPrinter()
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(path))
            with patch.object(printing, "printer_for", return_value=printer), patch.object(
                    report_export, "QPainter", wraps=report_export.QPainter) as painter:
                self.assertFalse(actions.print_document())
                self.assertEqual(calls, [False, False, True])
                painter.assert_not_called()
                self.assertFalse(path.exists())
                self.assertIn("سحبت صلاحية التقرير", owner.notice.show_message.call_args.args[0])
                state.update(laid_out=False, deny=False)
                calls.clear()
                self.assertTrue(actions.print_document())
                self.assertEqual(calls, [False, False, True])
                painter.assert_called_once_with(printer)
                self.assertTrue(path.read_bytes().startswith(b"%PDF-"))

    def test_reviewed_report_prints_every_page_and_refuses_stale_data(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock, patch
        from PySide6.QtPrintSupport import QPrinter
        from morv.infra.reports import Table, TEXT, MONEY
        from morv.ui import printing, report_export
        from tests.qt_app import own_widget

        table = Table("test", "كشف حساب", "", ("البيان", "المبلغ"), (TEXT, MONEY),
                      tuple(("line", (f"بند {n}", n * 100)) for n in range(180)))
        stamp = "2026-12-01 10:00"
        review = Mock()
        dialog = own_widget(self, printing.ReportPreview(
            None, table, _shop(), stamp, "مدير", review=review))
        self.assertGreater(dialog.page_count, 1)
        self.assertFalse(dialog.print_btn.isHidden())
        with TemporaryDirectory() as folder:
            destination = Path(folder) / "report.pdf"
            printer = QPrinter()
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(destination))
            with patch("morv.ui.printing.printer_for", return_value=printer), patch(
                    "morv.ui.report_export._paint_pages", wraps=report_export._paint_pages) as paint:
                review.side_effect = ValueError("تغير المستند")
                dialog.print_btn.click()
                paint.assert_not_called()
                self.assertFalse(destination.exists())
                review.side_effect = None
                dialog.print_btn.click()
                paint.assert_called_once()
                self.assertIsNone(paint.call_args.kwargs.get("page_index"))
                self.assertEqual(paint.call_args.args[2], stamp)
                self.assertTrue(destination.stat().st_size > 0)

        attachment = own_widget(self, printing.ReportPreview(None, table, _shop(), stamp))
        self.assertTrue(attachment.print_btn.isHidden())

    def test_a_device_with_no_printer_says_so_instead_of_failing_quietly(self):
        from unittest import mock
        from PySide6.QtPrintSupport import QPrinterInfo
        from morv.ui import printing
        with mock.patch.object(QPrinterInfo, "defaultPrinter", return_value=QPrinterInfo()):
            with self.assertRaises(printing.PrintError) as caught:
                printing.send(_shop(), printing.sale_document(_sale(), _shop()))
        self.assertIn("لا توجد طابعة", str(caught.exception))

    def test_a_print_job_that_cannot_start_is_not_reported_as_printed(self):
        from unittest import mock
        from PySide6.QtPrintSupport import QPrinter
        from morv.ui import printing
        from tests.qt_app import own_widget

        def broken_printer(_shop=None):
            printer = QPrinter(QPrinter.PrinterMode.HighResolution)
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName("/nonexistent-folder/job.pdf")
            return printer

        doc = printing.sale_document(_sale(), _shop())
        with mock.patch.object(printing, "printer_for", broken_printer):
            with self.assertRaises(printing.PrintError):
                printing.send(_shop(), doc)
            preview = own_widget(self, printing.PrintPreview(None, _shop(), doc))
            preview._print()
        self.assertFalse(preview.printed)


def _shop_with(paper: str):
    from morv.infra.shop import Shop
    return Shop(name="عالم البطاريات", phone="01000000000", paper=paper)


if __name__ == "__main__":
    unittest.main()
