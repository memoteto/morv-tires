"""Exercise license expiry against actual SQLite operations and posted sales."""
import sqlite3
import unittest

from morv.core.licensing import LicenseError
from morv.infra import inventory
from morv.infra.db.connection import open_db, read_snapshot, transaction
from morv.infra.license_gate import LicenseGate
from tests import test_license_state, test_sales
from tests.test_licensing import DAY, START
from morv.core.sales_rules import Payment
from morv.infra.sales import SaleLineIn


class LicenseWriteGateTest(unittest.TestCase):
    def setUp(self):
        self.clock = test_license_state.LicenseStateTest()
        self.clock.setUp()
        self.addCleanup(self.clock.doCleanups)
        self.gate = LicenseGate(self.clock.store)
        self.gate.activate(self.clock.token(days=1))
        self.shop = test_sales.SalesTest()
        self.shop.setUp()
        self.addCleanup(self.shop.tearDown)
        self.shop.con.close()
        self.shop.con = open_db(self.shop.dir / "s.db", license_gate=self.gate)
        self.con = self.shop.con

    def expire(self):
        self.clock.wall = START + DAY
        self.clock.tick = DAY * 1_000_000_000

    def test_sale_works_until_expiry_and_preserves_all_business_data(self):
        def post():
            return self.shop.post([SaleLineIn(self.shop.tire, 1, 200000)],
                                  [Payment("cash", 200000, received=200000)])
        post()
        before = list(self.con.iterdump())
        self.expire()
        with self.assertRaises(sqlite3.DatabaseError):
            post()
        self.assertFalse(self.con.in_transaction)
        self.assertEqual(list(self.con.iterdump()), before)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(self.con.execute("SELECT sum(debit-credit) FROM journal_lines").fetchone()[0], 0)
        self.gate.activate(self.clock.token(permanent=True, start=self.clock.wall))
        post()
        self.assertEqual(self.shop.counts()[0], 2)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_identical_direct_statement_and_cursor_are_denied_after_expiry(self):
        sql = "UPDATE items SET price_retail=? WHERE id=?"
        self.con.execute(sql, (220000, self.shop.tire))
        cursor = self.con.cursor()
        cursor.execute(sql, (230000, self.shop.tire))
        self.expire()
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute(sql, (240000, self.shop.tire))
        with self.assertRaises(sqlite3.DatabaseError):
            cursor.execute(sql, (250000, self.shop.tire))
        with self.assertRaises(sqlite3.DatabaseError):
            cursor.executemany(sql, [(260000, self.shop.tire)])
        self.assertEqual(self.con.execute("SELECT price_retail FROM items WHERE id=?",
                                          (self.shop.tire,)).fetchone()[0], 230000)

    def test_expiry_inside_transaction_rolls_back_before_commit(self):
        before = list(self.con.iterdump())
        with self.assertRaises(sqlite3.DatabaseError):
            with transaction(self.con):
                self.con.execute("UPDATE items SET price_retail=123 WHERE id=?", (self.shop.tire,))
                self.expire()
        self.assertFalse(self.con.in_transaction)
        self.assertEqual(list(self.con.iterdump()), before)

    def test_reads_and_sqlite_snapshot_remain_available(self):
        self.expire()
        with read_snapshot(self.con):
            self.assertTrue(self.con.execute("SELECT * FROM items").fetchall())
            self.assertTrue(self.con.execute("PRAGMA table_info(items)").fetchall())
        dest = sqlite3.connect(":memory:")
        try:
            self.con.backup(dest)
            self.assertEqual(list(dest.iterdump()), list(self.con.iterdump()))
        finally:
            dest.close()
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("PRAGMA user_version=999")
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("CREATE TABLE invalid(id)")
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("ATTACH DATABASE ':memory:' AS other")

    def test_new_connections_and_missing_license_fail_closed(self):
        self.expire()
        other = open_db(self.shop.dir / "s.db", license_gate=self.gate)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                other.execute("UPDATE items SET price_retail=0")
        finally:
            other.close()
        self.clock.path.unlink()
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE items SET price_retail=0")
        missing_db = self.shop.dir / "new.db"
        with self.assertRaises(LicenseError):
            open_db(missing_db, create=True, license_gate=self.gate)
        self.assertFalse(missing_db.exists())

    def test_failure_scope_writes_only_the_marker_and_the_run_row_after_expiry(self):
        from morv.infra import backup, settings
        from morv.infra.db.connection import _license_maintenance, transaction
        self.expire()
        backup.record_closing_failure(self.con)
        self.assertTrue(settings.get(self.con, backup._CLOSING_FAILED_AT, ""))
        self.assertEqual(1, self.con.execute("SELECT count(*) FROM backup_runs WHERE status='failed'").fetchone()[0])
        with _license_maintenance(self.con, "backup_failure"):
            with transaction(self.con):
                for sql in ("UPDATE items SET price_retail=0", "INSERT INTO audit_log (action) VALUES ('x')",
                            "UPDATE backup_runs SET status='ok'", "DELETE FROM backup_runs"):
                    with self.assertRaises(sqlite3.DatabaseError):
                        self.con.execute(sql)

    def test_maintenance_cannot_admit_business_transaction(self):
        from morv.infra.db.connection import NestedTransaction, _license_maintenance
        before = list(self.con.iterdump())
        self.expire()
        for scope in ("login", "password", "backup_record", "backup_setting", "backup_failure", "preference"):
            with _license_maintenance(self.con, scope):
                with self.assertRaises(sqlite3.DatabaseError):
                    self.con.execute("UPDATE items SET price_retail=0")
                with self.assertRaises(sqlite3.DatabaseError):
                    self.con.execute("UPDATE users SET role='manager'")
        with read_snapshot(self.con):
            with self.assertRaises(NestedTransaction):
                with _license_maintenance(self.con, "login"):
                    self.fail("maintenance admitted an existing transaction")
        self.assertEqual(list(self.con.iterdump()), before)
