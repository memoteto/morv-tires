"""P07 defective stage 2a: classify, impair, recover and reversals with proportional, non-negative spreading."""
import sqlite3
from unittest import mock

from morv.core import defective
from morv.infra import defective_disposals as dd
from morv.infra import inventory, inventory_defective, ledger, settings
from morv.infra.db.connection import transaction
from morv.infra.defective_disposals import DefectiveError, SegmentIn
from tests.defective_helpers import Stage1Base

DAY = "2026-11-15"


class Base(Stage1Base):
    def setUp(self):
        super().setUp()
        self.writedown([self.layers[0]], 95000)                  # W = 100000 over 4 x 120000
        sale, line = self.sell(4, "sale-s2-0001")                # releases all of it: base = 380000
        self.defect(sale, line, 4, "ret-s2-0001")
        self.seg = self.con.execute("SELECT id FROM defective_stock").fetchone()[0]

    def imp(self, amount, key="imp-s2-0001", day=DAY, seg=None, user=None):
        return dd.impair(self.con, user or self.admin, request_key=key, lines=[SegmentIn(seg or self.seg, amount)],
                         disposal_date=day, reason="هبوط سعر", reference="عرض-1")

    def rec(self, amount, key="rec-s2-0001", day=DAY, seg=None):
        return dd.recover(self.con, self.admin, request_key=key, lines=[SegmentIn(seg or self.seg, amount)],
                          disposal_date=day, reason="تعافي السعر", reference="عرض-2")

    def carried(self, seg=None):
        return self.con.execute("SELECT carried_remaining FROM defective_stock WHERE id=?", (seg or self.seg,)).fetchone()[0]

    def last(self):
        return self.con.execute(
            "SELECT l.account_code, l.debit, l.credit FROM journal_lines l WHERE l.entry_id = "
            "(SELECT max(id) FROM journal_entries WHERE source_type='defective_disposal') ORDER BY l.line_no").fetchall()

    def shrink(self, remaining):
        """Stands in for a later sale of units (stage 2b): the first units leave at their current value."""
        now = defective.replay(380000, 4, inventory_defective.events(self.con, self.seg))
        self.con.execute("UPDATE defective_stock SET qty_remaining=?, carried_remaining=? WHERE id=?",
                         (remaining, sum(now[4 - remaining:]), self.seg))


