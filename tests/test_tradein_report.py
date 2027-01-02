"""Trade-in profitability report: new item margin, old item fate, returns, reversals, as-of cutoff."""
import os
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from morv.core import sales_rules as sales_rules_module
from morv.core.old_goods import TradeIn, deal_breakeven
from morv.core.sales_rules import Payment
from morv.infra import (installments, items, old_goods, profit_report, purchasing, reports, sale_returns, sales,
                        tax_settings, tradein_report, users)
from morv.infra.db.bootstrap import open_main_db
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn


class TradeinReportTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "o.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.acc = items.create(self.con, self.admin, items.Item(
            None, "accessory", "AC-001", "دعاسة أرضية", brand="Generic", price_retail=10000,
            price_wholesale=9000, price_super=8000)).id
        purchasing.post_invoice(self.con, self.admin, request_key="buy-key-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-09-01",
                                lines=[PurchaseLine(self.acc, 20, 6000)])
        self.n = 0

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def sell(self, price=7000, value=2000, cash=None):
        """A discounted sale (normal price 10,000, cost 6,000) settled partly by an old battery."""
        self.n += 1
        cash = price - value if cash is None else cash
        return sales.post_sale(
            self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.acc, 1, price)], payments=[Payment("cash", cash, received=cash)],
            trade_ins=[TradeIn("battery", "بطارية قديمة", 1, value)])

    def fund(self, amount):
        """A trade-in-free cash sale, only so the drawer can actually pay out a later full refund."""
        self.n += 1
        return sales.post_sale(self.con, self.admin, request_key=f"fund-{self.n:04d}", customer_id=None,
                               sale_date="2026-11-01", lines=[SaleLineIn(self.acc, 1, amount)],
                               payments=[Payment("cash", amount, received=amount)])

    def trade_in_id(self, sale_id):
        return self.con.execute("SELECT id FROM sale_trade_ins WHERE sale_id=?", (sale_id,)).fetchone()[0]

    def line_id(self, sale_id):
        return self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale_id,)).fetchone()[0]

    def resell(self, trade_in, price, day="2026-11-15"):
        self.n += 1
        return old_goods.sell(self.con, self.admin, request_key=f"resell-{self.n:04d}",
                              lines=[(trade_in, 1, price)], method="cash", sale_date=day)

    def row(self, sale_id, start="2026-11-01", end="2026-11-30"):
        return next(r for r in tradein_report.collect(self.con, start, end) if r.sale_id == sale_id)

    def test_new_item_profit_is_its_own_net_revenue_minus_cost_trade_in_not_double_counted(self):
        sale = self.sell(price=7000, value=2000)          # discounted to 7,000 for the trade-in; cost 6,000
        r = self.row(sale.id)
        self.assertEqual(r.revenue, 7000)
        self.assertEqual(r.cost, 6000)
        self.assertEqual(r.items_profit, 1000)               # the discount already shows up here, nowhere else
        self.assertEqual(r.received_value, 2000)
        self.assertEqual(r.collected_at_sale, 5000)
        self.assertEqual(r.remaining_value, 2000)          # untouched, still the full received value
        self.assertEqual(r.realized_old_profit, 0)
        self.assertEqual(r.invoice_profit, 1000)              # new profit alone; received value adds nothing
        self.assertIsNone(r.compensation_before_tax)           # a loss has not even been asked about yet: no loss

    def test_realized_profit_and_remaining_value_after_a_partial_resale(self):
        sale = self.sell(price=7000, value=2000)
        self.resell(self.trade_in_id(sale.id), 1800)       # sold for less than its received value
        r = self.row(sale.id)
        self.assertEqual(r.remaining_value, 0)             # the only unit received is now gone
        self.assertEqual(r.realized_old_profit, 1800 - 2000)
        self.assertEqual(r.invoice_profit, 1000 + (1800 - 2000))
        self.assertIsNone(r.compensation_before_tax)           # nothing left in stock: no figure is shown at all

    def test_compensation_is_the_breakeven_sale_price_only_while_stock_remains(self):
        sale = self.sell(price=5500, value=2000)           # new item alone already a 500 loss (cost 6,000)
        r = self.row(sale.id)
        self.assertEqual(r.items_profit, -500)
        self.assertEqual(r.remaining_value, 2000)
        self.assertEqual(r.compensation_before_tax, 2000 + 500)  # book value plus the open loss: the price to break even
        self.resell(self.trade_in_id(sale.id), 2500)        # sells for exactly that price: breakeven reached
        r = self.row(sale.id)
        self.assertEqual(r.remaining_value, 0)
        self.assertEqual(r.invoice_profit, 0)
        self.assertIsNone(r.compensation_before_tax)             # nothing left, whatever the outcome

    def test_a_resale_above_book_value_can_still_fall_short_the_gap_is_shown_as_a_fact(self):
        sale = self.sell(price=4000, value=2000)            # new item alone a 2,000 loss
        self.resell(self.trade_in_id(sale.id), 2400)         # sold above its 2,000 book value, still not enough
        r = self.row(sale.id)
        self.assertEqual(r.invoice_profit, (4000 - 6000) + (2400 - 2000))
        self.assertIsNone(r.compensation_before_tax)             # nothing left in stock to size a gap against

    def test_old_goods_sale_reversal_undoes_its_realized_profit_and_restores_remaining_value(self):
        sale = self.sell(price=7000, value=2000)
        resold = self.resell(self.trade_in_id(sale.id), 1800, day="2026-11-15")
        old_goods.reverse_sale(self.con, self.admin, request_key="rev-0001", sale_id=resold.id, reason="غلط")
        today = date.today().isoformat()                     # reverse_sale always dates itself today
        r = self.row(sale.id, end=max(today, "2026-11-30"))
        self.assertEqual(r.remaining_value, 2000)            # back on the shelf as if never sold
        self.assertEqual(r.realized_old_profit, 0)
        self.assertEqual(r.invoice_profit, 1000)

    def test_handling_value_keeps_the_old_item_trackable_handling_item_empties_it(self):
        self.fund(10000)                                     # so a full refund can actually be paid in cash
        kept = self.sell(price=7000, value=2000)
        sale_returns.post_return(self.con, self.admin, request_key="ret-value-0001", sale_id=kept.id,
                                 lines=[ReturnLineIn(self.line_id(kept.id), 1, "sound")], reason="إرجاع",
                                 return_date="2026-11-12", old_goods_handling="value")
        r = self.row(kept.id)
        self.assertEqual(r.remaining_value, 2000)            # the shop still holds the battery, unaffected

        self.fund(10000)
        given_back = self.sell(price=7000, value=2000)
        sale_returns.post_return(self.con, self.admin, request_key="ret-item-0001", sale_id=given_back.id,
                                 lines=[ReturnLineIn(self.line_id(given_back.id), 1, "sound")], reason="إرجاع",
                                 return_date="2026-11-12", old_goods_handling="item")
        r = self.row(given_back.id)
        self.assertEqual(r.remaining_value, 0)               # the customer took the physical item back
        self.assertEqual(r.received_value, 2000)             # the original settlement fact itself is unchanged

    def test_the_new_items_own_return_reduces_its_net_profit_without_touching_the_old_goods_side(self):
        self.fund(10000)
        sale = self.sell(price=7000, value=2000)
        sale_returns.post_return(self.con, self.admin, request_key="ret-sound-0001", sale_id=sale.id,
                                 lines=[ReturnLineIn(self.line_id(sale.id), 1, "sound")], reason="عيب تصنيع",
                                 return_date="2026-11-12", old_goods_handling="value")
        r = self.row(sale.id)
        self.assertEqual(r.revenue, 0)                   # the whole line came back
        self.assertEqual(r.cost, 0)
        self.assertEqual(r.remaining_value, 2000)            # the trade-in itself is a separate, untouched fact

    def test_a_later_resale_or_reversal_does_not_change_a_report_already_cut_off_at_its_own_end_date(self):
        sale = self.sell(price=7000, value=2000)
        self.resell(self.trade_in_id(sale.id), 1800, day="2026-11-20")
        r = self.row(sale.id, end="2026-11-18")              # cut off before the resale's own date
        self.assertEqual(r.remaining_value, 2000)
        self.assertEqual(r.realized_old_profit, 0)
        r = self.row(sale.id, end="2026-11-30")              # now the resale is in view
        self.assertEqual(r.remaining_value, 0)
        self.assertEqual(r.realized_old_profit, -200)

    def test_an_invoice_without_a_trade_in_has_no_old_goods_figures(self):
        sales.post_sale(self.con, self.admin, request_key="plain-0001", customer_id=None, sale_date="2026-11-10",
                        lines=[SaleLineIn(self.acc, 1, 10000)], payments=[Payment("cash", 10000, received=10000)])
        [r] = tradein_report.collect(self.con, "2026-11-01", "2026-11-30")
        self.assertEqual((r.has_trade_in, r.invoice_profit, r.received_value, r.compensation_before_tax),
                         (False, 4000, 0, None))
        self.assertEqual(tradein_report.collect(self.con, "2026-11-01", "2026-11-30", "with"), [])

    def test_report_builds_through_the_central_catalog_with_the_grand_total_row(self):
        self.sell(price=7000, value=2000)
        self.sell(price=5500, value=2000)
        table = reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30")
        self.assertEqual(table.rows[-1][0], "grand")
        for _kind, cells in table.rows:
            self.assertEqual(len(cells), len(table.headers))
        self.assertEqual(table.rows[-1][1][5], 1000 + -500)   # items profit column, summed
        self.assertIsNone(table.rows[-1][1][-1])              # compensation never summed into a number

    def test_several_trade_in_rows_on_one_invoice_aggregate_together(self):
        self.n += 1
        sale = sales.post_sale(
            self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.acc, 1, 7000)], payments=[Payment("cash", 3000, received=3000)],
            trade_ins=[TradeIn("battery", "بطارية 1", 1, 2000), TradeIn("battery", "بطارية 2", 1, 2000)])
        r = self.row(sale.id)
        self.assertEqual(r.received_value, 4000)             # both rows counted
        self.assertEqual(r.remaining_value, 4000)             # neither resold yet

    def test_one_trade_in_resold_across_two_separate_documents_on_different_dates(self):
        self.n += 1
        sale = sales.post_sale(
            self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.acc, 1, 7000)], payments=[Payment("cash", 3000, received=3000)],
            trade_ins=[TradeIn("battery", "بطاريتان قديمتان", 2, 4000)])  # 2 units, 2000 book value each
        trade_in = self.trade_in_id(sale.id)
        self.n += 1
        old_goods.sell(self.con, self.admin, request_key=f"resell-{self.n:04d}",
                       lines=[(trade_in, 1, 1800)], method="cash", sale_date="2026-11-12")  # first unit
        r = self.row(sale.id, end="2026-11-12")
        self.assertEqual(r.remaining_value, 2000)              # the second unit's own share, untouched
        self.assertEqual(r.realized_old_profit, 1800 - 2000)
        self.n += 1
        old_goods.sell(self.con, self.admin, request_key=f"resell-{self.n:04d}",
                       lines=[(trade_in, 1, 2200)], method="cash", sale_date="2026-11-20")  # second unit
        r = self.row(sale.id, end="2026-11-30")
        self.assertEqual(r.remaining_value, 0)
        self.assertEqual(r.realized_old_profit, (1800 - 2000) + (2200 - 2000))

    def test_a_resale_dated_exactly_on_the_reports_own_end_date_is_included(self):
        sale = self.sell(price=7000, value=2000)
        self.resell(self.trade_in_id(sale.id), 1800, day="2026-11-30")
        r = self.row(sale.id, end="2026-11-30")              # the cutoff is <=, not <
        self.assertEqual(r.remaining_value, 0)
        self.assertEqual(r.realized_old_profit, 1800 - 2000)

    def test_a_multi_line_old_goods_resale_document_splits_net_total_exactly(self):
        """money.allocate distributes the document's net_total across its lines by price with zero drift,
        however many lines or however they differ in price - unlike the per-line SQL integer division this
        report used before, whose error could grow by about a piaster per extra line in one document."""
        tax_settings.save(self.con, self.admin, tax_settings.TaxSettings(enabled=True, rate_bp=1400), "تفعيل")
        self.n += 1
        sale1 = sales.post_sale(
            self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.acc, 1, 7000)], payments=[Payment("cash", 5000, received=5000)],
            trade_ins=[TradeIn("battery", "بطارية قديمة", 1, 2000)], prices_tax_inclusive=True)
        self.n += 1
        sale2 = sales.post_sale(
            self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.acc, 1, 7000)], payments=[Payment("cash", 5000, received=5000)],
            trade_ins=[TradeIn("battery", "بطارية قديمة", 1, 2000)], prices_tax_inclusive=True)
        self.n += 1
        doc = old_goods.sell(self.con, self.admin, request_key=f"resell-multi-{self.n:04d}",
                             lines=[(self.trade_in_id(sale1.id), 1, 1000), (self.trade_in_id(sale2.id), 1, 999)],
                             method="cash", sale_date="2026-11-15")
        r1, r2 = self.row(sale1.id), self.row(sale2.id)
        true_net_total = self.con.execute(
            "SELECT net_total FROM old_goods_sales WHERE id=?", (doc.id,)).fetchone()[0]
        split_net_sum = (r1.realized_old_profit + 2000) + (r2.realized_old_profit + 2000)  # back out the two nets
        self.assertEqual(split_net_sum, true_net_total)                 # exact, not merely close

    def test_a_resale_document_mixing_an_out_of_range_invoice_still_splits_its_share_correctly(self):
        """The resale document's OTHER line belongs to an invoice outside this report's own date range
        ([2026-11-01, 2026-11-30]); it must still count as a basis for money.allocate's split, or the
        in-range line would be handed the whole document's net_total instead of its own fair share."""
        self.n += 1
        outside = sales.post_sale(
            self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None, sale_date="2026-10-01",
            lines=[SaleLineIn(self.acc, 1, 7000)], payments=[Payment("cash", 5000, received=5000)],
            trade_ins=[TradeIn("battery", "بطارية قديمة", 1, 2000)])
        inside = self.sell(price=7000, value=2000)
        self.n += 1
        old_goods.sell(self.con, self.admin, request_key=f"resell-mixed-{self.n:04d}",
                       lines=[(self.trade_in_id(outside.id), 1, 1000), (self.trade_in_id(inside.id), 1, 2000)],
                       method="cash", sale_date="2026-11-15")
        r = self.row(inside.id)                             # only the in-range invoice's row is reported at all
        self.assertEqual(r.realized_old_profit, 2000 - 2000)  # its own 2,000-of-3,000 share, not the whole 3,000
        self.assertEqual(r.remaining_value, 0)

    def test_tax_exclusive_resale_price_is_not_treated_as_already_including_tax(self):
        """An explicit tax-exclusive-price resale: old_goods.sell adds VAT on top instead of splitting it out
        of the entered price, so net_total equals the entered price exactly - and the report must show that,
        not the inclusive-price figure, for the same entered amount."""
        tax_settings.save(self.con, self.admin, tax_settings.TaxSettings(enabled=True, rate_bp=1400), "تفعيل")
        self.n += 1
        sale = sales.post_sale(
            self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.acc, 1, 7000)], payments=[Payment("cash", 5000, received=5000)],
            trade_ins=[TradeIn("battery", "بطارية قديمة", 1, 2000)], prices_tax_inclusive=True)
        self.n += 1
        doc = old_goods.sell(self.con, self.admin, request_key=f"resell-excl-{self.n:04d}",
                             lines=[(self.trade_in_id(sale.id), 1, 1800)], method="cash", sale_date="2026-11-15",
                             prices_tax_inclusive=False)
        net_total, total = self.con.execute(
            "SELECT net_total, total FROM old_goods_sales WHERE id=?", (doc.id,)).fetchone()
        self.assertEqual(net_total, 1800)                   # the entered price itself, untouched by VAT
        self.assertEqual(total, 1800 + round(1800 * 0.14))  # VAT added on top, not split out of it
        r = self.row(sale.id)
        self.assertEqual(r.realized_old_profit, net_total - 2000)  # the report must use net_total, not total

    def test_a_hand_back_dated_before_a_prior_resale_reversal_is_refused(self):
        self.fund(10000)
        sale = self.sell(price=7000, value=2000)
        trade_in = self.trade_in_id(sale.id)
        resold = self.resell(trade_in, 1800, day="2026-11-15")
        old_goods.reverse_sale(self.con, self.admin, request_key="rev-hb-0001", sale_id=resold.id, reason="غلط")
        with self.assertRaises(sale_returns.ReturnError):
            sale_returns.post_return(
                self.con, self.admin, request_key="ret-hb-0001", sale_id=sale.id,
                lines=[ReturnLineIn(self.line_id(sale.id), 1, "sound")], reason="إرجاع",
                return_date="2026-11-13",                 # before the reversal, dated "today" by reverse_sale
                old_goods_handling="item")
        today = date.today().isoformat()
        sale_returns.post_return(                          # on or after the reversal's own date: allowed
            self.con, self.admin, request_key="ret-hb-0002", sale_id=sale.id,
            lines=[ReturnLineIn(self.line_id(sale.id), 1, "sound")], reason="إرجاع",
            return_date=max(today, "2026-11-30"), old_goods_handling="item")
        r = self.row(sale.id, end=max(today, "2026-11-30"))
        self.assertEqual(r.remaining_value, 0)               # handed back physically, as of its own return date

    def test_breakeven_price_is_shown_before_and_including_tax(self):
        tax_settings.save(self.con, self.admin, tax_settings.TaxSettings(enabled=True, rate_bp=1400), "تفعيل")
        self.n += 1
        sale = sales.post_sale(
            self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.acc, 1, 5500)], payments=[Payment("cash", 4270, received=4270)],
            trade_ins=[TradeIn("battery", "بطارية قديمة", 1, 2000)], prices_tax_inclusive=False)
        r = self.row(sale.id)
        self.assertEqual(r.compensation_before_tax, 2500)
        self.assertEqual(r.compensation_with_tax, 2500 + round(2500 * 0.14))  # VAT added on top, not a judgment
        table = reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30")
        self.assertEqual(table.headers[-2], "التعادل قبل الضريبة")
        self.assertEqual(table.headers[-1], "التعادل شامل الضريبة")
        line = next(cells for kind, cells in table.rows if kind == "line")
        self.assertEqual(line[-2], r.compensation_before_tax)
        self.assertEqual(line[-1], r.compensation_with_tax)

    def test_tax_inclusive_breakeven_column_is_hidden_while_tax_is_disabled(self):
        self.sell(price=5500, value=2000)
        table = reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30")
        self.assertEqual(table.headers[-1], "التعادل قبل الضريبة")
        self.assertNotIn("التعادل شامل الضريبة", table.headers)

    def test_breakeven_price_gate_on_the_pure_rule_itself(self):
        """Unit-tests the central gate directly: quantity, not book value, decides whether a price is shown."""
        before_tax, with_tax = deal_breakeven(
            remaining_value=0, remaining_qty=1, new_profit=-500, realized_old_profit=0, rate_bp=1400)
        self.assertEqual(before_tax, 0 + 500)                # its (zero) book value plus the open loss
        self.assertEqual(with_tax, 500 + round(500 * 0.14))  # still computed; reports.py hides it when tax is off

    def test_breakeven_price_still_shows_when_a_reversed_partial_resale_left_book_value_at_zero(self):
        """A real, reachable divergence through the ordinary API, not a hypothetical: a trade-in row of qty=3
        worth only 1 piastre total means the FIRST partial resale's cost share rounds down to exactly 0 (floor
        division), so the second resale of the remaining 2 units takes the entire recorded value as its own
        cost. Reversing that first (already-costless) resale hands its 1 unit back to the shelf without
        restoring any value to go with it, since none was ever charged against it - leaving a unit physically
        present with a book value of zero. An earlier version of this report's design notes claimed this could
        never happen; it can, and the qty-based gate must still show the breakeven price here."""
        self.n += 1
        sale = sales.post_sale(
            self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.acc, 1, 5500)], payments=[Payment("cash", 5499, received=5499)],
            trade_ins=[TradeIn("battery", "بطارية تقريبًا بلا قيمة", 3, 1)])   # new item alone a 500 loss
        trade_in = self.trade_in_id(sale.id)
        # Both resold at exactly their own cost (1 piastre total split 0/1), so neither resale itself realizes
        # a profit or loss - only the new item's own 500 loss should end up driving the deficit below.
        first = old_goods.sell(self.con, self.admin, request_key="resell-zero-0001",
                               lines=[(trade_in, 1, 1)], method="cash", sale_date="2026-11-15")
        old_goods.sell(self.con, self.admin, request_key="resell-zero-0002",
                       lines=[(trade_in, 2, 1)], method="cash", sale_date="2026-11-16")
        old_goods.reverse_sale(self.con, self.admin, request_key="rev-zero-0001", sale_id=first.id, reason="غلط")
        today = date.today().isoformat()
        r = self.row(sale.id, end=max(today, "2026-11-30"))
        self.assertEqual(r.remaining_value, 0)               # the second resale's cost took all of the 1 piastre
        self.assertEqual(r.compensation_before_tax, 0 + 500)  # yet a unit remains, so the price is still shown

    def test_value_handling_refunds_the_whole_invoice_beside_what_was_paid(self):
        self.fund(10000)
        kept = self.sell(price=7000, value=2000)             # paid 5,000 cash; trade-in covers the other 2,000
        r = self.row(kept.id)
        self.assertEqual(r.collected_at_sale, 5000)
        self.assertEqual((r.collected_at_sale, r.refunded), (5000, 0))              # nothing returned yet
        sale_returns.post_return(self.con, self.admin, request_key="ret-nc-0001", sale_id=kept.id,
                                 lines=[ReturnLineIn(self.line_id(kept.id), 1, "sound")], reason="إرجاع",
                                 return_date="2026-11-12", old_goods_handling="value")
        r = self.row(kept.id)
        # "value" handling refunds the full 7,000 in cash (the shop keeps the old item instead of cash for its
        # share), so more comes back out than this invoice itself ever took in - refunds can go negative.
        self.assertEqual((r.collected_at_sale, r.refunded), (5000, 7000))

    def test_refunds_item_handling_refunds_only_the_cash_portion_of_the_invoice(self):
        self.fund(10000)
        given_back = self.sell(price=7000, value=2000)
        sale_returns.post_return(self.con, self.admin, request_key="ret-nc-0002", sale_id=given_back.id,
                                 lines=[ReturnLineIn(self.line_id(given_back.id), 1, "sound")], reason="إرجاع",
                                 return_date="2026-11-12", old_goods_handling="item")
        r = self.row(given_back.id)
        self.assertEqual(r.collected_at_sale, 5000)
        self.assertEqual((r.collected_at_sale, r.refunded), (5000, 5000))                 # the 2,000 trade-in share went back as the item itself

    def test_refunds_ignores_a_refund_dated_after_the_reports_own_end(self):
        self.fund(10000)
        sale = self.sell(price=7000, value=2000)             # paid 5,000 cash
        sale_returns.post_return(self.con, self.admin, request_key="ret-nc-0003", sale_id=sale.id,
                                 lines=[ReturnLineIn(self.line_id(sale.id), 1, "sound")], reason="إرجاع",
                                 return_date="2026-12-15", old_goods_handling="value")
        r = self.row(sale.id, end="2026-11-30")              # the refund is dated after this cutoff
        self.assertEqual((r.collected_at_sale, r.refunded), (5000, 0))              # unaffected - as of end, nothing was refunded yet
        r = self.row(sale.id, end="2026-12-31")              # now the refund is in view
        self.assertEqual((r.collected_at_sale, r.refunded), (5000, 7000))

    def test_refunds_aggregates_two_separate_return_documents_on_one_invoice(self):
        self.n += 1
        sale = sales.post_sale(
            self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.acc, 2, 5000)], payments=[Payment("cash", 8000, received=8000)],
            trade_ins=[TradeIn("battery", "بطارية قديمة", 1, 2000)])            # 2 units @5,000; paid 8,000 cash
        self.fund(10000)
        line = self.line_id(sale.id)
        sale_returns.post_return(self.con, self.admin, request_key="ret-nc-multi-0001", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="إرجاع",
                                 return_date="2026-11-12", old_goods_handling="value")
        sale_returns.post_return(self.con, self.admin, request_key="ret-nc-multi-0002", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="إرجاع",
                                 return_date="2026-11-20", old_goods_handling="value")
        # Cross-check against the ledger directly, rather than hand-deriving old_goods.return_share's own
        # per-return proration, to prove the two return documents are genuinely summed, not just the last one.
        codes = tuple(set(sales_rules_module.PAYMENT_ACCOUNT.values()))
        refunded = self.con.execute(
            f"SELECT sum(jl.credit) FROM sale_returns r JOIN journal_lines jl ON jl.entry_id = r.journal_entry_id "
            f"AND jl.account_code IN ({','.join('?' * len(codes))}) WHERE r.sale_id=?",
            (*codes, sale.id)).fetchone()[0]
        r = self.row(sale.id)
        self.assertEqual((r.collected_at_sale, r.refunded), (8000, refunded))

    def test_report_is_denied_to_a_user_without_cost_visibility(self):
        clerk = users.create_user(self.con, self.admin, "clerk1", "موظف", "Clerk12345", "cashier")
        users.set_permission(self.con, self.admin, clerk.id, "reports.view", True)
        self.sell(price=7000, value=2000)
        with self.assertRaises(reports.ReportError):
            reports.build_for(self.con, clerk, "tradein_profitability", "2026-11-01", "2026-11-30")


