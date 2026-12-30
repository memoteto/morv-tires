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

    def fresh(self):
        con = open_db(self.path, create=True)
        self.addCleanup(con.close)
        migrate(con, self.migrations)
        return con

    @staticmethod
    def make_item(con, code):
        return con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire',?,?,?,1,1,1) RETURNING id", (code, "إطار", "اطار")).fetchone()[0]

    def test_a_fresh_database_has_the_table_with_its_columns(self):
        con = self.fresh()
        columns = [r[1] for r in con.execute("PRAGMA table_info(item_reorder_settings)")]
        self.assertEqual(columns, ["item_id", "lead_days", "safety_days", "updated_by", "updated_at"])

    def test_the_day_columns_take_whole_numbers_in_range_and_zero_is_not_null(self):
        con = self.fresh()
        items = [self.make_item(con, f"MG-C{i}") for i in range(12)]
        good = iter(items)
        for lead, safety in ((0, None), (None, 0), (365, 365), (2.0, 3), (None, None)):
            con.execute("INSERT INTO item_reorder_settings (item_id, lead_days, safety_days) VALUES (?,?,?)",
                        (next(good), lead, safety))
        self.assertEqual(con.execute("SELECT lead_days, safety_days FROM item_reorder_settings ORDER BY item_id"
                                     ).fetchall(), [(0, None), (None, 0), (365, 365), (2, 3), (None, None)])
        self.assertEqual(con.execute("SELECT typeof(lead_days) FROM item_reorder_settings WHERE item_id=?",
                                     (items[3],)).fetchone()[0], "integer")
        self.assertEqual(con.execute("SELECT count(*) FROM item_reorder_settings WHERE lead_days IS NULL").fetchone()[0], 2)
        self.assertEqual(con.execute("SELECT count(*) FROM item_reorder_settings WHERE lead_days = 0").fetchone()[0], 1)
        for column in ("lead_days", "safety_days"):
            for bad in (3.5, 0.5, -1, 366, "abc", "3.5"):
                with self.subTest(column=column, value=bad), self.assertRaises(sqlite3.IntegrityError):
                    con.execute(f"INSERT INTO item_reorder_settings (item_id, {column}) VALUES (?, ?)",
                                (items[-1], bad))
        self.assertEqual(con.execute("SELECT count(*) FROM item_reorder_settings WHERE item_id=?",
                                     (items[-1],)).fetchone()[0], 0)

    def test_the_foreign_key_to_items_is_enforced_on_its_own(self):
        con = self.fresh()
        item = self.make_item(con, "MG-FK")
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("INSERT INTO item_reorder_settings (item_id, lead_days) VALUES (?, 5)", (item + 100,))
        con.execute("INSERT INTO item_reorder_settings (item_id, lead_days) VALUES (?, 5)", (item,))
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("DELETE FROM items WHERE id=?", (item,))                  # an override keeps its item

    def test_backups_of_versions_85_and_86_restore_and_upgrade_with_their_fake_data(self):
        from morv.infra import backup
        con = self.old_db()
        admin = users.create_user(con, None, "mg86_bk", "مدير", "Admin12345", "manager")
        con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001')")
        tire = self.make_item(con, "MG-BK")
        purchasing.post_invoice(con, admin, request_key="mg86-bk-0001", supplier_id=1, supplier_invoice_no="S-9",
                                invoice_date="2026-11-01", lines=[PurchaseLine(tire, 4, 100000, "2423")])
        folder = self.path.parent / "backups"
        v85 = backup.create_backup(con, "manual", dest_dir=folder, plain=True)
        self.assertTrue(v85.ok and backup.restore_test(con, v85.path).ok)
        migrate(con, [m for m in self.migrations if m.version <= self.target.version])
        reorder_settings.set_item(con, admin, tire, 0, 4)
        v86 = backup.create_backup(con, "manual", dest_dir=folder, plain=True)
        self.assertTrue(v86.ok and backup.restore_test(con, v86.path).ok)
        for source, version in ((v85.path, self.target.version - 1), (v86.path, self.target.version)):
            copy = self.path.parent / f"restored-{version}.db"
            copy.write_bytes(source.read_bytes())
            restored = open_db(copy)
            self.addCleanup(restored.close)
            self.assertEqual(current_version(restored), version)
            self.assertEqual(restored.execute("SELECT qty_received FROM stock_lots").fetchone(), (4,))
            self.assertEqual(restored.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0], 1)
            self.assertEqual(restored.execute("SELECT code FROM items WHERE id=?", (tire,)).fetchone(), ("MG-BK",))
            migrate(restored, self.migrations)                              # a restored older backup upgrades cleanly
            self.assertEqual(current_version(restored), self.migrations[-1].version)
            self.assertEqual(restored.execute("SELECT lead_days, safety_days FROM item_reorder_settings").fetchall(),
                             [(0, 4)] if version == self.target.version else [])
            self.assertEqual(restored.execute("SELECT qty_received FROM stock_lots").fetchone(), (4,))
            self.assertEqual(tuple(restored.execute("PRAGMA foreign_key_check")), ())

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
