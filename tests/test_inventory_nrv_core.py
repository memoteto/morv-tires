"""P07 stage 1: NRV core rules reproduce the approved numeric examples and keep their invariants."""
import random
import unittest

from datetime import date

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


def consume(cost, writedown, qty, takes):
    """Sequential consumption exactly as issue will do it: FIFO slice_cost, then the coupled writedown."""
    c_rem, w_rem, q_rem, parts = cost, writedown, qty, []
    for take in takes:
        c = costing.slice_cost(c_rem, q_rem, take)
        w = nrv.writedown_part(w_rem, c_rem, 0, c)
        parts.append((c, w))
        c_rem, w_rem, q_rem = c_rem - c, w_rem - w, q_rem - take
    return parts, (c_rem, w_rem)


def give_back(cost, writedown, qty, takes):
    """Returns of one allocation: the existing cumulative take_units for cost, coupled writedown."""
    c_rem, w_rem, done, before, parts = cost, writedown, 0, 0, []
    for take in takes:
        c = costing.take_units([("a", qty, cost)], done, take)[0][2]
        w = nrv.writedown_part(writedown, cost, before, c)
        parts.append((c, w))
        c_rem, w_rem, done, before = c_rem - c, w_rem - w, done + take, before + c
    return parts, (c_rem, w_rem)


class WritedownPartTest(unittest.TestCase):
    def test_example_b_selling_one_of_four_releases_250(self):
        c = costing.slice_cost(4800, 4, 1)
        self.assertEqual((c, nrv.writedown_part(1000, 4800, 0, c)), (1200, 250))

    def test_example_d_rounding_goes_to_the_last_unit(self):
        parts, rest = consume(1001, 101, 3, [2, 1])
        self.assertEqual(parts, [(667, 67), (334, 34)])
        self.assertEqual(rest, (0, 0))

    def test_reported_case_c10003_w10002_q5_never_gives_a_negative_net(self):
        parts, rest = give_back(10003, 10002, 5, [1, 1, 1, 1, 1])
        self.assertEqual(parts[2][0], 2000)                       # the cost part is unchanged (FIFO rule kept)
        self.assertTrue(all(w <= c for c, w in parts), parts)
        self.assertEqual((sum(c for c, _ in parts), sum(w for _, w in parts), rest), (10003, 10002, (0, 0)))

    def test_reported_case_with_two_already_returned_then_one(self):
        parts, _ = give_back(10003, 10002, 5, [2, 1])
        self.assertLessEqual(parts[1][1], parts[1][0])

    def test_full_consumption_takes_everything_and_zero_writedown_stays_zero(self):
        self.assertEqual(nrv.writedown_part(101, 1001, 0, 1001), 101)
        self.assertEqual(nrv.writedown_part(0, 1001, 0, 400), 0)
        self.assertEqual(nrv.writedown_part(0, 0, 0, 0), 0)

    def test_full_writedown_follows_the_cost_exactly(self):
        for c in (0, 1, 7, 4999):
            self.assertEqual(nrv.writedown_part(5000, 5000, 0, c), c)

    def test_mixed_cost_layers_release_per_layer_not_by_item_average(self):
        # example e: (2 x 1000) has no writedown, (2 x 1300) has 400; selling 3 units takes 2 + 1
        first, _ = consume(2000, 0, 2, [2])
        second, _ = consume(2600, 400, 2, [1])
        self.assertEqual((first, second), ([(2000, 0)], [(1300, 200)]))

    def test_partial_returns_repeated_add_up_to_the_release(self):
        parts, rest = give_back(1334, 67, 2, [1, 1])
        self.assertEqual((sum(w for _, w in parts), rest), (67, (0, 0)))

    def test_rejects_inconsistent_input(self):
        for bad in ((101, 100, 0, 50), (10, 100, 60, 41), (-1, 100, 0, 50), (10.0, 100, 0, 50)):
            with self.assertRaises(nrv.NrvError):
                nrv.writedown_part(*bad)

    def test_property_sequences_keep_each_part_bounded_and_totals_exact(self):
        rng = random.Random(13)
        for _ in range(3000):
            qty = rng.randint(1, 9)
            cost = rng.choice([rng.randint(0, 40), rng.randint(0, 20000), 10003])
            writedown = rng.choice([cost, max(0, cost - 1), rng.randint(0, cost)])
            takes, left = [], qty
            while left:
                t = rng.randint(1, left)
                takes.append(t)
                left -= t
            for run in (consume, give_back):
                parts, rest = run(cost, writedown, qty, takes)
                self.assertTrue(all(0 <= w <= c for c, w in parts), (run.__name__, cost, writedown, qty, takes, parts))
                self.assertEqual((sum(c for c, _ in parts), sum(w for _, w in parts), rest),
                                 (cost, writedown, (0, 0)), (run.__name__, cost, writedown, qty, takes))


