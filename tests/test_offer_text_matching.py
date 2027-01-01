"""Matching pasted supplier offers to shop items that are filled the way real cards are, not as the parser expects."""
from types import SimpleNamespace
import itertools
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
        self.assertTrue(countries.same("كوريا", "كوريا الجنوبية"))
        self.assertTrue(countries.same("Korean", "south korea"))
        self.assertTrue(countries.same("كوريا الشمالية", "North Korea"))
        self.assertFalse(countries.same("North Korea", "Korea"))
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

    def test_bare_korea_means_south_korea_in_supplier_offers(self):
        for written in ("كوريا", "كوري", "كورية", "Korea", "Korean", "South Korea", "كوريا الجنوبية"):
            with self.subTest(written):
                line = row(f"Atlas {written} 3500")
                self.assertEqual((line.origin, line.notes, line.issues), ("كوريا الجنوبية", "", ()))

    def test_explicit_north_korea_does_not_match_south_korea(self):
        for written in ("كوريا الشمالية", "كوري شمالي", "North Korea", "North Korean"):
            with self.subTest(written):
                line = row(f"Atlas {written} 3500")
                self.assertEqual((line.origin, line.notes, line.issues), ("كوريا الشمالية", "", ()))
                self.assertEqual(match_candidates(line, [item(1, size="205/70R15", origin="كوريا")]), ())
                self.assertEqual(match_candidates(line, [item(2, size="205/70R15", origin="كوريا الشمالية")]), (2,))

    def test_a_card_with_bare_korea_matches_south_korea(self):
        line = row("Atlas South Korea 3500")
        card = item(1, size="205/70R15", origin="كوريا")
        self.assertEqual(match_candidates(line, [card]), (1,))
        self.assertEqual(near_matches(line, [card]), ())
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


FIVE_OFFERS = (
    """15/205/70
دينامو صيني خط ٢٧٠٠
أطلس تايلندي خط ٣٥٠٠
ديستون تايلندي ٣٥٠٠
لاسا تركي ٤٦٠٠
ماكسيس تايلندي ٤٥٠٠
16/235/65
فيتور صيني خط ٤٤٠٠
ماكسيس تايلندي ٥٤٥٠
لاسا تركي ٥٧٠٠
ميشلان تايلندي ٧٤٠٠""",
    """MAXXIS 235/65 R16 Thailand 5450
LASSA 235-65-16 Turkey 5700
MICHELIN 235/65R16 تايلندا 7400
ATLAS 205/70R15 تايلند 3500
دينامو 205/70/15 China 2700""",
    """فارتا 70 أمبير ألماني 3500 جنيه
بوش 60Ah كوري 2900 جنيه
ACDelco 80 AH سعودي 4200
كلورايد 55 امبير مصري 2600
فارتا 70.0 أمبير Germany 3500""",
    """عرض أسعار الإطارات
الأسعار شاملة الضريبة
ماكسيس 205/70R15 تايلندي - 10 قطع - 4500 جنيه
لاسا 235/65R16 تركي - 4 قطع - 5700 جنيه
ميشلان 235/65R16 تايلندي - 6 قطع - 7400 جنيه
خصم 3%
الشحن 250 جنيه
الدفع نقدًا
التوريد خلال 3 أيام""",
    """ماكسيس 235/65R16 5450
لاسا تركي 5700
أطلس 205/70R15 تايلندي
بطارية 70 أمبير 3400
ماركة غير معروفة 205/70R15 صيني 2500
ميشلان 235/65R16 تايلندي 7400 عدد 4""",
)


def expected_for(source):
    """What each of the five offers' lines must come to, whatever surrounds it in a pasted message."""
    qty_line = "ماكسيس 205/70R15 تايلندي - 10 قطع - 4500 جنيه"
    if source == qty_line:
        return {"status": "item", "price": 450000, "qty": 10, "size": "205/70R15", "origin": "تايلاند"}
    if source == "لاسا تركي 5700":
        return {"status": "unparsed", "size": None}                      # no size heading of its own: review
    if source == "عرض أسعار الإطارات":
        return {"status": "title"}
    if source == "أطلس 205/70R15 تايلندي":
        return {"status": "item", "price": None}                         # no price: never invented
    return None


