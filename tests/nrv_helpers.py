"""Shared fake-data builders for the P07 NRV document tests."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import purchasing, sale_returns, sales, settings, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import load_migrations, migrate
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn


class NrvBase(unittest.TestCase):
    """A migrated temp database with a manager, one supplier, one tire and two cost layers."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.addCleanup(lambda: (os.environ.pop("MORV_DATA_DIR", None), shutil.rmtree(self.dir, ignore_errors=True)))
        self.con = open_db(self.dir / "t.db", create=True)
        self.addCleanup(self.con.close)
        migrate(self.con, load_migrations())
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        self.sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.tire = self.item("TR-1")
        self.layers = [self.buy(self.tire, 4, 120000, "2024", "buy-key-0001"),
                       self.buy(self.tire, 2, 130000, "2124", "buy-key-0002")]
        settings.put(self.con, "inventory.nrv_enabled", "1")

    def item(self, code):
        return self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire', ?, ?, ?, 200000, 180000, 160000) RETURNING id", (code, code, code.lower())).fetchone()[0]

    def buy(self, item, qty, unit, dot, key, day="2026-11-01"):
        purchasing.post_invoice(self.con, self.admin, request_key=key, supplier_id=self.sup,
                                supplier_invoice_no=f"S-{key}", invoice_date=day, lines=[PurchaseLine(item, qty, unit, dot)])
        return self.con.execute("SELECT max(id) FROM cost_layers").fetchone()[0]

    def sell(self, qty, key, day="2026-11-10", item=None):
        sale = sales.post_sale(self.con, self.admin, request_key=key, customer_id=None,
                               lines=[SaleLineIn(item or self.tire, qty, 200000)],
                               payments=[Payment("cash", 200000 * qty, received=200000 * qty)], sale_date=day)
        return sale, self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]

    def give_back(self, sale, line, qty, key, day):
        return sale_returns.post_return(self.con, self.admin, request_key=key, sale_id=sale.id,
                                        lines=[ReturnLineIn(line, qty, "sound")], reason="سبب وهمي",
                                        refund_method="cash", return_date=day)

    def user(self, name, role="cashier", perms=()):
        u = users.create_user(self.con, self.admin, name, name, "Pass12345x", role)
        for p in perms:
            users.set_permission(self.con, self.admin, u.id, p, True)
        return u

    def layer(self, layer_id):
        return self.con.execute("SELECT qty_remaining, cost_remaining, writedown_remaining FROM cost_layers WHERE id=?",
                                (layer_id,)).fetchone()
