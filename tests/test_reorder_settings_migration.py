"""Migration 0086 only adds the per-item reorder settings table; existing data stays exactly as it was."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.infra import purchasing, reorder_settings, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import current_version, load_migrations, migrate
from morv.infra.purchasing import PurchaseLine

DATA_TABLES = ("users", "suppliers", "items", "purchase_invoices", "purchase_lines", "stock_lots", "stock_movements",
               "cost_layers", "journal_entries", "journal_lines", "audit_log", "settings")


class ReorderSettingsMigrationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="morv_mig86_")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "old.db"
        self.migrations = load_migrations()
        self.target = next(m for m in self.migrations if m.name == "item_reorder_settings")

    def old_db(self):
        con = open_db(self.path, create=True)
        self.addCleanup(con.close)
        migrate(con, [m for m in self.migrations if m.version < self.target.version])
        self.assertEqual(current_version(con), self.target.version - 1)
        return con

    def test_upgrading_a_populated_database_changes_no_existing_row_and_adds_an_empty_table(self):
        con = self.old_db()
        self.assertIsNone(con.execute("SELECT 1 FROM sqlite_master WHERE name='item_reorder_settings'").fetchone())
        admin = users.create_user(con, None, "mg86_admin", "مدير", "Admin12345", "manager")
        con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001')")
        tire = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super, min_qty) "
                           "VALUES ('tire', 'MG-86', 'إطار', 'اطار', 200000, 200000, 200000, 7) RETURNING id").fetchone()[0]
        purchasing.post_invoice(con, admin, request_key="mg86-buy-0001", supplier_id=1, supplier_invoice_no="S-1",
                                invoice_date="2026-11-01", lines=[PurchaseLine(tire, 5, 100000, "2423")])
        before = {t: tuple(con.execute(f"SELECT * FROM {t} ORDER BY 1")) for t in DATA_TABLES}
        self.assertTrue(before["items"] and before["stock_lots"] and before["journal_lines"])
        migrate(con, [m for m in self.migrations if m.version <= self.target.version])
        self.assertEqual(current_version(con), self.target.version)
        after = {t: tuple(con.execute(f"SELECT * FROM {t} ORDER BY 1")) for t in DATA_TABLES}
        self.assertEqual(after, before)
        self.assertEqual(con.execute("SELECT count(*) FROM item_reorder_settings").fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT min_qty FROM items WHERE id=?", (tire,)).fetchone()[0], 7)
        migrate(con, [m for m in self.migrations if m.version <= self.target.version])        # running again is a no-op
        self.assertEqual(current_version(con), self.target.version)
        self.assertEqual(tuple(con.execute("PRAGMA foreign_key_check")), ())

    def test_a_fresh_database_has_the_table_with_its_limits(self):
        con = open_db(self.path, create=True)
        self.addCleanup(con.close)
        migrate(con, self.migrations)
        columns = [r[1] for r in con.execute("PRAGMA table_info(item_reorder_settings)")]
        self.assertEqual(columns, ["item_id", "lead_days", "safety_days", "updated_by", "updated_at"])
        item = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire','MG-F','إطار','اطار',1,1,1) RETURNING id").fetchone()[0]
        con.execute("INSERT INTO item_reorder_settings (item_id, lead_days, safety_days) VALUES (?, 0, NULL)", (item,))
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("INSERT INTO item_reorder_settings (item_id, lead_days) VALUES (?, 400)", (item + 1,))
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("INSERT INTO item_reorder_settings (item_id, safety_days) VALUES (999, -1)")

    def test_the_new_table_works_through_the_settings_module_after_an_upgrade(self):
        con = self.old_db()
        admin = users.create_user(con, None, "mg86_u", "مدير", "Admin12345", "manager")
        item = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire','MG-U','إطار','اطار',1,1,1) RETURNING id").fetchone()[0]
        migrate(con, self.migrations)
        reorder_settings.set_item(con, admin, item, 0, 3)
        self.assertEqual(tuple(con.execute("SELECT lead_days, safety_days FROM item_reorder_settings")), ((0, 3),))


if __name__ == "__main__":
    unittest.main()