class FiveOffersTest(unittest.TestCase):
    def check(self, text):
        for parsed in parse_offer_text(text):
            wanted = expected_for(parsed.source)
            for field, value in (wanted or {}).items():
                with self.subTest(line=parsed.source, field=field):
                    self.assertEqual(getattr(parsed, field), value, parsed.issues)

    def test_each_offer_alone(self):
        for source in FIVE_OFFERS:
            self.check(source)

    def test_every_order_and_spacing_of_the_five_offers_together(self):
        for order in itertools.permutations(FIVE_OFFERS):
            for sep in ("\n", "\n\n"):
                self.check(sep.join(order))

    def test_a_quantity_dash_price_line_still_rejects_real_negatives(self):
        for text in ("205/70R15\nماكسيس تايلندي - 10 قطع - -4500 جنيه", "205/70R15\nماكسيس تايلندي -4500 جنيه",
                     "205/70R15\nماكسيس تايلندي - -10 قطع - 4500 جنيه", "205/70R15\nماكسيس 4500 - 10"):
            with self.subTest(text):
                parsed = parse_offer_text(text)[-1]
                self.assertTrue(parsed.price is None or parsed.qty is None or parsed.issues)
                self.assertFalse(parsed.price and parsed.price < 0)
                self.assertTrue(parsed.qty is None or parsed.qty > 0)
        self.assertEqual(parse_offer_text("205/70R15\nماكسيس 4500 - 10 قطع")[-1].qty, 10)

    def test_an_item_line_with_its_own_size_is_no_heading_for_the_lines_below(self):
        after_heading = parse_offer_text("235/65R16\nماكسيس 235/65R16 5450\nلاسا تركي 5700")
        self.assertEqual([p.status for p in after_heading], ["context", "item", "unparsed"])
        self.assertEqual(parse_offer_text("235/65R16\nماكسيس 5450\nلاسا تركي 5700")[-1].size, "235/65R16")


class IdentityPairTest(unittest.TestCase):
    def cards(self):
        return [item(1, "Atlas", size="205/70R15", code="AT-1", barcode="6221111111111"),
                item(2, "Atlas", size="205/70R15", code="AT-2", barcode="6222222222222")]

    def test_both_identifiers_must_point_at_the_same_card(self):
        both = row("Atlas كود AT-1 باركود 6221111111111 3500")
        self.assertEqual(match_candidates(both, self.cards()), (1,))
        wrong_barcode = row("Atlas كود AT-1 باركود 6229999999999 3500")
        self.assertEqual(match_candidates(wrong_barcode, self.cards()), ())
        self.assertEqual([(n.item_id, n.reason) for n in near_matches(wrong_barcode, self.cards())],
                         [(1, offer_text.IDENTITY_CONFLICT)])

    def test_a_barcode_that_belongs_to_another_card_blocks_both(self):
        crossed = row("Atlas كود AT-1 باركود 6222222222222 3500")
        self.assertEqual(match_candidates(crossed, self.cards()), ())
        self.assertEqual({n.item_id for n in near_matches(crossed, self.cards())}, {1, 2})
        self.assertTrue(all(n.reason == offer_text.IDENTITY_CONFLICT for n in near_matches(crossed, self.cards())))


