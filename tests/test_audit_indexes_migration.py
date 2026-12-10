"""Migration 0070 adds lookup indexes only: data and ledger are untouched and real queries use them."""
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import ledger, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import current_version, load_migrations, migrate
from morv.infra.sales import SaleLineIn

INDEXES = {
    "sales_customer": ("sales", ["customer_id"]),
    "stock_movements_item": ("stock_movements", ["item_id"]),
}


class AuditIndexesMigrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="morv_audit_index_")
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.con = open_db(self.folder / "old.db", create=True)
        self.addCleanup(self.con.close)
        self.migrations = load_migrations()
        self.index = next(m for m in self.migrations if m.name == "audit_performance_indexes")
        migrate(self.con, [m for m in self.migrations if m.version < self.index.version])
        self.assertEqual(current_version(self.con), self.index.version - 1)
        admin = users.create_user(self.con, None, "index_admin", "مدير اختبار", "Admin12345", "manager")
        item = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service', 'IDX-SV', 'خدمة', 'خدمه', 100000, 100000, 100000) RETURNING id").fetchone()[0]
        self.customer = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل اختبار', 'عميل اختبار', '01000000123', 1000000) RETURNING id").fetchone()[0]
        for n, method in enumerate(("cash", "credit", "cash")):
            payment = Payment("cash", 100000, received=100000) if method == "cash" else Payment("credit", 100000)
            sales.post_sale(self.con, admin, request_key=f"idx-sale-{n:04d}",
                            customer_id=self.customer if method == "credit" else None,
                            lines=[SaleLineIn(item, 1, 100000)], payments=[payment], sale_date="2026-11-10")
        self.item = item

    def posted(self):
        tables = ("sales", "sale_lines", "journal_entries", "journal_lines")
        return {t: tuple(self.con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}

    def test_upgrade_adds_only_indexes_and_preserves_data(self):
        for name in INDEXES:
            self.assertIsNone(self.con.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone())
        before, balance = self.posted(), ledger.account_balance(self.con, "1110")
        through_index = [m for m in self.migrations if m.version <= self.index.version]   # later ones may exist
        self.assertEqual(migrate(self.con, through_index), [self.index.version])
        self.assertEqual(migrate(self.con, through_index), [])
        self.assertEqual(self.posted(), before)
        self.assertEqual(ledger.account_balance(self.con, "1110"), balance)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        for name, (table, columns) in INDEXES.items():
            self.assertEqual([r[2] for r in self.con.execute(f"PRAGMA index_info({name})")], columns, name)
            self.assertEqual(self.con.execute("SELECT tbl_name FROM sqlite_master WHERE name = ?", (name,)).fetchone()[0], table)

    def test_real_queries_use_the_new_indexes(self):
        migrate(self.con, self.migrations)
        probes = {
            "sales_customer": ("SELECT count(*), max(sale_date) FROM sales WHERE customer_id=?", (self.customer,)),
            "stock_movements_item": ("SELECT coalesce(sum(qty), 0) FROM stock_movements WHERE item_id = ? "
                                     "AND date(at) < ?", (self.item, "2026-12-01")),
        }
        for name, (sql, params) in probes.items():
            plan = " | ".join(r[3] for r in self.con.execute("EXPLAIN QUERY PLAN " + sql, params))
            self.assertIn(name, plan)

    def test_fresh_database_has_the_indexes(self):
        fresh = open_main_db(self.folder / "fresh.db")
        try:
            names = {r[0] for r in fresh.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
            self.assertLessEqual(set(INDEXES), names)
        finally:
            fresh.close()


if __name__ == "__main__":
    unittest.main()
