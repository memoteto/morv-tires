"""A stock-out dated before the stock existed, or one that starves a later-dated out, is refused (#138)."""
from morv.core.sales_rules import Payment
from morv.core.text import ltr
from morv.infra import defective_disposals as dd
from morv.infra import (inventory, ledger, period_lock, purchase_returns, purchasing, sale_returns, sales, settings,
                        stock_adjustments, stock_asof)
from morv.infra import inventory_writedowns as writedowns
from morv.infra.defective_disposals import DefectiveError
from morv.infra.purchase_returns import PurchaseReturnError, ReturnLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleError, SaleLineIn
from morv.infra.stock_adjustments import AdjustLine, StockAdjustError
from tests import test_reports_batch2 as base
from tests.defective_helpers import Stage1Base
from tests.nrv_helpers import NrvBase
from tests.stock_guard import unguarded


class _Stock(base._Base):
    def setUp(self):
        super().setUp()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        self.tire = self.item("tire", "TR-1")

    def buy(self, qty, day, cost=100000):
        purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=1,
                                supplier_invoice_no=self.key("S"), invoice_date=day, received_date=day,
                                lines=[PurchaseLine(self.tire, qty, cost, "2124")])

    def sell(self, qty, day):
        return sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                               lines=[SaleLineIn(self.tire, qty, 200000)],
                               payments=[Payment("cash", 200000 * qty, received=200000 * qty)], sale_date=day)

    def count(self, table):
        return self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

class BackdatedStockTest(_Stock):
    def test_sale_dated_before_receipt_is_refused_and_leaves_nothing(self):
        self.buy(10, "2026-11-20")
        with self.assertRaisesRegex(SaleError, "2026-11-15"):
            self.sell(4, "2026-11-15")
        self.assertEqual((self.count("sales"), self.count("stock_issues"), self.count("cost_allocations")), (0, 0, 0))

    def test_sale_larger_than_what_had_arrived_by_its_date_is_refused(self):
        self.buy(5, "2026-11-01")
        self.buy(5, "2026-11-20", 150000)
        with self.assertRaises(SaleError):
            self.sell(8, "2026-11-10")
        self.sell(5, "2026-11-10")

    def test_backdated_sale_cannot_starve_a_later_dated_sale(self):
        self.buy(5, "2026-11-01")
        self.buy(5, "2026-11-25")
        self.sell(5, "2026-11-20")
        with self.assertRaisesRegex(SaleError, "2026-11-20"):
            self.sell(3, "2026-11-10")

    def test_valid_backdated_and_same_day_sales_still_post(self):
        self.buy(10, "2026-11-10")
        self.sell(3, "2026-11-10")
        self.sell(3, "2026-11-12")
        self.buy(5, "2026-11-05")
        self.sell(2, "2026-11-06")
        self.assertEqual(self.count("stock_issues"), 3)

    def test_loss_adjustment_dated_before_receipt_is_refused(self):
        self.buy(5, "2026-11-20")
        with self.assertRaisesRegex(StockAdjustError, "2026-11-10"):
            stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("adj"), adjust_date="2026-11-10",
                                              reason="تلف وهمي", lines=[AdjustLine(self.tire, "loss", 2)])
        self.assertEqual(self.count("stock_adjustments"), 0)


