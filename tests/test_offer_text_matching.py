"""Matching pasted supplier offers to shop items that are filled the way real cards are, not as the parser expects."""
from types import SimpleNamespace
import unittest

from morv.core import countries
from morv.core.offer_text import ORIGIN_DIFFERS, ORIGIN_MISSING, match_candidates, near_matches, parse_offer_text
from tests.test_offer_text import EXAMPLE

BRANDS = ["دينامو", "أطلس", "ديستون", "لاسا", "ماكسيس", "فيتور", "ماكسيس", "لاسا", "ميشلان"]
SIZES = ["205/70R15"] * 5 + ["235/65R16"] * 4
ORIGINS = ["الصين", "تايلاند", "تايلاند", "تركيا", "تايلاند", "الصين", "تايلاند", "تركيا", "تايلاند"]


def item(id_, brand="Atlas", kind="tire", active=True, model="", **attrs):
    return SimpleNamespace(id=id_, brand=brand, kind=kind, active=active, model=model, attrs=attrs)


def row(text):
    return parse_offer_text("205/70R15\n" + text)[-1]


class CountryNamesTest(unittest.TestCase):
    def test_arabic_english_and_typing_variants_name_one_country(self):
        for variant in ("تايلاند", "تايلند", "Thailand", "THAILAND", "تايلندي", "التايلاندية", "Thai"):
            with self.subTest(variant):
                self.assertTrue(countries.same(variant, "تايلاند"))
        self.assertTrue(countries.same("كوريا", "كوريا الجنوبية"))
        self.assertTrue(countries.same("Turkey", "تركيه"))
        self.assertTrue(countries.same("المانيا", "ألمانيا"))

    def test_different_blank_and_unknown_countries_never_match(self):
        self.assertFalse(countries.same("فرنسا", "تايلاند"))
        self.assertFalse(countries.same("", "تايلاند"))
        self.assertFalse(countries.same("", ""))
        self.assertTrue(countries.same("بلد غير معروف", "بلد  غير معروف"))        # unknown text equals only itself
        self.assertFalse(countries.same("بلد غير معروف", "تايلاند"))


class NearMatchTest(unittest.TestCase):
    def test_spelling_of_the_card_country_does_not_hide_a_match(self):
        line = row("أطلس تايلندي 3500")
        cards = [item(1, size="205/70R15", origin="Thailand"), item(2, size="205/70 R15", origin="تايلند"),
                 item(3, size="205/70R15", origin="الصين")]
        self.assertEqual(match_candidates(line, cards), (1, 2))

    def test_a_card_without_a_country_is_a_review_suggestion_not_a_match(self):
        line = row("أطلس تايلندي 3500")
        card = item(1, size="205/70R15")
        self.assertEqual(match_candidates(line, [card]), ())
        self.assertEqual(near_matches(line, [card]), (near_matches(line, [card])[0],))
        self.assertEqual(near_matches(line, [card])[0].reason, ORIGIN_MISSING)

    def test_a_card_with_another_country_is_reported_as_a_conflict(self):
        line = row("أطلس تايلندي 3500")
        found = near_matches(line, [item(1, size="205/70R15", origin="الصين")])
        self.assertEqual((found[0].reason, found[0].card_origin), (ORIGIN_DIFFERS, "الصين"))
        self.assertIn("الصين", found[0].text("تايلاند"))

    def test_the_brand_country_is_not_the_manufacturing_country(self):
        line = row("ديستون تايلندي 3500")
        card = item(1, "ديستون", size="205/70R15", brand_country="تايلاند")       # brand country filled, origin blank
        self.assertEqual(match_candidates(line, [card]), ())
        self.assertEqual([n.reason for n in near_matches(line, [card])], [ORIGIN_MISSING])

    def test_other_brand_size_pr_model_kind_or_inactive_are_never_suggested(self):
        line = row("أطلس تايلندي 3500")
        cards = [item(1, "Michelin", size="205/70R15"), item(2, size="205/75R15"), item(3, size="205/70R15C"),
                 item(4, size="205/70R15", active=False), item(5, kind="battery", size="205/70R15")]
        self.assertEqual(near_matches(line, cards), ())
        pr_line = row("Atlas 8PR تايلندي 3500")
        self.assertEqual(near_matches(pr_line, [item(1, size="205/70R15", pr="6PR")]), ())
        self.assertEqual([n.item_id for n in near_matches(pr_line, [item(2, size="205/70R15", pr="8PR")])], [2])

    def test_a_line_without_a_stated_country_has_no_country_suggestions(self):
        line = row("أطلس 3500")
        self.assertEqual(near_matches(line, [item(1, size="205/70R15")]), ())
        self.assertEqual(match_candidates(line, [item(1, size="205/70R15")]), (1,))

    def test_size_order_spelling_and_digits_in_the_offer_find_the_same_card(self):
        cards = [item(1, "Maxxis", size="235/65R16", origin="Thailand")]
        for heading in ("16/235/65", "235/65R16", "235/65 R16", "٢٣٥/٦٥R١٦", "235/65r16"):
            for brand in ("ماكسيس", "Maxxis", "maxxis"):
                with self.subTest(heading=heading, brand=brand):
                    line = parse_offer_text(f"{heading}\n{brand} تايلندي 5450")[-1]
                    self.assertEqual(match_candidates(line, cards), (1,))

    def test_the_nine_pasted_lines_against_cards_filled_four_different_ways(self):
        lines = [r for r in parse_offer_text(EXAMPLE) if r.status == "item"]
        shapes = {
            "english": lambda o: {"تايلاند": "Thailand", "الصين": "China", "تركيا": "Turkey"}[o],
            "typed": lambda o: {"تايلاند": "تايلند", "الصين": "الصين", "تركيا": "تركيه"}[o],
        }
        for name, shape in shapes.items():
            cards = [item(i, b, size=s, origin=shape(o)) for i, (b, s, o) in enumerate(zip(BRANDS, SIZES, ORIGINS, strict=True), 1)]
            with self.subTest(name):
                self.assertEqual([match_candidates(r, cards) for r in lines], [(i,) for i in range(1, 10)])
        blank = [item(i, b, size=s) for i, (b, s) in enumerate(zip(BRANDS, SIZES, strict=True), 1)]
        self.assertTrue(all(not match_candidates(r, blank) for r in lines))
        self.assertEqual([[n.item_id for n in near_matches(r, blank)] for r in lines], [[i] for i in range(1, 10)])
