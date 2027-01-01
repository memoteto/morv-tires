"""Verify one hundred distinct synthetic supplier messages against explicit expected outcomes."""
from types import SimpleNamespace
import unittest

from morv.core.offer_text import match_candidates, parse_offer_text


def row(status, kind=None, size=None, ah=None, brand=None, origin=None, price=None,
        qty=None, dot=None, pr=None, warning=False):
    return (status, kind, size, ah, brand, origin, price, qty, dot, pr, warning)


def tire(size="205/70R15", brand="أطلس", price=350000, **kwargs):
    return row("item", "tire", size, brand=brand, price=price, **kwargs)


def battery(ah=70, brand="فارتا", price=250000, **kwargs):
    return row("item", "battery", ah=ah, brand=brand, price=price, **kwargs)


def header(size="205/70R15", ah=None, **kwargs):
    return row("context", "battery" if ah is not None else "tire",
               None if ah is not None else size, ah, **kwargs)


def message(name, source, *expected):
    return (name, source, expected, None)


def block(name, body, expected, *, source_header="205/70R15", expected_header=None):
    return message(name, source_header + "\n" + body, expected_header or header(), expected)


def catalog_item(id_, brand="Atlas", kind="tire", active=True, model="", **attrs):
    return SimpleNamespace(id=id_, brand=brand, kind=kind, active=active, model=model, attrs=attrs)


def matched(name, body, expected, candidates, ids):
    return (name, "205/70R15\n" + body, (header(), expected), (candidates, ids))


