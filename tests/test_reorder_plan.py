"""Pure suggestion formula: shortage floor, cover demand, rounding, unknown inputs and reason text."""
import unittest

from morv.core import reorder_plan as plan


class SuggestTest(unittest.TestCase):
    def test_zero_sales_suggests_only_the_shortage(self):
        s = plan.suggest(2, 6, 0, 30, 30)
        self.assertEqual((s.code, s.qty), (plan.NO_SALES, 4))

    def test_cover_demand_above_the_minimum_orders_up_to_demand(self):
        s = plan.suggest(2, 6, 12, 30, 30)
        self.assertEqual((s.code, s.qty), (plan.COVER, 10))

    def test_sales_inside_the_minimum_orders_up_to_the_minimum(self):
        s = plan.suggest(2, 6, 3, 30, 30)
        self.assertEqual((s.code, s.qty), (plan.MINIMUM, 4))

    def test_cover_days_scale_the_demand(self):
        self.assertEqual(plan.suggest(0, 6, 12, 30, 60).qty, 24)
        self.assertEqual(plan.suggest(0, 6, 12, 60, 30).qty, 6)

    def test_rounding_is_always_up(self):
        # 7 sold in 30 days, 15 days cover: 3.5 units wanted -> 4
        self.assertEqual(plan.suggest(0, 1, 7, 30, 15).qty, 4)
        self.assertEqual(plan.suggest(0, 1, 1, 90, 30).qty, 1)

    def test_never_below_the_shortage_to_reach_the_minimum(self):
        for on_hand in range(0, 6):
            for sold in (0, 1, 5, 40):
                s = plan.suggest(on_hand, 6, sold, 30, 30)
                self.assertGreaterEqual(s.qty, 6 - on_hand)
                self.assertGreaterEqual(s.qty, 0)

    def test_large_sales_stay_exact_integers(self):
        s = plan.suggest(0, 6, 10 ** 9, 30, 30)
        self.assertEqual(s.qty, 10 ** 9)

    def test_stock_at_or_above_the_minimum_needs_nothing(self):
        for on_hand in (6, 7, 100):
            s = plan.suggest(on_hand, 6, 50, 30, 30)
            self.assertEqual((s.code, s.qty), (plan.ENOUGH, 0))

    def test_unknown_stock_gives_no_number(self):
        s = plan.suggest(None, 6, 50, 30, 30)
        self.assertEqual((s.code, s.qty), (plan.UNKNOWN_STOCK, None))

    def test_no_minimum_gives_no_number(self):
        for minimum in (None, 0, -1):
            s = plan.suggest(3, minimum, 50, 30, 30)
            self.assertEqual((s.code, s.qty), (plan.NO_MINIMUM, None))

    def test_negative_net_sales_count_as_zero(self):
        s = plan.suggest(2, 6, -5, 30, 30)
        self.assertEqual((s.code, s.qty, s.sold), (plan.NO_SALES, 4, 0))

    def test_invalid_periods_are_refused(self):
        for days, cover in ((0, 30), (30, 0), (-1, 30), (plan.MAX_DAYS + 1, 30), (True, 30), (30.0, 30)):
            with self.subTest(days=days, cover=cover), self.assertRaises(ValueError):
                plan.suggest(1, 6, 1, days, cover)

    def test_reason_text_names_stock_minimum_sales_and_cover(self):
        text = plan.reason_text(plan.suggest(2, 6, 12, 30, 30))
        for part in ("الرصيد", "2", "أقل من الحد", "6", "البيع", "12", "خلال", "30", "تغطية"):
            self.assertIn(part, text)

    def test_every_code_has_a_reason(self):
        cases = (plan.suggest(None, 6, 1, 30, 30), plan.suggest(3, 0, 1, 30, 30), plan.suggest(9, 6, 1, 30, 30),
                 plan.suggest(1, 6, 0, 30, 30), plan.suggest(1, 6, 1, 30, 30), plan.suggest(1, 6, 60, 30, 30))
        self.assertEqual({c.code for c in cases},
                         {plan.UNKNOWN_STOCK, plan.NO_MINIMUM, plan.ENOUGH, plan.NO_SALES, plan.MINIMUM, plan.COVER})
        for case in cases:
            self.assertTrue(plan.reason_text(case))


if __name__ == "__main__":
    unittest.main()
