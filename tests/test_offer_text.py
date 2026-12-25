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
        lines = [row for row in rows if row.status == "item"]
        self.assertEqual(len(lines), 9)
        self.assertEqual([row.price for row in lines],
                         [270000, 350000, 350000, 460000, 450000, 440000, 545000, 570000, 740000])
        self.assertEqual([row.size for row in lines], ["205/70R15"] * 5 + ["235/65R16"] * 4)
        self.assertEqual([row.notes for row in lines if row.notes], ["خط", "خط", "خط"])
        self.assertTrue(all(row.qty is None and row.dot is None for row in lines))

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

    def test_limits(self):
        for source in ("x" * (MAX_TEXT + 1), "\n" * MAX_LINES, "x" * 2001):
            with self.assertRaises(ValueError):
                parse_offer_text(source)
