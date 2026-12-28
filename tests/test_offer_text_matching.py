"""Matching pasted supplier offers to shop items that are filled the way real cards are, not as the parser expects."""
from types import SimpleNamespace
import unittest

from morv.core import countries
from morv.core import brand_catalog
from morv.core import offer_text
from morv.core.offer_text import (ORIGIN_DIFFERS, ORIGIN_MISSING, match_candidates,
                                   near_matches, parse_offer_text)
from morv.core.text import norm_ar
from tests.test_offer_text import EXAMPLE

BRANDS = ["دينامو", "أطلس", "ديستون", "لاسا", "ماكسيس", "فيتور", "ماكسيس", "لاسا", "ميشلان"]
SIZES = ["205/70R15"] * 5 + ["235/65R16"] * 4
ORIGINS = ["الصين", "تايلاند", "تايلاند", "تركيا", "تايلاند", "الصين", "تايلاند", "تركيا", "تايلاند"]


def item(id_, brand="Atlas", kind="tire", active=True, model="", code="", barcode="", **attrs):
    return SimpleNamespace(id=id_, brand=brand, kind=kind, active=active, model=model, code=code, barcode=barcode,
                           attrs=attrs)


def row(text):
    return parse_offer_text("205/70R15\n" + text)[-1]


class CountryNamesTest(unittest.TestCase):
    def test_arabic_english_and_typing_variants_name_one_country(self):
        for variant in ("تايلاند", "تايلند", "Thailand", "THAILAND", "تايلندي", "التايلاندية", "Thai"):
            with self.subTest(variant):
                self.assertTrue(countries.same(variant, "تايلاند"))
        self.assertTrue(countries.same("كوريا الجنوبية", "South Korea"))
        self.assertTrue(countries.same("كوري", "Korea"))
        self.assertFalse(countries.same("كوريا", "كوريا الجنوبية"))             # a bare "Korea" is not South Korea
        self.assertFalse(countries.same("Korean", "south korea"))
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


class ParserUsesTheCountryTableTest(unittest.TestCase):
    def test_every_spelling_the_table_knows_is_read_as_the_country_not_as_a_model(self):
        cases = {"Thailand": "تايلاند", "thai": "تايلاند", "تايلند": "تايلاند", "تايلندا": "تايلاند", "Turkey": "تركيا",
                 "تركيه": "تركيا", "تركي": "تركيا", "China": "الصين", "south korea": "كوريا الجنوبية"}
        for written, country in cases.items():
            with self.subTest(written):
                line = parse_offer_text(f"205/70R15\nAtlas {written} 3500")[-1]
                self.assertEqual((line.status, line.origin, line.model, line.notes, line.issues),
                                 ("item", country, None, "", ()))
                self.assertFalse(line.unresolved_specs)

    def test_a_bare_korea_is_not_guessed_and_is_left_for_review(self):
        line = parse_offer_text("205/70R15\nAtlas كوري 3500")[-1]
        self.assertIsNone(line.origin)
        self.assertIn("راجع الوصف الإضافي", line.issues)

    def test_a_card_with_a_bare_korea_is_not_taken_for_south_korea(self):
        line = row("Atlas South Korea 3500")
        card = item(1, size="205/70R15", origin="كوريا")
        self.assertEqual(match_candidates(line, [card]), ())
        self.assertEqual([n.reason for n in near_matches(line, [card])], [ORIGIN_DIFFERS])
        self.assertEqual(match_candidates(line, [item(2, size="205/70R15", origin="كوريا الجنوبية")]), (2,))

    def test_no_country_spelling_is_also_a_listed_brand(self):
        from morv.core import countries
        brands = {norm_ar(b) for kind in ("tire", "battery") for b in brand_catalog.names(kind)}
        self.assertEqual(brands & set(countries.detectable()), set())


