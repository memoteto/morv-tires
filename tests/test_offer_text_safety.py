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
