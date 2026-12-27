"""Smart purchase plan: formulas, availability days, priorities and data limits, on synthetic numbers."""
import itertools
import unittest

from morv.core import reorder_plan as rp


def plan(on_hand=30, approved=10, sold=60, avail=30, window=30, cover=15, lead=20, safety=5):
    return rp.plan(on_hand, approved, sold, avail, window, cover, lead, safety)


class FormulaTest(unittest.TestCase):
    def test_two_a_day_lead_twenty_safety_five_approved_ten_stock_thirty_cover_fifteen(self):
        p = plan()
        self.assertEqual((p.suggested_min, p.effective_min, p.target, p.qty), (50, 50, 50, 20))
        self.assertEqual((p.priority, p.runs_out_before_arrival), (rp.URGENT, True))
        self.assertGreater(p.qty, 0)                     # urgent never comes with a silent zero purchase
        self.assertIn("قبل وصول الشحنة", p.reason)
        self.assertIn("توريدًا أسرع", p.reason)

    def test_the_approved_minimum_wins_when_it_is_larger_and_cover_demand_wins_when_larger(self):
        self.assertEqual(plan(approved=80, on_hand=40).effective_min, 80)
        p = plan(approved=10, lead=1, safety=0, cover=60, on_hand=5)      # 2/day * 60 = 120 above the minimum 2
        self.assertEqual((p.effective_min, p.target, p.qty), (10, 120, 115))

    def test_safety_days_are_counted_once(self):
        p = plan(on_hand=0, approved=0, lead=3, safety=4, cover=1)
        self.assertEqual(p.suggested_min, 14)            # 2 a day * (3 + 4), not 2 * (3 + 4) + 2 * 4
        self.assertEqual(p.target, 14)                   # cover demand 2 stays below the effective minimum

    def test_the_task_example_ten_per_batch(self):
        p = rp.plan(5, 0, 60, 30, 30, 30, 3, 4)          # 60 sold in 30 days, lead 3, safety 4 days
        self.assertEqual(p.suggested_min, 14)

    def test_rounding_is_integer_and_upward(self):
        p = rp.plan(0, 0, 10, 30, 30, 30, 3, 0)          # 10/30 * 3 = 1 exactly; float math drifts here
        self.assertEqual(p.suggested_min, 1)
        p = rp.plan(0, 0, 7, 30, 30, 30, 1, 0)           # 7/30 -> 1 whole unit
        self.assertEqual(p.suggested_min, 1)

    def test_enough_stock_means_no_purchase(self):
        p = plan(on_hand=200)
        self.assertEqual((p.qty, p.priority), (0, rp.NONE))

    def test_zero_balance_is_urgent_and_buys_the_target(self):
        p = plan(on_hand=0)
        self.assertEqual((p.priority, p.qty), (rp.URGENT, 50))

    def test_below_the_effective_minimum_but_not_late_is_near(self):
        p = plan(on_hand=25, lead=10, safety=5)          # lasts 12.5 days, lead 10: not late; below minimum 30
        self.assertEqual((p.priority, p.qty, p.runs_out_before_arrival), (rp.NEAR, 5, False))

    def test_buying_only_to_restore_cover_is_normal(self):
        p = plan(on_hand=70, approved=10, lead=1, safety=0, cover=60)      # speed 2, target 120, lasts 35 days
        self.assertEqual((p.priority, p.qty), (rp.NORMAL, 50))


class DataLimitsTest(unittest.TestCase):
    def test_a_new_item_without_a_minimum_gets_no_made_up_figure(self):
        p = plan(avail=3, sold=20, approved=0)
        self.assertEqual((p.priority, p.speed_per_day, p.suggested_min), (rp.UNSURE, None, None))
        self.assertIn("غير موثوقة", p.reason)

    def test_a_new_item_with_a_minimum_falls_back_to_the_approved_minimum(self):
        p = plan(avail=3, sold=20, approved=10, on_hand=4)
        self.assertEqual((p.speed_per_day, p.suggested_min, p.effective_min, p.qty), (None, None, 10, 6))
        self.assertIn("اعتُمد الحد المعتمد", p.reason)

    def test_unknown_stock_is_unknown_not_zero(self):
        p = plan(on_hand=None)
        self.assertEqual((p.priority, p.qty, p.target), (rp.UNSURE, None, None))

    def test_unset_lead_or_safety_is_not_zero(self):
        for lead, safety in ((None, 5), (20, None), (None, None)):
            with self.subTest(lead=lead, safety=safety):
                p = plan(lead=lead, safety=safety)
                self.assertIsNone(p.suggested_min)
                self.assertEqual(p.effective_min, 10)
                self.assertIn("غير محددة", p.reason)
        zero = plan(lead=0, safety=0, on_hand=0)
        self.assertEqual(zero.suggested_min, 0)          # an explicit zero is a value

    def test_no_sales_over_a_fully_available_window_means_zero_speed_not_unknown(self):
        p = plan(sold=0, on_hand=3, approved=5)
        self.assertEqual((p.speed_per_day, p.suggested_min, p.qty), (0.0, 0, 2))

    def test_negative_sales_count_as_zero(self):
        self.assertEqual(plan(sold=-5).speed_per_day, 0.0)

    def test_huge_numbers_are_exact_and_not_cut(self):
        p = rp.plan(0, 0, 10**9, 30, 30, 3650, 365, 365)
        self.assertEqual(p.suggested_min, 10**9 * 730 // 30 + 1)
        self.assertEqual(p.target, 10**9 * 3650 // 30 + 1)

    def test_urgent_with_zero_quantity_never_happens_on_a_grid(self):
        for on_hand, approved, sold, avail, cover, lead, safety in itertools.product(
                (0, 1, 7, 30, 500), (0, 5, 40), (0, 1, 60, 900), (1, 7, 30), (1, 15, 90), (None, 0, 3, 20), (None, 0, 5)):
            p = rp.plan(on_hand, approved, sold, avail, 30, cover, lead, safety)
            with self.subTest(p=(on_hand, approved, sold, avail, cover, lead, safety)):
                self.assertTrue(p.priority != rp.URGENT or p.qty or p.runs_out_before_arrival, p.reason)
                self.assertIn(p.priority, rp.PRIORITIES)
                self.assertTrue(p.qty is None or p.qty >= 0)


class AvailabilityTest(unittest.TestCase):
    START = "2026-11-01"

    def count(self, opening, events, days=10):
        return rp.available_days(opening, events, self.START, days)

    def test_stock_from_before_counts_every_day_until_it_runs_out(self):
        self.assertEqual(self.count(5, [("2026-11-04", -5)]), 4)           # days 1-4 start with stock

    def test_received_and_sold_out_the_same_day_is_an_available_day(self):
        self.assertEqual(self.count(0, [("2026-11-05", 3), ("2026-11-05", -3)]), 1)

    def test_empty_days_are_not_counted_and_a_later_receipt_restarts_the_count(self):
        events = [("2026-11-02", -4), ("2026-11-06", 10)]
        self.assertEqual(self.count(4, events), 2 + 5)                     # days 1-2, then days 6-10

    def test_an_item_that_never_had_stock_has_no_available_days(self):
        self.assertEqual(self.count(0, []), 0)

    def test_the_window_is_bounded(self):
        self.assertEqual(self.count(5, [], days=3), 3)
        self.assertEqual(self.count(5, [("2026-12-30", -5)], days=3), 3)


if __name__ == "__main__":
    unittest.main()