class BatteryCapacityTest(unittest.TestCase):
    def test_equal_capacities_match_however_the_card_wrote_them(self):
        line = parse_offer_text("70 امبير\nBosch 3500")[-1]
        self.assertEqual((line.kind, line.ah), ("battery", 70))
        for stored in ("70", "70.0", "070", "٧٠", "70,0", " 70 "):
            with self.subTest(stored):
                self.assertEqual(match_candidates(line, [item(1, "Bosch", kind="battery", ah=stored)]), (1,))
        for stored in ("7", "70.5", "700", "", "abc"):
            with self.subTest(stored):
                self.assertEqual(match_candidates(line, [item(1, "Bosch", kind="battery", ah=stored)]), ())


class CodeAndBarcodeTest(unittest.TestCase):
    def test_code_and_barcode_are_read_and_do_not_become_price_or_description(self):
        line = row("Atlas كود AT-205 3500")
        self.assertEqual((line.code, line.barcode, line.price, line.issues), ("AT-205", None, 350000, ()))
        line = row("Atlas باركود 6221234567890 تايلندي 3500")
        self.assertEqual((line.barcode, line.origin, line.price, line.issues), ("6221234567890", "تايلاند", 350000, ()))

    def test_the_item_owning_the_code_is_the_match_whatever_its_brand_spelling(self):
        line = row("كود AT-205 3500")
        self.assertEqual((line.status, line.brand), ("item", None))
        cards = [item(1, "Atlas", size="205/70R15", code="at-205"), item(2, "Atlas", size="205/70R15", code="AT-206")]
        self.assertEqual(match_candidates(line, cards), (1,))
        barcode = row("باركود 6221234567890 3500")
        self.assertEqual(match_candidates(barcode, [item(3, "Maxxis", size="205/70R15", barcode="6221234567890")]), (3,))

    def test_a_code_that_contradicts_the_line_is_a_conflict_not_a_match_and_not_a_fallback(self):
        line = row("Atlas كود AT-205 3500")
        wrong_size = item(1, "Atlas", size="195/65R15", code="AT-205")
        other = item(2, "Atlas", size="205/70R15", code="X-1")
        self.assertEqual(match_candidates(line, [wrong_size, other]), ())
        self.assertEqual([(n.item_id, n.reason) for n in near_matches(line, [wrong_size, other])],
                         [(1, offer_text.IDENTITY_CONFLICT)])
        other_brand = item(3, "Michelin", size="205/70R15", code="AT-205")
        self.assertEqual(match_candidates(line, [other_brand]), ())

    def test_a_code_nobody_owns_never_falls_back_to_the_brand_it_is_only_reviewed(self):
        line = row("Atlas كود ZZ-9 3500")
        card = item(1, size="205/70R15", code="AT-205")
        self.assertEqual(match_candidates(line, [card]), ())
        self.assertEqual([n.reason for n in near_matches(line, [card])], [offer_text.CODE_UNKNOWN])
        self.assertEqual(match_candidates(row("Atlas 3500"), [card]), (1,))              # no code, no change

    def test_identity_does_not_excuse_a_country_conflict(self):
        line = row("Atlas كود AT-205 تايلندي 3500")
        card = item(1, size="205/70R15", code="AT-205", origin="الصين")
        self.assertEqual(match_candidates(line, [card]), ())
        self.assertEqual([n.reason for n in near_matches(line, [card])], [ORIGIN_DIFFERS])


class UnlistedBrandTest(unittest.TestCase):
    def test_an_unlisted_brand_written_differently_is_only_suggested(self):
        self.assertIsNone(brand_catalog.find("tire", "Vitour"))
        line = row("Vitour صيني 3500")
        card = item(1, "فيتور", size="205/70R15", origin="الصين")
        self.assertEqual(match_candidates(line, [card]), ())
        self.assertEqual([n.reason for n in near_matches(line, [card])], [offer_text.BRAND_UNLISTED])
        self.assertEqual(match_candidates(line, [item(2, "vitour", size="205/70R15", origin="الصين")]), (2,))

    def test_a_listed_brand_is_never_suggested_for_another_brand_and_other_facts_must_agree(self):
        listed = row("Atlas صيني 3500")
        self.assertEqual(near_matches(listed, [item(1, "فيتور", size="205/70R15", origin="الصين")]), ())
        line = row("Vitour صيني 3500")
        self.assertEqual(near_matches(line, [item(1, "فيتور", size="205/65R15", origin="الصين")]), ())
        self.assertEqual(near_matches(line, [item(2, "فيتور", size="205/70R15", origin="تركيا")]), ())
        self.assertEqual(near_matches(line, [item(3, "Michelin", size="205/70R15", origin="الصين")]), ())


