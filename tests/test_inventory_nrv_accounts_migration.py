"""P07 stage 1: migration 0045 adds only the two NRV accounts to a database with real operating history."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import inventory, ledger, purchasing, sale_returns, sales, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import current_version, load_migrations, migrate
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn

TABLES = ("journal_entries", "journal_lines", "cost_layers", "cost_allocations", "stock_lots", "stock_issues",
          "stock_movements", "sales", "sale_lines", "sale_returns", "sale_return_lines", "purchase_lines")


class NrvAccountsMigrationTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.addCleanup(lambda: (os.environ.pop("MORV_DATA_DIR", None), shutil.rmtree(self.dir, ignore_errors=True)))
        self.con = open_db(self.dir / "old.db", create=True)
        self.addCleanup(self.con.close)
        self.migrations = load_migrations()
        self.assertEqual((self.migrations[44].version, self.migrations[44].name), (45, "inventory_nrv_accounts"))
        migrate(self.con, self.migrations[:44])
        self.assertEqual(current_version(self.con), 44)

    def seed_history(self):
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) "
                         "VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.tire = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire', 'TR-1', 'TR-1', 'tr-1', 200000, 180000, 160000) RETURNING id").fetchone()[0]
        for qty, cost, dot, key in ((2, 100000, "2024", "k-buy-0001"), (2, 120000, "2124", "k-buy-0002")):
            purchasing.post_invoice(self.con, self.admin, request_key=key, supplier_id=sup,
                                    supplier_invoice_no=f"S-{key}", invoice_date="2026-11-01",
                                    lines=[PurchaseLine(self.tire, qty, cost, dot)])
        sale = sales.post_sale(self.con, self.admin, request_key="sale-key-0001", customer_id=None,
                               lines=[SaleLineIn(self.tire, 3, 200000)],
                               payments=[Payment("cash", 600000, received=600000)], sale_date="2026-11-10")
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key="ret-key-0001", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="سبب وهمي",
                                 refund_method="cash", return_date="2026-11-12")
        # reconcile targets the latest schema, so the clean baseline is asserted after the upgrade instead

    def snapshot(self):
        # columns added by 0046 to 0048 are left out; they have their own upgrade tests
        cols = {"cost_layers": "id, item_id, purchase_line_id, adjustment_line_id, opening_line_id, received_date, "
                               "qty_received, cost_total, qty_remaining, cost_remaining"}
        for table in ("cost_allocations", "sale_return_lines"):
            cols[table] = ", ".join(r[1] for r in self.con.execute(f"PRAGMA table_info({table})")
                                    if r[1] not in ("writedown_released", "correction_id"))
        # correction_id: migration 0088, left out the same way; it has its own test coverage
        cols["stock_movements"] = ", ".join(r[1] for r in self.con.execute("PRAGMA table_info(stock_movements)")
                                            if r[1] != "correction_id")
        for table in ("sale_lines", "purchase_lines", "purchase_return_lines"):    # item_name: migration 0081
            cols[table] = ", ".join(r[1] for r in self.con.execute(f"PRAGMA table_info({table})")
                                    if r[1] != "item_name")
        cols["sale_return_lines"] = ", ".join(c for c in cols["sale_return_lines"].split(", ") if c != "item_name")
        data = {t: self.con.execute(f"SELECT {cols.get(t, '*')} FROM {t} ORDER BY 1").fetchall() for t in TABLES}
        balances = self.con.execute(
            "SELECT l.account_code, sum(l.debit), sum(l.credit) FROM journal_lines l GROUP BY l.account_code "
            "ORDER BY 1").fetchall()
        return data, balances

    def test_upgrade_keeps_real_stock_sales_and_ledger_untouched(self):
        self.seed_history()
        before, accounts_before = self.snapshot(), self.con.execute("SELECT * FROM accounts ORDER BY code").fetchall()
        self.assertTrue(before[0]["cost_layers"] and before[0]["stock_issues"] and before[0]["sale_return_lines"])

        migrate(self.con, self.migrations[:45])
        self.assertEqual(current_version(self.con), 45)
        self.assertEqual(self.snapshot(), before)
        accounts_nrv = self.con.execute("SELECT * FROM accounts ORDER BY code").fetchall()
        self.assertEqual({a[0] for a in accounts_nrv} - {a[0] for a in accounts_before}, {"1490", "5150"})
        self.assertEqual([a for a in accounts_nrv if a[0] not in ("1490", "5150")], accounts_before)

        # Later approved migrations are separate from the historical NRV account assertion.
        migrate(self.con, self.migrations[:67])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.con.execute("SELECT * FROM accounts ORDER BY code").fetchall(), accounts_nrv)
        migrate(self.con, self.migrations)
        self.assertEqual(current_version(self.con), len(self.migrations))
        self.assertEqual(self.snapshot(), before)
        accounts_after = self.con.execute("SELECT * FROM accounts ORDER BY code").fetchall()
        later = ("2360", "4160", "5170")
        renamed = [("1410", "مخزون الإطارات والبطاريات", *a[2:]) if a[0] == "1410" else a
                   for a in accounts_after if a[0] not in later]
        self.assertEqual(renamed, accounts_nrv)
        self.assertEqual([a for a in accounts_after if a[0] in later + ("1410",)], [
            ("1410", "مخزون البضاعة", "14", "asset", "debit", 1, 1, 1),
            ("2360", "مستحقات المسؤولين", "23", "liability", "credit", 1, 1, 1),
            ("4160", "مبيعات الإكسسوارات", "41", "revenue", "credit", 1, 1, 1),
            ("5170", "تكلفة الإكسسوارات المباعة", "51", "expense", "debit", 1, 1, 1)])
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_existing_flows_still_post_after_the_upgrade(self):
        self.seed_history()
        migrate(self.con, self.migrations)
        sales.post_sale(self.con, self.admin, request_key="sale-key-0002", customer_id=None,
                        lines=[SaleLineIn(self.tire, 1, 200000)],
                        payments=[Payment("cash", 200000, received=200000)], sale_date="2026-11-15")
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual((ledger.account_balance(self.con, "1490"), ledger.account_balance(self.con, "5150")), (0, 0))

    def test_accounts_are_a_credit_contra_asset_and_a_debit_expense_under_their_groups(self):
        migrate(self.con, self.migrations)
        row = {r[0]: r for r in self.con.execute(
            "SELECT code, name, parent_code, kind, normal_side, postable FROM accounts "
            "WHERE code IN ('1490', '5150')")}
        self.assertEqual(row["1490"][2:], ("14", "asset", "credit", 1))
        self.assertEqual(row["5150"][2:], ("51", "expense", "debit", 1))
        self.assertTrue(row["1490"][1] and row["5150"][1])


if __name__ == "__main__":
    unittest.main()
