"""P07 defective stage 1: segments, net carried value on return, reconcile checks and the guarded backfill."""
import random
import sqlite3
import unittest
from unittest import mock

from morv.core import defective
from morv.core.sales_rules import Payment
from morv.infra import defective_backfill as bf
from morv.infra import inventory, inventory_defective, ledger, purchasing, reports, sale_returns, sales, settings, users
from morv.infra import inventory_writedowns as nw
from morv.infra.db.connection import open_db, transaction
from morv.infra.db.migrator import load_migrations, migrate
from morv.infra.inventory_writedowns import LineIn
from morv.infra.sale_returns import ReturnLineIn
from tests.nrv_helpers import NrvBase


class CoreSegmentsTest(unittest.TestCase):
    def test_cumulative_split_is_exact_and_independent_of_the_partition(self):
        rnd = random.Random(5)
        for units in range(1, 13):
            for total in range(0, 41):
                values = defective.unit_values(total, units)
                self.assertEqual(sum(values), total)
                self.assertTrue(all(v >= 0 for v in values))
                cut = rnd.randint(0, units)
                self.assertEqual(defective.cumulative(total, units, cut) + sum(values[cut:]), total)
        self.assertEqual(defective.unit_values(100, 3), [33, 34, 33])
        self.assertEqual(defective.unit_values(2, 3), [1, 0, 1])

    def test_layers_and_lots_of_different_shapes_merge_into_exact_segments(self):
        out = defective.segments([(1, 3, 300, 30), (2, 2, 260, 0)], [(10, 2, 0), (11, 3, 0)])
        self.assertEqual([(s.layer_id, s.lot_id, s.qty, s.hist, s.base) for s in out],
                         [(1, 10, 2, 200, 180), (1, 11, 1, 100, 90), (2, 11, 2, 260, 260)])
        self.assertEqual((sum(s.qty for s in out), sum(s.hist for s in out), sum(s.base for s in out)), (5, 560, 530))

    def test_random_shapes_always_sum_to_the_line(self):
        rnd = random.Random(9)
        for _ in range(300):
            layers = [(i, rnd.randint(1, 5), rnd.randint(0, 900)) for i in range(rnd.randint(1, 4))]
            layer_parts = [(i, q, c, rnd.randint(0, c)) for i, q, c in layers]
            total = sum(q for _, q, _, _ in layer_parts)
            cuts = sorted(rnd.sample(range(1, total), min(total - 1, rnd.randint(0, 3)))) if total > 1 else []
            sizes = [b - a for a, b in zip([0, *cuts], [*cuts, total], strict=True)]
            segs = defective.segments(layer_parts, [(100 + i, q, 0) for i, q in enumerate(sizes)])
            self.assertEqual(sum(s.qty for s in segs), total)
            self.assertEqual(sum(s.hist for s in segs), sum(c for _, _, c, _ in layer_parts))
            self.assertEqual(sum(s.base for s in segs), sum(c - r for _, _, c, r in layer_parts))

    def test_lot_quantity_mismatch_is_refused(self):
        with self.assertRaises(ValueError):
            defective.segments([(1, 3, 300, 0)], [(10, 2, 0)])
        with self.assertRaises(ValueError):
            defective.segments([(1, 2, 300, 0)], [(10, 3, 0)])


class Stage1Base(NrvBase):
    def writedown(self, layers, price, key="nw-def-0001", day="2026-11-05"):
        d = nw.prepare(self.con, self.admin, request_key=key, valuation_date=day, reason="هبوط السوق", basis="عروض",
                       lines=[LineIn(i, price, 0) for i in layers])
        nw.approve(self.con, self.admin, writedown_id=d.id)

    def defect(self, sale, line, qty, key, day="2026-11-12", condition="defective"):
        return sale_returns.post_return(self.con, self.admin, request_key=key, sale_id=sale.id,
                                        lines=[ReturnLineIn(line, qty, condition)], reason="سبب وهمي",
                                        refund_method="cash", return_date=day)

    def entry(self, source_type):
        return self.con.execute("SELECT l.account_code, l.debit, l.credit FROM journal_lines l JOIN journal_entries e "
                                "ON e.id = l.entry_id WHERE e.source_type=? ORDER BY e.id DESC, l.line_no",
                                (source_type,)).fetchall()

    def segments(self):
        return self.con.execute("SELECT return_line_id, segment_no, layer_id, qty_in, hist_in, base_in, "
                                "carried_remaining, status FROM defective_stock ORDER BY id").fetchall()


