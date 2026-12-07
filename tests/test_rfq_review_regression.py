"""Regression cases for bounded supplier comparison using the actual pricing calculator."""
import unittest
from unittest.mock import patch

from morv.core.rfq import QuoteLine, QuoteTerms
from morv.core.rfq_compare import Need, Offer, Pick, build_plan, search
from morv.infra.rfq_pricing import price_basket

TODAY = '2026-12-06'


def offer(i, qty, price=100000, **terms):
    line = QuoteLine(1, str(i), qty, price, offered_item_id=1, conformity='match')
    return Offer(i, i, str(i), QuoteTerms(price_mode='none', **terms), (line,), (i,))


class ReviewRegression(unittest.TestCase):
    def test_minimum_order_middle_quantities_are_searched(self):
        offers = [offer(i, 80, minimum_order=4000000) for i in range(1, 5)]
        needs = (Need(1, 1, 100),)
        valid = build_plan(needs, offers, [Pick(0, 0, 50), Pick(1, 0, 50)], price_basket, TODAY)
        result = search(needs, offers, price_basket, TODAY)
        self.assertIsNotNone(result.plan)
        self.assertTrue(result.plan.complete)
        self.assertEqual(result.plan.payable, valid.payable)
        self.assertFalse(result.proven)

    def test_cancel_before_expensive_preparation(self):
        offers = [offer(i, 20000) for i in range(1, 3)]
        with patch('morv.core.rfq_compare._ways', side_effect=AssertionError('counting after cancellation')):
            result = search((Need(1, 1, 20000),), offers, price_basket, TODAY, cancelled=lambda: True)
        self.assertEqual(result.stopped, 'cancelled')
        self.assertFalse(result.proven)
        self.assertEqual(result.examined, 0)

    def test_advisory_prefers_warning_free_plan_without_changing_historical_default(self):
        offers = [offer(1, 4, freight_scope='per_delivery', freight_amount=10000), offer(2, 4, 110000)]
        needs = (Need(1, 1, 4),)
        old = search(needs, offers, price_basket, TODAY)
        self.assertEqual(old.plan.payable, 410000)
        self.assertTrue(old.plan.warnings)
        result = search(needs, offers, price_basket, TODAY, prefer_warning_free=True)
        self.assertEqual(result.plan.payable, 440000)
        self.assertFalse(result.plan.warnings)
        warned = search(needs, offers[:1], price_basket, TODAY, prefer_warning_free=True)
        self.assertTrue(warned.plan.warnings)
