"""Item movement class and sales trend from dated stock events and dated sellable sales."""
import unittest
from datetime import date, timedelta

from morv.core import reorder_plan as rp

START = "2026-11-02"


def day(n):
    return (date.fromisoformat(START) + timedelta(days=n)).isoformat()


class MovementTest(unittest.TestCase):
    def move(self, sales, *, opening=100, events=(), days=30, first_seen=None):
        return rp.movement(opening, list(events), dict(sales), START, days, first_seen)

    def test_few_available_days_say_insufficient_data_and_never_classify(self):
        result = self.move({day(2): 3}, opening=0, events=[(day(25), 10)], first_seen=day(25))   # 5 of 30 days
        self.assertEqual((result.kind, result.trend, result.speed), (rp.MOVE_UNSURE, rp.TREND_UNKNOWN, None))
        self.assertTrue(result.new)
        self.assertIn("بيانات غير كافية", result.reason)

    def test_no_sales_over_enough_days_is_dead_stock_not_unknown(self):
        result = self.move({})
        self.assertEqual((result.kind, result.trend), (rp.DEAD, rp.TREND_UNKNOWN))
        self.assertIn("مبيعات قليلة", result.reason)

    def test_fast_normal_and_slow_follow_the_units_per_available_day(self):
        self.assertEqual(self.move({day(i): 1 for i in range(30)}).kind, rp.FAST)             # a unit a day
        self.assertEqual(self.move({day(i): 1 for i in range(0, 30, 3)}).kind, rp.NORMAL_MOVE)   # 10 in 30 days
        self.assertEqual(self.move({day(3): 1, day(20): 1}).kind, rp.SLOW)                     # 2 in 30 days

    def test_speed_counts_only_the_days_the_item_was_available(self):
        events = [(day(19), 40)]                                                   # nothing before the 20th day
        result = self.move({day(i): 1 for i in range(19, 30)}, opening=0, events=events, first_seen=day(19))
        self.assertEqual(result.speed, 1)                                           # 11 sold over 11 available days
        self.assertEqual(result.kind, rp.FAST)
        self.assertTrue(result.new)

    def test_rising_falling_and_flat_trends(self):
        rising = self.move({**{day(i): 1 for i in range(0, 15, 3)}, **{day(i): 2 for i in range(15, 30)}})
        self.assertEqual(rising.trend, rp.TREND_UP)
        self.assertLess(rising.older_rate, rising.recent_rate)
        falling = self.move({**{day(i): 2 for i in range(0, 15)}, **{day(i): 1 for i in range(15, 30, 3)}})
        self.assertEqual(falling.trend, rp.TREND_DOWN)
        flat = self.move({day(i): 1 for i in range(0, 30, 2)})
        self.assertEqual(flat.trend, rp.TREND_FLAT)

    def test_a_trend_needs_sales_and_available_days_in_both_halves(self):
        few = self.move({day(1): 1, day(20): 2})
        self.assertEqual(few.trend, rp.TREND_UNKNOWN)
        self.assertIn("مبيعات قليلة", few.reason)
        late = self.move({day(i): 2 for i in range(24, 30)}, opening=0, events=[(day(22), 50)])     # 8 days, all recent
        self.assertEqual(late.trend, rp.TREND_UNKNOWN)
        self.assertIn("نصفي الفترة", late.reason)

    def test_returns_lower_demand_and_never_below_zero(self):
        result = self.move({day(1): 5, day(2): -9})
        self.assertEqual(result.kind, rp.DEAD)

    def test_the_recent_half_starts_with_the_balance_the_older_half_left(self):
        events = [(day(10), -100)]                                                  # sold out on day 10
        result = self.move({day(i): 1 for i in range(0, 10)}, events=events)
        self.assertEqual(result.trend, rp.TREND_UNKNOWN)                           # nothing available in the recent half

    def test_a_restocked_old_item_is_not_new_but_a_first_ever_receipt_inside_the_window_is(self):
        events = [(day(10), 40)]                      # sold out before the window, received again on day 10
        old = self.move({day(i): 1 for i in range(10, 30)}, opening=0, events=events, first_seen="2026-06-01")
        self.assertFalse(old.new)
        first = self.move({day(i): 1 for i in range(10, 30)}, opening=0, events=events, first_seen=day(10))
        self.assertTrue(first.new)
        self.assertFalse(self.move({}, first_seen=START).new)                        # present from the first day
        self.assertFalse(self.move({}, first_seen=None).new)                         # no history: not claimed as new