class RestoreOnReturnTest(unittest.TestCase):
    def check(self, result, c, released):
        # entry: Dr 1410 c [+ Dr 5150 if negative] = Cr COGS (c - released) + Cr 1490 restored [+ Cr 5150 if positive]
        debit = c + max(0, -result.pnl_credit)
        credit = (c - released) + result.restored + max(0, result.pnl_credit)
        self.assertEqual(debit, credit)

    def test_example_f_same_value_restores_the_released_amount(self):
        r = nrv.restore_on_return(1200, 1, 250, nrv.Valuation(950, True))
        self.assertEqual((r.restored, r.pnl_credit, r.needs_revaluation), (250, 0, False))
        self.check(r, 1200, 250)

    def test_example_g_improved_value_reduces_the_restored_writedown(self):
        r = nrv.restore_on_return(1200, 1, 250, nrv.Valuation(1100, True))
        self.assertEqual((r.restored, r.pnl_credit), (100, 150))
        self.check(r, 1200, 250)

    def test_example_h_lower_value_records_an_additional_writedown(self):
        r = nrv.restore_on_return(1200, 1, 250, nrv.Valuation(800, True))
        self.assertEqual((r.restored, r.pnl_credit), (400, -150))
        self.check(r, 1200, 250)

    def test_example_i_current_value_above_cost_restores_nothing(self):
        r = nrv.restore_on_return(1200, 1, 250, nrv.Valuation(1500, True))
        self.assertEqual((r.restored, r.pnl_credit, r.needs_revaluation), (0, 250, False))
        self.check(r, 1200, 250)

    def test_missing_valuation_with_a_release_is_never_taken_as_an_improvement(self):
        r = nrv.restore_on_return(1200, 1, 250, None)
        self.assertEqual((r.restored, r.pnl_credit, r.needs_revaluation), (250, 0, True))
        self.check(r, 1200, 250)

    def test_missing_valuation_without_a_release_needs_nothing(self):
        r = nrv.restore_on_return(1200, 1, 0, None)
        self.assertEqual((r.restored, r.pnl_credit, r.needs_revaluation), (0, 0, False))

    def test_stale_valuation_never_books_a_gain_but_flags_revaluation(self):
        r = nrv.restore_on_return(1200, 1, 250, nrv.Valuation(1100, False))
        self.assertEqual((r.restored, r.pnl_credit, r.needs_revaluation), (250, 0, True))
        self.check(r, 1200, 250)

    def test_stale_valuation_never_books_a_loss_either_decision_s3(self):
        r = nrv.restore_on_return(1200, 1, 250, nrv.Valuation(800, False))
        self.assertEqual((r.restored, r.pnl_credit, r.needs_revaluation), (250, 0, True))
        self.check(r, 1200, 250)

    def test_stale_valuation_without_a_release_restores_nothing_and_still_asks(self):
        r = nrv.restore_on_return(1200, 1, 0, nrv.Valuation(100, False))
        self.assertEqual((r.restored, r.pnl_credit, r.needs_revaluation), (0, 0, True))

    def test_restored_never_exceeds_the_historical_cost(self):
        self.assertEqual(nrv.restore_on_return(1200, 1, 0, nrv.Valuation(0, True)).restored, 1200)
        self.assertEqual(nrv.restore_on_return(1200, 2, 0, nrv.Valuation(0, True)).restored, 1200)

    def test_release_above_the_returned_cost_is_rejected(self):
        with self.assertRaises(nrv.NrvError):
            nrv.restore_on_return(100, 1, 101, nrv.Valuation(10, True))

    def test_entry_always_balances_and_only_a_current_valuation_changes_the_result(self):
        rng = random.Random(11)
        for _ in range(1000):
            qty = rng.randint(1, 5)
            c = rng.randint(0, 9000)
            released = rng.randint(0, c)
            state = rng.choice([None, nrv.Valuation(rng.randint(0, 4000), True),
                                nrv.Valuation(rng.randint(0, 4000), False)])
            r = nrv.restore_on_return(c, qty, released, state)
            self.check(r, c, released)
            self.assertTrue(0 <= r.restored <= c)
            if state is None or not state.current:
                self.assertEqual((r.restored, r.pnl_credit), (released, 0), (c, released, state, r))


