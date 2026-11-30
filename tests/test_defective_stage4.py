"""P07 defective stage 4: repair moves cosmetic units back to sellable stock at min(carried, NRV)."""
from morv.infra import defective_disposals as dd
from unittest import mock

from morv.core.sales_rules import Payment
from morv.infra import inventory, ledger, sales, stock_adjustments
from morv.infra.defective_disposals import DefectiveError, RepairIn
from morv.infra.sales import SaleLineIn
from morv.infra.stock_adjustments import StockAdjustError
from tests.defective_helpers import Stage1Base

DAY = "2026-11-15"


class Base(Stage1Base):
    def setUp(self):
        super().setUp()
        self.writedown([self.layers[0]], 95000)                  # W = 100000 over 4 x 120000
        sale, line = self.sell(4, "sale-s4-0001")
        self.defect(sale, line, 4, "ret-s4-0001")                # base 380000, 95000 a unit
        self.seg = self.con.execute("SELECT id FROM defective_stock").fetchone()[0]

    def classify(self, status="cosmetic", key="cls-s4-0001"):
        return dd.classify(self.con, self.admin, request_key=key, segment_ids=[self.seg], status=status,
                           disposal_date=DAY, reason="فحص", reference="فحص-1")

    def fix(self, qty, nrv, key="rep-s4-0001", user=None):
        return dd.repair(self.con, user or self.admin, request_key=key, lines=[RepairIn(self.seg, qty, nrv)],
                         disposal_date=DAY, reason="إصلاح خارجي", reference="عرض سعر-7")

    def seg_row(self):
        return self.con.execute("SELECT qty_remaining, carried_remaining FROM defective_stock WHERE id=?",
                                (self.seg,)).fetchone()


class RepairTest(Base):
    def test_without_capitalisation_units_return_at_carried_value(self):
        self.classify()
        before = inventory.on_hand(self.con, self.tire)
        self.fix(1, 100000)
        self.assertEqual(self.entry("defective_disposal"), [("1410", 95000, 0), ("1430", 0, 95000)])
        self.assertEqual(self.seg_row(), (3, 285000))
        self.assertEqual(inventory.on_hand(self.con, self.tire), before + 1)
        layer = self.con.execute("SELECT qty_received, cost_total, writedown_remaining FROM cost_layers "
                                 "WHERE id=(SELECT max(id) FROM cost_layers)").fetchone()
        self.assertEqual(layer, (1, 95000, 0))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_nrv_below_carried_cuts_the_excess_to_5150(self):
        self.classify()
        self.fix(1, 90000)
        self.assertEqual(sorted(self.entry("defective_disposal")),
                         sorted([("1410", 90000, 0), ("5150", 5000, 0), ("1430", 0, 95000)]))
        self.assertEqual(ledger.account_balance(self.con, "1430"), 285000)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_only_cosmetic_units_can_be_repaired(self):
        with self.assertRaisesRegex(DefectiveError, "التجميلي"):
            self.fix(1, 100000)
        self.classify("safety")
        with self.assertRaisesRegex(DefectiveError, "التجميلي"):
            self.fix(1, 100000, key="rep-s4-0002")
        self.assertEqual(self.seg_row(), (4, 380000))

    def test_nrv_and_quantity_are_validated(self):
        self.classify()
        with self.assertRaisesRegex(DefectiveError, "صافي القيمة"):
            self.fix(1, 0)
        with self.assertRaisesRegex(DefectiveError, "الكمية المتاحة"):
            self.fix(5, 100000, key="rep-s4-0003")

    def test_zero_carried_units_are_refused(self):
        self.classify()
        dd.impair(self.con, self.admin, request_key="imp-s4-0001", lines=[dd.SegmentIn(self.seg, 380000)],
                  disposal_date=DAY, reason="لا قيمة", reference="عرض-1")
        with self.assertRaisesRegex(DefectiveError, "لا قيمة دفترية"):
            self.fix(1, 100000)

    def test_replay_is_idempotent(self):
        self.classify()
        first = self.fix(1, 100000)
        again = self.fix(1, 100000)
        self.assertEqual((again.id, again.replayed), (first.id, True))
        self.assertEqual(self.seg_row(), (3, 285000))

    def test_permission_is_required(self):
        self.classify()
        plain = self.user("workerf", perms=())
        with self.assertRaises(DefectiveError):
            self.fix(1, 100000, user=plain)

    def test_stock_adjustment_reversal_is_blocked_for_a_repair(self):
        self.classify()
        self.fix(1, 100000)
        adj = self.con.execute("SELECT max(id) FROM stock_adjustments").fetchone()[0]
        with self.assertRaisesRegex(StockAdjustError, "إصلاح معيب"):
            stock_adjustments.reverse_adjustment(self.con, self.admin, request_key="rev-s4-0001",
                                                 adjustment_id=adj, reason="خطأ")