class SignVersusSeparatorTest(unittest.TestCase):
    NEGATIVE = ("Atlas سعر - 4500 جنيه", "Atlas سعر -4500 جنيه", "Atlas السعر : - 4500 جنيه", "Atlas price - 4500 EGP",
                "Atlas سعر − ٤٥٠٠ جنيه", "Atlas سعر – 4500", "Atlas عدد - 10 قطع 4500 جنيه", "Atlas عدد -10 قطع 4500 جنيه",
                "Atlas الكمية - 10 قطع 4500 جنيه", "Atlas qty - 10 pcs 4500 EGP", "Atlas 4500 جنيه عدد - 10 قطع",
                "ماكسيس تايلندي - -10 قطع - 4500 جنيه", "ماكسيس تايلندي - 10 قطع - - 4500 جنيه",
                "ماكسيس تايلندي - 10 قطع - -4500 جنيه", "ماكسيس تايلندي -10 قطع - 4500 جنيه",
                "ماكسيس تايلندي - 10 قطع -4500 جنيه")

    def test_a_minus_sign_is_never_silently_dropped_whatever_surrounds_it(self):
        for text in self.NEGATIVE:
            with self.subTest(text):
                parsed = parse_offer_text(f"205/70R15\n{text}")[-1]
                self.assertTrue(parsed.issues, "a negative value must be flagged")
                self.assertFalse(parsed.price is not None and parsed.qty is not None and not parsed.issues)
                self.assertNotEqual((parsed.price, parsed.qty), (450000, 10))
                self.assertTrue(parsed.price is None or parsed.price > 0)
                self.assertTrue(parsed.qty is None or parsed.qty > 0)

    def test_the_same_dash_between_finished_fields_is_still_a_separator(self):
        for text in ("ماكسيس 205/70R15 تايلندي - 10 قطع - 4500 جنيه", "Maxxis Thai - 10 pcs - 4500 EGP",
                     "ماكسيس تايلندي - 10 قطع - 4500 جنيه", "ماكسيس تايلندي – ١٠ قطع – ٤٥٠٠ جنيه",
                     "ماكسيس تايلندي - 4500 جنيه - 10 قطع"):
            with self.subTest(text):
                parsed = parse_offer_text(f"205/70R15\n{text}")[-1]
                self.assertEqual((parsed.price, parsed.qty, parsed.issues), (450000, 10, ()))

    def test_labelled_values_read_normally_without_a_sign(self):
        parsed = parse_offer_text("205/70R15\nAtlas سعر 4500 جنيه")[-1]
        self.assertEqual((parsed.price, parsed.issues), (450000, ()))
        parsed = parse_offer_text("205/70R15\nAtlas عدد 10 قطع 4500 جنيه")[-1]
        self.assertEqual((parsed.price, parsed.qty, parsed.issues), (450000, 10, ()))

    def test_every_recognized_price_label_preserves_a_signed_price(self):
        for label in ("سعر", "السعر", "سعر الوحدة", "سعر الوحده", "سعر القطعة", "للقطعة", "للقطعه",
                      "unit price", "per piece", "price", "total", "الإجمالي"):
            for sign in ("-", "−", "–", "—"):
                for punctuation in (" ", ": ", "= "):
                    for space in ("", " "):
                        with self.subTest(label=label, sign=sign, punctuation=punctuation, space=space):
                            parsed = row(f"Atlas {label}{punctuation}{sign}{space}4500 جنيه")
                            self.assertIsNone(parsed.price, parsed)
                            self.assertTrue(parsed.issues)

    def test_every_recognized_quantity_label_preserves_a_signed_quantity(self):
        for label in ("عدد", "كمية", "الكمية", "كميه", "الكميه", "qty", "quantity"):
            for sign in ("-", "−", "–", "—"):
                for punctuation in (" ", ": ", "= "):
                    for space in ("", " "):
                        with self.subTest(label=label, sign=sign, punctuation=punctuation, space=space):
                            parsed = row(f"Atlas {label}{punctuation}{sign}{space}10 قطع 4500 جنيه")
                            self.assertIsNone(parsed.qty, parsed)
                            self.assertTrue(parsed.issues)


