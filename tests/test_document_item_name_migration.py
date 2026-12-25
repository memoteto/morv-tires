"""Migration 0081 adds a nullable item-name snapshot to the four line tables without touching posted rows."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import ledger, purchase_returns, purchasing, sale_returns, sales, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import current_version, load_migrations, migrate
from morv.infra.purchase_returns import ReturnLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn

TABLES = ("sale_lines", "purchase_lines", "sale_return_lines", "purchase_return_lines")


class DocumentItemNameMigrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="morv_item_name_")
        self.addCleanup(self.temp.cleanup)
        self.con = open_db(Path(self.temp.name) / "old.db", create=True)
        self.addCleanup(self.con.close)
        self.migrations = load_migrations()
        self.step = next(m for m in self.migrations if m.name == "document_item_name_snapshot")
        migrate(self.con, [m for m in self.migrations if m.version < self.step.version])
        self.assertEqual(current_version(self.con), self.step.version - 1)
        admin = users.create_user(self.con, None, "name_admin", "مدير اختبار", "Admin12345", "manager")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001')")
        item = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire', 'NM-TR', 'اسم قديم', 'اسم قديم', 200000, 200000, 200000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(self.con, admin, request_key="nm-buy-0001", supplier_id=1, supplier_invoice_no="S-1",
                                invoice_date="2026-11-01", lines=[PurchaseLine(item, 5, 100000, "2124")])
        sale = sales.post_sale(self.con, admin, request_key="nm-sale-0001", customer_id=None,
                               lines=[SaleLineIn(item, 2, 200000)], payments=[Payment("cash", 400000, 400000)],
                               sale_date="2026-11-02")
        sale_line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, admin, request_key="nm-sret-0001", sale_id=sale.id,
                                 lines=[ReturnLineIn(sale_line, 1, "sound")], reason="إرجاع", refund_method="cash",
                                 return_date="2026-11-03")
        purchase_line = self.con.execute("SELECT id FROM purchase_lines").fetchone()[0]
        purchase_returns.post_return(self.con, admin, request_key="nm-pret-0001", supplier_id=1,
                                     lines=[ReturnLine(purchase_line, 1)], reason="عيب", return_date="2026-11-04")

    def rows(self):
        return {t: tuple(self.con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in TABLES}

    def test_upgrade_adds_empty_snapshots_and_keeps_every_posted_row(self):
        before, balance = self.rows(), ledger.account_balance(self.con, "1410")
        through = [m for m in self.migrations if m.version <= self.step.version]
        self.assertEqual(migrate(self.con, through), [self.step.version])
        self.assertEqual(migrate(self.con, through), [])
        for table in TABLES:
            columns = [r[1] for r in self.con.execute(f"PRAGMA table_info({table})")]
            self.assertEqual(columns[-1], "item_name", table)
            self.assertEqual(self.con.execute(f"SELECT count(*) FROM {table} WHERE item_name IS NOT NULL").fetchone()[0],
                             0, "no invented historical names")
            self.assertTrue(before[table], table)
            self.assertEqual([r[:-1] for r in self.rows()[table]], [r for r in before[table]])
        self.assertEqual(ledger.account_balance(self.con, "1410"), balance)
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(self.con.execute("SELECT count(*) FROM financial_document_totals WHERE valid=0").fetchone()[0], 0)

    def test_posted_lines_stay_immutable_after_the_upgrade(self):
        migrate(self.con, self.migrations)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE sale_lines SET item_name='x'")
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE purchase_lines SET item_name='x'")


if __name__ == "__main__":
    unittest.main()