class InvoiceProfitabilityTest(unittest.TestCase):
    """Every sale kind side by side, against hand-worked figures: one unit costs 6,000, no tax."""

    setUp, tearDown = TradeinReportTest.setUp, TradeinReportTest.tearDown
    line_id, trade_in_id = TradeinReportTest.line_id, TradeinReportTest.trade_in_id

    def post(self, qty, price, payments, customer=None, trade_ins=()):
        self.n += 1
        return sales.post_sale(
            self.con, self.admin, request_key=f"inv-key-{self.n:04d}", customer_id=customer, sale_date="2026-11-10",
            lines=[SaleLineIn(self.acc, qty, price)], payments=payments, trade_ins=list(trade_ins))

    def give_back(self, sale, qty, key, day="2026-11-12", con=None, method=None):
        con = con or self.con
        sale_returns.post_return(con, self.admin, request_key=key, sale_id=sale.id,
                                 lines=[ReturnLineIn(self.line_id(sale.id), qty, "sound")], reason="إرجاع",
                                 return_date=day, refund_method=method)

    def mixed_book(self):
        cust = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit, national_id, address) VALUES "
            "('عميل وهمي','عميل وهمي','01000000011',500000,'29001011234567','عنوان وهمي') RETURNING id").fetchone()[0]
        cash = self.post(1, 10000, [Payment("cash", 10000, received=10000)])
        credit = self.post(1, 9000, [Payment("credit", 9000)], cust)
        instalment = self.post(1, 12000, [Payment("installment", 12000)], cust)
        installments.post_contract(
            self.con, self.admin, request_key="contract-0001", sale_id=instalment.id, down=2000, rate_bp=2000,
            months=6, first_due="2026-12-10", national_id="29001011234567", down_method="cash",
            contract_date="2026-11-10")
        split = self.post(2, 8000, [Payment("cash", 6000, received=6000), Payment("credit", 10000)], cust)
        exchange = self.post(1, 7000, [Payment("cash", 5000, received=5000)],
                             trade_ins=[TradeIn("battery", "بطارية قديمة", 1, 2000)])
        old_goods.sell(self.con, self.admin, request_key="old-sale-0001",
                       lines=[(self.trade_in_id(exchange.id), 1, 2600)], method="cash", sale_date="2026-11-15")
        return cash, credit, instalment, split, exchange

    def figures(self, exchange="all", start="2026-11-01", end="2026-11-30"):
        return [(r.number, r.revenue, r.cost, r.invoice_profit, r.collected_at_sale, r.refunded)
                for r in tradein_report.collect(self.con, start, end, exchange)]

    def balance(self, account):
        return self.con.execute("SELECT coalesce(sum(credit - debit), 0) FROM journal_lines WHERE account_code=?",
                                (account,)).fetchone()[0]

    def item_report_profit(self, start, end):
        return sum(f.profit for f in profit_report.collect(self.con, start, end, "item").values())

    def test_every_sale_kind_matches_the_hand_figures_the_ledger_and_the_item_report(self):
        cash, credit, instalment, split, exchange = self.mixed_book()
        self.assertEqual(self.figures(), [
            (cash.number, 10000, 6000, 4000, 10000, 0),
            (credit.number, 9000, 6000, 3000, 0, 0),
            (instalment.number, 12000, 6000, 6000, 0, 0),      # the contract's 2,000 down is not on the invoice
            (split.number, 16000, 12000, 4000, 6000, 0),
            (exchange.number, 7000, 6000, 1600, 5000, 0)])     # items 1,000 + old battery 2,600 - 2,000
        grand = reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30").rows[-1][1]
        self.assertEqual(grand[3:12], (54000, 36000, 18000, 2000, 0, 600, 18600, 21000, 0))
        self.assertEqual(self.item_report_profit("2026-11-01", "2026-11-30"), 18000)
        self.assertEqual(self.balance("4160") + self.balance("5170"), 18000)
        self.assertEqual(self.balance("4150") + self.balance("5130"), 600)

    def test_the_exchange_filter_splits_the_invoices_without_overlap(self):
        exchange = self.mixed_book()[-1]
        self.assertEqual([r[0] for r in self.figures("with")], [exchange.number])
        self.assertEqual(sorted(self.figures("with") + self.figures("without")), sorted(self.figures()))
        plain = reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30", "without")
        self.assertFalse([h for h in plain.headers if "القديم" in h or "التعادل" in h])
        self.assertEqual(plain.rows[-1][1][6], 17000)          # displayed invoices' profit only
        with self.assertRaises(reports.ReportError):
            reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30", "bogus")

    def test_old_goods_cells_are_blank_on_invoices_that_took_none(self):
        self.mixed_book()
        table = reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30")
        at = table.headers.index("ربح القديم المباع")
        self.assertEqual([cells[at] for kind, cells in table.rows if kind == "line"], [None] * 4 + [600])

    def test_returns_reduce_their_invoice_and_a_credit_share_is_not_money_paid_back(self):
        _cash, credit, _instalment, split, _exchange = self.mixed_book()
        self.give_back(credit, 1, "ret-credit-0001")
        self.give_back(split, 1, "ret-split-0001", method="cash")
        rows = {r[0]: r[1:] for r in self.figures()}
        self.assertEqual(rows[credit.number], (0, 0, 0, 0, 0))
        self.assertEqual(rows[split.number][:4], (8000, 6000, 2000, 6000))
        self.assertEqual(rows[split.number][4], -self.balance_of_return(split, "1110"))
        self.assertEqual(sum(r[2] - (600 if r[1] == 6000 and r[3] == 5000 else 0) for r in rows.values()),
                         self.item_report_profit("2026-11-01", "2026-11-30"))

    def balance_of_return(self, sale, account):
        return self.con.execute(
            "SELECT coalesce(sum(jl.debit - jl.credit), 0) FROM sale_returns r JOIN journal_lines jl "
            "ON jl.entry_id = r.journal_entry_id WHERE r.sale_id=? AND jl.account_code=?",
            (sale.id, account)).fetchone()[0]

    def test_a_later_return_is_the_whole_difference_from_the_item_report_of_its_own_period(self):
        cash = self.post(1, 10000, [Payment("cash", 10000, received=10000)])
        self.give_back(cash, 1, "ret-late-0001", day="2026-12-05")
        self.assertEqual(self.figures()[0][3], 4000)                       # cut off before the return
        self.assertEqual(self.figures(end="2026-12-31")[0][3], 0)          # the invoice carries it once known
        self.assertEqual(self.figures(start="2026-12-01", end="2026-12-31"), [])
        self.assertEqual(self.item_report_profit("2026-12-01", "2026-12-31"), -4000)

    def test_a_return_committed_while_the_report_reads_cannot_split_its_figures(self):
        sale = self.post(1, 10000, [Payment("cash", 10000, received=10000)])
        writer = open_main_db(self.dir / "o.db")
        real = tradein_report._cash_figures

        def commit_then_read(con, start, end):
            self.give_back(sale, 1, "ret-race-0001", con=writer)
            return real(con, start, end)

        try:
            with mock.patch.object(tradein_report, "_cash_figures", commit_then_read):
                table = reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30")
        finally:
            writer.close()
        cells = table.rows[0][1]
        self.assertEqual((cells[3], cells[-4], cells[-2]), (10000, 4000, 0))      # all from before it
        after = self.figures()[0]
        self.assertEqual((after[1], after[5]), (0, 10000))

    def test_hand_backs_and_resale_reversals_dated_after_the_end_leave_an_earlier_report_alone(self):
        given_back = self.post(1, 7000, [Payment("cash", 5000, received=5000)],
                               trade_ins=[TradeIn("battery", "بطارية أولى", 1, 2000)])
        resold = self.post(1, 7000, [Payment("cash", 5000, received=5000)],
                           trade_ins=[TradeIn("battery", "بطارية ثانية", 1, 2000)])
        document = old_goods.sell(self.con, self.admin, request_key="old-sale-late",
                                  lines=[(self.trade_in_id(resold.id), 1, 2600)], method="cash",
                                  sale_date="2026-11-15")
        today = date.today().isoformat()
        later = max(today, "2026-12-31")
        sale_returns.post_return(self.con, self.admin, request_key="ret-late-item", sale_id=given_back.id,
                                 lines=[ReturnLineIn(self.line_id(given_back.id), 1, "sound")], reason="إرجاع",
                                 return_date="2026-12-15", old_goods_handling="item")
        old_goods.reverse_sale(self.con, self.admin, request_key="rev-late-0001", sale_id=document.id, reason="غلط")
        cut = lambda end: [(r.remaining_value, r.realized_old_profit)
                           for r in tradein_report.collect(self.con, "2026-11-01", end)]
        reversal = self.con.execute("SELECT reversal_date FROM old_goods_sale_reversals").fetchone()[0]
        self.assertGreater(reversal, "2026-11-30")
        self.assertEqual(cut("2026-11-30"), [(2000, 0), (0, 600)])
        self.assertEqual(cut(later), [(0, 0), (2000, 0)])

    def test_the_refunded_total_adds_across_invoices_and_old_cells_stay_blank_without_a_trade_in(self):
        first = self.post(1, 10000, [Payment("cash", 10000, received=10000)])
        second = self.post(1, 9000, [Payment("cash", 9000, received=9000)])
        self.give_back(first, 1, "ret-sum-0001")
        self.give_back(second, 1, "ret-sum-0002")
        table = reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30")
        at = table.headers.index
        self.assertEqual(table.rows[-1][1][at("المردود للعميل")], 19000)
        for header in ("قيمة القديم المستلم", "قيمة القديم المتبقي", "ربح القديم المباع"):
            self.assertEqual([cells[at(header)] for kind, cells in table.rows if kind == "line"], [None, None], header)
