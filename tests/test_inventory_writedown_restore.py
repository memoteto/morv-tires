"""P07 stage 4a: sale returns and loss reversals re-establish the writedown; revaluation requests and lock blocker."""
import sqlite3
from unittest import mock

from morv.infra import profit_report, inventory, ledger, period_lock, reports, stock_adjustments as sa
from morv.infra import inventory_writedowns as nw
from morv.infra.inventory_writedowns import LineIn
from tests.nrv_helpers import NrvBase


class RestoreTest(NrvBase):
    def writedown(self, layers, price, key="nw-rst-0001", day="2026-11-05"):
        d = nw.prepare(self.con, self.admin, request_key=key, valuation_date=day, reason="هبوط السوق", basis="عروض",
                       lines=[LineIn(i, price, 0) for i in layers])
        nw.approve(self.con, self.admin, writedown_id=d.id)

    def entry(self, source_type):
        return self.con.execute("SELECT l.account_code, l.debit, l.credit FROM journal_lines l JOIN journal_entries e "
                                "ON e.id = l.entry_id WHERE e.source_type=? ORDER BY e.id DESC, l.line_no",
                                (source_type,)).fetchall()

    @staticmethod
    def reval(lines):
        return [x for x in lines if "إعادة تقييم" in x]

    def requests(self):
        return self.con.execute("SELECT layer_id, released, restored, reason, status FROM "
                                "inventory_revaluation_requests ORDER BY id").fetchall()

    def test_current_valuation_restores_the_released_writedown(self):
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(1, "sale-rst-0001", "2026-11-10")
        self.give_back(sale, line, 1, "ret-rst-0001", "2026-11-12")
        rows = self.entry("sale_return")
        self.assertIn(("1410", 120000, 0), rows)
        self.assertIn(("1490", 0, 25000), rows)
        self.assertEqual(sum(r[1] for r in rows if r[0] in ("1410",)), 120000)
        self.assertEqual(self.layer(self.layers[0]), (4, 480000, 100000))
        self.assertEqual(self.requests(), [])
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(ledger.account_balance(self.con, "1490"), -100000)

    def test_zero_writedown_return_entry_is_unchanged(self):
        sale, line = self.sell(1, "sale-rst-0002", "2026-11-10")
        self.give_back(sale, line, 1, "ret-rst-0002", "2026-11-12")
        accounts = {r[0] for r in self.entry("sale_return")}
        self.assertTrue({"1410", "5110"} <= accounts)
        self.assertFalse({"1490", "5150"} & accounts)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_stale_valuation_restores_released_only_and_opens_a_blocking_request(self):
        item = self.item("S-1")
        layer = self.buy(item, 4, 120000, "2024", "stale-buy-0001", day="2026-10-01")
        self.writedown([layer], 95000, key="nw-rst-0002", day="2026-10-05")
        sale, line = self.sell(1, "sale-rst-0003", "2026-11-10", item=item)
        self.give_back(sale, line, 1, "ret-rst-0003", "2026-11-12")
        self.assertEqual(self.layer(layer), (4, 480000, 100000))
        self.assertNotIn("5150", {r[0] for r in self.entry("sale_return")})
        self.assertEqual(self.requests(), [(layer, 25000, 25000, "stale", "open")])
        self.assertTrue(self.reval(period_lock.blockers(self.con, "2026-11-30")))
        from morv.infra import business_alerts
        before = tuple(self.con.iterdump())
        alerts = business_alerts.active(self.con, self.admin, "2026-12-15")
        period, = [a for a in alerts if a.kind == "period_lock"]
        self.assertEqual(period.tone, "bad")
        self.assertIn("موانع قفل", period.detail)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_improved_value_restores_less_and_credits_5150(self):
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(1, "sale-rst-0004", "2026-11-10")
        self.writedown([self.layers[0]], 110000, key="nw-rst-0003", day="2026-11-11")
        self.give_back(sale, line, 1, "ret-rst-0004", "2026-11-12")
        rows = self.entry("sale_return")
        self.assertIn(("1490", 0, 10000), rows)
        self.assertIn(("5150", 0, 15000), rows)
        self.assertEqual(self.layer(self.layers[0]), (4, 480000, 40000))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_lowered_value_restores_more_and_debits_5150(self):
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(1, "sale-rst-0005", "2026-11-10")
        self.writedown([self.layers[0]], 80000, key="nw-rst-0004", day="2026-11-11")
        self.give_back(sale, line, 1, "ret-rst-0005", "2026-11-12")
        rows = self.entry("sale_return")
        self.assertIn(("1490", 0, 40000), rows)
        self.assertIn(("5150", 15000, 0), rows)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_any_split_of_returns_restores_the_whole_release(self):
        for n, parts in enumerate(([1, 1, 1, 1], [3, 1], [2, 2], [1, 3], [4])):
            with self.subTest(parts=parts):
                item = self.item(f"P-{n}")
                layer = self.buy(item, 4, 2001, "2024", f"split-buy-{n:04d}", day="2026-10-01")
                self.writedown([layer], 1999, key=f"nw-split-{n:04d}", day="2026-10-05")   # stale: restore = release
                sale, line = self.sell(4, f"split-sale-{n:03d}", "2026-11-10", item=item)
                self.assertEqual(self.layer(layer), (0, 0, 0))
                for i, q in enumerate(parts):
                    self.give_back(sale, line, q, f"split-ret-{n}-{i:03d}", "2026-11-12")
                self.assertEqual(self.layer(layer), (4, 8004, 8))
                self.assertEqual(inventory.reconcile(self.con), [])

    def test_loss_reversal_restores_the_released_writedown(self):
        self.writedown([self.layers[0]], 95000)
        adj = sa.post_adjustment(self.con, self.admin, request_key="adj-rst-0001", adjust_date="2026-11-12",
                                 reason="عجز جرد", lines=[sa.AdjustLine(self.tire, "loss", 1)])
        sa.reverse_adjustment(self.con, self.admin, request_key="adj-rst-0002", adjustment_id=adj.id, reason="خطأ عد")
        rows = self.entry("stock_adjustment")
        self.assertIn(("1490", 0, 25000), rows)
        self.assertIn(("5270", 0, 95000), rows)
        self.assertEqual(self.layer(self.layers[0]), (4, 480000, 100000))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_new_valuation_closes_the_request_and_clears_the_blocker(self):
        item = self.item("S-2")
        layer = self.buy(item, 4, 120000, "2024", "stale-buy-0002", day="2026-10-01")
        self.writedown([layer], 95000, key="nw-rst-0005", day="2026-10-05")
        sale, line = self.sell(1, "sale-rst-0006", "2026-11-10", item=item)
        self.give_back(sale, line, 1, "ret-rst-0006", "2026-11-12")
        self.writedown([layer], 95000, key="nw-rst-0006", day="2026-11-12")
        self.assertEqual(self.requests()[0][4], "closed")
        self.assertEqual(self.reval(period_lock.blockers(self.con, "2026-11-30")), [])

    def test_request_without_released_writedown_only_warns(self):
        self.con.execute("INSERT INTO inventory_revaluation_requests (return_line_id, layer_id, item_id, return_date, "
                         "released, restored, reason) VALUES (?,?,?,?,0,0,'stale')", (self._fake_return_line(), self.layers[0],
                                                                                       self.tire, "2026-11-12"))
        self.assertEqual(self.reval(period_lock.blockers(self.con, "2026-11-30")), [])
        self.assertTrue(any("دون انخفاض" in w for w in period_lock.warnings(self.con, "2026-11-30")))

    def _fake_return_line(self):
        sale, line = self.sell(1, "sale-rst-0007", "2026-11-10")
        self.give_back(sale, line, 1, "ret-rst-0007", "2026-11-12")
        return self.con.execute("SELECT max(id) FROM sale_return_lines").fetchone()[0]

    def test_requests_cannot_be_deleted_or_reopened(self):
        item = self.item("S-3")
        layer = self.buy(item, 4, 120000, "2024", "stale-buy-0003", day="2026-10-01")
        self.writedown([layer], 95000, key="nw-rst-0007", day="2026-10-05")
        sale, line = self.sell(1, "sale-rst-0008", "2026-11-10", item=item)
        self.give_back(sale, line, 1, "ret-rst-0008", "2026-11-12")
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("DELETE FROM inventory_revaluation_requests")
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE inventory_revaluation_requests SET released = 0")

    def test_return_failure_rolls_back_layer_allocation_and_request(self):
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(1, "sale-rst-0009", "2026-11-10")
        before = (self.layer(self.layers[0]), self.con.execute("SELECT count(*) FROM cost_allocations").fetchone()[0])
        with mock.patch("morv.infra.sale_returns.audit", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
            self.give_back(sale, line, 1, "ret-rst-0009", "2026-11-12")
        self.assertEqual((self.layer(self.layers[0]), self.con.execute("SELECT count(*) FROM cost_allocations").fetchone()[0]),
                         before)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_profit_report_nets_returned_cost_of_the_writedown(self):
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(1, "sale-rst-0010", "2026-11-10")
        self.give_back(sale, line, 1, "ret-rst-0010", "2026-11-12")
        table = reports.sales_profit(self.con, "2026-11-01", "2026-11-30")
        line_cells = [cells for kind, cells in table.rows if kind == "line"][0]
        self.assertEqual(line_cells[5], 0)                                  # net cost is zero after a full return
        by_invoice = profit_report.collect(self.con, "2026-11-01", "2026-11-30", "invoice")
        self.assertEqual(by_invoice[sale.id].net_cost, 0)

    def test_reconcile_flags_a_restore_that_disagrees_with_the_entry(self):
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(1, "sale-rst-0011", "2026-11-10")
        self.give_back(sale, line, 1, "ret-rst-0011", "2026-11-12")
        self.con.execute("DROP TRIGGER cost_allocations_no_update")
        self.con.execute("UPDATE cost_allocations SET writedown_released = writedown_released + 1 "
                         "WHERE return_line_id IS NOT NULL")
        self.assertTrue(any("استعادة الانخفاض" in b for b in inventory.reconcile(self.con)))

    def test_sound_return_after_a_full_writedown_posts_no_zero_cost_line(self):
        self.writedown([self.layers[0]], 0)                       # W = 480000, so a sale releases all of its 120000
        sale, line = self.sell(1, "sale-rst-0012", "2026-11-10")
        self.give_back(sale, line, 1, "ret-rst-0012", "2026-11-12")
        self.assertEqual(sorted(self.entry("sale_return")),
                         [("1110", 0, 200000), ("1410", 120000, 0), ("1490", 0, 120000), ("4190", 200000, 0)])
        self.assertEqual(self.layer(self.layers[0]), (4, 480000, 480000))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_unit_sold_before_a_valuation_returns_to_the_current_writedown(self):
        sale, line = self.sell(1, "sale-rst-0013", "2026-11-03")             # r = 0: no valuation existed yet
        self.writedown([self.layers[0]], 95000, key="nw-rst-0008")           # W = 75000 over the 3 units left
        self.give_back(sale, line, 1, "ret-rst-0013", "2026-11-12")
        self.assertEqual(sorted(self.entry("sale_return")),
                         [("1110", 0, 200000), ("1410", 120000, 0), ("1490", 0, 25000), ("4190", 200000, 0),
                          ("5110", 0, 120000), ("5150", 25000, 0)])
        self.assertEqual(self.layer(self.layers[0]), (4, 480000, 100000))     # net 380000 = 4 x the 95000 NRV
        self.assertEqual(self.requests(), [])
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_unit_sold_before_a_stale_valuation_restores_nothing_and_asks_for_a_revaluation(self):
        item = self.item("S-4")
        layer = self.buy(item, 4, 120000, "2024", "stale-buy-0004", day="2026-10-01")
        sale, line = self.sell(1, "sale-rst-0014", "2026-10-03", item=item)
        self.writedown([layer], 95000, key="nw-rst-0009", day="2026-10-05")
        self.give_back(sale, line, 1, "ret-rst-0014", "2026-11-12")
        self.assertEqual(self.layer(layer), (4, 480000, 75000))
        self.assertEqual(self.requests(), [(layer, 0, 0, "stale", "open")])
        self.assertNotIn("5150", {r[0] for r in self.entry("sale_return")})
        self.assertEqual(inventory.reconcile(self.con), [])
