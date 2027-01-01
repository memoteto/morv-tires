"""Migration 0080 adds one lookup index on cost_layers(item_id): data untouched, the item history query uses it."""
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import ledger, purchasing, sales, stock_asof, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import current_version, load_migrations, migrate
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn


class CostLayersItemIndexMigrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="morv_layer_index_")
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.con = open_db(self.folder / "old.db", create=True)
        self.addCleanup(self.con.close)
        self.migrations = load_migrations()
        self.index = next(m for m in self.migrations if m.name == "cost_layers_item_index")
        migrate(self.con, [m for m in self.migrations if m.version < self.index.version])
        self.assertEqual(current_version(self.con), self.index.version - 1)
        self.admin = users.create_user(self.con, None, "index_admin", "مدير اختبار", "Admin12345", "manager")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001')")
        self.item = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire', 'IDX-TR', 'إطار', 'اطار', 200000, 200000, 200000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(self.con, self.admin, request_key="idx-buy-0001", supplier_id=1,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(self.item, 5, 100000, "2124")])
        sales.post_sale(self.con, self.admin, request_key="idx-sale-0001", customer_id=None,
                        lines=[SaleLineIn(self.item, 1, 200000)],
                        payments=[Payment("cash", 200000, received=200000)], sale_date="2026-11-02")

    def posted(self):
        tables = ("cost_layers", "cost_allocations", "journal_entries", "journal_lines")
        return {t: tuple(self.con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}

    def test_upgrade_adds_only_the_index_and_preserves_data(self):
        self.assertIsNone(self.con.execute("SELECT 1 FROM sqlite_master WHERE name = 'cost_layers_item'").fetchone())
        before, balance = self.posted(), ledger.account_balance(self.con, "1410")
        through_index = [m for m in self.migrations if m.version <= self.index.version]   # later ones may exist
        self.assertEqual(migrate(self.con, through_index), [self.index.version])
        self.assertEqual(migrate(self.con, through_index), [])
        self.assertEqual(self.posted(), before)
        self.assertEqual(ledger.account_balance(self.con, "1410"), balance)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual([r[2] for r in self.con.execute("PRAGMA index_info(cost_layers_item)")], ["item_id"])
        self.assertEqual(self.con.execute("SELECT tbl_name FROM sqlite_master WHERE name = 'cost_layers_item'")
                         .fetchone()[0], "cost_layers")

    def test_the_item_history_query_reads_layers_through_the_index(self):
        migrate(self.con, self.migrations)
        seen = []
        self.con.set_trace_callback(seen.append)
        stock_asof._negative_days(self.con, self.item)
        self.con.set_trace_callback(None)
        sql = next(q for q in seen if q.startswith("WITH ev"))
        plan = " | ".join(r[3] for r in self.con.execute("EXPLAIN QUERY PLAN " + sql))
        self.assertIn("cost_layers_item", plan)

    def test_fresh_database_has_the_index(self):
        fresh = open_main_db(self.folder / "fresh.db")
        try:
            names = {r[0] for r in fresh.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
            self.assertIn("cost_layers_item", names)
        finally:
            fresh.close()


if __name__ == "__main__":
    unittest.main()