class EligibleLayerTest(_Stock):
    """A backdated sale draws only on layers and lots that were in stock on its day (decision 101)."""

    def layers(self):
        return self.con.execute("SELECT received_date, qty_remaining, cost_remaining FROM cost_layers ORDER BY id").fetchall()

    def cost_of_last_sale(self):
        return self.con.execute("SELECT cost_total FROM stock_issues ORDER BY id DESC LIMIT 1").fetchone()[0]

    def dates_of_last_sale(self):
        issue = self.con.execute("SELECT max(id) FROM stock_issues").fetchone()[0]
        return [[d for d, in self.con.execute(sql, (issue,))] for sql in (
            "SELECT l.received_date FROM cost_allocations a JOIN cost_layers l ON l.id = a.layer_id WHERE a.issue_id=? ORDER BY a.id",
            "SELECT l.received_date FROM stock_movements m JOIN stock_lots l ON l.id = m.lot_id WHERE m.issue_id=? ORDER BY m.id")]

    def test_a_late_entered_older_receipt_is_used_instead_of_the_newer_layer(self):
        self.buy(5, "2026-11-20", 150000)                            # entered first, received later
        self.buy(5, "2026-11-01", 100000)
        self.sell(3, "2026-11-10")
        self.assertEqual(self.dates_of_last_sale(), [["2026-11-01"], ["2026-11-01"]])
        self.assertEqual(self.cost_of_last_sale(), 300000)
        self.assertEqual(self.layers(), [("2026-11-20", 5, 750000), ("2026-11-01", 2, 200000)])
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_fifo_is_kept_among_the_eligible_layers(self):
        self.buy(2, "2026-11-01", 100000)
        self.buy(2, "2026-11-03", 110000)
        self.buy(5, "2026-11-20", 150000)
        self.sell(3, "2026-11-10")
        self.assertEqual(self.cost_of_last_sale(), 2 * 100000 + 110000)
        self.sell(2, "2026-11-21")
        self.assertEqual(self.cost_of_last_sale(), 110000 + 150000)

    def test_a_layer_used_up_by_a_later_sale_is_not_replaced_by_one_received_later(self):
        self.buy(5, "2026-11-01", 100000)
        self.buy(5, "2026-11-15", 150000)
        self.sell(5, "2026-11-20")                                   # takes the whole first layer
        before = (self.layers(), self.count("sales"), self.count("journal_entries"))
        with self.assertRaises(SaleError) as ctx:
            self.sell(3, "2026-11-10")
        self.assertIn("2026-11-10", str(ctx.exception))
        self.assertEqual((self.layers(), self.count("sales"), self.count("journal_entries")), before)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_units_returned_after_the_sale_date_are_not_eligible(self):
        self.buy(5, "2026-11-01", 100000)
        self.buy(5, "2026-11-03", 150000)
        first = self.sell(5, "2026-11-05")
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (first.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=first.id,
                                 lines=[ReturnLineIn(line, 2, "sound")], reason="سبب وهمي", refund_method="cash",
                                 return_date="2026-11-20")
        self.sell(5, "2026-11-10")
        self.assertEqual(self.dates_of_last_sale(), [["2026-11-03"], ["2026-11-03"]])
        self.assertEqual(self.cost_of_last_sale(), 750000)
        self.sell(2, "2026-11-20")                                   # the returned units, on the day they came back
        self.assertEqual(self.cost_of_last_sale(), 200000)

    def test_a_picked_lot_that_arrived_later_is_refused(self):
        self.buy(5, "2026-11-01")
        self.buy(5, "2026-11-20")
        later = self.con.execute("SELECT id FROM stock_lots WHERE received_date='2026-11-20'").fetchone()[0]
        with self.assertRaisesRegex(SaleError, "2026-11-10"):
            sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                            lines=[SaleLineIn(self.tire, 1, 200000, picks={later: 1}, pick_reason="اختيار وهمي")],
                            payments=[Payment("cash", 200000, received=200000)], sale_date="2026-11-10")
        self.assertEqual(self.count("sales"), 0)