def lines(text):
    return parse_offer_text(text)


class OfferFieldsTest(unittest.TestCase):
    def test_capacity_is_one_number_however_it_is_written_and_a_fraction_is_not_a_capacity(self):
        for written in ("70", "70.0", "70,0", "070", "٧٠.٠"):
            with self.subTest(written):
                first, second = lines(f"{written} امبير\nBosch 3500")
                self.assertEqual((first.status, first.ah, second.status, second.ah, second.issues),
                                 ("context", 70, "item", 70, ()))
        self.assertEqual(lines("70.5 امبير\nBosch 3500")[0].status, "unparsed")
        self.assertEqual(lines("0 امبير\nBosch 3500")[0].status, "unparsed")

    def test_a_dashed_size_is_read_like_a_slashed_one_with_the_order_flagged_and_letters_kept(self):
        first, second = lines("235-65-16\nAtlas 3500")
        self.assertEqual((first.size, second.status, second.issues), ("235/65R16", "item",
                                                                       ("ترتيب المقاس مفترض، راجع علامة R",)))
        sizes = {text: lines(f"{text}\nAtlas 3500")[0].size for text in
                 ("235/65R16", "235/65 R16 LT", "235/65R16LT", "235/65R16C", "235/65 R16 C", "235/65B16", "235/65ZR16")}
        self.assertEqual(sizes, {"235/65R16": "235/65R16", "235/65 R16 LT": "235/65R16LT", "235/65R16LT": "235/65R16LT",
                                 "235/65R16C": "235/65R16C", "235/65 R16 C": "235/65R16C", "235/65B16": "235/65B16",
                                 "235/65ZR16": "235/65ZR16"})
        self.assertEqual(len(set(sizes.values())), 5)                                     # R, LT, C, B, ZR stay apart
        self.assertEqual(lines("235/65R16 Centurion 3500")[0].brand, "centurion")        # a word is not a suffix

    def test_a_dash_between_price_and_quantity_is_never_a_sign_and_a_negative_price_is_never_positive(self):
        for text in ("Atlas 3500 - 4", "Atlas 3500-4", "Atlas 4 - 3500", "Atlas -3500", "Atlas 3500 - 4 - 7"):
            with self.subTest(text):
                parsed = lines(f"235/65R16\n{text}")[1]
                self.assertIsNone(parsed.price)
                self.assertTrue(parsed.issues)
        self.assertEqual(lines("235/65R16\nAtlas 3500 4 قطع")[1].price, 350000)

    def test_titles_and_commercial_terms_are_not_products(self):
        parsed = lines("عرض سعر شركة النور\nQuotation Nile Trading Co\n235/65R16\nAtlas تايلندي 3500\nالشحن مجاني\n"
                       "خصم 5%\nالأسعار لا تشمل الضريبة\nمدة التوريد 3 أيام\nالتوريد خلال 3 أيام\nصلاحية العرض 7 أيام")
        self.assertEqual([p.status for p in parsed], ["title", "title", "context", "item", "condition", "condition",
                                                      "condition", "condition", "condition", "condition"])
        self.assertEqual(parsed[0].issues + parsed[1].issues, ())
        self.assertEqual(lines("Atlas تايلندي\n235/65R16\nAtlas 3500")[0].status, "unparsed")   # a product, not a title
