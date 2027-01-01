"""DOT in the RFQ decision: equal prices prefer the fresher batch; a big freshness gap is only a note."""
import unittest

from morv.core.rfq import QuoteLine, QuoteTerms
from morv.core.rfq_compare import Need, Offer, compare_offers, dot_notes, search
from morv.infra.rfq_pricing import price_basket

TODAY = "2026-12-06"


def offer(i, price, dot, qty=4):
    line = QuoteLine(1, f"lot-{i}", qty, price, dot=dot, conformity="match")
    return Offer(i, i, f"مورد {i}", QuoteTerms(price_mode="none"), (line,), (1,), "offered", "2026-12-31")


def best(offers, qty=1):
    found = search((Need(1, 11, qty),), offers, price_basket, TODAY)
    return [offers[p.offer_index].supplier_id for p in found.plan.picks]


class DotTieBreakTest(unittest.TestCase):
    def test_equal_price_prefers_fresher_dot_in_any_order(self):
        for first, second in (("0226", "0426"), ("0426", "0226")):
            offers = [offer(1, 150000, first), offer(2, 150000, second)]
            fresher = 1 if first == "0426" else 2
            self.assertEqual(best(offers), [fresher])
            ranked = compare_offers((Need(1, 11, 1),), offers, price_basket, TODAY)
            self.assertEqual(offers[ranked[0].offer_index].supplier_id, fresher)

    def test_equal_price_equivalent_dot_notation_preserves_age_ranking(self):
        for code in ('٠٤٢٦', '۰۴۲۶', '04 26', ' 0426 '):
            with self.subTest(code=code):
                offers = [offer(1, 150000, '0226'), offer(2, 150000, code)]
                self.assertEqual(best(offers), [2])
                ranked = compare_offers((Need(1, 11, 1),), offers, price_basket, TODAY)
                self.assertEqual(offers[ranked[0].offer_index].supplier_id, 2)

    def test_equal_price_known_dot_beats_unknown(self):
        self.assertEqual(best([offer(1, 150000, None), offer(2, 150000, "0126")]), [2])

    def test_price_still_decides_before_dot(self):
        self.assertEqual(best([offer(1, 150000, "0226"), offer(2, 155000, "0426")]), [1])


class DotNotesTest(unittest.TestCase):
    def notes(self, offers, **kw):
        needs = (Need(1, 11, 1),)
        plan = search(needs, offers, price_basket, TODAY).plan
        return plan, dot_notes(needs, offers, plan, TODAY, **kw)

    def test_note_names_the_fresher_dearer_offer_when_gap_is_eight_weeks_or_more(self):
        plan, notes = self.notes([offer(1, 150000, "2025"), offer(2, 155000, "0426")])
        self.assertEqual(len(notes), 1)
        self.assertIn("مورد 2", notes[0])
        self.assertIn("0426", notes[0])
        self.assertEqual(plan.warnings, ())             # a note never blocks one-click approval

    def test_small_gap_gives_no_note(self):
        self.assertEqual(self.notes([offer(1, 150000, "0226"), offer(2, 155000, "0426")])[1], ())

    def test_unknown_dot_on_the_chosen_offer_is_noted(self):
        notes = self.notes([offer(1, 140000, None), offer(2, 155000, "0426")])[1]
        self.assertEqual(len(notes), 1)
        self.assertIn("غير معروف", notes[0])

    def test_no_note_when_nothing_fresher_is_offered(self):
        self.assertEqual(self.notes([offer(1, 140000, "0426"), offer(2, 155000, "0126")])[1], ())


if __name__ == "__main__":
    unittest.main()