class BackdatedShortageAndReturnTest(_Stock):
    """A shortage or a supplier return dated in the past obeys the same eligibility as a back-dated sale."""

    def shortage(self, qty, day):
        return stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("adj"), adjust_date=day,
                                                 reason="عجز وهمي", lines=[AdjustLine(self.tire, "loss", qty)])

    def give_back_to_supplier(self, line_id, qty, day):
        return purchase_returns.post_return(self.con, self.admin, request_key=self.key("prt"), supplier_id=1,
                                            lines=[ReturnLine(line_id, qty)], reason="مرتجع وهمي", return_date=day)

    def line(self, n):
        return self.con.execute("SELECT id FROM purchase_lines ORDER BY id LIMIT 1 OFFSET ?", (n - 1,)).fetchone()[0]

    def state(self):
        return (self.con.execute("SELECT qty_remaining, cost_remaining FROM cost_layers ORDER BY id").fetchall(),
                self.con.execute("SELECT qty_on_hand FROM stock_lots ORDER BY id").fetchall(),
                self.count("journal_entries"), self.count("stock_adjustments"), self.count("purchase_returns"))

    def test_a_shortage_takes_the_layer_of_its_day_not_a_batch_that_arrived_later(self):
        self.buy(5, "2026-11-20", 150000)                            # entered first, received later
        self.buy(5, "2026-11-01", 100000)
        self.shortage(3, "2026-11-10")
        self.assertEqual(self.con.execute("SELECT value FROM stock_adjustment_lines").fetchone()[0], 300000)
        self.assertEqual(self.con.execute("SELECT qty_remaining FROM cost_layers ORDER BY id").fetchall(), [(5,), (2,)])
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_a_shortage_cannot_use_a_layer_a_later_sale_used_up_nor_one_received_after_it(self):
        self.buy(5, "2026-11-01", 100000)
        self.buy(5, "2026-11-15", 150000)
        self.sell(5, "2026-11-20")
        before = self.state()
        with self.assertRaisesRegex(StockAdjustError, "2026-11-10"):
            self.shortage(3, "2026-11-10")
        self.assertEqual(self.state(), before)

    def test_a_post_after_the_stock_changed_since_the_preview_is_refused_and_a_fresh_one_posts(self):
        self.buy(1, "2026-11-01", 100000)
        self.buy(5, "2026-11-02", 150000)
        lines = [AdjustLine(self.tire, "loss", 1)]
        shown = stock_adjustments.fingerprint(stock_adjustments.preview(self.con, self.admin, lines, "2026-11-10"))
        self.assertEqual(stock_adjustments.preview(self.con, self.admin, lines, "2026-11-10")[0].value, 100000)
        self.sell(1, "2026-11-05")                                   # the cheaper layer is used up after the preview
        before = self.state()
        with self.assertRaisesRegex(StockAdjustError, "أعد المعاينة") as ctx:
            stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("adj"), adjust_date="2026-11-10",
                                              reason="عجز وهمي", lines=lines, expected=shown)
        self.assertEqual(str(ctx.exception), "تغيّر المخزون منذ المعاينة، أعد المعاينة")
        self.assertIn("1,000.00", ctx.exception.detail)
        self.assertIn("1,500.00", ctx.exception.detail)
        self.assertEqual(self.state(), before)
        fresh = stock_adjustments.fingerprint(stock_adjustments.preview(self.con, self.admin, lines, "2026-11-10"))
        stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("adj"), adjust_date="2026-11-10",
                                          reason="عجز وهمي", lines=lines, expected=fresh)
        self.assertEqual(self.con.execute("SELECT value FROM stock_adjustment_lines").fetchone()[0], 150000)

    def test_a_writedown_approved_after_the_preview_changes_the_entry_split_and_refuses_the_old_preview(self):
        settings.put(self.con, "inventory.nrv_enabled", "1")
        self.buy(1, "2026-11-01", 120000)                            # one unit costing 1,200.00
        lines = [AdjustLine(self.tire, "loss", 1)]
        shown_priced = stock_adjustments.preview(self.con, self.admin, lines, "2026-11-10")
        shown = stock_adjustments.fingerprint(shown_priced)
        self.assertEqual((shown_priced[0].value, shown_priced[0].released), (120000, (0,)))
        layer = self.con.execute("SELECT id FROM cost_layers").fetchone()[0]
        doc = writedowns.prepare(self.con, self.admin, request_key="wd-after-preview", valuation_date="2026-11-10",
                                 reason="انخفاض وهمي", basis="عرض وهمي", lines=[writedowns.LineIn(layer, 100000, 0)])
        writedowns.approve(self.con, self.admin, writedown_id=doc.id)   # 1,200.00 becomes 1,000.00 + 200.00 in 1490
        before = self.state()
        with self.assertRaisesRegex(StockAdjustError, "أعد المعاينة") as ctx:
            stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("adj"), adjust_date="2026-11-10",
                                              reason="عجز وهمي", lines=lines, expected=shown)
        self.assertEqual(str(ctx.exception), "تغيّر المخزون منذ المعاينة، أعد المعاينة")
        self.assertIn("200.00", ctx.exception.detail)                 # the released share moved
        self.assertIn("فتغيّر توزيع القيد", ctx.exception.detail)
        self.assertEqual(self.state(), before)
        fresh_priced = stock_adjustments.preview(self.con, self.admin, lines, "2026-11-10")
        self.assertEqual((fresh_priced[0].value, fresh_priced[0].released), (120000, (20000,)))
        stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("adj"), adjust_date="2026-11-10",
                                          reason="عجز وهمي", lines=lines,
                                          expected=stock_adjustments.fingerprint(fresh_priced))
        posted = {row[0]: (row[1], row[2]) for row in self.con.execute(
            "SELECT l.account_code, l.debit, l.credit FROM journal_lines l "
            "JOIN stock_adjustments s ON s.journal_entry_id = l.entry_id")}
        self.assertEqual(posted["5270"], (100000, 0))                 # exactly what the fresh preview showed
        self.assertEqual(posted["1490"], (20000, 0))
        self.assertEqual(posted["1410"], (0, 120000))

    def test_a_shortage_larger_than_what_had_arrived_is_refused(self):
        self.buy(5, "2026-11-01")
        self.buy(5, "2026-11-20", 150000)
        before = self.state()
        with self.assertRaisesRegex(StockAdjustError, "2026-11-10"):
            self.shortage(8, "2026-11-10")
        self.assertEqual(self.state(), before)

    def test_a_shortage_on_a_day_a_layer_was_held_still_posts(self):
        self.buy(5, "2026-11-01", 100000)
        self.buy(5, "2026-11-15", 150000)
        self.sell(3, "2026-11-20")
        self.shortage(2, "2026-11-10")
        self.assertEqual(self.con.execute("SELECT value FROM stock_adjustment_lines").fetchone()[0], 200000)

    def test_a_return_cannot_take_units_a_later_sale_already_took_from_the_layer(self):
        self.buy(10, "2026-11-01", 100000)
        self.buy(10, "2026-11-01", 100000)
        sold = self.sell(8, "2026-11-10")
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sold.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sold.id,
                                 lines=[ReturnLineIn(line, 3, "sound")], reason="سبب وهمي", refund_method="cash",
                                 return_date="2026-11-12")
        before = self.state()
        with self.assertRaisesRegex(PurchaseReturnError, "2026-11-05"):
            self.give_back_to_supplier(self.line(1), 5, "2026-11-05")
        self.assertEqual(self.state(), before)
        self.give_back_to_supplier(self.line(1), 2, "2026-11-05")      # what the layer held on every later day
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_a_return_dated_before_the_batch_arrived_is_refused(self):
        self.buy(5, "2026-11-20")
        with self.assertRaises(PurchaseReturnError):
            self.give_back_to_supplier(self.line(1), 2, "2026-11-10")
        self.assertEqual(self.count("purchase_returns"), 0)