class TypedIdentityTest(unittest.TestCase):
    def test_a_labelled_identifier_must_match_its_own_field(self):
        card = item(1, "Atlas", size="205/70R15", code="6220000000000", barcode="6221111111111")
        for text in ("Atlas code 6221111111111 3500", "Atlas barcode 6220000000000 3500",
                     "Atlas code 6221111111111 barcode 6220000000000 3500"):
            with self.subTest(text=text):
                parsed = row(text)
                self.assertEqual(match_candidates(parsed, [card]), ())
                self.assertEqual([n.reason for n in near_matches(parsed, [card])], [offer_text.IDENTITY_CONFLICT])
        correct = row("Atlas code 6220000000000 barcode 6221111111111 3500")
        self.assertEqual(match_candidates(correct, [card]), (1,))


class BrandLabelTest(unittest.TestCase):
    def test_a_known_brand_after_a_leading_label_is_not_a_country_of_brand(self):
        card = item(1, "Atlas", size="205/70R15", origin="Thailand")
        for text in ("ماركة Atlas تايلاندي 3500", "ماركة:Atlas تايلاندي 3500",
                     "brand Atlas Thailand 3500"):
            with self.subTest(text=text):
                parsed = row(text)
                self.assertEqual((parsed.brand, parsed.origin, parsed.price, parsed.issues),
                                 ("أطلس", "تايلاند", 350000, ()))
                self.assertEqual(match_candidates(parsed, [card]), (1,))

    def test_brand_country_and_unknown_brand_are_still_for_review(self):
        for text in ("Atlas ماركة فرنسي 3500", "ماركة Atlas بلد الماركة فرنسا 3500",
                     "ماركة غير معروفة صيني 2500"):
            with self.subTest(text=text):
                parsed = row(text)
                self.assertIsNone(parsed.origin)
                self.assertTrue(parsed.issues)
                self.assertFalse(match_candidates(parsed, [item(1, size="205/70R15", origin="Thailand")]))


class ProductTypeLabelTest(unittest.TestCase):
    def test_kind_label_before_or_after_brand_is_not_the_brand_or_model(self):
        for kind, brand, marking, country, attrs, labels in (
            ("tire", "ماكسيس", "235/65R16", "Thailand", {"size": "235/65R16"},
             ("إطار", "إطار:", "كاوتش", "Tire", "tyre")),
            ("battery", "فارتا", "70 أمبير", "Germany", {"ah": "70"},
             ("بطارية", "بطارية:", "Battery")),
        ):
            card = item(1, brand, kind, origin=country, **attrs)
            for label in labels:
                for text in (f"{label} {brand} {marking}", f"{marking} {label} {brand}",
                             f"{brand} {label} {marking}", f"{label} {marking} {brand}"):
                    with self.subTest(text=text):
                        result = parse_offer_text(f"{text} {country} 4500 عدد 2")[-1]
                        self.assertEqual((result.brand, result.model, result.price, result.qty, result.issues),
                                         (brand, None, 450000, 2, ()))
                        self.assertEqual(match_candidates(result, [card]), (1,))

    def test_label_does_not_change_actual_brand_or_model(self):
        result = parse_offer_text("JK Tyre 235/65R16 4500")[-1]
        self.assertEqual(result.brand, "جي كي تاير")
        self.assertFalse(result.issues)
        result = parse_offer_text("إطار ماكسيس M36 235/65R16 4500")[-1]
        self.assertTrue(result.issues)
        self.assertFalse(match_candidates(result, [item(1, "Maxxis", size="235/65R16")]))

    def test_conflicting_kind_is_never_matched(self):
        for text in ("بطارية ماكسيس 235/65R16 4500", "إطار فارتا 70 أمبير 4500",
                     "بطارية ماكسيس 235/65R16 code T1 4500",
                     "ماكسيس بطارية 235/65R16 code T1 4500"):
            with self.subTest(text=text):
                result = parse_offer_text(text)[-1]
                self.assertTrue(result.issues)
                self.assertFalse(match_candidates(result, [item(1, "Maxxis", size="235/65R16", code="T1"),
                                                            item(2, "Varta", "battery", ah="70")]))