# All cases below are synthetic. The nine user-supplied items are tested separately in test_offer_text.py.
CASES = (
    # Construction, formats and layout.
    block("01_standard", "Atlas 3500", tire()),
    block("02_zr", "Atlas 3500", tire(size="205/70ZR15"),
          source_header="205/70ZR15", expected_header=header("205/70ZR15")),
    block("03_bias", "Atlas 3500", tire(size="205/70B15"),
          source_header="205/70B15", expected_header=header("205/70B15")),
    block("04_commercial_suffix", "Atlas 3500", tire(size="225/70R15C"),
          source_header="225/70R15C", expected_header=header("225/70R15C")),
    block("05_light_truck", "Atlas 3500", tire(size="235/75R15LT"),
          source_header="235/75R15LT", expected_header=header("235/75R15LT")),
    block("06_commercial_no_aspect", "Atlas 3500", tire(size="195R14C"),
          source_header="195R14C", expected_header=header("195R14C")),
    block("07_inch", "Atlas 3500", tire(size="7.50R16"),
          source_header="7.50R16", expected_header=header("7.50R16")),
    block("08_compact_inch", "Atlas 3500", tire(size="7.50R16"),
          source_header="750R16", expected_header=header("7.50R16")),
    block("09_flotation", "Atlas 3500", tire(size="31X10.50R15LT"),
          source_header="31X10.50R15LT", expected_header=header("31X10.50R15LT")),
    block("10_hyphen_construction", "Atlas 3500", tire(size="205/70-15"),
          source_header="205/70-15", expected_header=header("205/70-15")),
    block("11_metric_slashes", "Atlas 3500", tire(warning=True),
          source_header="205/70/15", expected_header=header(warning=True)),
    block("12_rim_first", "Atlas 3500", tire(warning=True),
          source_header="15/205/70", expected_header=header(warning=True)),
    message("13_inline_size", "Atlas 205/70R15 3500", tire()),
    block("14_spaces", "Atlas 3500", tire(), source_header="205 / 70 R 15"),
    block("15_arabic_size", "أطلس ٣٥٠٠", tire(), source_header="٢٠٥/٧٠R١٥"),
    # Currency and money: accepted formats and deliberately unsupported alternatives.
    block("16_persian_price", "Atlas ۳۵۰۰٫۵۰", tire(price=350050)),
    block("17_arabic_thousands", "أطلس ٣٬٥٠٠ جنيه", tire()),
    block("18_western_decimal", "Atlas 3,500.25 EGP", tire(price=350025)),
    block("19_direction_marks", "\u200fAtlas\u200e 3500", tire()),
    block("20_currency_leading", "Atlas جنيه 3500", tire()),
    block("21_currency_trailing", "Atlas 3500 ج.م.", tire()),
    block("22_bad_grouping", "Atlas 3,50", tire(price=None, warning=True)),
    block("23_three_decimal_places", "Atlas 3500.567", tire(price=None, warning=True)),
    block("24_zero_price", "Atlas 0", tire(price=None, warning=True)),
    block("25_negative_ascii", "Atlas -3500", tire(price=None, warning=True)),
    block("26_negative_unicode", "Atlas −3500", tire(price=None, warning=True)),
    block("27_foreign_currency_leading", "Atlas USD 3500", tire(price=None, warning=True)),
    block("28_foreign_currency_trailing", "Atlas 3500 دولار", tire(price=None, warning=True)),
    block("29_currency_symbol", "Atlas $3500", tire(price=None, warning=True)),
    block("30_thousands_spaces", "Atlas 3 500", tire(price=None, warning=True)),
    # Explicit known quantity, unavailable quantity, unsafe quantity.
    block("31_count_suffix", "Atlas 4 قطع 3500", tire(qty=4)),
    block("32_count_prefix", "Atlas عدد 4 3500", tire(qty=4)),
    block("33_count_prefix_suffix", "Atlas عدد 4 قطع 3500", tire(qty=4)),
    block("34_count_english", "Atlas qty: 4 3500", tire(qty=4)),
    block("35_count_pcs", "Atlas 4 pcs 3500", tire(qty=4)),
    block("36_count_arabic", "Atlas عدد ٤ 3500", tire(qty=4)),
    block("37_count_zero", "Atlas 0 قطع 3500", tire(qty=0)),
    block("38_count_negative", "Atlas -4 قطع 3500", tire(warning=True)),
    block("39_count_negative_unicode", "Atlas −4 قطع 3500", tire(warning=True)),
    block("40_count_decimal", "Atlas 4.5 قطع 3500", tire(warning=True)),
    block("41_count_range", "Atlas 12-20 قطع 3500", tire(warning=True)),
    block("42_count_alternative", "Atlas 4 أو 5 قطع 3500", tire(warning=True)),
    block("43_count_slash", "Atlas 4/5 قطع 3500", tire(warning=True)),
    block("44_count_multiple", "Atlas عدد 2 عدد 3 4 قطع 3500", tire(warning=True)),
    block("45_count_above_limit", "Atlas 1000001 قطع 3500", tire(warning=True)),
    # Explicit manufacturing date and ply; invalid values must not be parsed in parts.
    block("46_dot", "Atlas DOT 2425 3500", tire(dot="2425")),
    block("47_dot_arabic", "Atlas DOT ٢٤٢٥ 3500", tire(dot="2425")),
    block("48_dot_separators", "Atlas DOT:2425 3500", tire(dot="2425")),
    block("49_dot_fraction", "Atlas DOT 2425.5 3500", tire(warning=True)),
    block("50_dot_negative", "Atlas DOT -2425 3500", tire(warning=True)),
    block("51_dot_invalid_week", "Atlas DOT 9925 3500", tire(warning=True)),
    block("52_dot_multiple", "Atlas DOT 2425 DOT 2525 3500", tire(warning=True)),
    block("53_pr", "Atlas 8PR 3500", tire(pr="8PR")),
    block("54_pr_spaced", "Atlas 8 PR 3500", tire(pr="8PR")),
    block("55_pr_zero", "Atlas 0PR 3500", tire(warning=True)),
    block("56_pr_negative", "Atlas -8PR 3500", tire(warning=True)),
    block("57_pr_fraction", "Atlas 8.5PR 3500", tire(warning=True)),
    block("58_pr_range", "Atlas 8-10PR 3500", tire(warning=True)),
    block("59_all_specs", "Atlas 4 قطع 8PR DOT 2425 3500", tire(qty=4, pr="8PR", dot="2425")),
    # Battery context, amps, and pricing conditions.
    block("60_battery_ah", "Varta 2500", battery(), source_header="70Ah",
          expected_header=header(ah=70)),
    block("61_battery_arabic", "كلورايد مصري ٢٠٠٠", battery(62, "كلورايد", 200000, origin="مصر"),
          source_header="٦٢ أمبير", expected_header=header(ah=62)),
    block("62_battery_labelled_header", "Varta 2500", battery(), source_header="بطارية 70Ah",
          expected_header=header(ah=70)),
    message("63_battery_inline", "Varta 70Ah 2500", battery()),
    block("64_battery_tradein", "فارتا 3100 مع القديم", battery(price=None, warning=True),
          source_header="70 أمبير", expected_header=header(ah=70)),
    block("65_battery_qty", "Varta 2 قطع 2500", battery(qty=2), source_header="70Ah",
          expected_header=header(ah=70)),
    message("66_battery_zero", "0Ah\nVarta 2500", row("unparsed", warning=True), row("unparsed", warning=True)),
    message("67_ambiguous_kind", "70Ah 205/70R15\nAtlas 3500", row("unparsed", warning=True),
            row("unparsed", warning=True)),
    # Brands, manufactured-in countries and unsupported wording.
    block("68_origin_china", "دينامو صيني 3500", tire(brand="دينامو", origin="الصين")),
    block("69_origin_turkey", "لاسا تركي 3500", tire(brand="لاسا", origin="تركيا")),
    block("70_origin_thailand", "ماكسيس تايلاندي 3500", tire(brand="ماكسيس", origin="تايلاند")),
    block("71_origin_explicit_korea", "Atlas كوريا الجنوبية 3500", tire(origin="كوريا الجنوبية")),
    block("72_origin_korean", "Atlas كوري 3500", tire(origin="كوريا الجنوبية")),
    block("73_origin_conflict", "Atlas تايلندي تركي 3500", tire(warning=True)),
    block("74_unknown_brand", "فيتور صيني 3500", tire(brand="فيتور", origin="الصين")),
    block("75_extra_note", "Atlas خط 3500", tire(warning=True)),
    block("76_missing_brand", "تايلندي 3500", row("unparsed", "tire", "205/70R15", price=350000, warning=True)),
    # Not a price, conditions, and missing values.
    block("77_missing_price", "Atlas", tire(price=None, warning=True)),
    block("78_cash_credit_prices", "Atlas 3500 نقدي 3700 آجل", tire(price=None, warning=True)),
    block("79_price_range", "Atlas 3500–3700", tire(price=None, warning=True)),
    block("80_price_for_bundle", "Atlas 4 ب 4500", tire(price=None, warning=True)),
    block("81_warranty_only", "Atlas ضمان 12", tire(price=None, warning=True)),
    block("82_model_number_only", "Atlas موديل 4000", tire(price=None, warning=True)),
    block("83_manufacture_year_only", "Atlas سنة 2025", tire(price=None, warning=True)),
    block("84_phone_only", "Atlas 01212345678", tire(price=None, warning=True)),
    block("85_delivery_duration_only", "Atlas توصيل 3", tire(price=None, warning=True)),
    # Different entire messages, duplicates, unknown data, lost context.
    message("86_no_context", "Atlas 3500", row("unparsed", warning=True)),
    message("87_blank_message", "", row("blank")),
    message("88_duplicate_lines", "205/70R15\nAtlas 3500\nAtlas 3500", header(), tire(), tire()),
    message("89_switch_size", "205/70R15\nAtlas 3500\n235/65R16\nميشلان 7400",
            header(), tire(), header("235/65R16"), tire("235/65R16", "ميشلان", 740000)),
    message("90_switch_kind", "205/70R15\nAtlas 3500\n70Ah\nVarta 2500",
            header(), tire(), header(ah=70), battery()),
    message("91_context_invalid", "205/70R15\nAtlas 3500\n16/235/??\nAtlas 4500",
            header(), tire(), row("unparsed", warning=True), row("unparsed", warning=True)),
    message("92_metadata", "205/70R15\nAtlas 3500\nالشحن 50\nAtlas 4500",
            header(), tire(), row("condition", warning=True), row("unparsed", warning=True)),
    message("93_empty_between_rows", "205/70R15\nAtlas 3500\n\nAtlas 3400",
            header(), tire(), row("blank"), tire(price=340000)),
    message("94_size_only_last", "205/70R15\nAtlas 3500\n235/65R16",
            header(), tire(), header("235/65R16")),
    # Catalogue conflicts, different manufacturer, inactive items, model/brand distinctions.
    matched("95_match_wrong_brand", "Michelin 6200", tire(brand="ميشلان", price=620000),
            [catalog_item(1, "Michelin", size="205/70R15"), catalog_item(2, size="205/70R15")], (1,)),
    matched("96_match_ambiguous", "لاسا 4600", tire(brand="لاسا", price=460000),
            [catalog_item(1, "Lassa", size="205/70R15"), catalog_item(2, "لاسا", size="205/70R15")], (1, 2)),
    matched("97_match_inactive", "دينامو 2800", tire(brand="دينامو", price=280000),
            [catalog_item(1, "Dynamo", active=False, size="205/70R15")], ()),
    matched("98_match_origin_conflict", "Atlas تايلندي 3500", tire(origin="تايلاند"),
            [catalog_item(1, size="205/70R15", origin="الصين")], ()),
    matched("99_match_suffix_conflict", "ماكسيس 4500", tire(brand="ماكسيس", price=450000),
            [catalog_item(1, "Maxxis", size="205/70R15C"), catalog_item(2, "Maxxis", size="205/70R15")], (2,)),
    matched("100_match_ply_conflict", "Deestone 8PR 3500", tire(brand="ديستون", pr="8PR"),
            [catalog_item(1, "Deestone", size="205/70R15", pr="6PR"),
             catalog_item(2, "Deestone", size="205/70R15", pr="8PR")], (2,)),
)


