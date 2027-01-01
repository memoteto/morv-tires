"""P07 stage 2: schema guards, history of upgrade, atomic failure, concurrency, rounding sweep and file restore."""
import random
import sqlite3
import threading
from unittest import mock

from morv.infra import backup, inventory, inventory_writedowns as nw, ledger, period_lock, purchasing
from morv.infra import sale_returns
from morv.infra.db.connection import open_db
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.db.migrator import current_version, load_migrations, migrate
from morv.infra.inventory_writedowns import LineIn, WritedownError
from tests.nrv_helpers import NrvBase


class SafetyTest(NrvBase):
    def prep(self, key, layers=None, price=95000, day="2026-11-20"):
        return nw.prepare(self.con, self.admin, request_key=key, valuation_date=day, reason="هبوط السوق",
                          basis="عروض موردين", lines=[LineIn(i, price, 0) for i in (layers or [self.layers[0]])])

    def snap(self):
        return (self.con.execute("SELECT id, qty_remaining, cost_remaining, writedown_remaining FROM cost_layers "
                                 "ORDER BY id").fetchall(),
                self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0],
                self.con.execute("SELECT count(*) FROM audit_log").fetchone()[0],
                self.con.execute("SELECT status, entry_id FROM inventory_writedowns ORDER BY id").fetchall())

    # ---- schema ----
    def test_layer_check_and_immutability_triggers(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE cost_layers SET writedown_remaining = cost_remaining + 1 WHERE id=?", (self.layers[0],))
        d = self.prep("nw-key-1001")
        nw.approve(self.con, self.admin, writedown_id=d.id)
        for sql in ("DELETE FROM inventory_writedowns", "DELETE FROM inventory_writedown_lines",
                    "UPDATE inventory_writedown_lines SET delta = delta", "UPDATE inventory_writedowns SET reason='xxxx'",
                    "UPDATE inventory_writedowns SET status='cancelled'"):
            with self.assertRaises(sqlite3.DatabaseError, msg=sql):
                self.con.execute(sql)

    def test_header_checks_reject_inconsistent_rows(self):
        sql = ("INSERT INTO inventory_writedowns (number, request_key, payload_hash, kind, status, valuation_date, "
               "reason, basis, prepared_by, reverses_id, decided_by, decided_at, decision_reason) "
               "VALUES ('N1','key-12345','h',?,?,'2026-11-20','سبب','أساس',?,?,?,?,?)")
        uid, now = self.admin.id, "2026-11-30 10:00:00"
        for row in (("valuation", "posted", uid, None, uid, now, None),       # a valuation must start prepared
                    ("void", "posted", uid, None, uid, now, None),            # a void must reverse something
                    ("valuation", "prepared", uid, None, uid, None, None)):   # a prepared one has no decision
            with self.assertRaises(sqlite3.DatabaseError, msg=str(row)):
                self.con.execute(sql, row)
        d = self.prep("nw-key-1010")
        with self.assertRaises(sqlite3.IntegrityError):                          # a rejection needs a reason
            self.con.execute("UPDATE inventory_writedowns SET status='rejected', decided_by=?, decided_at=? "
                             "WHERE id=?", (uid, now, d.id))

    # ---- failure injection: nothing survives a mid-way failure ----
    def test_failures_after_each_write_roll_everything_back(self):
        d = self.prep("nw-key-1002")
        before = self.snap()
        for target in ("morv.infra.inventory_writedowns._finalize", "morv.infra.inventory_writedowns.audit"):
            with mock.patch(target, side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    nw.approve(self.con, self.admin, writedown_id=d.id)
            self.assertEqual(self.snap(), before)
        with mock.patch("morv.infra.ledger.post_entry", side_effect=ledger.LedgerError("boom")):
            with self.assertRaises(WritedownError):
                nw.approve(self.con, self.admin, writedown_id=d.id)
        self.assertEqual(self.snap(), before)
        nw.approve(self.con, self.admin, writedown_id=d.id)                      # still works afterwards
        after = self.snap()
        with mock.patch("morv.infra.inventory_writedowns.audit", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                nw.void(self.con, self.admin, request_key="void-key-1001", writedown_id=d.id,
                        void_date="2026-11-21", reason="سبب الإبطال")
        self.assertEqual(self.snap(), after)
        self.assertEqual(inventory.reconcile(self.con), [])

    # ---- concurrency: two connections on one WAL file ----
    def race(self, *jobs):
        out, gate = [None] * len(jobs), threading.Barrier(len(jobs))

        def run(i, job):
            con = open_db(self.dir / "t.db")        # one connection per thread, as the application does
            gate.wait()
            try:
                out[i] = ("ok", job(con))
            except Exception as e:      # noqa: BLE001 - the outcome is asserted by the callers
                out[i] = ("err", e)
            finally:
                con.close()
        ts = [threading.Thread(target=run, args=(i, j)) for i, j in enumerate(jobs)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        return out

    def test_two_approvals_of_one_document_post_exactly_once(self):
        d = self.prep("nw-key-1003")
        out = self.race(lambda c: nw.approve(c, self.admin, writedown_id=d.id),
                        lambda c: nw.approve(c, self.admin, writedown_id=d.id))
        self.assertEqual(sorted(o[0] for o in out), ["err", "ok"])
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_entries WHERE source_type="
                                          "'inventory_writedown'").fetchone()[0], 1)
        self.assertEqual(self.layer(self.layers[0])[2], 100000)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_two_returns_of_the_same_sold_unit_restore_the_writedown_once(self):
        d = self.prep("nw-key-1010")
        nw.approve(self.con, self.admin, writedown_id=d.id)
        sale, line = self.sell(1, "race-sale-0001", "2026-11-21")
        out = self.race(lambda c: sale_returns.post_return(c, self.admin, request_key="race-ret-0001", sale_id=sale.id,
                                                           lines=[ReturnLineIn(line, 1, "sound")], reason="سبب وهمي",
                                                           refund_method="cash", return_date="2026-11-22"),
                        lambda c: sale_returns.post_return(c, self.admin, request_key="race-ret-0002", sale_id=sale.id,
                                                           lines=[ReturnLineIn(line, 1, "sound")], reason="سبب وهمي",
                                                           refund_method="cash", return_date="2026-11-22"))
        self.assertEqual(sorted(o[0] for o in out), ["err", "ok"])
        self.assertEqual(self.layer(self.layers[0]), (4, 480000, 100000))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_approve_versus_reject_and_versus_lock_have_one_winner(self):
        d, e = self.prep("nw-key-1004"), self.prep("nw-key-1005", layers=[self.layers[1]], price=100000)
        out = self.race(lambda c: nw.approve(c, self.admin, writedown_id=d.id),
                        lambda c: nw.reject(c, self.admin, writedown_id=d.id, reason="رفض متزامن"))
        self.assertEqual(sorted(o[0] for o in out), ["err", "ok"])
        status = self.con.execute("SELECT status FROM inventory_writedowns WHERE id=?", (d.id,)).fetchone()[0]
        self.assertEqual(self.layer(self.layers[0])[2], 100000 if status == "posted" else 0)
        out = self.race(lambda c: nw.approve(c, self.admin, writedown_id=e.id),
                        lambda c: period_lock.lock_period(c, self.admin, request_key="lock-key-1001",
                                                          through_date="2026-11-25"))
        status = self.con.execute("SELECT status FROM inventory_writedowns WHERE id=?", (e.id,)).fetchone()[0]
        locked = ledger.locked_through(self.con)
        self.assertFalse(status == "prepared" and locked)                          # a lock never strands a prepared doc
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_same_key_prepared_concurrently_makes_one_document(self):
        args = dict(request_key="nw-key-1006", valuation_date="2026-11-20", reason="هبوط", basis="عروض",
                    lines=[LineIn(self.layers[0], 95000, 0)])
        out = self.race(lambda c: nw.prepare(c, self.admin, **args), lambda c: nw.prepare(c, self.admin, **args))
        self.assertEqual([o[0] for o in out], ["ok", "ok"])
        self.assertEqual(self.con.execute("SELECT count(*) FROM inventory_writedowns").fetchone()[0], 1)

    def test_approve_versus_a_sale_never_leaves_a_stale_valuation(self):
        d = self.prep("nw-key-1007")

        def sale(c2):
            from morv.core.sales_rules import Payment
            from morv.infra import sales
            from morv.infra.sales import SaleLineIn
            return sales.post_sale(c2, self.admin, request_key="sale-key-1007", customer_id=None,
                                   lines=[SaleLineIn(self.tire, 1, 200000)],
                                   payments=[Payment("cash", 200000, received=200000)], sale_date="2026-11-21")
        out = self.race(lambda c: nw.approve(c, self.admin, writedown_id=d.id), sale)
        status = self.con.execute("SELECT status FROM inventory_writedowns WHERE id=?", (d.id,)).fetchone()[0]
        self.assertIn(status, ("prepared", "posted"))
        self.assertEqual(inventory.reconcile(self.con), [])
        if status == "posted":                                                     # approval won: the sale saw the layer after it
            self.assertEqual(out[0][0], "ok")

    # ---- rounding sweep over random layers (fixed seed) ----
    def test_random_layers_tie_to_the_ledger_and_never_exceed_cost(self):
        rnd = random.Random(7)
        layers = [self.buy(self.item(f"R-{i}"), rnd.randint(1, 9), rnd.randint(1, 500000), "2024", f"rnd-key-{i:04d}")
                  for i in range(25)]
        for rnd_round in range(3):
            lines = [LineIn(layer, rnd.choice((0, 1, rnd.randint(1, 600000))), rnd.choice((0, 0, rnd.randint(1, 5000))))
                     for layer in layers]
            d = nw.prepare(self.con, self.admin, request_key=f"rnd-doc-{rnd_round:04d}", valuation_date="2026-11-20",
                           reason="مسح عشوائي", basis="بذرة ثابتة", lines=lines)
            nw.approve(self.con, self.admin, writedown_id=d.id)
            self.assertEqual(inventory.reconcile(self.con), [])
            self.assertEqual(self.con.execute("SELECT count(*) FROM cost_layers WHERE writedown_remaining > "
                                              "cost_remaining").fetchone()[0], 0)

    # ---- reconcile detects tampering ----
    def test_reconcile_flags_a_layer_balance_and_an_entry_that_disagree(self):
        nw.approve(self.con, self.admin, writedown_id=self.prep("nw-key-1008").id)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.con.execute("UPDATE cost_layers SET writedown_remaining = writedown_remaining - 1 WHERE id=?", (self.layers[0],))
        text = " ".join(inventory.reconcile(self.con))
        self.assertIn("الانخفاض", text)
        self.assertIn("1490", text)

    # ---- file-level restore keeps data and guards ----
    def test_snapshot_copy_keeps_documents_triggers_and_reconcile(self):
        nw.approve(self.con, self.admin, writedown_id=self.prep("nw-key-1009").id)
        dest = self.dir / "copy.db"
        backup._snapshot(self.con, dest)
        copy = open_db(dest)
        self.addCleanup(copy.close)
        self.assertEqual(inventory.reconcile(copy), [])
        self.assertEqual(copy.execute("SELECT status FROM inventory_writedowns").fetchone()[0], "posted")
        with self.assertRaises(sqlite3.DatabaseError):
            copy.execute("DELETE FROM inventory_writedowns")


class UpgradeTest(NrvBase):
    """45 to 46 on a database that already holds purchases, a sale and a return."""

    def setUp(self):
        super().setUp()
        self.migs = load_migrations()
        self.assertEqual(self.migs[45].name, "inventory_writedowns")

    def test_upgrade_adds_only_the_new_objects(self):
        con = open_db(self.dir / "old.db", create=True)
        self.addCleanup(con.close)
        migrate(con, self.migs[:45])
        self.assertEqual(current_version(con), 45)
        from morv.infra import sales, users
        admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
        con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        item = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire','TR-9','TR-9','tr-9',200000,180000,160000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(con, admin, request_key="old-buy-0001", supplier_id=1, supplier_invoice_no="S-1",
                                invoice_date="2026-11-01", lines=[purchasing.PurchaseLine(item, 3, 100000, "2024")])
        from morv.core.sales_rules import Payment
        sales.post_sale(con, admin, request_key="old-sale-0001", customer_id=None,
                        lines=[sales.SaleLineIn(item, 1, 200000)], payments=[Payment("cash", 200000, received=200000)],
                        sale_date="2026-11-10")
        tables = ("journal_entries", "journal_lines", "stock_lots", "stock_issues", "cost_allocations", "audit_log")
        before = {t: con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}
        layers_before = con.execute("SELECT id, item_id, qty_remaining, cost_remaining FROM cost_layers").fetchall()
        migrate(con, self.migs[:46])
        self.assertEqual(current_version(con), 46)
        self.assertEqual({t: con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}, before)
        self.assertEqual(con.execute("SELECT id, item_id, qty_remaining, cost_remaining FROM cost_layers").fetchall(),
                         layers_before)
        self.assertEqual(con.execute("SELECT DISTINCT writedown_remaining FROM cost_layers").fetchall(), [(0,)])
        self.assertEqual(inventory.reconcile(con), [])
        sales.post_sale(con, admin, request_key="old-sale-0002", customer_id=None,
                        lines=[sales.SaleLineIn(item, 1, 200000)], payments=[Payment("cash", 200000, received=200000)],
                        sale_date="2026-11-11")
        self.assertEqual(inventory.reconcile(con), [])


class UpgradeTo47Test(NrvBase):
    """46 to 47 on a database with a written-down layer and a sale made before the release rule existed."""

    def test_old_allocations_keep_zero_release_and_reconcile_stays_clean(self):
        from morv.core.sales_rules import Payment
        from morv.infra import purchasing, sales, users
        migs = load_migrations()
        self.assertEqual(migs[46].name, "allocation_writedown_release")
        con = open_db(self.dir / "v46.db", create=True)
        self.addCleanup(con.close)
        migrate(con, migs[:46])
        admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
        con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        item = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire','TR-9','TR-9','tr-9',200000,180000,160000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(con, admin, request_key="v46-buy-0001", supplier_id=1, supplier_invoice_no="S-1",
                                invoice_date="2026-11-01", lines=[purchasing.PurchaseLine(item, 4, 100000, "2024")])
        sales.post_sale(con, admin, request_key="v46-sale-0001", customer_id=None,
                        lines=[sales.SaleLineIn(item, 1, 200000)], payments=[Payment("cash", 200000, received=200000)],
                        sale_date="2026-11-10")
        before = con.execute("SELECT id, issue_id, layer_id, qty, cost FROM cost_allocations ORDER BY id").fetchall()
        migrate(con, migs[:47])
        self.assertEqual(current_version(con), 47)
        self.assertEqual(con.execute("SELECT id, issue_id, layer_id, qty, cost FROM cost_allocations ORDER BY id").fetchall(),
                         before)
        self.assertEqual(con.execute("SELECT DISTINCT writedown_released FROM cost_allocations").fetchall(), [(0,)])
        self.assertEqual(inventory.reconcile(con), [])
        sales.post_sale(con, admin, request_key="v46-sale-0002", customer_id=None,
                        lines=[sales.SaleLineIn(item, 1, 200000)], payments=[Payment("cash", 200000, received=200000)],
                        sale_date="2026-11-11")
        self.assertEqual(inventory.reconcile(con), [])