class BrandInTextTest(unittest.TestCase):
    def test_brand_found_after_arbitrary_words_without_discarding_description(self):
        cards = [item(1, "Maxxis", size="235/65R16", origin="Thailand"),
                 item(2, "Maxxis", size="235/65R16", origin="China"),
                 item(3, "Michelin", size="235/65R16", origin="Thailand")]
        for prefix in ("متوفر الآن", "جديد", "وارد حديثا", "شغل ممتاز", "another description"):
            with self.subTest(prefix=prefix):
                parsed = parse_offer_text(f"{prefix} ماكسيس 235/65R16 تايلندي 5450 عدد 2")[-1]
                self.assertEqual((parsed.brand, parsed.model, parsed.price, parsed.qty), ("ماكسيس", None, 545000, 2))
                self.assertIn(norm_ar(prefix), parsed.notes)
                self.assertTrue(parsed.issues)
                self.assertEqual(match_candidates(parsed, cards), (1,))

    def test_common_type_word_and_punctuation_are_not_identity(self):
        card = item(1, "Maxxis", size="235/65R16", origin="Thailand")
        for text in ("كوتش ماكسيس 235/65R16 تايلندي 5450",
                     "كوتش: MAXXIS 235/65R16 Thailand 5450",
                     "235/65R16 كوتش ماكسيس تايلندي 5450"):
            with self.subTest(text=text):
                parsed = parse_offer_text(text)[-1]
                self.assertEqual((parsed.brand, parsed.model, parsed.issues), ("ماكسيس", None, ()))
                self.assertEqual(match_candidates(parsed, [card]), (1,))

    def test_multiple_distinct_catalogue_brands_leave_the_item_unresolved(self):
        card = item(1, "Maxxis", size="235/65R16", code="T1")
        for text in ("ماكسيس ميشلان 235/65R16 5450", "متوفر MAXXIS / Michelin 235/65R16 5450",
                     "ماكسيس ولاسا 235/65R16 code T1 5450"):
            with self.subTest(text=text):
                parsed = parse_offer_text(text)[-1]
                self.assertEqual(parsed.status, "unparsed")
                self.assertTrue(parsed.issues)
                self.assertFalse(match_candidates(parsed, [card]))

    def test_longer_brand_and_explicit_model_keep_their_identity(self):
        parsed = parse_offer_text("متوفر JK Tyre 235/65R16 4500")[-1]
        self.assertEqual(parsed.brand, "جي كي تاير")
        parsed = parse_offer_text("متوفر ماكسيس 235/65R16 M36 4500")[-1]
        self.assertEqual(parsed.model, "m36")
        self.assertFalse(match_candidates(parsed, [item(1, "Maxxis", size="235/65R16")]))
        self.assertEqual(match_candidates(parsed, [item(2, "Maxxis", size="235/65R16", model="M36")]), (2,))

    def test_partial_brand_and_unknown_brand_are_not_guessed(self):
        card = item(1, "Maxxis", size="235/65R16")
        parsed = parse_offer_text("كوتش MAXXISPLUS 235/65R16 4500")[-1]
        self.assertFalse(match_candidates(parsed, [card]))
        parsed = parse_offer_text("فيتور 235/65R16 4500")[-1]
        self.assertEqual(match_candidates(parsed, [item(2, "فيتور", size="235/65R16")]), (2,))

    def test_all_catalogue_display_names_are_recognized_inside_text(self):
        for kind in ("tire", "battery"):
            for name in brand_catalog.names(kind):
                with self.subTest(kind=kind, name=name):
                    hits = brand_catalog.mentions(kind, norm_ar(f"متوفر الآن {name}"))
                    self.assertEqual([entry for _, _, entry in hits], [brand_catalog.find(kind, name)])