class BackdatedSaleAfterWritedownTest(NrvBase):
    """A write-down describes the layer on its date, so no earlier-dated sale, shortage or return may draw on it."""

    def value(self, day, layer):
        doc = writedowns.prepare(self.con, self.admin, request_key=f"wd-key-{day}-{layer}", valuation_date=day,
                                 reason="انخفاض وهمي", basis="عرض وهمي", lines=[writedowns.LineIn(layer, 100000, 0)])
        writedowns.approve(self.con, self.admin, writedown_id=doc.id)

    def state(self):
        return ([self.layer(x) for x in self.layers], ledger.account_balance(self.con, "1490"),
                ledger.account_balance(self.con, "5110"), self.con.execute("SELECT count(*) FROM sales").fetchone()[0])

    def test_a_sale_dated_before_the_writedown_of_its_layer_is_refused(self):
        self.value("2026-11-15", self.layers[0])
        before = self.state()
        with self.assertRaises(SaleError) as ctx:
            self.sell(1, "sale-key-0001", day="2026-11-10")
        self.assertIn(ltr("2026-11-15"), str(ctx.exception))
        self.assertEqual(self.state(), before)

    def test_a_sale_on_or_after_the_writedown_date_releases_its_share(self):
        self.value("2026-11-15", self.layers[0])                      # 4 units: 480,000 -> 400,000
        self.sell(1, "sale-key-0002", day="2026-11-15")
        self.assertEqual(self.layer(self.layers[0]), (3, 360000, 60000))
        self.assertEqual(ledger.account_balance(self.con, "5110"), 100000)
        self.assertEqual(ledger.account_balance(self.con, "1490"), -60000)

    def test_a_writedown_of_a_layer_the_sale_does_not_reach_changes_nothing(self):
        self.value("2026-11-15", self.layers[1])
        self.sell(4, "sale-key-0003", day="2026-11-10")
        with self.assertRaises(SaleError):                            # FIFO now reaches the valued layer
            self.sell(1, "sale-key-0004", day="2026-11-10")

    def test_the_older_layer_is_not_skipped_for_a_newer_one_without_a_writedown(self):
        self.value("2026-11-15", self.layers[0])
        with self.assertRaises(SaleError):
            self.sell(2, "sale-key-0005", day="2026-11-10")
        self.assertEqual(self.layer(self.layers[1]), (2, 260000, 0))

    def shortage(self, day):
        return stock_adjustments.post_adjustment(self.con, self.admin, request_key=f"adj-key-{day}", adjust_date=day,
                                                 reason="عجز وهمي", lines=[AdjustLine(self.tire, "loss", 1)])

    def give_back_to_supplier(self, day):
        line = self.con.execute("SELECT purchase_line_id FROM cost_layers WHERE id=?", (self.layers[0],)).fetchone()[0]
        return purchase_returns.post_return(self.con, self.admin, request_key=f"prt-key-{day}", supplier_id=self.sup,
                                            lines=[ReturnLine(line, 1)], reason="مرتجع وهمي", return_date=day)

    def test_a_shortage_dated_before_the_writedown_of_its_layer_is_refused(self):
        self.value("2026-11-15", self.layers[0])
        before = self.state()
        with self.assertRaises(StockAdjustError) as ctx:
            self.shortage("2026-11-10")
        self.assertIn(ltr("2026-11-15"), str(ctx.exception))
        self.assertEqual(self.state(), before)
        self.shortage("2026-11-15")

    def test_a_return_dated_before_the_writedown_of_its_layer_is_refused(self):
        self.value("2026-11-15", self.layers[0])
        before = self.state()
        with self.assertRaises(PurchaseReturnError) as ctx:
            self.give_back_to_supplier("2026-11-10")
        self.assertIn(ltr("2026-11-15"), str(ctx.exception))
        self.assertEqual(self.state(), before)
        self.give_back_to_supplier("2026-11-15")


