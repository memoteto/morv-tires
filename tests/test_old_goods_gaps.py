"""Old-goods gaps found by deliberate-error testing: dates, split costs and shares, references, VAT."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.old_goods import OldGoodsError, TradeIn
from morv.core.sales_rules import Payment
from morv.infra import items, old_goods, purchasing, sale_returns, sales, settings, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleError, SaleLineIn


class OldGoodsGapsTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "g.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.acc = items.create(self.con, self.admin, items.Item(
            None, "accessory", "AC-001", "دعاسة أرضية", brand="Generic", price_retail=10000,
            price_wholesale=9000, price_super=8000)).id
        purchasing.post_invoice(self.con, self.admin, request_key="buy-key-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(self.acc, 20, 6000)])
        self.n = 0

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def sell(self, trade, qty=1, price=10000, cash=None, payments=None, **extra):
        self.n += 1
        value = sum(t.value for t in trade)
        paid = payments if payments is not None else [Payment("cash", qty * price - value,
                                                              received=qty * price - value)]
        return sales.post_sale(self.con, self.admin, request_key=f"gap-sale-{self.n:04d}", customer_id=extra.pop("customer_id", None),
                               sale_date="2026-11-10", lines=[SaleLineIn(self.acc, qty, price)],
                               payments=paid, trade_ins=trade, **extra)

    def resell(self, row, qty, price, day="2026-11-15", method="cash", reference=None):
        self.n += 1
        return old_goods.sell(self.con, self.admin, request_key=f"gap-og-{self.n:04d}", lines=[(row.id, qty, price)],
                              method=method, sale_date=day, reference=reference)

    def test_old_goods_cannot_be_sold_before_they_were_received(self):
        self.sell([TradeIn("battery", "بطارية قديمة", 1, 2000)])
        row = old_goods.stock(self.con)[0]
        with self.assertRaisesRegex(OldGoodsError, "قبل تاريخ استلام"):
            self.resell(row, 1, 2500, day="2026-11-09")
        self.assertEqual(self.resell(row, 1, 2500, day="2026-11-10").cost_total, 2000)

    def test_unit_by_unit_resales_add_up_to_the_recorded_value(self):
        self.sell([TradeIn("tire", "إطار قديم", 3, 100)])
        row = old_goods.stock(self.con)[0]
        costs = [self.resell(row, 1, 90).cost_total for _ in range(3)]
        self.assertEqual(costs, [33, 33, 34])
        self.assertEqual(self.con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines "
                                          "WHERE account_code='1420'").fetchone()[0], 0)

    def test_card_resale_needs_a_reference_and_cash_does_not(self):
        self.sell([TradeIn("battery", "بطارية قديمة", 2, 2000)])
        row = old_goods.stock(self.con)[0]
        with self.assertRaisesRegex(OldGoodsError, "رقم المرجع"):
            self.resell(row, 1, 2500, method="card")
        self.assertEqual(self.resell(row, 1, 2500, method="card", reference="POS-1").cost_total, 1000)
        self.assertEqual(self.resell(row, 1, 2500).cost_total, 1000)

    def test_split_returns_settle_exactly_the_received_value(self):
        self.sell([], price=20000)          # funds the drawer: a value return pays the old value in cash too
        sale = self.sell([TradeIn("battery", "قديمة", 1, 1001)], qty=3, price=3334)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        for step in range(3):
            sale_returns.post_return(
                self.con, self.admin, request_key=f"gap-ret-{step:04d}", sale_id=sale.id,
                lines=[ReturnLineIn(line, 1, "sound")], reason="إرجاع", return_date="2026-11-12",
                old_goods_handling="value")
        shares = [r[0] for r in self.con.execute("SELECT value FROM sale_return_trade_ins ORDER BY return_id")]
        self.assertEqual(sum(shares), 1001)
        self.assertEqual(shares, [333, 334, 334])

    def test_vat_does_not_hide_a_resale_below_the_recorded_cost(self):
        settings.put(self.con, "tax.enabled", "1")
        self.sell([TradeIn("battery", "بطارية قديمة", 1, 2000)], prices_tax_inclusive=True)
        row = old_goods.stock(self.con)[0]
        cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
        users.set_permission(self.con, self.admin, cashier.id, "sales.below_cost", False)
        self.n += 1
        # 2,100 gross is 1,842 net of 14% VAT: below the 2,000 cost although the gross is above it
        with self.assertRaisesRegex(OldGoodsError, "أقل من تكلفة"):
            old_goods.sell(self.con, cashier, request_key=f"gap-og-{self.n:04d}", lines=[(row.id, 1, 2100)],
                           method="cash", sale_date="2026-11-15")

    def test_old_goods_never_join_an_instalment_sale(self):
        customer = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000012', 1000000) RETURNING id").fetchone()[0]
        with self.assertRaisesRegex(SaleError, "الآجل أو التقسيط"):
            self.sell([TradeIn("battery", "قديمة", 1, 2000)], payments=[Payment("installment", 8000)],
                      customer_id=customer)
        self.assertEqual(old_goods.stock(self.con), [])


if __name__ == "__main__":
    unittest.main()
