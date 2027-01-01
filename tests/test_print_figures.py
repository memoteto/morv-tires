"""A printed sale carries the figures of its posted ledger entries, old goods included."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.old_goods import TradeIn
from morv.core.sales_rules import Payment
from morv.infra import items, purchasing, sale_view, sales, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn
from tests.qt_app import get_app, require_qt


@require_qt()
class PrintedSaleMatchesLedgerTest(unittest.TestCase):
    def setUp(self):
        get_app()
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.con = open_main_db(self.dir / "o.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.item = items.create(self.con, self.admin, items.Item(
            None, "accessory", "AC-001", "دعاسة أرضية", brand="Generic", price_retail=10000,
            price_wholesale=9000, price_super=8000)).id
        purchasing.post_invoice(self.con, self.admin, request_key="buy-key-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(self.item, 20, 6000)])

    def balance(self, code):
        return self.con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines WHERE account_code=?",
                                (code,)).fetchone()[0]

    def test_old_goods_and_paid_amounts_on_paper_equal_the_ledger_and_the_invoice_total(self):
        from morv.core.money import fmt
        from morv.infra import shop
        from morv.ui import printing
        cash_before, old_before = self.balance("1110"), self.balance("1420")
        posted = sales.post_sale(
            self.con, self.admin, request_key="sale-key-0001", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.item, 1, 10000)], payments=[Payment("cash", 8000, received=8000)],
            trade_ins=[TradeIn("battery", "بطارية قديمة 65 أمبير", 1, 2000)])
        doc = printing.sale_document(sale_view.get_sale(self.con, posted.id), shop.load(self.con))
        details = dict(doc.payment_details)
        self.assertEqual(fmt(self.balance("1420") - old_before), details["قديم مستلم (من المستحق)"])
        self.assertEqual(fmt(self.balance("1110") - cash_before), details["المبلغ المسدد"])
        self.assertEqual(fmt(10000), dict(doc.totals)["الصافي"].removesuffix(" ج.م"))
        paid_plus_old = (self.balance("1110") - cash_before) + (self.balance("1420") - old_before)
        self.assertEqual(10000, paid_plus_old)

    def test_a_sale_without_old_goods_prints_no_old_goods_row(self):
        from morv.infra import shop
        from morv.ui import printing
        posted = sales.post_sale(
            self.con, self.admin, request_key="sale-key-0002", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(self.item, 1, 10000)], payments=[Payment("cash", 10000, received=10000)])
        doc = printing.sale_document(sale_view.get_sale(self.con, posted.id), shop.load(self.con))
        self.assertEqual([], [label for label, _ in doc.payment_details if "قديم" in label])


if __name__ == "__main__":
    unittest.main()