class Reverse(Base):
    def undo(self, repair, key="rrev-s4-0001", day=DAY, user=None):
        return dd.reverse(self.con, user or self.admin, request_key=key, disposal_id=repair.id, reverse_date=day,
                          reason="إصلاح خاطئ")

    def snapshot(self):
        q = self.con.execute
        return (q("SELECT sum(qty_remaining), sum(cost_remaining) FROM cost_layers").fetchone(),
                inventory.on_hand(self.con, self.tire), self.seg_row(),
                ledger.account_balance(self.con, "1410"), ledger.account_balance(self.con, "1430"),
                ledger.account_balance(self.con, "5150"))

    def check(self):
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_reversal_restores_units_value_lot_layer_and_ledger(self):
        self.classify()
        before = self.snapshot()
        r = self.fix(2, 90000 * 2)                                 # NRV 90000 a unit: 5000 cut per unit
        self.check()
        self.undo(r)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(sorted(self.entry("defective_disposal")[:3]),
                         sorted([("1430", 190000, 0), ("1410", 0, 180000), ("5150", 0, 10000)]))
        lot = self.con.execute("SELECT qty_on_hand, dot FROM stock_lots WHERE adjustment_line_id IS NOT NULL").fetchone()
        self.assertEqual(lot, (0, "2024"))
        self.assertEqual(self.con.execute("SELECT lot_id FROM defective_stock WHERE id=?", (self.seg,)).fetchone()[0],
                         self.con.execute("SELECT lot_id FROM defective_stock WHERE id=?", (self.seg,)).fetchone()[0])
        self.check()

    def test_new_lot_keeps_the_original_dot(self):
        self.classify()
        self.fix(1, 100000)
        self.assertEqual(self.con.execute("SELECT dot FROM stock_lots WHERE adjustment_line_id IS NOT NULL").fetchone()[0],
                         "2024")

    def test_second_reversal_and_replay(self):
        self.classify()
        r = self.fix(1, 100000)
        first = self.undo(r)
        again = self.undo(r)
        self.assertEqual((again.id, again.replayed), (first.id, True))
        with self.assertRaisesRegex(DefectiveError, "معكوس سابقًا"):
            self.undo(r, key="rrev-s4-0002")
        self.assertEqual(self.seg_row(), (4, 380000))
        self.check()

    def test_a_reversal_cannot_be_reversed(self):
        self.classify()
        back = self.undo(self.fix(1, 100000))
        with self.assertRaises(DefectiveError):
            self.undo(back, key="rrev-s4-0003")

    def test_reversal_refused_after_the_repaired_unit_was_sold(self):
        self.classify()
        r = self.fix(1, 100000)
        sales.post_sale(self.con, self.admin, request_key="sale-s4-0002", customer_id=None, sale_date=DAY,
                        lines=[SaleLineIn(self.tire, 3, 200000)], payments=[Payment("cash", 600000, received=600000)])
        snap = self.snapshot()
        with self.assertRaisesRegex(DefectiveError, "صُرفت أو بيعت"):
            self.undo(r)
        self.assertEqual(self.snapshot(), snap)
        self.check()

    def test_reversal_refused_after_a_later_operation_on_the_segment(self):
        self.classify()
        r = self.fix(1, 100000)
        dd.impair(self.con, self.admin, request_key="imp-s4-0002", lines=[dd.SegmentIn(self.seg, 3000)],
                  disposal_date=DAY, reason="هبوط", reference="عرض-1")
        with self.assertRaisesRegex(DefectiveError, "جرى عليها تصرف"):
            self.undo(r)

    def test_reversal_needs_permission_open_period_and_a_valid_date(self):
        self.classify()
        r = self.fix(1, 100000)
        plain = self.user("workerg", perms=())
        with self.assertRaises(DefectiveError):
            self.undo(r, user=plain)
        with self.assertRaisesRegex(DefectiveError, "قبل تاريخ المستند"):
            self.undo(r, day="2026-11-10")
        self.assertEqual(self.seg_row(), (3, 285000))

    def test_locked_period_refuses_the_reversal(self):
        self.classify()
        r = self.fix(1, 100000)
        with mock.patch.object(dd.ledger, "locked_through", return_value=DAY), \
                self.assertRaisesRegex(DefectiveError, "مقفلة"):
            self.undo(r)
        self.assertEqual(self.seg_row(), (3, 285000))

    def test_failure_midway_leaves_nothing_behind(self):
        self.classify()
        r = self.fix(1, 100000)
        snap = self.snapshot()
        with mock.patch.object(dd.stock_adjustments, "unlink_gains", side_effect=RuntimeError("boom")), \
                self.assertRaises(RuntimeError):
            self.undo(r)
        self.assertEqual(self.snapshot(), snap)
        self.check()