class SyntheticOfferCorpusTest(unittest.TestCase):
    def test_exactly_one_hundred_synthetic_scenarios(self):
        self.assertEqual(len(CASES), 100)
        self.assertEqual(len({name for name, *_ in CASES}), 100)
        self.assertEqual(len({source for _, source, *_ in CASES}), 100)
        for name, source, expected, matching in CASES:
            with self.subTest(scenario=name):
                result = parse_offer_text(source)
                self.assertEqual([r.source for r in result], source.split("\n"))
                self.assertEqual([r.line_no for r in result], list(range(1, len(expected) + 1)))
                self.assertEqual(len(result), len(expected))
                for actual, fields in zip(result, expected, strict=True):
                    state = (actual.status, actual.kind, actual.size, actual.ah, actual.brand,
                             actual.origin, actual.price, actual.qty, actual.dot, actual.pr)
                    self.assertEqual(state, fields[:-1])
                    if fields[-1] is not None:
                        self.assertEqual(bool(actual.issues), fields[-1])
                if name == "92_metadata":
                    self.assertEqual(result[2].conditions, ("الشحن 50",))
                self.assertEqual(sum(r.status == "item" for r in result),
                                 sum(fields[0] == "item" for fields in expected))
                if matching:
                    candidates, ids = matching
                    self.assertEqual(match_candidates(result[-1], candidates), ids)
