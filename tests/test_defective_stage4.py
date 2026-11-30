"""P07 defective stage 4: repair moves cosmetic units back to sellable stock at min(carried, NRV)."""
from morv.infra import defective_disposals as dd
from morv.infra import inventory, ledger, stock_adjustments
from morv.infra.defective_disposals import DefectiveError, RepairIn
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