class LegacyBackdatedDataTest(_Stock):
    """Data posted before the guard existed: reconcile reports it and a period lock cannot stamp it."""

    def setUp(self):
        super().setUp()
        self.buy(10, "2026-11-20")
        with unguarded():
            self.sell(4, "2026-11-15")

    def test_reconcile_names_the_item_and_the_first_negative_day(self):
        found = [m for m in inventory.reconcile(self.con) if "سالب" in m]
        self.assertEqual(len(found), 1)
        self.assertIn("2026-11-15", found[0])
        self.assertIn("-4", found[0])

    def test_period_lock_blocks_a_period_that_contains_the_negative_day_only(self):
        self.assertTrue(any("سالب" in m for m in period_lock.blockers(self.con, "2026-11-18")))
        self.assertFalse(any("سالب" in m for m in period_lock.blockers(self.con, "2026-11-10")))

    def test_clean_history_reports_nothing(self):
        self.assertEqual(stock_asof.negative_history(self.con, "2026-11-10"), [])


class BackdatedRepairReversalTest(Stage1Base):
    """Reversing a repair takes the repaired unit out on the reversal date, so it obeys the history guard."""

    def setUp(self):
        super().setUp()
        self.rp = self.item("RP-1")
        self.buy(self.rp, 1, 100000, "2024", "rpbuy-0001")
        sale, line = self.sell(1, "rpsale-0001", "2026-11-02", item=self.rp)
        self.defect(sale, line, 1, "rpret-0001", day="2026-11-03")
        seg = self.con.execute("SELECT id FROM defective_stock WHERE item_id=?", (self.rp,)).fetchone()[0]
        dd.classify(self.con, self.admin, request_key="rpcls-0001", segment_ids=[seg], status="cosmetic",
                    disposal_date="2026-11-04", reason="فحص", reference="فحص-1")
        self.repair = dd.repair(self.con, self.admin, request_key="rprep-0001", lines=[dd.RepairIn(seg, 1, 90000)],
                                disposal_date="2026-11-10", reason="إصلاح", reference="عرض-1")
        resale, reline = self.sell(1, "rpsale-0002", "2026-11-12", item=self.rp)       # sells the repaired unit
        self.give_back(resale, reline, 1, "rpret-0002", "2026-11-20")

    def undo(self, day, key):
        return dd.reverse(self.con, self.admin, request_key=key, disposal_id=self.repair.id, reverse_date=day,
                          reason="إصلاح خاطئ")

    def rows(self):
        tables = ("defective_disposals", "stock_adjustments", "stock_adjustment_lines", "journal_entries",
                  "cost_allocations", "stock_movements")
        return [self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables]

    def test_reversal_dated_before_a_later_sale_of_the_repaired_unit_is_refused_and_leaves_nothing(self):
        before = self.rows()
        with self.assertRaisesRegex(DefectiveError, "2026-11-12"):
            self.undo("2026-11-11", "rprev-0001")
        self.assertEqual(self.rows(), before)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_reversal_dated_after_the_unit_came_back_still_posts(self):
        self.undo("2026-11-21", "rprev-0002")
        self.assertEqual(inventory.reconcile(self.con), [])