class SavedBrandTest(unittest.TestCase):
    def test_catalogue_brand_is_extracted_from_a_composite_card_without_rewriting_it(self):
        cards = [item(1, "Atlas Thailand خط", size="205/70R15", origin="Thailand"),
                 item(2, "Atlas Thailand", size="205/70R15", origin="Thailand")]
        parsed = row("Atlas Thailand خط 3500")
        self.assertEqual(match_candidates(parsed, cards[:1]), (1,))
        self.assertEqual(match_candidates(parsed, cards), (1, 2))
        self.assertEqual(cards[0].brand, "Atlas Thailand خط")
        self.assertEqual(match_candidates(row("Atlas Thailand 3500"), cards), (2,))
        self.assertEqual([n.item_id for n in near_matches(row("Atlas Thailand 3500"), cards)], [1])

    def test_unknown_compound_brand_is_recognized_from_the_active_card_names(self):
        cards = [item(1, "Test Compound", size="205/70R15", origin="China"),
                 item(2, "Test", size="205/70R15", origin="China")]
        brands = {"tire": [c.brand for c in cards]}
        parsed = parse_offer_text("متوفر Test Compound 205/70R15 China 3500", brands=brands)[0]
        self.assertEqual(parsed.brand, "test compound")
        self.assertEqual(match_candidates(parsed, cards), (1,))
        self.assertTrue(parsed.issues)

    def test_left_right_and_used_qualifiers_are_not_discarded(self):
        cards = [item(1, "Example Nova يمين", "battery", ah="70", origin="Egypt"),
                 item(2, "Example Nova شمال", "battery", ah="70", origin="Egypt"),
                 item(3, "Example Nova كسر زيرو", "battery", ah="70", origin="Egypt")]
        brands = {"battery": [c.brand for c in cards]}
        for suffix, expected in (("يمين", 1), ("شمال", 2), ("كسر زيرو", 3)):
            parsed = parse_offer_text(f"Example Nova {suffix} 70 أمبير مصري 3500", brands=brands)[0]
            self.assertEqual(parsed.brand, "example nova")
            self.assertEqual(match_candidates(parsed, cards), (expected,))
            self.assertTrue(parsed.issues)
        parsed = parse_offer_text("Example Nova 70 أمبير مصري 3500", brands=brands)[0]
        self.assertEqual(match_candidates(parsed, cards), ())
        self.assertEqual([n.item_id for n in near_matches(parsed, cards)], [1, 2, 3])

    def test_embedded_country_is_not_a_structured_manufacturing_origin(self):
        cards = [item(1, "Atlas Thailand", size="205/70R15"),
                 item(2, "Atlas Thailand", size="205/70R15", origin="China")]
        parsed = row("Atlas Thailand 3500")
        self.assertFalse(match_candidates(parsed, cards))
        self.assertEqual([n.reason for n in near_matches(parsed, cards)],
                         [ORIGIN_MISSING, offer_text.BRAND_DETAIL])

    def test_same_country_mentioned_twice_is_not_a_country_conflict(self):
        parsed = row("Atlas تايلندي Thailand 3500")
        self.assertEqual(parsed.origin, "تايلاند")
        self.assertFalse(parsed.issues)
        self.assertEqual(match_candidates(parsed, [item(1, size="205/70R15", origin="Thailand")]), (1,))

    def test_description_without_brand_never_becomes_a_brand(self):
        for text in ("بطارية 70 أمبير 3500", "كسر زيرو 70 أمبير 3500"):
            parsed = parse_offer_text(text)[0]
            self.assertFalse(parsed.brand)
            self.assertTrue(parsed.issues)
            self.assertFalse(match_candidates(parsed, [item(1, "كسر زيرو", "battery", ah="70")]))

    def test_conflicting_structured_model_is_not_overridden_by_composite_brand(self):
        card = item(1, "Atlas M36", size="205/70R15", model="M99")
        parsed = row("Atlas M36 3500")
        self.assertFalse(match_candidates(parsed, [card]))
