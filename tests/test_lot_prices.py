"""Per-batch sale prices: fallback, permissions, validation against the chosen batch, and untouched history."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.sales_rules import Payment
from morv.infra import inventory, lot_prices, purchasing, sale_returns, sales, settings, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.lot_prices import LotPriceError
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleError, SaleLineIn


class LotPriceTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "lot-prices.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
        sup = self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) "
                               "VALUES ('مورد وهمي','مورد وهمي','01000000001') RETURNING id").fetchone()[0]
        self.tire = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-1','TR-1','tr-1',250000,240000,230000) RETURNING id").fetchone()[0]
        for qty, cost, dot, key in ((5, 100000, "2121", "lp-buy-0001"), (50, 150000, "2525", "lp-buy-0002")):
            purchasing.post_invoice(self.con, self.admin, request_key=key, supplier_id=sup,
                                    supplier_invoice_no=f"S-{key}", invoice_date="2026-11-01",
                                    lines=[PurchaseLine(self.tire, qty, cost, dot)])
        self.old, self.new = (r[0] for r in inventory.available_lots(self.con, self.tire))
        self.n = 0

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def post(self, lines, by=None, key=None, **kw):
        self.n += 1
        gross = sum(ln.qty * ln.unit_price for ln in lines) - kw.get("invoice_discount", 0)
        return sales.post_sale(self.con, by or self.admin, request_key=key or f"lp-sale-{self.n:04d}",
                               customer_id=None, lines=lines, payments=[Payment("cash", gross, received=gross)],
                               sale_date="2026-11-10", **kw)

    def price_old_and_new(self):
        lot_prices.set_prices(self.con, self.admin, self.old, 220000, 210000, 200000)
        lot_prices.set_prices(self.con, self.admin, self.new, 260000, 250000, 240000)

    def test_an_unpriced_batch_follows_the_item_by_tier_and_a_partial_price_mixes(self):
        self.assertEqual(lot_prices.effective(self.con, self.tire, self.old), (250000, 240000, 230000))
        lot_prices.set_prices(self.con, self.admin, self.old, 220000, None, None)
        self.assertEqual(lot_prices.effective(self.con, self.tire, self.old), (220000, 240000, 230000))
        self.assertEqual([lot_prices.tier_price(self.con, self.tire, self.old, t)
                          for t in ("retail", "wholesale", "super")], [220000, 240000, 230000])
        lot_prices.set_prices(self.con, self.admin, self.old, None, None, None)
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_lot_prices").fetchone()[0], 0)

    def test_only_a_user_with_the_price_permission_sets_them_and_values_are_checked(self):
        with self.assertRaises(LotPriceError):
            lot_prices.set_prices(self.con, self.cashier, self.old, 1000, None, None)
        for bad in (0, -5, 10.5, "9"):
            with self.subTest(bad=bad), self.assertRaises(LotPriceError):
                lot_prices.set_prices(self.con, self.admin, self.old, bad, None, None)
        with self.assertRaises(LotPriceError):
            lot_prices.set_prices(self.con, self.admin, 9999, 1000, None, None)
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='lot.prices'").fetchone()[0], 0)

    def test_a_price_is_valid_for_the_batch_taken_not_for_another_batch(self):
        self.price_old_and_new()
        self.post([SaleLineIn(self.tire, 1, 220000, picks={self.old: 1})], by=self.cashier)
        with self.assertRaisesRegex(SaleError, "ولا تملك صلاحية تعديل السعر"):
            self.post([SaleLineIn(self.tire, 1, 260000, picks={self.old: 1})], by=self.cashier)
        with self.assertRaises(SaleError):
            self.post([SaleLineIn(self.tire, 1, 250000, picks={self.old: 1})], by=self.cashier)
        self.post([SaleLineIn(self.tire, 1, 260000, picks={self.new: 1}, pick_reason="طلب العميل")],
                  by=self.admin)

    def test_two_batches_with_two_prices_post_as_two_lines_without_averaging(self):
        self.price_old_and_new()
        posted = self.post([SaleLineIn(self.tire, 5, 220000, picks={self.old: 5}),
                            SaleLineIn(self.tire, 2, 260000, picks={self.new: 2})])
        self.assertEqual(self.con.execute("SELECT qty, unit_price FROM sale_lines ORDER BY line_no").fetchall(),
                         [(5, 220000), (2, 260000)])
        self.assertEqual(posted.total, 5 * 220000 + 2 * 260000)
        self.assertEqual(self.con.execute("SELECT qty, cost_total FROM stock_issues ORDER BY id").fetchall(),
                         [(5, 500000), (2, 300000)], "FIFO cost never follows the sale price")
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_changing_a_batch_price_later_leaves_old_invoices_returns_and_replays_alone(self):
        self.price_old_and_new()
        lines = [SaleLineIn(self.tire, 2, 220000, picks={self.old: 2})]
        first = self.post(lines, by=self.cashier, key="lp-replay-0001")
        lot_prices.set_prices(self.con, self.admin, self.old, 300000, 290000, 280000)
        again = self.post(lines, by=self.cashier, key="lp-replay-0001")
        self.assertTrue(again.replayed)
        self.assertEqual(again.id, first.id)
        line_id = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (first.id,)).fetchone()[0]
        returned = sale_returns.post_return(self.con, self.admin, request_key="lp-return-0001", sale_id=first.id,
                                            lines=[ReturnLineIn(line_id, 2)], reason="مرتجع تجريبي",
                                            refund_method="cash", return_date="2026-11-11")
        self.assertEqual(returned.total, 440000, "the refund is the price the customer paid")
        self.assertEqual(self.con.execute("SELECT unit_price FROM sale_lines WHERE id=?", (line_id,)).fetchone()[0],
                         220000)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_invoice_discount_and_vat_are_shared_per_line_and_add_up(self):
        settings.put(self.con, "tax.enabled", "1")
        self.price_old_and_new()
        lines = [SaleLineIn(self.tire, 5, 220000, picks={self.old: 5}),
                 SaleLineIn(self.tire, 3, 260000, picks={self.new: 3})]
        quote = sales.compute_sale_totals(self.con, lines, invoice_discount=10001, prices_tax_inclusive=True)
        self.assertEqual(sum(a.payable for a in quote.lines), quote.total)
        self.assertEqual(sum(a.tax_amount for a in quote.lines), quote.tax_total)
        posted = self.post(lines, invoice_discount=10001, prices_tax_inclusive=True)
        self.assertEqual(self.con.execute("SELECT sum(invoice_share), sum(net_total), sum(tax_amount) "
                                          "FROM sale_lines WHERE sale_id=?", (posted.id,)).fetchone(),
                         (10001, posted.total, quote.tax_total))
        self.assertEqual(inventory.reconcile(self.con), [])


if __name__ == "__main__":
    unittest.main()
