"""Commercial pricing reuses purchase arithmetic for taxes, tiers, conditional freight and cents."""
from dataclasses import replace
import unittest

from morv.core.rfq import Discount, OrderDiscount, QuantityPrice, QuoteLine, QuoteTerms, RfqError
from morv.infra.purchasing import PurchaseLine, compute_allocations, compute_line_taxes
from morv.infra.rfq_pricing import price_basket


class BasketPricingTest(unittest.TestCase):
    def line(self, price=10000, qty=10, **kw):
        return QuoteLine(1, "batch-a", qty, price, conformity="match", **kw)

    def test_financial_segments_keep_graduated_prices_and_conserve_calculator_totals(self):
        lines = (self.line(10000, 4, tier_mode='graduated', tiers=(QuantityPrice(3, 8000),),
                           discount=Discount('amount', 103), tax_rate_bp=1400, deductible=True),
                 replace(self.line(20000, 2, tax_rate_bp=500, deductible=False), request_line_id=2))
        for mode in ('inclusive', 'exclusive'):
            with self.subTest(mode=mode):
                price = price_basket(lines, QuoteTerms(price_mode=mode, freight_amount=101,
                                     freight_taxable=True, invoice_discount=Discount('amount', 99)), (4, 2))
                details = price.financial_lines
                self.assertEqual([(r.owner, r.qty, r.unit_price) for r in details],
                                 [(0, 2, 10000), (0, 2, 8000), (1, 2, 20000)])
                self.assertEqual(sum(r.line_discount for r in details), 103)
                self.assertEqual(sum(r.invoice_share for r in details), 99)
                self.assertEqual(sum(r.freight_share for r in details), 101)
                self.assertEqual(sum(r.tax for r in details), price.tax)
                self.assertEqual(sum(r.deductible_tax for r in details), price.deductible_tax)
                self.assertEqual(sum(r.economic for r in details), price.economic)
                self.assertEqual(sum(r.payable for r in details), price.payable)
                for owner, expected in enumerate(price.line_values):
                    rows = [r for r in details if r.owner == owner]
                    self.assertEqual(tuple(sum(getattr(r, key) for r in rows)
                                           for key in ('economic','payable','invoice_share','freight_share')), expected)

    def test_full_line_discount_can_be_offset_by_real_freight_as_in_purchase_engine(self):
        line = self.line(100, 1, discount=Discount("percent", 10000))
        terms = QuoteTerms(price_mode="none", freight_amount=100)
        expected = compute_allocations([PurchaseLine(1, 1, 100, line_discount=100)], 100, "qty", 0)
        self.assertEqual(expected[0].net_total, 100)
        self.assertEqual(price_basket((line,), terms, (1,)).economic, 100)

    def test_three_supplier_counterexample_reprices_freight(self):
        a = (self.line(100000, 4), replace(self.line(200000, 2), request_line_id=2))
        b = (self.line(105000, 4), replace(self.line(195000, 2), request_line_id=2))
        c = (self.line(98000, 4), replace(self.line(210000, 1), request_line_id=2))
        ta = QuoteTerms(price_mode="none", freight_amount=50000)
        tb = QuoteTerms(price_mode="none", freight_amount=30000, free_freight_at=600000)
        tc = QuoteTerms(price_mode="none", freight_amount=80000)
        self.assertEqual(price_basket(a, ta, (4, 2)).economic, 850000)
        self.assertEqual(price_basket(b, tb, (4, 2)).economic, 810000)
        split = price_basket(c, tc, (4, 0)).economic + price_basket(b, tb, (0, 2)).economic
        self.assertEqual(split, 892000)

    def test_inclusive_exclusive_and_non_deductible_are_distinct(self):
        exclusive = self.line(10000, 1, tax_rate_bp=1400, deductible=True)
        a = price_basket((exclusive,), QuoteTerms(price_mode="exclusive"), (1,))
        inclusive = replace(exclusive, unit_price=11400)
        b = price_basket((inclusive,), QuoteTerms(price_mode="inclusive"), (1,))
        self.assertEqual((a.economic, a.payable, a.tax), (10000, 11400, 1400))
        self.assertEqual((a.gross,a.discounts,a.before_tax),(10000,0,10000))
        self.assertEqual((a.economic, a.payable), (b.economic, b.payable))
        c = price_basket((replace(inclusive, deductible=False),), QuoteTerms(price_mode="inclusive"), (1,))
        self.assertEqual((c.economic, c.payable), (11400, 11400))

    def test_payable_preview_does_not_invent_deductibility_and_none_ignores_retained_metadata(self):
        from morv.infra.rfq_pricing import quote_amounts
        line = self.line(10000,2,tax_rate_bp=1400)
        terms = QuoteTerms(price_mode='exclusive',freight_amount=500)
        for mode, price in (('exclusive',10000),('inclusive',11400)):
            entry = replace(line,unit_price=price)
            basis = replace(terms,price_mode=mode)
            preview = quote_amounts((entry,),basis,(2,))
            self.assertEqual((preview.payable,preview.tax,preview.economic),(23300,2800,None))
            for deductible in (True,False):
                strict = price_basket((replace(entry,deductible=deductible),),basis,(2,))
                self.assertEqual(preview.payable,strict.payable)
            with self.assertRaises(RfqError):
                price_basket((entry,),basis,(2,))
        none = price_basket((replace(line,deductible=True),),QuoteTerms(price_mode='none'),(2,))
        self.assertEqual((none.payable,none.tax,none.economic),(20000,0,20000))
        self.assertIsNone(none.segments[0].input_tax_rate)
        self.assertIsNone(none.segments[0].input_tax_deductible)

    def test_unknown_price_or_tax_never_becomes_zero(self):
        for line, terms in ((self.line(None), QuoteTerms(price_mode="none")),
                            (self.line(), QuoteTerms()),
                            (self.line(), QuoteTerms(price_mode="exclusive"))):
            with self.subTest(line=line, terms=terms), self.assertRaises(RfqError):
                price_basket((line,), terms, (1,))

    def test_quantity_tiers_are_recomputed_for_selected_quantity(self):
        line = self.line(100, 10, tiers=(QuantityPrice(5, 80),))
        terms = QuoteTerms(price_mode="none")
        self.assertEqual(price_basket((line,), terms, (4,)).economic, 400)
        self.assertEqual(price_basket((line,), terms, (5,)).economic, 400)
        self.assertEqual(price_basket((replace(line, tier_mode="graduated"),), terms, (5,)).economic, 480)

    def test_order_discount_threshold_replaces_base_and_never_stacks_silently(self):
        terms = QuoteTerms(price_mode="none", invoice_discount=Discount("amount", 5),
                           order_tiers=(OrderDiscount(500, 5, Discount("percent", 1000)),))
        line = self.line(100, 10)
        self.assertEqual(price_basket((line,), terms, (4,)).economic, 395)
        self.assertEqual(price_basket((line,), terms, (5,)).economic, 450)

    def test_invoice_percent_base_is_explicit(self):
        line = self.line(10000, 1, discount=Discount("amount", 1000))
        terms = QuoteTerms(price_mode="none", invoice_discount=Discount("percent", 1000))
        self.assertEqual(price_basket((line,), terms, (1,)).economic, 8100)
        self.assertEqual(price_basket((line,), replace(terms, discount_basis="gross_price"), (1,)).economic, 8000)

    def test_manual_freight_requires_new_shares_when_quantities_change(self):
        line = self.line(100, 5, freight_share=100)
        terms = QuoteTerms(price_mode="none", freight_amount=100, freight_basis="manual")
        self.assertEqual(price_basket((line,), terms, (5,)).economic, 600)
        with self.assertRaisesRegex(RfqError, "تغيرت السلة"):
            price_basket((line,), terms, (4,))
        self.assertEqual(price_basket((line,), terms, (4,), manual_shares=(100,)).economic, 500)

    def test_minimum_order_and_invalid_quantities_refused(self):
        line = self.line(100, 10)
        with self.assertRaises(RfqError):
            price_basket((line,), QuoteTerms(price_mode="none", minimum_order=500), (4,))
        for quantities in ((11,), (-1,), (True,), (0,), ()):
            with self.subTest(quantities=quantities), self.assertRaises(RfqError):
                price_basket((line,), QuoteTerms(price_mode="none"), quantities)

    def test_purchase_arithmetic_parity_for_many_small_cent_values(self):
        for inclusive in (False, True):
            for cost in (3, 7, 101, 9999):
                lines = (self.line(cost, 3, tax_rate_bp=1400, deductible=True),
                         replace(self.line(cost + 1, 2, tax_rate_bp=500, deductible=False), request_line_id=2))
                terms = QuoteTerms(price_mode="inclusive" if inclusive else "exclusive", freight_amount=7,
                                   invoice_discount=Discount("amount", 1), freight_taxable=True)
                raw = [PurchaseLine(1, 3, cost, input_tax_rate=1400, input_tax_deductible=True),
                       PurchaseLine(2, 2, cost + 1, input_tax_rate=500, input_tax_deductible=False)]
                alloc = compute_allocations(raw, 7, "qty", 1)
                tax = compute_line_taxes(raw, alloc, tax_enabled=True, prices_tax_inclusive=inclusive,
                                        freight_taxable=True)
                result = price_basket(lines, terms, (3, 2))
                with self.subTest(inclusive=inclusive, cost=cost):
                    self.assertEqual(result.economic, sum(t.cost_amount for t in tax))
                    self.assertEqual(result.payable, sum(t.cost_amount + t.deductible_amount for t in tax))
                    self.assertEqual(sum(r[2] for r in result.line_values), 1)
                    self.assertEqual(sum(r[3] for r in result.line_values), 7)

    def test_unknown_conditions_and_per_delivery_are_not_silent(self):
        result = price_basket((self.line(),), QuoteTerms(price_mode="none", freight_scope="per_delivery",
                             unmodeled_conditions="يتطلب تأكيد المورد"), (1,))
        self.assertEqual(len(result.warnings), 2)

    def test_mixed_rate_inclusive_discount_and_freight_threshold_boundaries(self):
        lines = (self.line(11400, 1, tax_rate_bp=1400, deductible=True),
                 replace(self.line(10500, 1, tax_rate_bp=500, deductible=True), request_line_id=2))
        terms = QuoteTerms(price_mode="inclusive", freight_amount=2000, free_freight_at=20000)
        self.assertEqual(price_basket(lines, terms, (1, 1)).freight, 0)
        self.assertEqual(price_basket(lines, replace(terms, free_freight_at=20001), (1, 1)).freight, 2000)
        discounted = replace(terms, invoice_discount=Discount("percent", 1000))
        result = price_basket(lines, discounted, (1, 1))
        self.assertEqual((result.invoice_discount, result.freight), (2190, 2000))
        with self.assertRaises(RfqError):
            replace(discounted, discount_basis="after_line_ex_vat").validate()

    def test_large_basket_conserves_all_totals(self):
        lines = tuple(replace(self.line(1000 + i, 1), request_line_id=i + 1) for i in range(1000))
        terms = QuoteTerms(price_mode="none", freight_amount=10001, invoice_discount=Discount("amount", 5001))
        result = price_basket(lines, terms, (1,) * len(lines))
        self.assertEqual(result.economic, sum(line.unit_price for line in lines) + 5000)
        self.assertEqual(result.payable, result.economic)
        self.assertEqual(sum(row[2] for row in result.line_values), 5001)
        self.assertEqual(sum(row[3] for row in result.line_values), 10001)

    def test_rule_validation_and_amount_limits(self):
        for terms in (QuoteTerms(freight_taxable=1), QuoteTerms(tier_basis="after_order_ex_vat"),
                      QuoteTerms(order_tiers=(OrderDiscount(10, 5, Discount()), OrderDiscount(20, 2, Discount())))):
            with self.subTest(terms=terms), self.assertRaises(RfqError):
                terms.validate()
        for line in (self.line(0), self.line(-1), self.line(10**12, 10),
                     self.line(tiers=(QuantityPrice(5, 10), QuantityPrice(4, 5)))):
            with self.subTest(line=line), self.assertRaises(RfqError):
                price_basket((line,), QuoteTerms(price_mode="none"), (5,))
