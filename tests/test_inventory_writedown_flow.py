"""P07 stage 2: lifecycle, permissions, history checks, idempotency and ledger effects of NRV documents."""
import sqlite3

from morv.infra import inventory, inventory_writedowns as nw, ledger, period_lock, settings
from morv.infra.inventory_writedowns import LineIn, WritedownError
from tests.nrv_helpers import NrvBase

DAY = "2026-11-20"


class FlowTest(NrvBase):
    def prep(self, key="nw-key-0001", day=DAY, layers=None, price=95000, cost=0):
        layers = layers or [self.layers[0]]
        return nw.prepare(self.con, self.admin, request_key=key, valuation_date=day, reason="هبوط السوق",
                          basis="عروض موردين", lines=[LineIn(i, price, cost) for i in layers])

    def test_prepare_has_no_ledger_or_layer_effect(self):
        d = self.prep()
        self.assertEqual((d.status, d.replayed), ("prepared", False))
        self.assertEqual(self.layer(self.layers[0]), (4, 480000, 0))
        self.assertEqual(ledger.account_balance(self.con, "1490"), 0)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_approve_posts_one_balanced_entry_and_ties_1490(self):
        d = self.prep()
        nw.approve(self.con, self.admin, writedown_id=d.id)
        self.assertEqual(self.layer(self.layers[0]), (4, 480000, 100000))     # 480000 - 4*95000
        self.assertEqual((ledger.account_balance(self.con, "5150"), ledger.account_balance(self.con, "1490")),
                         (100000, -100000))
        self.assertEqual(ledger.account_balance(self.con, "1410"), 480000 + 260000)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_mixed_document_posts_gross_lines_and_never_exceeds_cost(self):
        nw.approve(self.con, self.admin, writedown_id=self.prep().id)
        d = nw.prepare(self.con, self.admin, request_key="nw-key-0002", valuation_date=DAY, reason="تحديث",
                       basis="سوق", lines=[LineIn(self.layers[0], 150000, 0), LineIn(self.layers[1], 100000, 0)])
        nw.approve(self.con, self.admin, writedown_id=d.id)
        self.assertEqual(self.layer(self.layers[0])[2], 0)                       # NRV above cost: fully reversed
        self.assertEqual(self.layer(self.layers[1])[2], 60000)
        self.assertEqual(inventory.reconcile(self.con), [])
        lines = self.con.execute("SELECT account_code, debit, credit FROM journal_lines l JOIN journal_entries e "
                                 "ON e.id = l.entry_id WHERE e.source_type='inventory_writedown' AND "
                                 "e.source_id=? ORDER BY l.line_no", (d.id,)).fetchall()
        self.assertEqual(lines, [("5150", 60000, 0), ("1490", 0, 60000), ("1490", 100000, 0), ("5150", 0, 100000)])

    def test_replay_and_conflicting_key(self):
        d = self.prep()
        again = self.prep()
        self.assertEqual((again.id, again.replayed), (d.id, True))
        with self.assertRaises(WritedownError):
            self.prep(price=90000)

    def test_permissions_and_commercial_gate(self):
        cashier = self.user("cash1")
        with self.assertRaises(WritedownError):
            nw.prepare(self.con, cashier, request_key="nw-key-0009", valuation_date=DAY, reason="سبب", basis="أساس",
                       lines=[LineIn(self.layers[0], 1, 0)])
        d = self.prep()
        with self.assertRaises(WritedownError):
            nw.approve(self.con, cashier, writedown_id=d.id)
        settings.put(self.con, "inventory.nrv_enabled", "0")
        for call in (lambda: self.prep("nw-key-0003"), lambda: nw.approve(self.con, self.admin, writedown_id=d.id)):
            with self.assertRaisesRegex(WritedownError, "غير مفعّل"):
                call()
        nw.cancel(self.con, self.admin, writedown_id=d.id, reason="إغلاق قبل التفعيل")     # clearing stays open
        self.assertEqual(period_lock.blockers(self.con, "2026-11-25"), [])

    def test_reject_cancel_need_reason_and_are_final(self):
        a, b = self.prep(), self.prep("nw-key-0004", layers=[self.layers[1]])
        with self.assertRaises(WritedownError):
            nw.reject(self.con, self.admin, writedown_id=a.id, reason=" ")
        nw.reject(self.con, self.admin, writedown_id=a.id, reason="الدليل ضعيف")
        nw.cancel(self.con, self.admin, writedown_id=b.id, reason="أُعدّ بالخطأ")
        for d in (a, b):
            with self.assertRaises(WritedownError):
                nw.approve(self.con, self.admin, writedown_id=d.id)
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_entries WHERE source_type="
                                          "'inventory_writedown'").fetchone()[0], 0)

    def test_separate_approver_blocks_the_preparer(self):
        settings.put(self.con, "inventory.writedown.separate_approver", "1")
        d = self.prep()
        with self.assertRaisesRegex(WritedownError, "المُعِدّ"):
            nw.approve(self.con, self.admin, writedown_id=d.id)

    def test_approval_refused_when_a_movement_netted_to_the_same_balances(self):
        d = self.prep()
        sale, line = self.sell(1, "sale-key-0001", "2026-11-12")
        self.give_back(sale, line, 1, "ret-key-0001", "2026-11-13")           # qty and cost are back to the same values
        self.assertEqual(self.layer(self.layers[0])[:2], (4, 480000))
        with self.assertRaisesRegex(WritedownError, "حركة"):
            nw.approve(self.con, self.admin, writedown_id=d.id)
        self.assertEqual(self.layer(self.layers[0])[2], 0)

    def test_valuation_dated_before_a_movement_or_a_later_valuation_is_refused(self):
        self.sell(1, "sale-key-0002", "2026-11-12")
        with self.assertRaisesRegex(WritedownError, "حركة"):
            self.prep(day="2026-11-11")
        nw.approve(self.con, self.admin, writedown_id=self.prep("nw-key-0005", day="2026-11-15").id)
        with self.assertRaisesRegex(WritedownError, "تقييم سابق"):
            self.prep("nw-key-0006", day="2026-11-14", layers=[self.layers[0]])
        with self.assertRaisesRegex(WritedownError, "استلام"):
            self.prep("nw-key-0007", day="2026-10-30", layers=[self.layers[1]])

    def test_confirmation_without_entry_posts_but_respects_the_period_lock(self):
        d = self.prep(price=130000, layers=[self.layers[1]])                    # NRV equals cost: delta 0
        nw.approve(self.con, self.admin, writedown_id=d.id)
        self.assertIsNone(self.con.execute("SELECT entry_id FROM inventory_writedowns WHERE id=?", (d.id,)).fetchone()[0])
        self.assertEqual(inventory.reconcile(self.con), [])

    def raw_lock(self, through):
        self.con.execute("INSERT INTO period_locks (id, number, request_key, payload_hash, kind, through_date, user_id) "
                         "VALUES (900, 'PL-TEST-900', 'raw-lock-0001', 'x', 'lock', ?, ?)", (through, self.admin.id))

    def test_prepare_refused_inside_a_locked_period(self):
        self.raw_lock("2026-11-08")
        with self.assertRaisesRegex(WritedownError, "مقفلة"):
            self.prep(day="2026-11-07", price=130000, layers=[self.layers[1]])

    def test_confirmation_without_entry_cannot_post_inside_a_locked_period(self):
        d = self.prep(day="2026-11-05", price=130000, layers=[self.layers[1]])
        self.raw_lock("2026-11-08")                                             # a lock that reached the period afterwards
        with self.assertRaisesRegex(WritedownError, "مقفلة"):
            nw.approve(self.con, self.admin, writedown_id=d.id)
        with self.assertRaises(sqlite3.IntegrityError):                          # the database refuses it even without the guard
            self.con.execute("UPDATE inventory_writedowns SET status='posted', decided_by=?, "
                             "decided_at='2026-11-30 10:00:00' WHERE id=?", (self.admin.id, d.id))
        self.assertEqual(self.con.execute("SELECT status FROM inventory_writedowns WHERE id=?", (d.id,)).fetchone()[0],
                         "prepared")

    def test_pending_document_blocks_the_lock_for_everyone_until_decided(self):
        d = self.prep(day="2026-11-05")
        with self.assertRaises(period_lock.LockError) as ctx:
            period_lock.lock_period(self.con, self.admin, request_key="lock-key-0004", through_date="2026-11-08")
        self.assertIn(d.number, str(ctx.exception))
        nw.reject(self.con, self.admin, writedown_id=d.id, reason="لا دليل كافٍ")
        period_lock.lock_period(self.con, self.admin, request_key="lock-key-0005", through_date="2026-11-08")

    def test_void_mirrors_and_is_refused_after_a_movement_or_a_later_valuation(self):
        d = nw.approve(self.con, self.admin, writedown_id=self.prep().id)
        v = nw.void(self.con, self.admin, request_key="void-key-0001", writedown_id=d.id, void_date=DAY, reason="تقييم خاطئ")
        self.assertEqual(self.layer(self.layers[0])[2], 0)
        self.assertEqual(ledger.account_balance(self.con, "1490"), 0)
        self.assertEqual(nw.void(self.con, self.admin, request_key="void-key-0001", writedown_id=d.id, void_date=DAY,
                                 reason="تقييم خاطئ").replayed, True)
        with self.assertRaisesRegex(WritedownError, "مُبطَل"):
            nw.void(self.con, self.admin, request_key="void-key-0002", writedown_id=d.id, void_date=DAY, reason="مرة ثانية")
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(v.status, "posted")

    def test_void_refused_after_movement_netting_to_same_balances(self):
        d = nw.approve(self.con, self.admin, writedown_id=self.prep().id)
        sale, line = self.sell(1, "sale-key-0003", "2026-11-21")
        self.give_back(sale, line, 1, "ret-key-0003", "2026-11-22")
        self.assertEqual(self.layer(self.layers[0]), (4, 480000, 100000))        # balances equal the post-approval state
        with self.assertRaisesRegex(WritedownError, "حركة"):
            nw.void(self.con, self.admin, request_key="void-key-0003", writedown_id=d.id, void_date="2026-11-23",
                    reason="بعد حركة")

    def test_void_refused_when_a_later_valuation_exists(self):
        d = nw.approve(self.con, self.admin, writedown_id=self.prep().id)
        nw.approve(self.con, self.admin, writedown_id=self.prep("nw-key-0011", day="2026-11-22", price=100000).id)
        with self.assertRaisesRegex(WritedownError, "تقييم لاحق|تغيّرت"):
            nw.void(self.con, self.admin, request_key="void-key-0004", writedown_id=d.id, void_date="2026-11-23",
                    reason="بعد تقييم لاحق")
