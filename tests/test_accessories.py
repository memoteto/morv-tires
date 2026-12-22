"""Accessory item kind: central kind table, migration, and a full buy/sell/return/count cycle."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core import item_kinds
from morv.core.sales_rules import Payment
from morv.infra import inventory, items, ledger, profit_report, purchasing, sale_returns, sales, stock_adjustments
from morv.infra import stock_view, users
from morv.infra.db import migrator
from morv.infra.db.bootstrap import open_main_db
from morv.infra.purchasing import PurchaseLine, PurchaseError
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn


class ItemKindTableTest(unittest.TestCase):
    def test_existing_kinds_keep_their_accounts_and_dot_rule(self):
        self.assertEqual(item_kinds.COGS_ACCOUNTS, {"tire": "5110", "battery": "5120", "accessory": "5170"})
        self.assertEqual(item_kinds.REVENUE_ACCOUNT["service"], "4130")
        self.assertEqual(item_kinds.STOCKED, ("tire", "battery", "accessory"))
        self.assertEqual([k for k in item_kinds.KEYS if item_kinds.BY_KEY[k].needs_dot], ["tire"])


class AccessoryCycleTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "a.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        self.sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.acc = items.create(self.con, self.admin, items.Item(
            None, "accessory", "AC-001", "دعاسة أرضية", brand="Generic", price_retail=9000,
            price_wholesale=8000, price_super=7000)).id
        self.n = 0

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def buy(self, qty, cost):
        self.n += 1
        return purchasing.post_invoice(self.con, self.admin, request_key=f"buy-key-{self.n:04d}", supplier_id=self.sup,
                                       supplier_invoice_no=f"S-{self.n}", invoice_date="2026-11-01",
                                       lines=[PurchaseLine(self.acc, qty, cost)])

    def sell(self, qty, price):
        self.n += 1
        return sales.post_sale(self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None,
                               sale_date="2026-11-10", lines=[SaleLineIn(self.acc, qty, price)],
                               payments=[Payment("cash", qty * price, received=qty * price)])

    def bal(self, code):
        return self.con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines WHERE account_code=?",
                                (code,)).fetchone()[0]

    def layers_value(self):
        return self.con.execute("SELECT coalesce(sum(cost_remaining), 0) FROM cost_layers").fetchone()[0]

    def test_accessory_needs_no_tire_or_battery_fields(self):
        it = items.get(self.con, self.acc)
        self.assertEqual(it.kind, "accessory")
        self.assertEqual(it.attrs, {})

    def test_buy_sell_return_count_keep_stock_and_ledger_tied(self):
        self.buy(10, 5000)
        self.buy(10, 6000)
        sale = self.sell(4, 9000)
        self.assertEqual(self.bal("4160"), -36000)
        self.assertEqual(self.bal("5170"), 20000)
        self.assertEqual(inventory.on_hand(self.con, self.acc), 16)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        self.n += 1
        sale_returns.post_return(self.con, self.admin, request_key=f"ret-key-{self.n:04d}", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="إرجاع", return_date="2026-11-12")
        self.assertEqual(self.bal("5170"), 15000)
        self.assertEqual(inventory.on_hand(self.con, self.acc), 17)
        self.n += 1
        stock_adjustments.post_adjustment(
            self.con, self.admin, request_key=f"adj-key-{self.n:04d}", adjust_date="2026-11-13", reason="جرد فعلي",
            lines=[stock_adjustments.AdjustLine(self.acc, "loss", 2)])
        self.assertEqual(inventory.on_hand(self.con, self.acc), 15)
        self.assertEqual(self.bal("1410"), self.layers_value())
        self.assertEqual(ledger.account_balance(self.con, "1410"), self.layers_value())

    def test_reports_list_the_accessory(self):
        self.buy(3, 5000)
        self.sell(1, 9000)
        self.assertTrue([r for r in stock_view.summary(self.con) if r[0] == self.acc])
        groups = profit_report.collect(self.con, "2026-11-01", "2026-11-30", "kind")
        self.assertIn(("إكسسوارات",), groups)

    def test_tire_still_requires_dot_and_service_is_not_purchasable(self):
        tire = items.create(self.con, self.admin, items.Item(
            None, "tire", "TR-9", "إطار", brand="X", price_retail=9000, price_wholesale=8000, price_super=7000,
            attrs={"size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial"})).id
        with self.assertRaisesRegex(PurchaseError, "DOT"):
            purchasing.post_invoice(self.con, self.admin, request_key="buy-tire-0001", supplier_id=self.sup,
                                    supplier_invoice_no="T-1", invoice_date="2026-11-01",
                                    lines=[PurchaseLine(tire, 1, 5000)])


class AccessoryMigrationTest(unittest.TestCase):
    def test_rebuild_keeps_existing_items_fields_and_children(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        con = sqlite3.connect(Path(tmp.name) / "m.db", isolation_level=None)
        self.addCleanup(con.close)
        con.execute("PRAGMA foreign_keys=ON")
        migrator.migrate(con, migrator.load_migrations()[:76])
        con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                    "VALUES ('battery','B-1','بطارية','بطارية',100,90,80)")
        con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (1,'ah','70')")
        fields_before = con.execute("SELECT count(*) FROM item_fields").fetchone()[0]
        self.assertEqual(migrator.migrate(con), [77])
        self.assertEqual(con.execute("SELECT kind, code FROM items").fetchall(), [("battery", "B-1")])
        self.assertEqual(con.execute("SELECT field_key, value FROM item_attrs").fetchall(), [("ah", "70")])
        self.assertEqual(con.execute("SELECT count(*) FROM item_fields").fetchone()[0], fields_before)
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(con.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                    "VALUES ('accessory','A-1','x','x',100,90,80)")
        accounts = dict(con.execute("SELECT code, normal_side FROM accounts WHERE code IN ('4160','5170')"))
        self.assertEqual(accounts, {"4160": "credit", "5170": "debit"})


if __name__ == "__main__":
    unittest.main()