class ZeroQuantityTest(unittest.TestCase):
    """The layer tables forbid a zero quantity with positive cost (and the reverse); the core refuses it too."""

    def test_positive_cost_with_zero_quantity_is_refused_not_fully_written_down(self):
        with self.assertRaises(nrv.NrvError):
            nrv.target_writedown(500, 0, 100)
        with self.assertRaises(nrv.NrvError):
            nrv.writedown_delta(500, 0, 0, 100)

    def test_positive_quantity_with_zero_cost_is_refused(self):
        with self.assertRaises(nrv.NrvError):
            nrv.target_writedown(0, 3, 100)

    def test_an_empty_layer_has_nothing_to_write_down(self):
        self.assertEqual(nrv.target_writedown(0, 0, 100), 0)
        self.assertEqual(nrv.writedown_delta(0, 0, 0, 0), 0)
        self.assertEqual(nrv.writedown_part(0, 0, 0, 0), 0)

    def test_a_return_of_zero_units_is_refused(self):
        with self.assertRaises(nrv.NrvError):
            nrv.restore_on_return(0, 0, 0, None)
        with self.assertRaises(nrv.NrvError):
            nrv.restore_on_return(500, 0, 100, nrv.Valuation(10, True))

    def test_consuming_the_whole_layer_leaves_zero_cost_and_zero_writedown(self):
        parts, rest = consume(1001, 101, 3, [3])
        self.assertEqual((parts, rest), ([(1001, 101)], (0, 0)))
        self.assertEqual(nrv.target_writedown(*rest[:1], 0, 50), 0)


def compositions(qty):
    for mask in range(1 << (qty - 1)):
        run, parts = 1, []
        for bit in range(qty - 1):
            if mask >> bit & 1:
                parts.append(run)
                run = 1
            else:
                run += 1
        parts.append(run)
        yield parts


class ReturnFragmentationTest(unittest.TestCase):
    """Splitting the same returns differently (for example across periods) must not move the money."""

    def prefixes(self, cost, writedown, qty, takes):
        parts, _ = give_back(cost, writedown, qty, takes)
        out, c_sum, w_sum, units = {}, 0, 0, 0
        for take, (c, w) in zip(takes, parts, strict=True):
            units, c_sum, w_sum = units + take, c_sum + c, w_sum + w
            out[units] = (c_sum, w_sum)
        return out

    def test_every_split_gives_the_same_writedown_at_every_common_point(self):
        for cost, writedown, qty in ((10003, 10002, 5), (1334, 67, 2), (1001, 101, 3), (9999, 4321, 7), (7, 6, 4)):
            runs = [self.prefixes(cost, writedown, qty, p) for p in compositions(qty)]
            for units in range(1, qty + 1):
                seen = {run[units] for run in runs if units in run}
                self.assertEqual(len(seen), 1, (cost, writedown, qty, units, seen))

    def test_each_period_total_stays_within_half_a_piaster_of_the_exact_share(self):
        rng = random.Random(5)
        for _ in range(400):
            qty = rng.randint(2, 8)
            cost = rng.choice([rng.randint(qty, 30000), 10003])
            writedown = rng.choice([cost, cost - 1, rng.randint(0, cost)])
            for takes in compositions(qty):
                for c_sum, w_sum in self.prefixes(cost, writedown, qty, takes).values():
                    self.assertLessEqual(w_sum, c_sum)
                    exact_twice = 2 * writedown * c_sum
                    self.assertLessEqual(abs(2 * w_sum * cost - exact_twice), cost, (cost, writedown, qty, takes))

    def test_three_periods_with_different_splits_end_with_the_same_total(self):
        cost, writedown, qty = 10003, 10002, 5
        period_one_two_units = self.prefixes(cost, writedown, qty, [1, 1, 3])
        period_one_two_units_b = self.prefixes(cost, writedown, qty, [2, 1, 2])
        self.assertEqual(period_one_two_units[2], period_one_two_units_b[2])
        self.assertEqual(period_one_two_units[5], (cost, writedown))
        self.assertEqual(period_one_two_units_b[5], (cost, writedown))