class ImpairRecoverTest(Base):
    def test_impair_posts_dr_5150_cr_1430_and_spreads_over_the_units(self):
        self.imp(40000)
        self.assertEqual(self.carried(), 340000)
        self.assertEqual(self.last(), [("5150", 40000, 0), ("1430", 0, 40000)])
        self.assertEqual(ledger.account_balance(self.con, "1430"), 340000)
        self.assertEqual(self.con.execute("SELECT kind, ledger_amount, entry_id IS NOT NULL FROM defective_disposals")
                         .fetchone(), ("impair", 40000, 1))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_recovery_cap_is_the_shortfall_of_the_remaining_units_only(self):
        self.imp(40000)
        self.shrink(3)                                           # one unit left: its 10000 share goes with it
        self.assertEqual(self.carried(), 255000)
        with self.assertRaises(DefectiveError):
            self.rec(35000)
        self.rec(30000)
        self.assertEqual(self.carried(), 285000)
        self.assertEqual(self.last(), [("5150", 0, 30000), ("1430", 30000, 0)])
        with self.assertRaises(DefectiveError):
            self.rec(1, key="rec-s2-0002")

    def test_recovery_without_a_prior_impairment_and_impairing_more_than_carried_are_refused(self):
        with self.assertRaises(DefectiveError):
            self.rec(1)
        with self.assertRaises(DefectiveError):
            self.imp(380001)
        self.imp(380000)                                         # the whole carried value; every unit reaches zero
        self.assertEqual(self.carried(), 0)
        self.assertEqual(self.con.execute("SELECT qty_remaining FROM defective_stock").fetchone()[0], 4)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.rec(380000, key="rec-s2-0003")                      # and back to the base exactly
        self.assertEqual(self.carried(), 380000)

    def test_small_values_never_go_negative(self):
        item = self.item("S-1")
        layer = self.buy(item, 3, 1, "2024", "small-buy-0001")      # 3 units at 1 piaster each
        sale, line = self.sell(3, "small-sale-001", item=item)
        self.defect(sale, line, 3, "small-ret-001")
        seg = self.con.execute("SELECT id FROM defective_stock WHERE layer_id=?", (layer,)).fetchone()[0]
        self.assertEqual(self.carried(seg), 3)
        self.imp(2, key="small-imp-001", seg=seg)
        self.assertEqual(self.carried(seg), 1)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.rec(1, key="small-rec-001", seg=seg)
        self.assertEqual(self.carried(seg), 2)
        with self.assertRaises(DefectiveError):
            self.imp(3, key="small-imp-002", seg=seg)

    def test_one_document_over_two_segments_has_one_entry_and_two_lines(self):
        sale, line = self.sell(2, "sale-s2-0002", item=self.tire)
        self.defect(sale, line, 2, "ret-s2-0002")
        other = self.con.execute("SELECT max(id) FROM defective_stock").fetchone()[0]
        d = dd.impair(self.con, self.admin, request_key="imp-s2-multi", disposal_date=DAY, reason="هبوط سعر",
                      reference="عرض-3", lines=[SegmentIn(self.seg, 1000), SegmentIn(other, 500)])
        self.assertEqual(self.con.execute("SELECT count(*) FROM defective_disposal_lines WHERE disposal_id=?",
                                          (d.id,)).fetchone()[0], 2)
        self.assertEqual(self.last(), [("5150", 1500, 0), ("1430", 0, 1500)])
        self.assertEqual(inventory.reconcile(self.con), [])