class UpgradeTo48Test(NrvBase):
    """47 to 48 on a database holding a sale and a return made before restores existed."""

    def test_old_return_lines_keep_zero_release_and_new_returns_work(self):
        from morv.core.sales_rules import Payment
        from morv.infra import purchasing, sales, users
        migs = load_migrations()
        self.assertEqual(migs[47].name, "return_writedown_restore")
        con = open_db(self.dir / "v47.db", create=True)
        self.addCleanup(con.close)
        migrate(con, migs[:47])
        admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
        con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        item = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire','TR-9','TR-9','tr-9',200000,180000,160000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(con, admin, request_key="v47-buy-0001", supplier_id=1, supplier_invoice_no="S-1",
                                invoice_date="2026-11-01", lines=[purchasing.PurchaseLine(item, 4, 100000, "2024")])
        sale = sales.post_sale(con, admin, request_key="v47-sale-0001", customer_id=None,
                               lines=[sales.SaleLineIn(item, 2, 200000)],
                               payments=[Payment("cash", 400000, received=400000)], sale_date="2026-11-10")
        line = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(con, admin, request_key="v47-ret-0001", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="سبب وهمي", refund_method="cash",
                                 return_date="2026-11-11")
        before = con.execute("SELECT id, return_id, sale_line_id, qty, value, cost FROM sale_return_lines").fetchall()
        migrate(con, migs[:48])
        self.assertEqual(current_version(con), 48)
        self.assertEqual(con.execute("SELECT id, return_id, sale_line_id, qty, value, cost FROM sale_return_lines")
                         .fetchall(), before)
        self.assertEqual(con.execute("SELECT DISTINCT writedown_released FROM sale_return_lines").fetchall(), [(0,)])
        self.assertEqual(inventory.reconcile(con), [])
        sale_returns.post_return(con, admin, request_key="v47-ret-0002", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="سبب وهمي", refund_method="cash",
                                 return_date="2026-11-12")
        self.assertEqual(inventory.reconcile(con), [])
