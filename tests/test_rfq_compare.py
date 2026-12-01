"""RFQ comparison: eligibility, whole-plan pricing and bounded search checked against brute force."""
from dataclasses import replace
from itertools import product
import unittest

from morv.core.rfq import QuantityPrice, QuoteLine, QuoteTerms, RfqError
from morv.core.rfq_compare import Need, Offer, Pick, build_plan, compare_offers, search
from morv.infra.rfq_pricing import price_basket

TODAY = "2026-12-01"
NEEDS = (Need(1, 11, 4), Need(2, 22, 2))


def line(request_line, price, qty, **kw):
    return QuoteLine(request_line, f"lot-{request_line}", qty, price, conformity="match", **kw)


def offer(quote_id, name, tyre, battery, *, freight=0, free_at=None, **kw):
    lines = tuple(x for x in (tyre, battery) if x is not None)
    terms = kw.pop("terms", QuoteTerms(price_mode="none", freight_amount=freight, free_freight_at=free_at))
    return Offer(quote_id, quote_id, name, terms, lines, tuple(range(1, len(lines) + 1)),
                 kw.pop("state", "offered"), kw.pop("expires", "2026-12-31"))


def three(tyre_c=98000):
    return [offer(1, "ألف", line(1, 100000, 4), line(2, 200000, 2), freight=50000),
            offer(2, "باء", line(1, 105000, 4), line(2, 195000, 2), freight=30000, free_at=600000),
            offer(3, "جيم", line(1, tyre_c, 4), line(2, 210000, 1), freight=80000)]


class CompareOffersTest(unittest.TestCase):
    def test_complete_offers_rank_by_economic_cost_and_partial_ones_carry_a_reason(self):
        rows = compare_offers(NEEDS, three(), price_basket, TODAY)
        self.assertEqual([r.offer_index for r in rows], [1, 0, 2])
        self.assertEqual([r.plan.economic if r.plan else None for r in rows], [810000, 850000, None])
        self.assertTrue(rows[0].proven and rows[0].plan.complete)
        self.assertIn("لا توجد كمية مؤهلة", rows[2].reasons[0])

    def test_unusable_offers_never_win_automatically(self):
        offers = three()
        offers[1] = replace(offers[1], state="withdrawn")
        offers[0] = replace(offers[0], expires="2026-11-30")
        offers[2] = replace(offers[2], terms=QuoteTerms())
        rows = compare_offers(NEEDS, offers, price_basket, TODAY)
        self.assertTrue(all(r.plan is None for r in rows))
        self.assertEqual(sorted(r.reasons[0] for r in rows),
                         sorted(["العرض مسحوب", "العرض منتهي الصلاحية", "أساس الضريبة غير محدد"]))

    def test_unmodeled_conditions_block_automatic_choice_but_manual_shows_a_warning(self):
        terms = QuoteTerms(price_mode="none", unmodeled_conditions="خصم عند السداد النقدي")
        only = [offer(1, "ألف", line(1, 100000, 4), line(2, 200000, 2), terms=terms)]
        self.assertIsNone(compare_offers(NEEDS, only, price_basket, TODAY)[0].plan)
        plan = build_plan(NEEDS, only, [Pick(0, 0, 4), Pick(0, 1, 2)], price_basket, TODAY)
        self.assertTrue(any("شروط غير ممثلة" in w for w in plan.warnings))