class ReturnEntryTest(Stage1Base):
    def test_no_writedown_keeps_the_old_entry_and_writes_one_pending_segment(self):
        sale, line = self.sell(1, "sale-d1-0001")
        self.defect(sale, line, 1, "ret-d1-0001")
        ret = [r for r in self.entry("sale_return") if r[0] in ("1430", "5110")]
        self.assertEqual(sorted(ret), [("1430", 120000, 0), ("5110", 0, 120000)])
        self.assertEqual(self.segments(), [(1, 1, self.layers[0], 1, 120000, 120000, 120000, "pending")])
        self.assertEqual(ledger.account_balance(self.con, "1430"), 120000)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_released_writedown_is_not_carried_again_and_no_phantom_gain(self):
        self.writedown([self.layers[0]], 95000)                                   # W = 100000 on 4 x 120000
        sale, line = self.sell(1, "sale-d1-0002")                                 # releases 25000
        self.defect(sale, line, 1, "ret-d1-0002")
        ret = [r for r in self.entry("sale_return") if r[0] in ("1430", "5110", "1490", "5150")]
        self.assertEqual(sorted(ret), [("1430", 95000, 0), ("5110", 0, 95000)])
        self.assertEqual(self.segments()[0][3:7], (1, 120000, 95000, 95000))
        self.assertEqual(self.con.execute("SELECT cost, writedown_released FROM sale_return_lines").fetchone(),
                         (120000, 25000))
        self.assertEqual(ledger.account_balance(self.con, "5110"), 0)
        self.assertEqual(ledger.account_balance(self.con, "1490"), -75000)
        self.assertEqual(ledger.account_balance(self.con, "5150"), 100000)       # one loss only, still in 5150
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_profit_report_cost_after_a_defective_return_matches_the_cost_account(self):
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(2, "sale-d1-0007")
        self.defect(sale, line, 1, "ret-d1-0008")
        table = reports.sales_profit(self.con, "2026-11-01", "2026-11-30")
        flat = [c for _, cells in table.rows for c in cells if isinstance(c, int)]
        self.assertEqual(ledger.account_balance(self.con, "5110"), 95000)
        self.assertIn(95000, flat)

    def test_line_over_two_layers_and_two_lots_splits_exactly(self):
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(6, "sale-d1-0003")
        self.defect(sale, line, 5, "ret-d1-0003")                                  # 4 from layer 1 + 1 from layer 2
        segs = self.segments()
        self.assertEqual([(s[2], s[3]) for s in segs], [(self.layers[0], 4), (self.layers[1], 1)])
        self.assertEqual((sum(s[4] for s in segs), sum(s[5] for s in segs)), (610000, 610000 - 100000))
        self.assertEqual(ledger.account_balance(self.con, "1430"), 510000)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_second_partial_return_uses_the_cumulative_offset(self):
        self.writedown([self.layers[0]], 95000)
        sale, line = self.sell(2, "sale-d1-0004")
        self.defect(sale, line, 1, "ret-d1-0004")
        self.defect(sale, line, 1, "ret-d1-0005")
        lines = self.con.execute("SELECT cost, writedown_released FROM sale_return_lines ORDER BY id").fetchall()
        self.assertEqual(lines, [(120000, 25000), (120000, 25000)])
        self.assertEqual(sum(s[6] for s in self.segments()), 190000)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_sound_return_writes_no_segment_and_old_entry_is_unchanged(self):
        sale, line = self.sell(1, "sale-d1-0005")
        self.defect(sale, line, 1, "ret-d1-0006", condition="sound")
        self.assertEqual(self.segments(), [])
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_failure_after_the_segment_insert_rolls_everything_back(self):
        sale, line = self.sell(1, "sale-d1-0006")

        real = inventory_defective.record_in_tx

        def wrapper(*a):
            real(*a)
            raise RuntimeError("boom")

        with mock.patch.object(inventory_defective, "record_in_tx", wrapper), self.assertRaises(RuntimeError):
            self.defect(sale, line, 1, "ret-d1-0007")
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_returns").fetchone()[0], 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM defective_stock").fetchone()[0], 0)
        self.assertEqual(ledger.account_balance(self.con, "1430"), 0)
        self.assertEqual(inventory.reconcile(self.con), [])


