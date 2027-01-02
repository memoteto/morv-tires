"""P07 stage 3: the writedown is released with consumption (sales, issues, count losses) and readers use net cost."""
import random

from morv.infra import profit_report, inventory, inventory_writedowns as nw, ledger, reports, stock_adjustments as sa
from morv.infra.db.migrator import current_version, load_migrations
from morv.infra.inventory_writedowns import LineIn
from tests.nrv_helpers import NrvBase


class ReleaseTest(NrvBase):
    def writedown(self, layers, price, key="nw-rel-0001", day="2026-11-05"):
        d = nw.prepare(self.con, self.admin, request_key=key, valuation_date=day, reason="هبوط السوق", basis="عروض",
                       lines=[LineIn(i, price, 0) for i in layers])
        nw.approve(self.con, self.admin, writedown_id=d.id)

    def entry(self, source_type):
        return self.con.execute("SELECT l.account_code, l.debit, l.credit FROM journal_lines l JOIN journal_entries e "
                                "ON e.id = l.entry_id WHERE e.source_type=? ORDER BY e.id DESC, l.line_no",
                                (source_type,)).fetchall()

    def test_example_b_sale_releases_a_quarter_of_the_writedown(self):
        self.writedown([self.layers[0]], 95000)                                   # 4 x 120000, W = 100000
        sale, _ = self.sell(1, "sale-rel-0001", "2026-11-10")
        self.assertEqual(self.entry("stock_issue")[:3], [("5110", 95000, 0), ("1490", 25000, 0), ("1410", 0, 120000)])
        self.assertEqual(self.layer(self.layers[0]), (3, 360000, 75000))
        self.assertEqual(self.con.execute("SELECT writedown_released FROM cost_allocations").fetchall()[0][0], 25000)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(ledger.account_balance(self.con, "1490"), -75000)
        self.assertIsNotNone(sale)

    def test_zero_writedown_keeps_the_two_line_entry_and_zero_release(self):
        self.sell(1, "sale-rel-0002", "2026-11-10")
        self.assertEqual(self.entry("stock_issue")[:2], [("5110", 120000, 0), ("1410", 0, 120000)])
        self.assertEqual(self.con.execute("SELECT DISTINCT writedown_released FROM cost_allocations").fetchall(), [(0,)])

    def test_sale_spanning_two_layers_releases_only_from_the_written_down_layer(self):
        self.writedown([self.layers[1]], 100000)                                  # 2 x 130000, W = 60000
        self.sell(5, "sale-rel-0003", "2026-11-10")                              # 4 from layer 1, 1 from layer 2
        self.assertEqual(self.layer(self.layers[1]), (1, 130000, 30000))
        self.assertEqual(self.con.execute("SELECT sum(writedown_released) FROM cost_allocations").fetchone()[0], 30000)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_fragmented_sales_release_exactly_the_whole_writedown(self):
        item = self.item("F-1")
        layer = self.buy(item, 5, 2001, "2024", "frag-buy-0001")                  # C = 10005
        self.writedown([layer], 1999, key="nw-rel-0002")                          # target 10005 - 9995 = 10
        total = 0
        for i in range(5):
            self.sell(1, f"frag-sale-{i:04d}", "2026-11-10", item=item)
            released = self.con.execute("SELECT writedown_released, cost FROM cost_allocations ORDER BY id DESC LIMIT 1").fetchone()
            self.assertLessEqual(released[0], released[1])
            total += released[0]
        self.assertEqual((total, self.layer(layer)), (10, (0, 0, 0)))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_random_sales_never_over_release_and_always_reconcile(self):
        rnd = random.Random(11)
        item = self.item("R-1")
        layer = self.buy(item, 40, 1013, "2024", "rnd-buy-0001")
        self.writedown([layer], rnd.randint(1, 900), key="nw-rel-0003")
        left = 40
        while left:
            q = min(left, rnd.randint(1, 6))
            self.sell(q, f"rnd-sale-{left:04d}", "2026-11-10", item=item)
            left -= q
            self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(self.layer(layer), (0, 0, 0))
        self.assertEqual(ledger.account_balance(self.con, "1490"), 0)

    def test_count_loss_releases_and_books_to_5270(self):
        self.writedown([self.layers[0]], 95000)
        adj = sa.post_adjustment(self.con, self.admin, request_key="adj-rel-0001", adjust_date="2026-11-12",
                                 reason="عجز جرد", lines=[sa.AdjustLine(self.tire, "loss", 1)])
        self.assertEqual(self.entry("stock_adjustment")[:3], [("5270", 95000, 0), ("1490", 25000, 0), ("1410", 0, 120000)])
        self.assertEqual(self.layer(self.layers[0]), (3, 360000, 75000))
        self.assertEqual(adj.loss_total, 120000)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_the_entry_shown_before_posting_is_the_entry_posted(self):
        self.writedown([self.layers[0]], 95000)
        found = self.item("TR-FOUND")
        lines = [sa.AdjustLine(self.tire, "loss", 1), sa.AdjustLine(found, "gain", 2, manual_unit_cost=5000)]
        shown = sa.entry_preview(sa.preview(self.con, self.admin, lines))
        sa.post_adjustment(self.con, self.admin, request_key="adj-rel-0009", adjust_date="2026-11-12",
                           reason="جرد وهمي", lines=lines)
        self.assertEqual(shown, self.entry("stock_adjustment"))
        self.assertEqual([code for code, _debit, _credit in shown], ["5270", "1490", "1410", "1410", "4220"])

    def test_sales_profit_report_uses_net_cost_and_below_cost_guard_uses_net(self):
        self.writedown([self.layers[0]], 95000)
        sale = self.sell(1, "sale-rel-0004", "2026-11-10")[0]
        by_invoice = profit_report.collect(self.con, "2026-11-01", "2026-11-30", "invoice")
        self.assertEqual(by_invoice[sale.id].net_cost, 95000)
        table = reports.sales_profit(self.con, "2026-11-01", "2026-11-30")
        flat = [c for _, cells in table.rows for c in cells if isinstance(c, int)]
        self.assertIn(95000, flat)                                               # net cost, not 120000

    def test_sale_at_the_valuation_price_is_not_below_cost(self):
        self.writedown([self.layers[0]], 95000)
        from morv.core.sales_rules import Payment
        from morv.infra import sales
        from morv.infra.sales import SaleLineIn
        cashier = self.user("cash2", perms=("sales.post", "sales.price_override"))
        sales.post_sale(self.con, cashier, request_key="sale-rel-0005", customer_id=None,
                        lines=[SaleLineIn(self.tire, 1, 95000)], payments=[Payment("cash", 95000, received=95000)],
                        sale_date="2026-11-10")                                   # 95000 < 120000 but not below net cost

    def test_failure_in_the_middle_of_a_sale_rolls_back_the_release(self):
        from unittest import mock
        self.writedown([self.layers[0]], 95000)
        before = (self.layer(self.layers[0]), self.con.execute("SELECT count(*) FROM cost_allocations").fetchone()[0])
        with mock.patch("morv.infra.inventory.audit", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
            self.sell(1, "sale-rel-0006", "2026-11-10")
        self.assertEqual((self.layer(self.layers[0]), self.con.execute("SELECT count(*) FROM cost_allocations").fetchone()[0]),
                         before)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_reconcile_flags_a_release_that_disagrees_with_the_entry(self):
        self.writedown([self.layers[0]], 95000)
        self.sell(1, "sale-rel-0007", "2026-11-10")
        self.assertEqual(inventory.reconcile(self.con), [])
        self.con.execute("DROP TRIGGER cost_allocations_no_update")
        self.con.execute("UPDATE cost_allocations SET writedown_released = writedown_released - 1 WHERE issue_id IS NOT NULL")
        text = " ".join(inventory.reconcile(self.con))
        self.assertIn("تحرير الانخفاض", text)

    def test_migration_is_the_latest_and_adds_one_column(self):
        migs = load_migrations()
        self.assertEqual((migs[46].version, migs[46].name), (47, "allocation_writedown_release"))
        self.assertEqual(current_version(self.con), len(migs))