class SuggestionTest(unittest.TestCase):
    def test_single_supplier_wins_when_splitting_would_repeat_freight(self):
        found = search(NEEDS, three(), price_basket, TODAY)
        self.assertTrue(found.proven)
        self.assertEqual(found.plan.economic, 810000)
        self.assertEqual({i for i, _ in found.plan.baskets}, {1})

    def test_split_wins_when_one_supplier_is_much_cheaper_on_one_line(self):
        offers = three(tyre_c=90000)
        offers[2] = replace(offers[2], terms=QuoteTerms(price_mode="none", freight_amount=0))
        found = search(NEEDS, offers, price_basket, TODAY)
        self.assertTrue(found.proven and found.plan.complete)
        self.assertEqual(found.plan.economic, 360000 + 390000 + 30000)
        self.assertEqual({i for i, _ in found.plan.baskets}, {1, 2})

    def test_exhaustive_search_matches_brute_force_over_every_whole_unit_split(self):
        offers = [offer(1, "ألف", line(1, 100000, 3, tiers=(QuantityPrice(2, 90000),)), line(2, 200000, 2),
                        freight=40000),
                  offer(2, "باء", line(1, 95000, 3), line(2, 150000, 1), freight=10000)]
        needs = (Need(1, 11, 4), Need(2, 22, 2))
        best = None
        for a1, b1, a2, b2 in product(range(4), range(4), range(3), range(2)):
            if a1 + b1 != 4 or a2 + b2 != 2:
                continue
            total = 0
            for idx, qtys in ((0, (a1, a2)), (1, (b1, b2))):
                picked = [(offers[idx].lines[k], q) for k, q in enumerate(qtys) if q]
                if picked:
                    total += price_basket(tuple(p for p, _ in picked), offers[idx].terms, tuple(q for _, q in picked)).economic
            best = total if best is None else min(best, total)
        found = search(needs, offers, price_basket, TODAY)
        self.assertTrue(found.proven)
        self.assertEqual(found.plan.economic, best)

    def test_ties_resolve_deterministically_to_the_first_offer(self):
        same = [offer(1, "ألف", line(1, 100000, 4), line(2, 200000, 2)),
                offer(2, "باء", line(1, 100000, 4), line(2, 200000, 2))]
        found = search(NEEDS, same, price_basket, TODAY)
        self.assertEqual({i for i, _ in found.plan.baskets}, {0})

    def test_missing_price_dot_and_conformity_exclude_a_lot_from_automatic_choice(self):
        needs = (Need(1, 11, 4, minimum_year=2022),)
        good = offer(1, "ألف", line(1, 100000, 4, dot="1023"), None)
        old = offer(2, "باء", line(1, 90000, 4, dot="1020"), None)
        unknown = offer(3, "جيم", line(1, 80000, 4), None)
        different = offer(4, "دال", replace(line(1, 70000, 4, dot="1023"), conformity="different"), None)
        unpriced = offer(5, "هاء", replace(line(1, 60000, 4, dot="1023"), unit_price=None), None)
        found = search(needs, [good, old, unknown, different, unpriced], price_basket, TODAY)
        self.assertEqual({i for i, _ in found.plan.baskets}, {0})

    def test_no_complete_cover_is_reported_not_faked(self):
        found = search((Need(1, 11, 9),), [offer(1, "ألف", line(1, 100000, 4), None)], price_basket, TODAY)
        self.assertIsNone(found.plan)
        self.assertTrue(found.proven)
        self.assertIn("لا توجد كمية مؤهلة", found.reasons[0])

    def test_large_space_is_restricted_and_never_claims_optimality(self):
        offers = [offer(i, f"م{i}", line(1, 100000 - i * 100, 40), None, freight=i * 1000) for i in range(1, 7)]
        found = search((Need(1, 11, 40),), offers, price_basket, TODAY)
        self.assertIsNotNone(found.plan)
        self.assertFalse(found.proven)
        self.assertEqual(found.stopped, "restricted")

    def test_case_time_and_cancel_limits_stop_the_search_without_a_proof(self):
        offers = three()
        self.assertEqual(search(NEEDS, offers, price_basket, TODAY, max_cases=3).stopped, "cases")
        ticks = iter(range(0, 1000, 10))
        slow = search(NEEDS, offers, price_basket, TODAY, max_ms=5, clock=lambda: next(ticks) * 1_000_000)
        self.assertEqual(slow.stopped, "time")
        self.assertFalse(slow.proven)
        stopped = search(NEEDS, offers, price_basket, TODAY, cancelled=lambda: True)
        self.assertEqual(stopped.stopped, "cancelled")
        self.assertFalse(stopped.proven)


class ManualPlanTest(unittest.TestCase):
    def test_partial_plan_reports_the_uncovered_quantity(self):
        plan = build_plan(NEEDS, three(), [Pick(0, 0, 4)], price_basket, TODAY)
        self.assertEqual(plan.shortfalls, ((2, 2),))
        self.assertFalse(plan.complete)
        self.assertEqual(plan.economic, 450000)

    def test_over_buying_and_unusable_offers_are_refused(self):
        offers = three()
        for picks, message in (([Pick(0, 0, 5)], "أكبر من المتاح"), ([Pick(2, 1, 2)], "أكبر من المتاح"),
                               ([Pick(0, 0, 0)], "موجبة"), ([Pick(0, 0, 2), Pick(0, 0, 2)], "مكررة")):
            with self.subTest(picks=picks), self.assertRaisesRegex(RfqError, message):
                build_plan(NEEDS, offers, picks, price_basket, TODAY)
        offers[0] = replace(offers[0], expires="2026-11-30")
        with self.assertRaisesRegex(RfqError, "منتهي"):
            build_plan(NEEDS, offers, [Pick(0, 0, 4)], price_basket, TODAY)
        with self.assertRaisesRegex(RfqError, "زائد"):
            build_plan((Need(1, 11, 3),), three(), [Pick(0, 0, 4)], price_basket, TODAY)


if __name__ == "__main__":
    unittest.main()