class ValidityTest(unittest.TestCase):
    def test_default_is_thirty_days_from_the_valuation_date(self):
        self.assertEqual(nrv.REVIEW_DAYS_DEFAULT, 30)
        start = date(2026, 11, 1)
        self.assertTrue(nrv.is_current(start, start))
        self.assertTrue(nrv.is_current(start, date(2026, 12, 1)))        # day 30
        self.assertFalse(nrv.is_current(start, date(2026, 12, 2)))       # day 31

    def test_limit_is_adjustable(self):
        start = date(2026, 11, 1)
        self.assertTrue(nrv.is_current(start, date(2026, 12, 15), review_days=60))
        self.assertFalse(nrv.is_current(start, date(2026, 11, 9), review_days=7))
        self.assertTrue(nrv.is_current(start, start, review_days=0))

    def test_a_return_before_the_valuation_date_is_refused(self):
        with self.assertRaises(nrv.NrvError):
            nrv.is_current(date(2026, 11, 10), date(2026, 11, 9))


class RestoredWritedownFragmentationTest(unittest.TestCase):
    """The writedown restored by a return must not depend on how the returns are split."""

    def run_split(self, cost, released, qty, takes, valuation):
        done = before = 0
        restored = pnl = 0
        trail = []
        for take in takes:
            c = costing.take_units([("a", qty, cost)], done, take)[0][2]
            r = nrv.writedown_part(released, cost, before, c)
            out = nrv.restore_on_return(c, take, r, valuation)
            restored, pnl = restored + out.restored, pnl + out.pnl_credit
            done, before = done + take, before + c
            trail.append((done, restored, pnl))
        return restored, pnl, {u: (a, b) for u, a, b in trail}

    def test_missing_and_stale_valuations_restore_exactly_the_release_for_every_split(self):
        for cost, released, qty in ((10003, 10002, 5), (1334, 67, 2), (9999, 4321, 7), (7, 6, 4)):
            for state in (None, nrv.Valuation(5, False), nrv.Valuation(10**6, False)):
                trails = [self.run_split(cost, released, qty, p, state) for p in compositions(qty)]
                for restored, pnl, _ in trails:
                    self.assertEqual((restored, pnl), (released, 0))
                for units in range(1, qty + 1):
                    seen = {t[2][units] for t in trails if units in t[2]}
                    self.assertEqual(len(seen), 1, (cost, released, qty, units, state, seen))

    def test_current_valuation_totals_do_not_depend_on_the_split(self):
        rng = random.Random(17)
        for _ in range(300):
            qty = rng.randint(2, 7)
            cost = rng.randint(qty, 30000)
            released = rng.randint(0, cost)
            state = nrv.Valuation(rng.randint(0, 6000), True)
            totals = {self.run_split(cost, released, qty, p, state)[:2] for p in compositions(qty)}
            self.assertEqual(len(totals), 1, (cost, released, qty, state, totals))


if __name__ == "__main__":
    unittest.main()
