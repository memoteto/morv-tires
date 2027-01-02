"""Pasted offers never turn a stray number or unknown line into a priced item."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from morv.core import offer_text
from morv.core.offer_text import match_candidates, near_matches, parse_offer_text


def card(card_id, brand, kind="tire", code="", model="", **attrs):
    if kind == "tire":
        attrs.setdefault("size", "195R14C")
    return SimpleNamespace(id=card_id, kind=kind, code=code, barcode="", name=brand, brand=brand, model=model,
                           active=1, attrs=attrs)


def under_size(line, **kwargs):
    return parse_offer_text(f"195R14C\n{line}", **kwargs)[-1]


class PriceSafetyTest(unittest.TestCase):
    def test_a_bare_small_number_or_a_year_is_not_a_price(self):
        for line in ("ماكسيس 10", "لاسا 2026", "لاسا 6221234567890"):
            with self.subTest(line=line):
                self.assertIsNone(under_size(line).price)

    def test_a_barcode_length_number_is_read_as_a_barcode(self):
        row = under_size("لاسا 6221234567890 3500")
        self.assertEqual((row.barcode, row.price), ("6221234567890", 350000))

    def test_account_lines_and_unknown_headings_are_not_items(self):
        for line in ("نولون 500", "تحويل 5000", "ايصال 4471", "حساب رقم 1234567", "دبابة 14"):
            with self.subTest(line=line):
                self.assertNotEqual(under_size(line).status, "item")

    def test_an_unknown_heading_ends_the_previous_size(self):
        self.assertNotEqual(parse_offer_text("195R14C\nدبابة 14\nلاسا 3500")[-1].status, "item")

    def test_a_set_price_is_left_to_the_user(self):
        self.assertIsNone(under_size("لاسا الجوز 7000").price)


class CountryAndQualifierTest(unittest.TestCase):
    def test_short_and_definite_country_spellings(self):
        for word, country in (("مصر", "مصر"), ("USA", "الولايات المتحدة"), ("UAE", "الإمارات"),
                              ("كوريا", "كوريا الجنوبية"), ("التركى", "تركيا")):
            with self.subTest(word=word):
                self.assertEqual(under_size(f"لاسا {word} 3500").origin, country)

    def test_qualifiers_are_read_from_any_position(self):
        for line in ("شمال Example 3500", "Example شمال 3500", "Example 3500 شمال"):
            with self.subTest(line=line):
                row = under_size(line, brands={"tire": ["Example شمال"]})
                self.assertEqual((row.brand, row.variants, row.price), ("example", ("شمال",), 350000))

    def test_grade_words_alone_are_only_suggested(self):
        cards = [card(1, "كسر زيرو", "battery", ah="70")]
        row = parse_offer_text("كسر زيرو 70 امبير 3500", brands={"battery": ["كسر زيرو"]})[0]
        self.assertEqual(match_candidates(row, cards), ())
        self.assertEqual([n.item_id for n in near_matches(row, cards)], [1])


class IdentityTest(unittest.TestCase):
    identities = {"TR-1": ("code", "tire"), "TR-0000001": ("code", "tire")}

    def test_a_bare_card_code_and_a_price_identify_the_card(self):
        row = parse_offer_text("TR-0000001 3500", identities=self.identities)[0]
        self.assertEqual((row.code, row.price, row.kind), ("TR-0000001", 350000, "tire"))
        self.assertEqual(match_candidates(row, [card(1, "لاسا", code="TR-0000001")]), (1,))

    def test_an_unknown_identifier_alone_says_why_it_is_not_matched(self):
        row = parse_offer_text("6221234567890 3500")[0]
        self.assertEqual((row.status, row.barcode, row.price), ("unparsed", "6221234567890", None))

    def test_a_code_contradicting_size_or_model_is_blocked_with_the_reason(self):
        cards = [card(1, "لاسا", code="TR-0000001", model="M1")]
        for text, fact in (("235/65R16\nTR-0000001 3500", "235/65R16"),
                           ("195R14C\nلاسا M2 كود TR-0000001 3500", "m2")):
            with self.subTest(text=text):
                row = parse_offer_text(text, identities=self.identities)[-1]
                self.assertEqual(match_candidates(row, cards), ())
                near = near_matches(row, cards)[0]
                self.assertEqual(near.reason, offer_text.IDENTITY_CONFLICT)
                self.assertIn(fact.lower(), near.text(row.origin).lower())


class ReviewFindingsTest(unittest.TestCase):
    identities = {"TR-0000001": ("code", "tire"), "BT-1": ("code", "battery")}

    def test_an_unreadable_heading_ends_the_previous_size(self):
        for heading in ("750x16", "7.50x16", "R13", "ملاكي"):
            with self.subTest(heading=heading):
                self.assertNotEqual(parse_offer_text(f"195R14C\n{heading}\nلاسا 3500")[-1].status, "item")

    def test_account_words_with_a_country_are_not_items(self):
        for line in ("عربون مصري 5000", "مندوب مصر 5000", "المطلوب مصري 25000"):
            with self.subTest(line=line):
                self.assertNotEqual(under_size(line).status, "item")

    def test_a_wrapped_or_labelled_card_code_is_read_without_false_extra_words(self):
        cards = [card(1, "لاسا", code="TR-0000001")]
        for line in ("(TR-0000001) 3500", "TR-0000001. 3500", "TR-0000001 - 3500", "الكود: TR-0000001 3500",
                     "TR-0000001، 3500"):
            with self.subTest(line=line):
                row = under_size(line, identities=self.identities)
                self.assertEqual((row.code, row.price), ("TR-0000001", 350000))
                self.assertEqual(match_candidates(row, cards), (1,))

    def test_a_card_code_never_changes_the_kind_of_the_lines_below(self):
        rows = parse_offer_text("195R14C\nBT-1 1800\nلاسا 3500", identities=self.identities)
        self.assertEqual((rows[-1].kind, rows[-1].size), ("tire", "195R14C"))

    def test_a_grade_word_before_the_brand_blocks_automatic_choice(self):
        for word in ("سوبر", "مستعمل", "كسر الزيرو"):
            with self.subTest(word=word):
                self.assertEqual(match_candidates(under_size(f"{word} لاسا 3500"), [card(1, "لاسا")]), ())

    def test_phone_numbers_years_and_dotted_countries(self):
        self.assertIsNone(under_size("لاسا +201012345678").barcode)
        self.assertIsNone(under_size("لاسا 2014").price)
        self.assertEqual(under_size("لاسا U.S.A 3500").origin, "الولايات المتحدة")
        self.assertEqual(under_size("لاسا انتاج مصري 3000").price, 300000)

    def test_an_unreadable_row_keeps_its_size_for_the_picker_checks(self):
        row = parse_offer_text("195R14C 4 قطع DOT 2324")[0]
        self.assertEqual((row.kind, row.size), ("tire", "195R14C"))


class ExplicitPriceTest(unittest.TestCase):
    def test_a_labelled_or_currency_price_is_taken_even_if_small_or_year_like(self):
        for line, price in (("لاسا 50 جنيه", 5000), ("لاسا السعر 2025", 202500), ("لاسا 100", 10000)):
            with self.subTest(line=line):
                self.assertEqual(under_size(line).price, price)

    def test_a_mobile_number_is_never_a_price(self):
        self.assertIsNone(under_size("لاسا 01012345678").price)


class MessyMessageTest(unittest.TestCase):
    def test_decorated_and_chat_stamped_headings_set_the_size(self):
        for heading in ("🔥 مقاس 205/70R15 🔥", "*مقاس 205/70R15*", "[02/01/2027, 10:15 ص] المورد: مقاس 205/70R15",
                        "المقاس: 205/70R15"):
            with self.subTest(heading=heading):
                row = parse_offer_text(f"02/01/2027\n{heading}\nلاسا 3500")[-1]
                self.assertEqual((row.status, row.size, row.price), ("item", "205/70R15", 350000))

    def test_date_and_section_lines_need_no_review_and_a_section_ends_the_size(self):
        rows = parse_offer_text("02/01/2027\n195R14C\n🔋 البطاريات 🔋\nلاسا 3500")
        self.assertEqual([r.status for r in rows], ["title", "context", "title", "unparsed"])

    def test_a_spaced_size_and_a_short_amp_unit_are_read(self):
        row = parse_offer_text("235 65 16 لاسا 5700")[0]
        self.assertEqual((row.size, row.price), ("235/65R16", 570000))
        self.assertTrue(row.issues)
        self.assertEqual(parse_offer_text("أطلس 70A Korean 3200")[0].ah, 70)

    def test_a_labelled_price_on_the_next_line_joins_the_product_for_review(self):
        rows = parse_offer_text("195R14C\nلاسا\nالسعر 4600")
        self.assertEqual([(r.status, r.price) for r in rows[1:]], [("item", 460000), ("title", None)])
        self.assertTrue(rows[1].issues)
        self.assertIsNone(parse_offer_text("195R14C\nلاسا\n4600")[1].price)

    def test_a_load_index_is_checked_against_the_card(self):
        cards = [card(1, "لاسا 91H", li="91", si="H")]
        cards[0].brand = "لاسا"
        self.assertEqual(match_candidates(under_size("لاسا 91H 3500"), cards), (1,))
        self.assertEqual(match_candidates(under_size("لاسا 99T 3500"), cards), ())
        self.assertTrue(under_size("لاسا 91H 3500").issues)


class OwnerScreenTest(unittest.TestCase):
    def test_a_code_line_with_a_labelled_price_is_read(self):
        row = parse_offer_text("كود TR-08 السعر 5700 جنيه", identities={"TR-08": ("code", "tire")})[0]
        self.assertEqual((row.status, row.code, row.price), ("item", "TR-08", 570000))

    def test_a_refused_number_or_dot_still_offers_the_card_for_review(self):
        cards = [card(1, "دينامو")]
        for line, price in (("دينامو 2026", None), ("دينامو 10", None), ("دينامو -3500", None),
                            ("دينامو 3500-4", None), ("دينامو DOT 9926 2700", 270000)):
            with self.subTest(line=line):
                row = under_size(line)
                self.assertEqual((row.price, match_candidates(row, cards)), (price, (1,)))
                self.assertTrue(row.issues)


class StruckLineTest(unittest.TestCase):
    def test_a_struck_or_crossed_line_is_never_clean(self):
        for source in ("205/55R16 ميشلان ~4500~", "~205/55R16 ميشلان 4500~", "❌ 205/55R16 ميشلان 4500",
                       "205/55R16 ميشلان 4500 ❌"):
            with self.subTest(source=source):
                row = parse_offer_text(source)[0]
                self.assertTrue(row.price is None or row.issues)
        for source in ("205/55R16 ميشلان 4500 ✗", "205/55R16 ميشلان 4500 ✕", "205/55R16 ميشلان 4500 ╳",
                       "205/55R16 ميشلان 4500 🗙", "205/55R16 ميشلان 4500 🗴"):
            with self.subTest(source=source):
                row = parse_offer_text(source)[0]
                self.assertTrue(row.price is None or row.issues)
        for heading in ("❌ 205/55R16", "205/55R16 ❌", "~205/55R16~"):
            with self.subTest(heading=heading):
                for row in parse_offer_text(heading + "\nميشلان 4500"):
                    if row.status == "item":
                        self.assertTrue(row.issues)
        self.assertEqual(parse_offer_text("205/55R16 ميشلان ~4000~ 3500")[0].status != "item" or
                         bool(parse_offer_text("205/55R16 ميشلان ~4000~ 3500")[0].issues), True)

    def test_a_lone_tilde_changes_nothing(self):
        for source in ("~205/55R16\nميشلان 4500", "205/55R16 ~\nميشلان 4500", "205/55R16\nميشلان 4500~",
                       "205/55R16\nميشلان ~4500", "205/55R16\n~ ميشلان 4500"):
            with self.subTest(source=source):
                row = parse_offer_text(source)[-1]
                self.assertEqual((row.size, row.price), ("205/55R16", 450000))
                # A tilde on the priced line itself may mean "about": it is reviewed; elsewhere it is noise
                self.assertEqual(bool(row.issues), "~" in source.split("\n")[-1])


class DiagnoseToolTest(unittest.TestCase):
    def test_the_old_program_database_is_refused(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "diagnose", Path(__file__).resolve().parents[1] / "tools" / "diagnose_offer_matching.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        with tempfile.TemporaryDirectory() as folder:
            offer = Path(folder) / "offer.txt"
            offer.write_text("195R14C", encoding="utf-8")
            database = Path(folder) / "tire_shop_live.db"
            self.assertEqual(tool.main(["tool", str(database), str(offer)]), 2)
            self.assertFalse(database.exists())


if __name__ == "__main__":
    unittest.main()
