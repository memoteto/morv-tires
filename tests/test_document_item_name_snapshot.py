"""A posted document keeps the item name it was posted with; only lines with no snapshot follow the live name."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import (purchase_returns, purchase_view, purchasing, sale_returns, sale_view, sales, users,
                        whatsapp_returns)
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import load_migrations, migrate
from morv.infra.purchase_returns import ReturnLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn

OLD, NEW = "اسم قديم", "اسم جديد"


class _Shop:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="morv_name_snap_")
        self.addCleanup(self.temp.cleanup)
        self.con = self.open(Path(self.temp.name) / "s.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "snap_admin", "مدير", "Admin12345", "manager")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001')")
        self.item = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire', 'SN-TR', ?, ?, 200000, 200000, 200000) RETURNING id", (OLD, OLD)).fetchone()[0]
        self.n = 0

    def open(self, path):
        return open_main_db(path)

    def key(self, prefix):
        self.n += 1
        return f"{prefix}-{self.n:06d}"

    def buy(self, qty=5):
        return purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=1,
                                       supplier_invoice_no=self.key("S"), invoice_date="2026-11-01",
                                       lines=[PurchaseLine(self.item, qty, 100000, "2124")])

    def sell(self, qty=2):
        return sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                               lines=[SaleLineIn(self.item, qty, 200000)],
                               payments=[Payment("cash", qty * 200000, qty * 200000)], sale_date="2026-11-02")

    def rename(self):
        self.con.execute("UPDATE items SET name=?, name_norm=? WHERE id=?", (NEW, NEW, self.item))

    def sale_line(self, sale_id):
        return self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale_id,)).fetchone()[0]

    def sale_return(self, sale_id):
        return sale_returns.post_return(self.con, self.admin, request_key=self.key("sret"), sale_id=sale_id,
                                        lines=[ReturnLineIn(self.sale_line(sale_id), 1, "sound")], reason="إرجاع",
                                        refund_method="cash", return_date="2026-11-03")

    def purchase_return(self, invoice_id):
        line = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (invoice_id,)).fetchone()[0]
        return purchase_returns.post_return(self.con, self.admin, request_key=self.key("pret"), supplier_id=1,
                                            lines=[ReturnLine(line, 1)], reason="عيب", return_date="2026-11-04")

    def return_names(self, kind, document_id):
        return [x.name for x in whatsapp_returns.local_document(self.con, self.admin, kind, document_id).items]


class NewDocumentsKeepTheirNameTest(_Shop, unittest.TestCase):
    def test_a_renamed_item_does_not_change_posted_invoices_or_their_returns(self):
        invoice, sale = self.buy(), self.sell()
        sret, pret = self.sale_return(sale.id), self.purchase_return(invoice.id)
        self.rename()
        self.assertEqual([ln.item_name for ln in sale_view.get_sale(self.con, sale.id).lines], [OLD])
        self.assertEqual([r.item_name for r in sale_view.returnable_lines(self.con, sale.id)], [OLD])
        self.assertEqual([ln.item_name for ln in purchase_view.get_invoice(self.con, invoice.id).lines], [OLD])
        table = purchase_view.invoice_document(self.con, invoice.id, include_returns=True)[2]
        self.assertEqual(table.rows[0][1][0], OLD)
        self.assertEqual(self.return_names("sale_return", sret.id), [OLD])
        self.assertEqual(self.return_names("purchase_return", pret.id), [OLD])
        self.assertEqual(self.con.execute("SELECT item_name FROM sale_lines").fetchone()[0], OLD)

    def test_a_return_and_its_reversal_keep_the_name_of_the_document_they_belong_to(self):
        invoice = self.buy()
        pret = self.purchase_return(invoice.id)
        self.rename()
        reversal = purchase_returns.reverse_return(self.con, self.admin, request_key=self.key("prev"),
                                                   return_id=pret.id, reason="رفض المورد")
        self.assertEqual(self.return_names("purchase_return", reversal.id), [OLD])

    def test_an_item_renamed_before_posting_is_snapshotted_under_its_new_name(self):
        self.rename()
        sale = (self.buy(), self.sell())[1]
        self.assertEqual([ln.item_name for ln in sale_view.get_sale(self.con, sale.id).lines], [NEW])


class OldDocumentsFallBackTest(_Shop, unittest.TestCase):
    """Lines posted before the upgrade carry no snapshot: no name is invented for them."""

    def open(self, path):
        con = open_db(path, create=True)
        self.migrations = load_migrations()
        self.step = next(m for m in self.migrations if m.name == "document_item_name_snapshot")
        migrate(con, [m for m in self.migrations if m.version < self.step.version])
        return con

    def test_old_lines_show_the_live_name_and_stay_empty_while_new_lines_snapshot(self):
        invoice, sale = self.buy(), self.sell()
        self.assertEqual(migrate(self.con, self.migrations[:self.step.version]), [self.step.version])
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_lines WHERE item_name IS NOT NULL").fetchone()[0], 0)
        self.rename()
        self.assertEqual([ln.item_name for ln in sale_view.get_sale(self.con, sale.id).lines], [NEW])
        self.assertEqual([ln.item_name for ln in purchase_view.get_invoice(self.con, invoice.id).lines], [NEW])
        # a return posted after the upgrade is a new document and keeps the name it saw
        sret = self.sale_return(sale.id)
        self.assertEqual(self.con.execute("SELECT item_name FROM sale_return_lines").fetchone()[0], NEW)
        self.con.execute("UPDATE items SET name='ثالث', name_norm='ثالث' WHERE id=?", (self.item,))
        self.assertEqual(self.return_names("sale_return", sret.id), [NEW])
        self.assertEqual([ln.item_name for ln in sale_view.get_sale(self.con, sale.id).lines], ["ثالث"])

    def test_posting_still_works_on_a_database_before_the_upgrade(self):
        self.buy(), self.sell()
        with self.assertRaises(sqlite3.OperationalError):
            self.con.execute("SELECT item_name FROM sale_lines")


if __name__ == "__main__":
    unittest.main()
