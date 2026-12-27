"""Migration 0084 adds the correction record and swaps one lot trigger; posted rows stay exactly as they were."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.infra import purchasing, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import current_version, load_migrations, migrate
from morv.infra.purchasing import PurchaseLine


class LotDotMigrationTest(unittest.TestCase):
    def test_upgrade_keeps_lots_and_documents_and_only_then_allows_an_audited_correction(self):
        temp = tempfile.TemporaryDirectory(prefix="morv_mig84_")
        self.addCleanup(temp.cleanup)
        con = open_db(Path(temp.name) / "old.db", create=True)
        self.addCleanup(con.close)
        migrations = load_migrations()
        target = next(m for m in migrations if m.name == "lot_dot_correction")
        migrate(con, [m for m in migrations if m.version < target.version])
        self.assertEqual(current_version(con), target.version - 1)
        admin = users.create_user(con, None, "mg_admin", "مدير", "Admin12345", "manager")
        con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001')")
        tire = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire', 'MG-TR', 'إطار', 'اطار', 200000, 200000, 200000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(con, admin, request_key="mg84-buy-0001", supplier_id=1, supplier_invoice_no="S-1",
                                invoice_date="2026-11-01", lines=[PurchaseLine(tire, 5, 100000, "2423")])
        tables = ("purchase_invoices", "purchase_lines", "stock_lots", "stock_movements", "cost_layers",
                  "journal_entries", "journal_lines", "audit_log")
        before = {t: tuple(con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}
        with self.assertRaises(sqlite3.DatabaseError):
            con.execute("UPDATE stock_lots SET dot='2324', mfg_key=2423")
        migrate(con, [m for m in migrations if m.version <= target.version])
        self.assertEqual(current_version(con), target.version)
        self.assertEqual({t: tuple(con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}, before)
        with self.assertRaises(sqlite3.DatabaseError):
            con.execute("UPDATE stock_lots SET dot='2324', mfg_key=2423")
        with self.assertRaises(sqlite3.DatabaseError):
            con.execute("UPDATE stock_lots SET qty_received=9")
        self.assertEqual(con.execute("SELECT count(*) FROM stock_lot_dot_corrections").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
