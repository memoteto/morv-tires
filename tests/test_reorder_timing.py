"""Delivery time against the expected stock-out: pure rules, never assuming an unknown lead time."""
import unittest
from fractions import Fraction

from morv.core import reorder_plan as rp


def plan(on_hand, sold=45, avail=30, window=30, lead=10, safety=5, approved=10):
    return rp.plan(on_hand, approved, sold, avail, window, 30, lead, safety)


class TimingTest(unittest.TestCase):
    def test_late_in_time_and_equal_to_the_stockout(self):
        self.assertEqual(rp.offer_timing(14, [Fraction(10, 3)]).kind, rp.LATE)
        self.assertEqual(rp.offer_timing(3, [Fraction(10, 3)]).kind, rp.IN_TIME)
        self.assertEqual(rp.offer_timing(5, [Fraction(5)]).kind, rp.IN_TIME)           # arriving the day it runs out
        self.assertEqual(rp.offer_timing(14, [Fraction(10, 3)]).gap, Fraction(14) - Fraction(10, 3))

    def test_an_unknown_lead_time_is_never_assumed_in_time_or_zero(self):
        timing = rp.offer_timing(None, [Fraction(4)])
        self.assertEqual(timing.kind, rp.LEAD_MISSING)
        self.assertIsNone(timing.gap)
        self.assertIn("غير مذكورة", rp.timing_text(timing))
        self.assertEqual(rp.offer_timing(None, [None]).kind, rp.NO_DEADLINE)          # nothing to be late for

    def test_the_earliest_stockout_among_the_supplied_items_decides(self):
        self.assertEqual(rp.offer_timing(6, [Fraction(20), Fraction(4), None]).kind, rp.LATE)
        self.assertEqual(rp.offer_timing(6, [None, None]).kind, rp.NO_DEADLINE)

    def test_in_time_for_some_items_and_unknown_for_others_is_never_confirmed(self):
        timing = rp.offer_timing(3, [Fraction(10), None])
        self.assertEqual(timing.kind, rp.UNCONFIRMED)
        self.assertIn("لا حكم مؤكد", rp.timing_text(timing))
        self.assertEqual(rp.offer_timing(3, [Fraction(10), Fraction(8)]).kind, rp.IN_TIME)

    def test_the_worst_timing_of_a_plan_is_the_least_safe_one(self):
        late, missing = rp.offer_timing(14, [Fraction(3)]), rp.offer_timing(None, [Fraction(3)])
        unconfirmed, fine = rp.offer_timing(3, [Fraction(9), None]), rp.offer_timing(3, [Fraction(9)])
        free = rp.offer_timing(3, [None])
        self.assertIs(rp.worst([fine, free, unconfirmed, missing, late]), late)
        self.assertIs(rp.worst([fine, free, unconfirmed, missing]), missing)
        self.assertIs(rp.worst([fine, free, unconfirmed]), unconfirmed)
        self.assertIs(rp.worst([free, fine]), fine)
        self.assertIsNone(rp.worst([]))

    def test_no_trusted_speed_gives_no_deadline_but_an_empty_shelf_is_already_out(self):
        self.assertIsNone(rp.stockout_days(plan(20, sold=0)))
        self.assertIsNone(rp.stockout_days(plan(5, sold=3, avail=3)))                  # 3 available days: not trusted
        self.assertEqual(rp.stockout_days(plan(0, sold=0, avail=3)), 0)
        self.assertEqual(rp.stockout_days(plan(5)), Fraction(5 * 30, 45))
        self.assertIsNone(rp.stockout_days(plan(None)))

    def test_text_names_the_gap_and_the_empty_shelf(self):
        late = rp.timing_text(rp.offer_timing(14, [Fraction(10, 3)]))
        self.assertIn("بعد النفاد المتوقع", late)
        self.assertIn("10.67", late.replace("\u2066", "").replace("\u2069", ""))
        self.assertIn("نافد الآن", rp.timing_text(rp.offer_timing(2, [Fraction(0)])))
        self.assertEqual(rp.timing_text(rp.offer_timing(2, [])), "")
        self.assertEqual(rp.offer_timing(0, [Fraction(0)]).kind, rp.IN_TIME)


if __name__ == "__main__":
    unittest.main()