class Divisibility(Base):
    def test_units_with_uneven_values_repair_and_reverse_exactly(self):
        self.classify()
        dd.impair(self.con, self.admin, request_key="imp-s4-0003", lines=[dd.SegmentIn(self.seg, 7)],
                  disposal_date=DAY, reason="هبوط", reference="عرض-1")
        before = (self.seg_row(), ledger.account_balance(self.con, "1430"))
        r = self.fix(3, 250000)
        carried = before[0][1] - self.seg_row()[1]
        self.assertEqual(self.con.execute("SELECT cost_total FROM cost_layers WHERE id=(SELECT max(id) FROM cost_layers)"
                                          ).fetchone()[0], min(carried, 250000))
        self.assertEqual(ledger.account_balance(self.con, "1430"), before[1] - carried)
        self.assertEqual(inventory.reconcile(self.con), [])
        dd.reverse(self.con, self.admin, request_key="rrev-s4-0004", disposal_id=r.id, reverse_date=DAY, reason="خطأ")
        self.assertEqual((self.seg_row(), ledger.account_balance(self.con, "1430")), before)
        self.assertEqual(inventory.reconcile(self.con), [])


class MultiSegment(Base):
    def setUp(self):
        super().setUp()
        layer = self.buy(self.tire, 3, 110000, "2224", "buy-key-0003", day="2026-11-03")
        sale, line = self.sell(5, "sale-s4-0003", day="2026-11-10")
        self.defect(sale, line, 5, "ret-s4-0002")
        self.segs = [r[0] for r in self.con.execute("SELECT id FROM defective_stock ORDER BY id")]
        dd.classify(self.con, self.admin, request_key="cls-s4-0002", segment_ids=self.segs, status="cosmetic",
                    disposal_date=DAY, reason="فحص", reference="فحص-2")
        self.layer3 = layer

    def test_several_segments_in_one_repair_then_sale_and_reversal(self):
        picks = [dd.RepairIn(s, 1, 100000) for s in self.segs[:2]]
        r = dd.repair(self.con, self.admin, request_key="rep-s4-0010", lines=picks, disposal_date=DAY,
                      reason="إصلاح خارجي", reference="عرض سعر-8")
        self.assertEqual(len(self.con.execute("SELECT 1 FROM stock_adjustment_lines WHERE direction='gain' "
                                              "AND cost_source='manual'").fetchall()), 2)
        total = sum(row[0] for row in self.con.execute("SELECT cost_total FROM cost_layers WHERE adjustment_line_id "
                                                       "IS NOT NULL"))
        self.assertEqual(self.entry("defective_disposal")[0][1], total)
        self.assertEqual(inventory.reconcile(self.con), [])
        dd.reverse(self.con, self.admin, request_key="rrev-s4-0010", disposal_id=r.id, reverse_date=DAY, reason="خطأ")
        self.assertEqual(sum(row[0] for row in self.con.execute("SELECT qty_remaining FROM defective_stock")), 9)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_repaired_unit_is_sold_from_its_new_layer(self):
        dd.repair(self.con, self.admin, request_key="rep-s4-0011", lines=[dd.RepairIn(self.segs[0], 1, 100000)],
                  disposal_date=DAY, reason="إصلاح خارجي", reference="عرض سعر-9")
        new_cost = self.con.execute("SELECT cost_total FROM cost_layers WHERE adjustment_line_id IS NOT NULL"
                                    ).fetchone()[0]
        stock = inventory.on_hand(self.con, self.tire)
        issued = self.con.execute("SELECT coalesce(max(id), 0) FROM stock_issues").fetchone()[0]
        sales.post_sale(self.con, self.admin, request_key="sale-s4-0004", customer_id=None, sale_date=DAY,
                        lines=[SaleLineIn(self.tire, stock, 200000)],
                        payments=[Payment("cash", 200000 * stock, received=200000 * stock)])
        used = self.con.execute("SELECT sum(a.cost) FROM cost_allocations a JOIN cost_layers c ON c.id = a.layer_id "
                                "WHERE c.adjustment_line_id IS NOT NULL AND a.issue_id > ?", (issued,)).fetchone()[0]
        self.assertEqual(used, new_cost)
        self.assertEqual(inventory.on_hand(self.con, self.tire), 0)
        self.assertEqual(inventory.reconcile(self.con), [])
