"""The existing comparison search respects commercial alternatives and shared lot ceilings."""
from dataclasses import replace
import unittest

from morv.core.rfq import RfqError
from morv.core.rfq_compare import Pick, build_plan, search
from morv.infra.rfq_pricing import price_basket
from tests.test_rfq_compare import NEEDS, TODAY, line, offer


class CapacityTest(unittest.TestCase):
    def test_same_supplier_alternatives_cannot_be_assembled_into_a_full_order(self):
        offers = (replace(offer(1, 'A', line(1, 100, 4), None), alternative_group=7),
                  replace(offer(2, 'B', None, line(2, 100, 2)), alternative_group=7))
        with self.assertRaises(RfqError):
            build_plan(NEEDS, offers, (Pick(0, 0, 4), Pick(1, 0, 2)), price_basket, TODAY)
        found = search(NEEDS, offers, price_basket, TODAY)
        self.assertIsNone(found.plan)
        self.assertTrue(found.proven)
        independent = (offers[0], replace(offers[1], alternative_group=None))
        self.assertTrue(search(NEEDS, independent, price_basket, TODAY).plan.complete)

    def test_multiple_lots_share_the_actual_free_ceiling(self):
        first = offer(1, 'A', line(1, 100, 3), line(2, 100, 2))
        second = offer(2, 'B', line(1, 200, 4), line(2, 200, 2))
        first = replace(first, lines=(first.lines[0], replace(first.lines[0], lot_key='other'), first.lines[1]),
                        line_ids=(1, 2, 3), capacity_groups=((10, 3), (10, 3), (20, 2)))
        with self.assertRaises(RfqError):
            build_plan(NEEDS, (first,), (Pick(0, 0, 2), Pick(0, 1, 2)), price_basket, TODAY)
        found = search(NEEDS, (first, second), price_basket, TODAY)
        self.assertTrue(found.plan.complete)
        self.assertEqual(sum(p.qty for p in found.plan.picks if p.offer_index == 0 and p.line_index < 2), 3)
        self.assertEqual(found.plan.economic, 700)