class RulesTest(Base):
    def test_dates_period_permission_and_gate(self):
        with self.assertRaises(DefectiveError):
            self.imp(1000, day="2026-11-01")                     # before the segment entered
        self.imp(1000)
        with self.assertRaises(DefectiveError):
            self.imp(1000, key="imp-s2-0002", day="2026-11-14")  # before the last operation on it
        with self.assertRaises(DefectiveError):
            self.imp(1000, key="imp-s2-0003", day="2999-01-01")
        with self.assertRaises(DefectiveError):
            self.imp(1000, key="imp-s2-0004", user=self.user("cashier1"))
        settings.put(self.con, "inventory.nrv_enabled", "0")
        with self.assertRaises(DefectiveError):
            self.imp(1000, key="imp-s2-0005")

    def test_replay_returns_the_same_document_and_a_changed_payload_is_refused(self):
        first = self.imp(1000)
        again = self.imp(1000)
        self.assertEqual((again.id, again.replayed), (first.id, True))
        self.assertEqual(self.con.execute("SELECT count(*) FROM defective_disposals").fetchone()[0], 1)
        with self.assertRaises(DefectiveError):
            self.imp(2000)

    def test_failure_after_the_writes_rolls_everything_back(self):
        with mock.patch.object(dd, "audit", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
            self.imp(40000)
        self.assertEqual(self.con.execute("SELECT count(*) FROM defective_disposals").fetchone()[0], 0)
        self.assertEqual(self.carried(), 380000)
        self.assertEqual(ledger.account_balance(self.con, "1430"), 380000)
        with mock.patch.object(dd.ledger, "post_entry", side_effect=dd.ledger.LedgerError("x")), \
                self.assertRaises(DefectiveError):
            self.imp(40000)
        self.assertEqual(self.carried(), 380000)

    def test_documents_and_lines_are_immutable_and_unit_range_is_checked(self):
        self.imp(1000)
        for sql in ("UPDATE defective_disposals SET reason = 'x'", "DELETE FROM defective_disposals",
                    "UPDATE defective_disposal_lines SET amount = 1", "DELETE FROM defective_disposal_lines"):
            with self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(sql)
        with self.assertRaises(sqlite3.DatabaseError), transaction(self.con):
            self.con.execute("INSERT INTO defective_disposals (id, number, kind, disposal_date, reference, reason, "
                             "request_key, payload_hash, ledger_amount, user_id) VALUES (99,'X','classify','2026-11-15',"
                             "'abc','abc','k-range-0001','h',0,1)")
            self.con.execute("INSERT INTO defective_disposal_lines (disposal_id, segment_id, unit_from, qty) "
                             "VALUES (99, ?, 3, 2)", (self.seg,))

    def test_reconcile_catches_a_drifted_carried_value(self):
        self.imp(1000)
        self.con.execute("UPDATE defective_stock SET carried_remaining = carried_remaining + 1")
        self.assertTrue(any("المعاد حسابها من الأحداث" in p for p in inventory.reconcile(self.con)))


class ClassifyReverseTest(Base):
    def cls(self, status, key="cls-s2-0001", day=DAY):
        return dd.classify(self.con, self.admin, request_key=key, segment_ids=[self.seg], status=status,
                           disposal_date=day, reason="فحص فني", reference="فحص-1")

    def test_classify_has_no_ledger_effect_and_follows_the_transitions(self):
        before = self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0]
        d = self.cls("cosmetic")
        self.assertEqual(self.con.execute("SELECT status FROM defective_stock").fetchone()[0], "cosmetic")
        self.assertEqual(self.con.execute("SELECT ledger_amount, entry_id FROM defective_disposals WHERE id=?",
                                          (d.id,)).fetchone(), (0, None))
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0], before)
        with self.assertRaises(DefectiveError):
            self.cls("cosmetic", key="cls-s2-0002")
        with self.assertRaises(DefectiveError):
            self.cls("pending", key="cls-s2-0003")
        self.cls("safety", key="cls-s2-0004")
        self.assertEqual(self.con.execute("SELECT status FROM defective_stock").fetchone()[0], "safety")

    def test_reverse_impair_restores_value_and_entry_and_cannot_repeat(self):
        d = self.imp(40000)
        r = dd.reverse(self.con, self.admin, request_key="rev-s2-0001", disposal_id=d.id, reverse_date=DAY,
                       reason="خطأ إدخال")
        self.assertEqual(self.carried(), 380000)
        self.assertEqual(self.last(), [("5150", 0, 40000), ("1430", 40000, 0)])
        self.assertEqual(ledger.account_balance(self.con, "1430"), 380000)
        self.assertEqual(inventory.reconcile(self.con), [])
        for target in (d.id, r.id):
            with self.assertRaises(DefectiveError):
                dd.reverse(self.con, self.admin, request_key=f"rev-s2-x{target}", disposal_id=target,
                           reverse_date=DAY, reason="تكرار")
        self.imp(1000, key="imp-s2-0009")                        # the segment is usable again

    def test_reverse_is_refused_once_a_later_operation_exists_on_the_segment(self):
        d = self.imp(40000)
        self.rec(10000)
        with self.assertRaises(DefectiveError):
            dd.reverse(self.con, self.admin, request_key="rev-s2-0002", disposal_id=d.id, reverse_date=DAY,
                       reason="خطأ إدخال")
        self.assertEqual(self.carried(), 350000)

    def test_reverse_classify_returns_the_old_status_only_if_unchanged(self):
        first = self.cls("cosmetic")
        second = self.cls("safety", key="cls-s2-0005")
        with self.assertRaises(DefectiveError):
            dd.reverse(self.con, self.admin, request_key="rev-s2-0003", disposal_id=first.id, reverse_date=DAY,
                       reason="تصحيح")
        dd.reverse(self.con, self.admin, request_key="rev-s2-0004", disposal_id=second.id, reverse_date=DAY, reason="تصحيح")
        dd.reverse(self.con, self.admin, request_key="rev-s2-0005", disposal_id=first.id, reverse_date=DAY, reason="تصحيح")
        self.assertEqual(self.con.execute("SELECT status FROM defective_stock").fetchone()[0], "pending")
        self.assertEqual(inventory.reconcile(self.con), [])
