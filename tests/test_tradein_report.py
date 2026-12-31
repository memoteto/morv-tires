"""Trade-in profitability report: new item margin, old item fate, returns, reversals, as-of cutoff."""
import os
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path

from morv.core.old_goods import TradeIn
from morv.core.sales_rules import Payment
from morv.infra import items, old_goods, purchasing, reports, sale_returns, sales, tradein_report, users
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
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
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
        self.assertEqual(r.new_revenue, 7000)
        self.assertEqual(r.new_cost, 6000)
        self.assertEqual(r.new_profit, 1000)               # the discount already shows up here, nowhere else
        self.assertEqual(r.received_value, 2000)
        self.assertEqual(r.cash_paid, 5000)
        self.assertEqual(r.remaining_value, 2000)          # untouched, still the full received value
        self.assertEqual(r.realized_old_profit, 0)
        self.assertEqual(r.deal_profit, 1000)              # new profit alone; received value adds nothing
        self.assertIsNone(r.compensation_needed)           # a loss has not even been asked about yet: no loss

    def test_realized_profit_and_remaining_value_after_a_partial_resale(self):
        sale = self.sell(price=7000, value=2000)
        self.resell(self.trade_in_id(sale.id), 1800)       # sold for less than its received value
        r = self.row(sale.id)
        self.assertEqual(r.remaining_value, 0)             # the only unit received is now gone
        self.assertEqual(r.realized_old_profit, 1800 - 2000)
        self.assertEqual(r.deal_profit, 1000 + (1800 - 2000))
        self.assertIsNone(r.compensation_needed)           # nothing left in stock: no figure is shown at all

    def test_compensation_is_the_gap_to_zero_only_while_stock_remains(self):
        sale = self.sell(price=5500, value=2000)           # new item alone already a 500 loss (cost 6,000)
        r = self.row(sale.id)
        self.assertEqual(r.new_profit, -500)
        self.assertEqual(r.remaining_value, 2000)
        self.assertEqual(r.compensation_needed, 500)        # exactly enough revenue, beyond book value, to reach 0
        self.resell(self.trade_in_id(sale.id), 2500)        # sells for 500 over its book value: breakeven reached
        r = self.row(sale.id)
        self.assertEqual(r.remaining_value, 0)
        self.assertEqual(r.deal_profit, 0)
        self.assertIsNone(r.compensation_needed)             # nothing left, whatever the outcome

    def test_a_resale_above_book_value_can_still_fall_short_the_gap_is_shown_as_a_fact(self):
        sale = self.sell(price=4000, value=2000)            # new item alone a 2,000 loss
        self.resell(self.trade_in_id(sale.id), 2400)         # sold above its 2,000 book value, still not enough
        r = self.row(sale.id)
        self.assertEqual(r.deal_profit, (4000 - 6000) + (2400 - 2000))
        self.assertIsNone(r.compensation_needed)             # nothing left in stock to size a gap against

    def test_old_goods_sale_reversal_undoes_its_realized_profit_and_restores_remaining_value(self):
        sale = self.sell(price=7000, value=2000)
        resold = self.resell(self.trade_in_id(sale.id), 1800, day="2026-11-15")
        old_goods.reverse_sale(self.con, self.admin, request_key="rev-0001", sale_id=resold.id, reason="غلط")
        today = date.today().isoformat()                     # reverse_sale always dates itself today
        r = self.row(sale.id, end=max(today, "2026-11-30"))
        self.assertEqual(r.remaining_value, 2000)            # back on the shelf as if never sold
        self.assertEqual(r.realized_old_profit, 0)
        self.assertEqual(r.deal_profit, 1000)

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
        self.assertEqual(r.new_revenue, 0)                   # the whole line came back
        self.assertEqual(r.new_cost, 0)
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

    def test_an_invoice_without_a_trade_in_never_appears(self):
        sales.post_sale(self.con, self.admin, request_key="plain-0001", customer_id=None, sale_date="2026-11-10",
                        lines=[SaleLineIn(self.acc, 1, 10000)], payments=[Payment("cash", 10000, received=10000)])
        self.assertEqual(tradein_report.collect(self.con, "2026-11-01", "2026-11-30"), [])

    def test_report_builds_through_the_central_catalog_with_the_grand_total_row(self):
        self.sell(price=7000, value=2000)
        self.sell(price=5500, value=2000)
        table = reports.build(self.con, "tradein_profitability", "2026-11-01", "2026-11-30")
        self.assertEqual(table.rows[-1][0], "grand")
        for _kind, cells in table.rows:
            self.assertEqual(len(cells), len(table.headers))
        self.assertEqual(table.rows[-1][1][5], 1000 + -500)   # new item profit column, summed
        self.assertIsNone(table.rows[-1][1][-1])              # compensation never summed into a number

    def test_report_is_denied_to_a_user_without_cost_visibility(self):
        clerk = users.create_user(self.con, self.admin, "clerk1", "موظف", "Clerk12345", "cashier")
        users.set_permission(self.con, self.admin, clerk.id, "reports.view", True)
        self.sell(price=7000, value=2000)
        with self.assertRaises(reports.ReportError):
            reports.build_for(self.con, clerk, "tradein_profitability", "2026-11-01", "2026-11-30")
