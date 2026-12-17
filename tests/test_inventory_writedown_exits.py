"""P07 stage 4b: supplier returns and gain removal take the writedown back to 5150; opening reversal stays refused."""
from morv.infra import inventory, ledger, purchase_returns, stock_adjustments as sa
from morv.infra import inventory_writedowns as nw
from morv.infra.inventory_writedowns import LineIn
from morv.infra.purchase_returns import ReturnLine
from tests.nrv_helpers import NrvBase


class ExitsTest(NrvBase):
    def writedown(self, layers, price, key="nw-ext-0001", day="2026-11-05"):
        d = nw.prepare(self.con, self.admin, request_key=key, valuation_date=day, reason="هبوط السوق", basis="عروض",
                       lines=[LineIn(i, price, 0) for i in layers])
        nw.approve(self.con, self.admin, writedown_id=d.id)

    def entry(self, source_type):
        return self.con.execute("SELECT l.account_code, l.debit, l.credit FROM journal_lines l JOIN journal_entries e "
                                "ON e.id = l.entry_id WHERE e.source_type=? ORDER BY e.id DESC, l.line_no",
                                (source_type,)).fetchall()

    def lot_of(self, layer):
        return self.con.execute("SELECT l.id FROM stock_lots l JOIN cost_layers c ON c.purchase_line_id = l.purchase_line_id "
                                "WHERE c.id=?", (layer,)).fetchone()[0]

    def purchase_line(self, layer):
        return self.con.execute("SELECT purchase_line_id FROM cost_layers WHERE id=?", (layer,)).fetchone()[0]

    def give_back_to_supplier(self, layer, qty, key):
        return purchase_returns.post_return(self.con, self.admin, request_key=key, supplier_id=self.sup,
                                            lines=[ReturnLine(self.purchase_line(layer), qty)], reason="سبب وهمي",
                                            return_date="2026-11-12")

    def test_supplier_return_refunds_the_proportional_writedown_to_5150(self):
        self.writedown([self.layers[0]], 95000)                                   # 4 x 120000, W = 100000
        self.give_back_to_supplier(self.layers[0], 1, "prt-ext-0001")
        rows = self.entry("purchase_return")
        self.assertIn(("1490", 25000, 0), rows)
        self.assertIn(("5150", 0, 25000), rows)
        self.assertIn(("1410", 0, 120000), rows)
        self.assertEqual(self.layer(self.layers[0]), (3, 360000, 75000))
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(ledger.account_balance(self.con, "1490"), -75000)

    def test_supplier_return_of_the_whole_layer_leaves_no_writedown(self):
        self.writedown([self.layers[0]], 95000)
        self.give_back_to_supplier(self.layers[0], 4, "prt-ext-0002")
        self.assertEqual(self.layer(self.layers[0]), (0, 0, 0))
        self.assertEqual(ledger.account_balance(self.con, "1490"), 0)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_reversal_puts_the_writedown_back(self):
        self.writedown([self.layers[0]], 95000)
        posted = self.give_back_to_supplier(self.layers[0], 1, "prt-ext-0003")
        purchase_returns.reverse_return(self.con, self.admin, request_key="prt-ext-0004", return_id=posted.id,
                                        reason="خطأ إدخال")
        rows = self.entry("purchase_return")
        self.assertIn(("1490", 0, 25000), rows)
        self.assertIn(("5150", 25000, 0), rows)
        self.assertEqual(self.layer(self.layers[0]), (4, 480000, 100000))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_return_without_writedown_has_the_old_entry(self):
        self.give_back_to_supplier(self.layers[0], 1, "prt-ext-0005")
        accounts = {r[0] for r in self.entry("purchase_return")}
        self.assertFalse({"1490", "5150"} & accounts)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_removing_a_gain_takes_the_layers_writedown_back(self):
        adj = sa.post_adjustment(self.con, self.admin, request_key="adj-ext-0001", adjust_date="2026-11-04",
                                 reason="زيادة جرد", lines=[sa.AdjustLine(self.tire, "gain", 2, dot="2024",
                                                                           source_lot_id=self.lot_of(self.layers[0]))])
        gain_layer = self.con.execute("SELECT max(id) FROM cost_layers").fetchone()[0]
        self.writedown([gain_layer], 80000, key="nw-ext-0002")                    # 200000 - 160000 = 40000
        self.assertEqual(self.layer(gain_layer), (2, 240000, 80000))
        sa.reverse_adjustment(self.con, self.admin, request_key="adj-ext-0002", adjustment_id=adj.id, reason="خطأ عد")
        rows = self.entry("stock_adjustment")
        self.assertIn(("1490", 80000, 0), rows)
        self.assertIn(("5150", 0, 80000), rows)
        self.assertEqual(self.layer(gain_layer), (0, 0, 0))
        self.assertEqual(ledger.account_balance(self.con, "1490"), 0)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_failure_in_a_supplier_return_rolls_everything_back(self):
        from unittest import mock
        self.writedown([self.layers[0]], 95000)
        before = (self.layer(self.layers[0]), self.con.execute("SELECT count(*) FROM cost_allocations").fetchone()[0],
                  self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0])
        with mock.patch("morv.infra.purchase_returns.audit", side_effect=RuntimeError("boom")), \
                self.assertRaises(RuntimeError):
            self.give_back_to_supplier(self.layers[0], 1, "prt-ext-0006")
        self.assertEqual((self.layer(self.layers[0]), self.con.execute("SELECT count(*) FROM cost_allocations").fetchone()[0],
                          self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0]), before)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_reconcile_flags_a_refund_that_disagrees_with_the_entry(self):
        self.writedown([self.layers[0]], 95000)
        self.give_back_to_supplier(self.layers[0], 1, "prt-ext-0007")
        self.con.execute("DROP TRIGGER cost_allocations_no_update")
        self.con.execute("UPDATE cost_allocations SET writedown_released = writedown_released + 1 "
                         "WHERE issue_id IN (SELECT id FROM stock_issues WHERE source_type='purchase_return')")
        self.assertTrue(any("الانخفاض المسترد" in b for b in inventory.reconcile(self.con)))
