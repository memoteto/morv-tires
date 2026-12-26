"""Exercise the supplier text importer with realistic synthetic messages and exact catalogue matching."""
from types import SimpleNamespace
import unittest

from morv.core.offer_text import MAX_LINES, MAX_TEXT, match_candidates, parse_offer_text

EXAMPLE = """15/205/70
دينامو صيني خط ٢٧٠٠
أطلس تايلندي خط ٣٥٠٠
ديستون تايلندي ٣٥٠٠
لاسا تركي ٤٦٠٠
ماكسيس تايلندي ٤٥٠٠
16/235/65
فيتور صيني خط ٤٤٠٠
ماكسيس تايلندي ٥٤٥٠
لاسا تركي ٥٧٠٠
ميشلان تايلندي ٧٤٠٠"""


def item(id_, brand="Atlas", kind="tire", active=True, model="", **attrs):
    return SimpleNamespace(id=id_, brand=brand, kind=kind, active=active, model=model, attrs=attrs)


class OfferTextTest(unittest.TestCase):
    def test_example(self):
        rows = parse_offer_text(EXAMPLE)
        self.assertEqual([row.source for row in rows], EXAMPLE.split("\n"))
        self.assertEqual([row.line_no for row in rows], list(range(1, 12)))
        headers = [row for row in rows if row.status == "context"]
        self.assertEqual([(r.line_no, r.size, r.issues) for r in headers],
                         [(1, "205/70R15", ("ترتيب المقاس مفترض، راجع علامة R",)),
                          (7, "235/65R16", ("ترتيب المقاس مفترض، راجع علامة R",))])
        lines = [row for row in rows if row.status == "item"]
        self.assertEqual(len(lines), 9)
        self.assertEqual([row.price for row in lines],
                         [270000, 350000, 350000, 460000, 450000, 440000, 545000, 570000, 740000])
        self.assertEqual([row.size for row in lines], ["205/70R15"] * 5 + ["235/65R16"] * 4)
        self.assertEqual([row.notes for row in lines if row.notes], ["خط", "خط", "خط"])
        self.assertTrue(all(row.qty is None and row.dot is None for row in lines))
        self.assertTrue(all("ترتيب المقاس مفترض، راجع علامة R" in r.issues for r in lines))
        brands = ["دينامو", "أطلس", "ديستون", "لاسا", "ماكسيس", "فيتور", "ماكسيس", "لاسا", "ميشلان"]
        origins = ["الصين", "تايلاند", "تايلاند", "تركيا", "تايلاند", "الصين", "تايلاند", "تركيا", "تايلاند"]
        sizes = ["205/70R15"] * 5 + ["235/65R16"] * 4
        catalogue = [item(i, brand, size=size, origin=origin) for i, (brand, size, origin)
                     in enumerate(zip(brands, sizes, origins, strict=True), 1)]
        self.assertEqual([match_candidates(r, catalogue) for r in lines], [(i,) for i in range(1, 10)])
        self.assertTrue(all(not match_candidates(r, ()) for r in lines))

    def test_reversed_size_heading_context_and_guards(self):
        for heading in ("15/205/70", "٢٠٥/٧٠/١٥"):
            with self.subTest(heading=heading):
                header, row = parse_offer_text(heading + "\nAtlas 3500")
                self.assertEqual((header.status, header.size), ("context", "205/70R15"))
                self.assertIn("ترتيب المقاس مفترض، راجع علامة R", header.issues)
                self.assertEqual((row.size, row.price), ("205/70R15", 350000))
                self.assertIn("ترتيب المقاس مفترض، راجع علامة R", row.issues)
        for heading in ("15/205/70 عدد 3", "15/205/70 DOT 1425", "15/205/70 8PR", "15/205", "15/999/70"):
            with self.subTest(heading=heading):
                header, row = parse_offer_text(heading + "\nAtlas 3500")
                self.assertEqual((header.status, row.status, row.size), ("unparsed", "unparsed", None))
        for heading in ("15/205/70 USD", "15/205/70 EGP", "15/205/70 كمية 2-3"):
            with self.subTest(heading=heading):
                header, row = parse_offer_text(heading + "\nAtlas 3500")
                self.assertEqual((header.status, row.status, row.size), ("unparsed", "unparsed", None))
                self.assertTrue(header.issues)
        rows = parse_offer_text("15/205/70\nAtlas 3500\n235/65R16\nAtlas 4500")
        self.assertEqual(rows[-1].size, "235/65R16")
        self.assertNotIn("ترتيب المقاس مفترض، راجع علامة R", rows[-1].issues)

    def test_synthetic_message_corpus(self):
        # These examples are fabricated; they are not a measured production-message corpus.
        for source, expected_size, expected_price in (
            ("205/70R15\nATLAS 3500", "205/70R15", 350000),
            ("٢٠٥/٧٠/١٥\nأطلس تايلاندي ٣٬٥٠٠ جنيه", "205/70R15", 350000),
            ("15/205/70\nATLAS 3,500.25 EGP", "205/70R15", 350025),
            ("\u200f205/70R15\u200e\n ATLAS ۳۵۰۰٫۵۰", "205/70R15", 350050),
            ("225/70R15C\nATLAS 4400", "225/70R15C", 440000),
            ("195R14C\nAtlas 4000", "195R14C", 400000),
            ("7.50R16\nATLAS 4500", "7.50R16", 450000),
            ("31X10.50R15LT\nATLAS 6000", "31X10.50R15LT", 600000),
            ("205/70B15\nATLAS 3600", "205/70B15", 360000),
            ("ATLAS 205/70R15 3500", "205/70R15", 350000),
            ("205/70R15\nAtlas 8PR DOT 2425 3500", "205/70R15", 350000),
            ("205/70R15\nAtlas 4 قطع 3500", "205/70R15", 350000),
            ("205/70R15\nAtlas qty: 4 3500", "205/70R15", 350000),
            ("205/70R15\nAtlas 3500 نقدي 3700 آجل", "205/70R15", None),
            ("205/70R15\nAtlas 3500–3700", "205/70R15", None),
            ("205/70R15\nAtlas 4 ب 4500", "205/70R15", None),
            ("205/70R15\nAtlas 3100 مع القديم", "205/70R15", None),
            ("205/70R15\nAtlas 3,50", "205/70R15", None),
            ("205/70R15\nAtlas -3500", "205/70R15", None),
            ("205/70R15\nAtlas 0", "205/70R15", None),
            ("205/70R15\nAtlas 3500.567", "205/70R15", None),
            ("70 أمبير\nفارتا 3100 مع القديم", None, None),
            ("بطارية ٧٠ أمبير\nكلورايد مصري ٢٥٠٠", None, 250000),
            ("70Ah\nVarta 2500", None, 250000),
            ("205/70R15\nATLAS 3500 دولار", "205/70R15", None),
        ):
            with self.subTest(source=source):
                rows = parse_offer_text(source)
                self.assertEqual([row.source for row in rows], source.split("\n"))
                self.assertEqual(rows[-1].status, "item")
                self.assertEqual(rows[-1].size, expected_size)
                self.assertEqual(rows[-1].price, expected_price)

    def test_paste_decimal_comma_requires_clear_local_price_not_thousands(self):
        prefix = '225/55R17 Yokohama عدد 1 '
        for suffix, price in (('63048,01 جنيه', 6304801), ('سعر 63048,01', 6304801),
                              ('63,048 جنيه', 6304800), ('٦٣٠٤٨,٠١ جنيه', 6304801)):
            with self.subTest(suffix=suffix):
                row = parse_offer_text(prefix + suffix)[0]
                self.assertEqual((row.price, row.qty, row.issues, row.source),
                                 (price, 1, (), prefix + suffix))
        for suffix in ('63048,01 USD', '63048,01', '63048٬01 جنيه', '63048,017 جنيه',
                       '63 048 جنيه', '63048,01 أو 63100 جنيه', '-63048,01 جنيه'):
            with self.subTest(suffix=suffix):
                row = parse_offer_text(prefix + suffix)[0]
                self.assertTrue(row.issues)
                self.assertIsNone(row.price)

    def test_paste_labelled_unit_price_and_total_must_agree_exactly(self):
        prefix = '225/55R17 Yokohama '
        for suffix, price, qty in (
                ('عدد 2 سعر الوحدة 63048 الإجمالي 126096', 6304800, 2),
                ('qty 2 unit price 3500.25 EGP total 7000.50 EGP', 350025, 2),
                ('عدد 2 سعر الوحدة 3500,25 الإجمالي 7000,50 جنيه', 350025, 2)):
            with self.subTest(suffix=suffix):
                row = parse_offer_text(prefix + suffix)[0]
                self.assertEqual((row.price, row.qty, row.issues, row.source), (price, qty, (), prefix + suffix))
        for suffix in ('عدد 2 سعر الوحدة 63048 الإجمالي 126097', 'عدد 2 الإجمالي 126096',
                       'سعر الوحدة 3500 الإجمالي 7000', 'عدد 2 سعر الوحدة 3500 الإجمالي 7000 USD',
                       'عدد 2 سعر الوحدة 3500 الإجمالي 7000 خصم 10 جنيه',
                       'عدد 2 سعر الوحدة 3500 الإجمالي 7000 مع القديم',
                       'عدد 0 سعر الوحدة 3500 الإجمالي 0', 'عدد 2 سعر الوحدة 3500 الإجمالي 7000 500'):
            with self.subTest(suffix=suffix):
                row = parse_offer_text(prefix + suffix)[0]
                self.assertTrue(row.issues)
                self.assertIsNone(row.price)

    def test_paste_known_flotation_mark_and_labelled_spaced_dot(self):
        for source, size, code in (
                ('31×10.50R15LT Hankook 13500 EGP عدد 3', '31X10.50R15LT', None),
                ('225/55R17 Yokohama DOT 14 25 سعر 13500 EGP عدد 3', '225/55R17', '1425'),
                ('225/55R17\nYokohama DOT 14 25 سعر 13500 EGP عدد 3', '225/55R17', '1425'),
                ('225/55R17\nYokohama DOT 14 25 unit price 13500 EGP qty 3', '225/55R17', '1425')):
            with self.subTest(source=source):
                row = parse_offer_text(source)[-1]
                self.assertEqual((row.size, row.dot, row.qty, row.price, row.issues),
                                 (size, code, 3, 1350000, ()))
                self.assertEqual(row.source, source.split("\n")[-1])
        for source in ('31*10.50R15LT Hankook 13500 EGP عدد 3',
                       '205×55R16 Hankook 13500 EGP عدد 3',
                       '225/55R17 Yokohama DOT 14 25 13500 EGP عدد 3',
                       '225/55R17 Yokohama DOT 14 qty 3 25 سعر 13500 EGP',
                       '225/55R17\nYokohama DOT 14 qty 3 25 سعر 13500 EGP',
                       'Yokohama DOT 14 225/55R17 25 سعر 13500 EGP عدد 3',
                       '225/55R17 Yokohama DOT 14/25 سعر 13500 EGP عدد 3',
                       '225/55R17 Yokohama DOT 14 25 DOT 1525 سعر 13500 EGP عدد 3',
                       '225/55R17 Yokohama DOT 94 25 سعر 13500 EGP عدد 3'):
            with self.subTest(source=source):
                self.assertTrue(parse_offer_text(source)[-1].issues)

    def test_fully_crossed_old_price_can_only_suggest_a_current_price(self):
        prefix = '195/60R15 Dunlop qty 7 '
        old = ''.join(c + '\u0336' for c in '8807')
        source = prefix + old + ' 8707 EGP'
        row = parse_offer_text(source)[0]
        self.assertEqual((row.price, row.qty, row.source), (870700, 7, source))
        self.assertTrue(row.issues)
        self.assertTrue(any('سعر مقترح' in issue for issue in row.issues))
        for text in (prefix + old + ' 8707 USD',
                     prefix + old[:-1] + ' 8707 EGP',
                     prefix + old + ' 8707 EGP ملغي',
                     'CANCELLED: ' + source,
                     prefix + old + ' 8707 8800 EGP',
                     prefix + old + ' -8707 EGP',
                     prefix + old + ' ' + old + ' 8707 EGP',
                     prefix + old + ' EGP',
                     '195/60R15 Dunlop qty ' + old + ' 8707 EGP'):
            with self.subTest(text=text):
                pending = parse_offer_text(text)[0]
                self.assertTrue(pending.issues)
                self.assertFalse(any('سعر مقترح' in issue for issue in pending.issues))

    def test_explicit_quantity_and_dot(self):
        row = parse_offer_text("205/70R15\nAtlas 4 قطع 8PR DOT 2425 3500")[-1]
        self.assertEqual((row.qty, row.dot, row.pr), (4, "2425", "8PR"))
        self.assertEqual(row.price, 350000)

    def test_ambiguous_or_negative_quantities_are_never_prefilled(self):
        for source in ("Atlas عدد 2 عدد 3 4 قطع 3500", "Atlas -4 قطع 3500",
                       "Atlas −4 قطع 3500", "Atlas عدد -4 3500", "Atlas 4.5 قطع 3500",
                       "Atlas 4 قطع عدد 5 3500", "Atlas 4-5 قطع 3500",
                       "Atlas 12-20 قطع 3500", "Atlas 4/5 قطع 3500",
                       "Atlas 4 أو 5 قطع 3500", "Atlas 4 قطع 5 قطع 3500"):
            with self.subTest(source=source):
                row = parse_offer_text("205/70R15\n" + source)[-1]
                self.assertIsNone(row.qty)
                self.assertEqual(row.size, "205/70R15")
                self.assertEqual(row.price, 350000)
                self.assertTrue(any("الكمية" in issue for issue in row.issues))
        row = parse_offer_text("205/70R15\nAtlas 0 قطع 3500")[-1]
        self.assertEqual(row.qty, 0)

    def test_malformed_numeric_specs_are_not_accepted_in_parts(self):
        for text, field in (("DOT 2425.5", "dot"), ("DOT -2425", "dot"),
                            ("-8PR", "pr"), ("8.5PR", "pr"), ("8-10PR", "pr")):
            with self.subTest(text=text):
                row = parse_offer_text("205/70R15\nAtlas " + text + " 3500")[-1]
                self.assertIsNone(getattr(row, field))
                self.assertTrue(row.issues)
                self.assertEqual(row.price, 350000)

    def test_metadata_numbers_are_not_prices(self):
        for source in ("Atlas سنة 2025", "Atlas ضمان 12", "Atlas موديل 4000",
                       "Atlas 01212345678", "Atlas 2025 سنة"):
            with self.subTest(source=source):
                row = parse_offer_text("205/70R15\n" + source)[-1]
                self.assertIsNone(row.price)
        row = parse_offer_text("205/70R15\nAtlas عدد 4 قطع 3500")[-1]
        self.assertEqual((row.qty, row.price, row.notes), (4, 350000, ""))
        row = parse_offer_text("205/70R15\nAtlas كوريا الجنوبية 3500")[-1]
        self.assertEqual(row.origin, "كوريا الجنوبية")

    def test_unparsed_heading_clears_context(self):
        rows = parse_offer_text("205/70R15\nAtlas 3500\n16/235/??\nAtlas 4400")
        self.assertEqual([row.status for row in rows], ["context", "item", "unparsed", "unparsed"])
        self.assertIsNone(rows[-1].size)

    def test_preserve_duplicate_rows_and_metadata(self):
        source = "205/70R15\nAtlas 3500\nAtlas 3500\n\nعرض اليوم"
        rows = parse_offer_text(source)
        self.assertEqual([r.source for r in rows], source.split("\n"))
        self.assertEqual([r.status for r in rows], ["context", "item", "item", "blank", "unparsed"])

    def test_exact_matching(self):
        row = parse_offer_text("205/70R15\nأطلس تايلندي 3500")[-1]
        candidates = [
            item(1, size="205/70R15", origin="تايلاند"),
            item(2, "Michelin", size="205/70R15", origin="تايلاند"),
            item(3, size="205/70R15C", origin="تايلاند"),
            item(4, size="205/70R15", origin="الصين"),
            item(5, size="205/70R15", origin="تايلاند", active=False),
            item(6, kind="battery", size="205/70R15", origin="تايلاند"),
            item(7, size="205/70R15"),
        ]
        self.assertEqual(match_candidates(row, candidates), (1,))
        self.assertEqual(match_candidates(row, [*candidates, item(8, brand="أطلس",
                                                                 size="205/70R15", origin="تايلاند")]), (1, 8))
        self.assertEqual(match_candidates(row, candidates[1:]), ())

    def test_unknown_brand_can_match_exact_saved_brand(self):
        row = parse_offer_text("235/65R16\nفيتور صيني 4400")[-1]
        self.assertEqual(match_candidates(row, [item(1, "فيتور", size="235/65R16", origin="الصين")]), (1,))

    def test_explicit_specs_not_ignored(self):
        row = parse_offer_text("205/70R15\nAtlas 8PR 3500")[-1]
        candidates = [item(1, size="205/70R15", pr="8PR"), item(2, size="205/70R15", pr="6PR")]
        self.assertEqual(match_candidates(row, candidates), (1,))
        row = parse_offer_text("205/70R15\nAtlas WSW 3500")[-1]
        self.assertEqual(match_candidates(row, candidates), ())
        row = parse_offer_text("70Ah\nVarta 3500")[-1]
        self.assertEqual(match_candidates(row, [item(1, "Varta", "battery", ah="70"),
                                                item(2, "Varta", "battery", ah="62")]), (1,))

    def test_quantity_prefix_wins_over_preceding_price_and_unit_labels_are_explicit(self):
        for source in ("Atlas 3500 عدد 4", "Atlas 3500 عدد: 4", "Atlas ٣٥٠٠ عدد ٤",
                       "Atlas 3,500.00 عدد=4", "Atlas عدد 4 سعر الوحدة 3500", "Atlas 4 قطع 3500 للقطعة"):
            with self.subTest(source=source):
                row = parse_offer_text("205/70R15\n" + source)[-1]
                self.assertEqual((row.price, row.qty, row.issues), (350000, 4, ()))
        for source in ("Atlas 3500 عدد 4 أو 5", "Atlas عدد –4 3500", "Atlas عدد 4.5 3500"):
            with self.subTest(source=source):
                row = parse_offer_text("205/70R15\n" + source)[-1]
                self.assertIsNone(row.qty)
                self.assertTrue(row.issues)

    def test_malformed_marking_and_unspecified_sections_clear_context(self):
        for heading in ("215 65 R16", "215 65", "215/65", "-40Ah", "–40Ah", "40.5Ah",
                        "40-41Ah", "40 أو 41Ah", "40 A", "مقاس جديد غير محدد", "بطاريات",
                        "205/70R15 DOT 9926", "205/70R15 DOT 2425", "205/70R15 DOT",
                        "205/70R15 8PR", "205/70R15 عدد 4", "205/70R15 عدد -4"):
            with self.subTest(heading=heading):
                rows = parse_offer_text("205/70R15\nAtlas 3500\n" + heading + "\nAtlas 3500")
                self.assertEqual(rows[-2].status, "unparsed")
                self.assertTrue(rows[-2].issues)
                self.assertEqual(rows[-1].status, "unparsed")
                self.assertIsNone(rows[-1].size)

    def test_brand_country_and_currency_are_not_manufacturing_origin(self):
        row = parse_offer_text("205/70R15\nAtlas جنيه مصري 3500")[-1]
        self.assertEqual((row.price, row.origin, row.issues), (350000, None, ()))
        candidates = [item(1, size="205/70R15", origin="فرنسا"),
                      item(2, size="205/70R15", origin="تايلاند")]
        row = parse_offer_text("205/70R15\nAtlas ماركة فرنسي 3500")[-1]
        self.assertIsNone(row.origin)
        self.assertTrue(row.issues)
        self.assertEqual(match_candidates(row, candidates), ())
        row = parse_offer_text("205/70R15\nAtlas تايلندي 3500")[-1]
        self.assertEqual(match_candidates(row, candidates), (2,))

    def test_global_currency_and_terms_preserve_original_text(self):
        for heading in ("عرض بالدولار", "الاسعار بالدولار الأمريكي", "التعامل بالريال السعودي",
                        "عملة القائمة GBP", "USD only", "بالدولار فقط"):
            with self.subTest(heading=heading):
                rows = parse_offer_text(heading + "\n205/70R15 Atlas 3500\n70Ah Varta 2500\n"
                                        "الأسعار بالجنيه المصري\n205/70R15 Atlas 3500")
                self.assertEqual(rows[0].status, "condition")
                self.assertEqual(rows[0].conditions, (heading,))
                self.assertTrue(all(r.price is None and r.issues for r in rows[1:3]))
                self.assertEqual(rows[3].status, "condition")
                self.assertEqual(rows[4].price, 350000)
        for heading in ("الأسعار شاملة الضريبة", "VAT excluded", "الدفع نقداً عند الاستلام",
                        "الأسعار للتقسيط", "خصم عند شراء 4 قطع", "الشحن مجاني فوق 5000",
                        "ضمان سنة", "لا يشمل الضمان سوء الاستخدام", "العرض صالح يوم واحد",
                        "العرض حتى نفاد المخزون", "valid today only"):
            with self.subTest(heading=heading):
                rows = parse_offer_text(heading + "\n205/70R15 Atlas 3500")
                self.assertEqual(rows[0].status, "condition")
                self.assertEqual(rows[0].conditions, (heading,))
                self.assertEqual(rows[1].price, 350000)
        for source in ("205/70R15 Atlas 3500 شامل الضريبة", "205/70R15 Atlas 3500 نقدي 3700 آجل"):
            with self.subTest(source=source):
                row = parse_offer_text(source)[0]
                self.assertEqual(row.conditions, (source,))
                self.assertTrue(row.issues)

    def test_separated_dash_bullet_is_only_accepted_for_complete_tire_markings(self):
        for dash in ("—", "–"):
            with self.subTest(dash=dash):
                row = parse_offer_text(dash + " 205/55R16 عدد 7 ميشلان 5806")[0]
                self.assertEqual((row.status, row.size, row.price, row.qty, row.issues),
                                 ("item", "205/55R16", 580600, 7, ()))
                for heading in (dash + "40Ah", dash + " 40Ah", dash + " 215 65 R16"):
                    rows = parse_offer_text(heading + "\nVarta 2500")
                    self.assertTrue(all(r.status == "unparsed" and r.issues for r in rows))

    def test_all_foreign_currency_prefixes_and_percentage_terms_are_unresolved(self):
        for heading in ("الأسعار بالدرهم", "الأسعار بالدينار الكويتي", "عرض بالليرة",
                        "الأسعار بالجنيه الاسترليني", "الأسعار بالروبل", "الدرهم الإماراتي",
                        "الجنيه الإسترليني", "الأسعار بالجنيه السوداني", "باليوان",
                        "عرض بالروبية", "الأسعار بالدراهم"):
            with self.subTest(heading=heading):
                rows = parse_offer_text(heading + "\n205/55R16 Atlas 3500")
                self.assertEqual((rows[0].status, rows[0].conditions), ("condition", (heading,)))
                self.assertIsNone(rows[1].price)
                self.assertTrue(rows[1].issues)
        for source in ("205/55R16 Atlas جنيه مصري 3500", "205/55R16 Atlas 3500 ج.م.",
                       "205/55R16 Atlas EGP 3500"):
            with self.subTest(source=source):
                row = parse_offer_text(source)[0]
                self.assertEqual((row.price, row.origin, row.issues), (350000, None, ()))
        for heading in ("شامل القيمة المضافة", "الأسعار 14٪ شامل", "الأسعار 14% غير شامل"):
            with self.subTest(heading=heading):
                rows = parse_offer_text(heading + "\n205/55R16 Atlas 3500")
                self.assertEqual((rows[0].status, rows[0].conditions), ("condition", (heading,)))
                self.assertEqual(rows[1].price, 350000)
                self.assertIsNone(rows[0].price)

    def test_unknown_currency_headings_and_non_price_currency_do_not_prefill_prices(self):
        product = '205/55R16 Atlas qty: 4 7200.20'
        for heading in ('الأسعار بالأورو', 'الأسعار بالعملة السعودية', 'العملة: US dollars',
                        'currency: British pounds', 'currency: XTS', 'الأسعار بالعملة المحلية'):
            with self.subTest(heading=heading):
                header, row = parse_offer_text(heading + '\n' + product)
                self.assertEqual((header.status, header.conditions), ('condition', (heading,)))
                self.assertIsNone(row.price)
                self.assertTrue(row.issues)
        for term in ('الشحن 200 جنيه', 'خصم 100 جنيه عند الدفع', 'الضريبة 100 جنيه',
                     'الدفع بالجنيه المصري عند الاستلام', 'شروط العرض: الشحن بالجنيه المصري',
                     'الأسعار شاملة الشحن 200 جنيه', 'السعر شامل المصاريف 100 جنيه'):
            with self.subTest(term=term):
                rows = parse_offer_text('الأسعار بالدولار الأمريكي\n' + term + '\n' + product)
                self.assertTrue(all(row.status == 'condition' for row in rows[:2]))
                self.assertIsNone(rows[-1].price)
                self.assertTrue(rows[-1].issues)
        rows = parse_offer_text('الأسعار بالدولار الأمريكي\n' + product + '\nالأسعار بالجنيه المصري\n' + product)
        self.assertEqual((rows[1].price, rows[-1].price), (None, 720020))
        rows = parse_offer_text('الأسعار بالجنيه المصري\nالشحن 20 USD\n' + product)
        self.assertEqual((rows[1].status, rows[-1].price), ('condition', 720020))

    def test_trailing_foreign_currency_declaration_qualifies_bare_prices(self):
        product = '205/55R16 Atlas qty: 4 7200.20'
        for footer in ('كل الأسعار بالدولار الأمريكي', 'جميع الأسعار بالريال السعودي', 'currency: US dollars'):
            with self.subTest(footer=footer):
                rows = parse_offer_text(product + '\n' + footer)
                self.assertIsNone(rows[0].price)
                self.assertTrue(rows[0].issues)
                self.assertEqual(rows[1].conditions, (footer,))
        rows = parse_offer_text(product + ' EGP\nكل الأسعار بالدولار الأمريكي')
        self.assertEqual(rows[0].price, 720020)

    def test_currency_terms_and_message_wide_scope(self):
        product = '205/55R16 Atlas 3500'
        for term in ('shipping', 'tax', 'insurance'):
            with self.subTest(term=term):
                rows = parse_offer_text(f'currency: EGP, {term} 200 USD\n{product}')
                self.assertEqual((rows[0].status, rows[1].price), ('condition', 350000))
                rows = parse_offer_text(f'currency: USD, {term} 200 EGP\n{product}')
                self.assertEqual((rows[0].status, rows[1].price), ('condition', None))
                rows = parse_offer_text(f'{term} 200 USD\n{product}')
                self.assertEqual(rows[0].status, 'condition')
        for header in ('العملة: USD، الشحن 200 جنيه', 'جميع الأسعار بالجنيه المصري واليورو',
                       'سعر الجملة بالدولار', 'الأسعار نقدي بالدولار', 'الأسعار شامل الضريبة بالدولار'):
            with self.subTest(header=header):
                rows = parse_offer_text(header + '\n' + product)
                self.assertEqual((rows[0].status, rows[1].price), ('condition', None))
        options = (
            (f'{product}\nكل الأسعار بالدولار الأمريكي\n{product}\nالأسعار بالجنيه المصري\n{product}',
             [None, None, 350000]),
            (f'all prices: EGP\n{product}\nall prices: USD\n{product}', [None, None]),
            (f'{product}\nالأسعار بالدولار الأمريكي\n{product}', [350000, None]),
        )
        for source, expected in options:
            with self.subTest(source=source):
                self.assertEqual([r.price for r in parse_offer_text(source) if r.status == 'item'], expected)

    def test_inclusive_percentage_is_not_a_separate_foreign_currency_charge(self):
        product = '205/55R16 Atlas 3500'
        foreign = ('الأسعار شاملة ضريبة 14% بالدولار', 'جميع الأسعار شاملة الضريبة 14% بالأورو',
                   'الأسعار شاملة الضريبة ١٤٫٥٪ بالدولار', 'الأسعار شاملة الضريبة 14 بالمئة بالدولار',
                   'الأسعار شاملة الضريبة 14 في المائة بالدولار', 'الأسعار شاملة الضريبة %14 بالدولار',
                   'all prices including tax 14 percent in USD', 'all prices inclusive of 14% VAT in EUR')
        local = ('الأسعار بالجنيه المصري شاملة الضريبة 14% بالدولار',
                 'الأسعار شاملة الشحن 200 USD', 'الأسعار شاملة الخصم 200 USD',
                 'الأسعار شاملة ضريبة 14% والشحن 200 USD', 'all prices including tax 14 percent and shipping 200 USD',
                 'الأسعار شاملة 14 بالمئة', 'all prices including 14 percent')
        for heading, expected in (*((h, None) for h in foreign), *((h, 350000) for h in local)):
            with self.subTest(heading=heading):
                header, row = parse_offer_text(heading + '\n' + product)
                self.assertEqual((header.status, header.conditions), ('condition', (heading,)))
                self.assertEqual(row.price, expected)
                if expected is None:
                    self.assertTrue(row.issues)

    def test_english_price_headers_do_not_consume_product_rows(self):
        product = '205/55R16 Atlas 3500'
        foreign = ('Prices including VAT 14% USD', 'Price incl. VAT 14% USD',
                   'Quotation including tax 14 percent in USD', 'Offer excl. VAT EUR',
                   'Prices are in USD', 'Offer USD', 'Quotation currency USD',
                   'Prices in EGP or USD', 'Prices in EGP and USD', 'Prices in EGP / USD')
        local = ('Price EGP including tax 14% USD', 'Prices including freight 200 USD',
                 'Offer EGP, shipping USD 200')
        for heading, expected in (*((h, None) for h in foreign), *((h, 350000) for h in local)):
            with self.subTest(heading=heading):
                header, row = parse_offer_text(heading + '\n' + product)
                self.assertEqual((header.status, header.conditions), ('condition', (heading,)))
                self.assertEqual(row.price, expected)
        for source in ('Price 205/55R16 Atlas 3500 EGP', 'Offer Atlas 205/55R16 3500 USD',
                       'Price 70Ah Varta 2000 EGP', 'Quotation 70Ah Varta 2000 USD',
                       '205/55R16\nPrice Atlas 3500 EGP', '205/55R16\nOffer Atlas USD',
                       '70Ah\nOffer Varta 2000 EGP', '205/55R16\nPrices Atlas 3500 incl. VAT USD'):
            with self.subTest(source=source):
                self.assertIn(parse_offer_text(source)[-1].status, ('item', 'unparsed'))

    def test_inherited_product_after_english_currency_prefix_is_not_a_condition(self):
        for prefix in ('Price EGP', 'Offer USD', 'Quotation EUR'):
            for brand in ('Atlas', 'UnlistedBrand'):
                with self.subTest(prefix=prefix, brand=brand):
                    rows = parse_offer_text(f'205/55R16\n{prefix} {brand} 3500\n225/55R17 Yokohama 4500 EGP')
                    self.assertIn(rows[1].status, ('item', 'unparsed'))
                    self.assertTrue(rows[1].issues)
                    self.assertEqual(rows[2].price, 450000)
        for term in ('Prices including VAT 14% USD', 'Price EGP including shipping 200 USD',
                     'Offer USD', 'Quotation currency USD'):
            with self.subTest(term=term):
                rows = parse_offer_text('205/55R16\n' + term)
                self.assertEqual((rows[1].status, rows[1].conditions), ('condition', (term,)))

    def test_additional_commercial_terms_and_plain_price_label(self):
        product = '205/55R16 Atlas qty: 4 7200.20'
        for term in ('السعر شامل المصاريف', 'الأسعار شاملة كامل المصروفات', 'التأمين على حساب المورد',
                     'مدة السداد 45 يوم', 'صلاحية الأسعار 48 ساعة', 'valid for 48 hours'):
            with self.subTest(term=term):
                rows = parse_offer_text(term + '\n' + product)
                self.assertEqual((rows[0].status, rows[0].conditions), ('condition', (term,)))
                self.assertEqual((rows[1].price, rows[1].issues), (720020, ()))
        for price in ('سعر 3500', 'السعر: 3500', 'سعر=3500', 'سعر الوحدة 3500'):
            with self.subTest(price=price):
                row = parse_offer_text('205/55R16 Atlas ' + price)[0]
                self.assertEqual((row.price, row.notes, row.issues), (350000, '', ()))
        for price in ('سعر 3500 أو 3700', 'سعر 3500 نقدي 3700 آجل', 'سعر 3500 السعر 3700'):
            with self.subTest(price=price):
                row = parse_offer_text('205/55R16 Atlas ' + price)[0]
                self.assertIsNone(row.price)
                self.assertTrue(row.issues)

    def test_partial_marks_never_become_a_price_and_a_different_item(self):
        for source in ("Michelin 205:55R16", "Varta 40:5Ah", "Michelin 205×55R16",
                       "Michelin 205·55R16", "Michelin 205 : 55R16", "Varta 40 : 5Ah"):
            with self.subTest(source=source):
                rows = parse_offer_text(source + "\nAtlas 6175")
                self.assertEqual([r.status for r in rows], ["unparsed", "unparsed"])
                self.assertTrue(all(r.issues and r.price is None for r in rows))
                self.assertFalse(match_candidates(rows[0], [item(1, "Michelin", size="55R16"),
                                                           item(2, "Varta", "battery", ah="5")]))
                self.assertFalse(match_candidates(rows[1], [item(3, size="55R16")]))
        rows = parse_offer_text("205/55R16\nMichelin 205 65R\nAtlas 6175")
        self.assertEqual([r.status for r in rows], ["context", "unparsed", "unparsed"])
        self.assertIsNone(rows[-1].size)
        for source, expected in (("Michelin 6175 205/55R16", "205/55R16"),
                                 ("Michelin 31X10.50R15LT 6175", "31X10.50R15LT")):
            with self.subTest(source=source):
                row = parse_offer_text(source)[0]
                self.assertEqual((row.price, row.size, row.issues), (617500, expected, ()))

    def test_limits(self):
        for source in ("x" * (MAX_TEXT + 1), "\n" * MAX_LINES, "x" * 2001):
            with self.assertRaises(ValueError):
                parse_offer_text(source)
