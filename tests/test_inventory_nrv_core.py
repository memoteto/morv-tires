"""P07 stage 1: NRV core rules reproduce the approved numeric examples and keep their invariants."""
import random
import unittest

from morv.core import costing, inventory_nrv as nrv


class TargetTest(unittest.TestCase):
    def test_example_a_four_units_at_1200_with_nrv_950(self):
        unit = nrv.nrv_unit(950, 0)
        self.assertEqual(nrv.target_writedown(4800, 4, unit), 1000)
        self.assertEqual(4800 - 1000, 4 * 950)

    def test_nrv_above_cost_needs_no_writedown(self):
        self.assertEqual(nrv.target_writedown(4800, 4, 1500), 0)

    def test_selling_cost_lowers_nrv_and_never_goes_negative(self):
        self.assertEqual(nrv.nrv_unit(1000, 50), 950)
        self.assertEqual(nrv.nrv_unit(40, 50), 0)
        self.assertEqual(nrv.target_writedown(4800, 4, nrv.nrv_unit(40, 50)), 4800)

    def test_example_c_reversal_is_bounded_by_the_current_writedown(self):
        # after selling one unit: 3 units, cost 3600, writedown 750
        self.assertEqual(nrv.writedown_delta(3600, 3, 750, 1100), -450)
        self.assertEqual(nrv.writedown_delta(3600, 3, 750, 1500), -750)
        self.assertEqual(nrv.writedown_delta(3600, 3, 750, 5000), -750)

    def test_further_drop_adds_only_the_difference(self):
        self.assertEqual(nrv.writedown_delta(3600, 3, 750, 800), 3600 - 2400 - 750)

    def test_rejects_float_negative_and_inconsistent_input(self):
        for bad in ((4800.0, 4, 950), (4800, 4, -1), (-1, 4, 950)):
            with self.assertRaises(nrv.NrvError):
                nrv.target_writedown(*bad)
        with self.assertRaises(nrv.NrvError):
            nrv.writedown_delta(100, 1, 101, 0)


class ReleaseTest(unittest.TestCase):
    def test_example_b_selling_one_of_four_releases_250(self):
        self.assertEqual(nrv.release(1000, 4, 1), 250)

    def test_example_d_rounding_goes_to_the_last_unit(self):
        first = nrv.release(101, 3, 2)
        self.assertEqual(first, 67)
        self.assertEqual(first + nrv.release(101 - first, 1, 1), 101)

    def test_full_consumption_releases_everything(self):
        self.assertEqual(nrv.release(101, 3, 3), 101)
        self.assertEqual(nrv.release(0, 3, 2), 0)

    def test_sequential_consumption_never_exceeds_or_loses_the_writedown(self):
        rng = random.Random(7)
        for _ in range(300):
            qty = rng.randint(1, 12)
            writedown = rng.randint(0, 5000)
            left_q, left_w, total = qty, writedown, 0
            while left_q:
                take = rng.randint(1, left_q)
                part = nrv.release(left_w, left_q, take)
                self.assertTrue(0 <= part <= left_w)
                left_q, left_w, total = left_q - take, left_w - part, total + part
            self.assertEqual((total, left_w), (writedown, 0))

    def test_mixed_cost_layers_release_per_layer_not_by_item_average(self):
        # example e: (2 x 1000) has no writedown, (2 x 1300) has 400; selling 3 units takes 2 + 1
        self.assertEqual(nrv.release(0, 2, 2), 0)
        self.assertEqual(nrv.release(400, 2, 1), 200)


class ReturnShareTest(unittest.TestCase):
    def test_example_k_repeated_partial_returns_add_up_to_the_release(self):
        first = nrv.return_share(2, 67, 0, 1)
        second = nrv.return_share(2, 67, 1, 1)
        self.assertEqual((first, second, first + second), (33, 34, 67))

    def test_a_full_return_gives_back_everything(self):
        self.assertEqual(nrv.return_share(4, 250, 0, 4), 250)

    def test_cannot_return_more_than_was_issued(self):
        with self.assertRaises(costing.InsufficientStock):
            nrv.return_share(2, 67, 1, 2)


class RestoreOnReturnTest(unittest.TestCase):
    def check(self, result, c, released):
        # entry: Dr 1410 c [+ Dr 5150 if negative] = Cr COGS (c - released) + Cr 1490 restored [+ Cr 5150 if positive]
        debit = c + max(0, -result.pnl_credit)
        credit = (c - released) + result.restored + max(0, result.pnl_credit)
        self.assertEqual(debit, credit)

    def test_example_f_same_value_restores_the_released_amount(self):
        r = nrv.restore_on_return(1200, 1, 250, 950)
        self.assertEqual((r.restored, r.pnl_credit), (250, 0))
        self.check(r, 1200, 250)

    def test_example_g_improved_value_reduces_the_restored_writedown(self):
        r = nrv.restore_on_return(1200, 1, 250, 1100)
        self.assertEqual((r.restored, r.pnl_credit), (100, 150))
        self.check(r, 1200, 250)

    def test_example_h_lower_value_records_an_additional_writedown(self):
        r = nrv.restore_on_return(1200, 1, 250, 800)
        self.assertEqual((r.restored, r.pnl_credit), (400, -150))
        self.check(r, 1200, 250)

    def test_example_i_value_above_cost_restores_nothing(self):
        r = nrv.restore_on_return(1200, 1, 250, 1500)
        self.assertEqual((r.restored, r.pnl_credit), (0, 250))
        self.check(r, 1200, 250)

    def test_no_valuation_in_force_restores_nothing(self):
        r = nrv.restore_on_return(1200, 1, 250, None)
        self.assertEqual((r.restored, r.pnl_credit), (0, 250))

    def test_restored_never_exceeds_the_historical_cost(self):
        self.assertEqual(nrv.restore_on_return(1200, 1, 0, 0).restored, 1200)
        self.assertEqual(nrv.restore_on_return(1200, 2, 0, 0).restored, 1200)

    def test_entry_always_balances(self):
        rng = random.Random(11)
        for _ in range(500):
            qty = rng.randint(1, 5)
            c = rng.randint(0, 9000)
            released = rng.randint(0, c)
            value = rng.choice([None, rng.randint(0, 4000)])
            self.check(nrv.restore_on_return(c, qty, released, value), c, released)


if __name__ == "__main__":
    unittest.main()