class TableRulesTest(Stage1Base):
    def setUp(self):
        super().setUp()
        sale, line = self.sell(1, "sale-d1-0010")
        self.defect(sale, line, 1, "ret-d1-0010")

    def test_segments_cannot_be_deleted_or_have_entry_columns_changed(self):
        for sql in ("DELETE FROM defective_stock", "UPDATE defective_stock SET hist_in = 1",
                    "UPDATE defective_stock SET base_in = 1", "UPDATE defective_stock SET qty_in = 5"):
            with self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(sql)

    def test_checks_refuse_inconsistent_values(self):
        for sql in ("UPDATE defective_stock SET carried_remaining = 130000", "UPDATE defective_stock SET qty_remaining = 0",
                    "UPDATE defective_stock SET status = 'x'", "UPDATE defective_stock SET qty_remaining = 2"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(sql)

    def test_reconcile_reports_a_book_value_that_drifts_from_the_ledger(self):
        self.con.execute("UPDATE defective_stock SET carried_remaining = 100000")
        self.assertTrue(any("حساب المعيب 1430" in p for p in inventory.reconcile(self.con)))
        self.con.execute("UPDATE defective_stock SET carried_remaining = 120000")
        self.assertEqual(inventory.reconcile(self.con), [])


class BackfillTest(NrvBase):
    """A database at schema 48 holding old-style defective returns, then the upgrade and the guarded backfill."""

    def old_db(self, writedown=False):
        migs = load_migrations()
        self.assertEqual(migs[48].name, "defective_stock")
        con = open_db(self.dir / "v48.db", create=True)
        self.addCleanup(con.close)
        migrate(con, migs[:48])
        admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
        con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        item = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire','TR-9','TR-9','tr-9',200000,180000,160000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(con, admin, request_key="v48-buy-0001", supplier_id=1, supplier_invoice_no="S-1",
                                invoice_date="2026-11-01", lines=[purchasing.PurchaseLine(item, 4, 100000, "2024")])
        if writedown:
            settings.put(con, "inventory.nrv_enabled", "1")
            layer = con.execute("SELECT max(id) FROM cost_layers").fetchone()[0]
            d = nw.prepare(con, admin, request_key="v48-wd-0001", valuation_date="2026-11-05", reason="هبوط",
                           basis="عروض", lines=[LineIn(layer, 80000, 0)])
            nw.approve(con, admin, writedown_id=d.id)
        sale = sales.post_sale(con, admin, request_key="v48-sale-0001", customer_id=None,
                               lines=[sales.SaleLineIn(item, 3, 200000)],
                               payments=[Payment("cash", 600000, received=600000)], sale_date="2026-11-10")
        line = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        for i, q in enumerate((1, 2)):
            sale_returns.post_return(con, admin, request_key=f"v48-ret-000{i}", sale_id=sale.id,
                                     lines=[ReturnLineIn(line, q, "defective")], reason="سبب وهمي",
                                     refund_method="cash", return_date="2026-11-11")
        return con, admin

    def test_upgrade_adds_no_rows_then_reconcile_flags_and_backfill_fixes(self):
        con, admin = self.old_db()
        migrate(con, load_migrations())
        self.assertEqual(con.execute("SELECT count(*) FROM defective_stock").fetchone()[0], 0)
        self.assertEqual(sum("لم يُرحَّل" in p for p in inventory.reconcile(con)), 2)
        p = bf.plan(con)
        self.assertTrue(p.ready, p.problems)
        self.assertEqual((p.carried, p.book, p.released), (300000, 300000, 0))
        self.assertEqual(bf.apply(con, admin), 2)
        self.assertEqual(con.execute("SELECT DISTINCT status FROM defective_stock").fetchall(), [("pending",)])
        self.assertEqual(con.execute("SELECT sum(qty_in), sum(carried_remaining) FROM defective_stock").fetchone(),
                         (3, 300000))
        self.assertEqual(inventory.reconcile(con), [])
        self.assertEqual(bf.apply(con, admin), 0)                                  # a rerun adds nothing

    def test_apply_needs_the_permission_and_nothing_is_written_without_it(self):
        con, admin = self.old_db()
        migrate(con, load_migrations())
        cashier = users.create_user(con, admin, "cash1", "أمين", "Pass12345x", "cashier")
        with self.assertRaises(users.AuthError):
            bf.apply(con, cashier)
        self.assertEqual(con.execute("SELECT count(*) FROM defective_stock").fetchone()[0], 0)

    def test_released_writedown_stops_the_backfill_for_the_accountant(self):
        con, admin = self.old_db(writedown=True)
        migrate(con, load_migrations())
        p = bf.plan(con)
        self.assertFalse(p.ready)
        self.assertGreater(p.released, 0)
        with self.assertRaises(bf.BackfillError):
            bf.apply(con, admin)
        self.assertEqual(con.execute("SELECT count(*) FROM defective_stock").fetchone()[0], 0)

    def test_a_manual_entry_in_1430_stops_the_backfill(self):
        con, admin = self.old_db()
        migrate(con, load_migrations())
        with transaction(con):
            ledger.post_entry(con, admin, "2026-11-20", "manual", 1, "قيد يدوي وهمي",
                              [("1430", 5000, 0), ("1110", 0, 5000)])
        p = bf.plan(con)
        self.assertFalse(p.ready)
        self.assertTrue(any("≠ رصيد المعيب" in x for x in p.problems))
        with self.assertRaises(bf.BackfillError):
            bf.apply(con, admin)
        self.assertEqual(con.execute("SELECT count(*) FROM defective_stock").fetchone()[0], 0)
