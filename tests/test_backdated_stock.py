"""A stock-out dated before the stock existed, or one that starves a later-dated out, is refused (#138)."""
from unittest import mock

from morv.core.sales_rules import Payment
from morv.infra import defective_disposals as dd
from morv.infra import inventory, period_lock, purchasing, sales, stock_adjustments, stock_asof
from morv.infra.defective_disposals import DefectiveError
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleError, SaleLineIn
from morv.infra.stock_adjustments import AdjustLine, StockAdjustError
from tests import test_reports_batch2 as base
from tests.defective_helpers import Stage1Base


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


class LegacyBackdatedDataTest(_Stock):
    """Data posted before the guard existed: reconcile reports it and a period lock cannot stamp it."""

    def setUp(self):
        super().setUp()
        self.buy(10, "2026-11-20")
        with mock.patch.object(inventory, "require_history"):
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
