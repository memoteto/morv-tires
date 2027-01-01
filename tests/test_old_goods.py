"""Old goods received on a sale invoice: payment, separate stock, resale profit, returns, permissions."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core.old_goods import OldGoodsError, TradeIn
from morv.core.sales_rules import Payment
from morv.infra import (items, ledger, old_goods, reports, sale_view, purchasing, sale_returns, sales, settings,
                        users, whatsapp_returns)
from morv.infra.db.bootstrap import open_main_db
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnError, ReturnLineIn
from morv.infra.sales import SaleError, SaleLineIn


class OldGoodsTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "o.db")
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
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

    def bal(self, code):
        return self.con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines WHERE account_code=?",
                                (code,)).fetchone()[0]

    def sell(self, by=None, trade=None, cash=8000, total=10000, **extra):
        self.n += 1
        return sales.post_sale(
            self.con, by or self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None,
            sale_date="2026-11-10", lines=[SaleLineIn(self.acc, 1, total)],
            payments=[Payment("cash", cash, received=cash)],
            trade_ins=[TradeIn("battery", "بطارية قديمة 65 أمبير", 1, 2000)] if trade is None else trade, **extra)

    def line_id(self, sale_id):
        return self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale_id,)).fetchone()[0]

    def give_back(self, sale_id, handling, method=None, by=None):
        self.n += 1
        return sale_returns.post_return(
            self.con, by or self.admin, request_key=f"ret-key-{self.n:04d}", sale_id=sale_id,
            lines=[ReturnLineIn(self.line_id(sale_id), 1, "sound")], reason="إرجاع", return_date="2026-11-12",
            old_goods_handling=handling)

    def big_item(self):
        """A 10,000.00 item with stock, so the audited a2-F9 amounts can be used as they are."""
        item = items.create(self.con, self.admin, items.Item(
            None, "accessory", "AC-BIG", "طقم وهمي", brand="Generic", price_retail=1000000,
            price_wholesale=1000000, price_super=1000000)).id
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        purchasing.post_invoice(self.con, self.admin, request_key="buy-key-0002", supplier_id=sup,
                                supplier_invoice_no="S-2", invoice_date="2026-11-01",
                                lines=[PurchaseLine(item, 4, 600000)])
        return item

    def sell_big(self, by, item, value, key=None):
        """One 10,000.00 invoice paid by the old goods valuation plus cash for the rest."""
        self.n += 1
        return sales.post_sale(
            self.con, by, request_key=key or f"big-key-{self.n:04d}", customer_id=None,
            sale_date="2026-11-10", lines=[SaleLineIn(item, 1, 1000000)],
            payments=[Payment("cash", 1000000 - value, received=1000000 - value)],
            trade_ins=[TradeIn("battery", "بطارية وهمية", 1, value)])

    def row_counts(self):
        """Row count of every table, to prove that a refused invoice wrote nothing at all."""
        names = [r[0] for r in self.con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {name: self.con.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in names}

    def test_old_value_settles_the_due_without_touching_revenue(self):
        sale = self.sell()
        self.assertEqual(sale.total, 10000)
        self.assertEqual(self.bal("4160"), -10000)
        self.assertEqual(self.bal("1110"), 8000)
        self.assertEqual(self.bal("1420"), 2000)
        self.assertEqual(self.bal("4150"), 0)
        self.assertEqual(old_goods.stock_value(self.con), 2000)
        self.assertEqual(self.bal("1420"), old_goods.stock_value(self.con))
        self.assertEqual(self.con.execute("SELECT sum(amount) FROM sale_payments").fetchone()[0], 8000)

    def test_vat_stays_on_the_full_invoice_not_the_cash_difference(self):
        settings.put(self.con, "tax.enabled", "1")
        self.sell(prices_tax_inclusive=True)
        self.assertEqual(self.bal("2350"), -1228)
        self.assertEqual(self.bal("4160"), -8772)
        self.assertEqual(self.bal("1420"), 2000)

    def test_value_must_leave_an_amount_due_and_payments_must_match(self):
        with self.assertRaisesRegex(SaleError, "أقل من إجمالي الفاتورة"):
            self.sell(trade=[TradeIn("tire", "إطار قديم", 2, 10000)], cash=1)
        with self.assertRaisesRegex(SaleError, "مجموع الدفع"):
            self.sell(cash=10000)
        with self.assertRaisesRegex(SaleError, "الآجل"):
            self.n += 1
            sales.post_sale(self.con, self.admin, request_key="sale-credit-01", customer_id=None,
                            sale_date="2026-11-10", lines=[SaleLineIn(self.acc, 1, 10000)],
                            payments=[Payment("credit", 8000)], trade_ins=[TradeIn("battery", "قديمة", 1, 2000)])
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_trade_ins").fetchone()[0], 0)

    def test_manager_and_cashier_value_and_the_valuation_is_audited(self):
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.trade_in", True, 1500)
        self.sell(by=self.cashier, trade=[TradeIn("tire", "إطار قديم 15", 2, 1500)], cash=8500)
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.trade_in", False)
        with self.assertRaisesRegex(SaleError, "صلاحية"):
            self.sell(by=self.cashier)
        self.sell(by=self.admin)
        rows = self.con.execute("SELECT username, detail FROM audit_log WHERE action='sale.trade_in' ORDER BY id"
                                ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertIn("1500", rows[0][1])

    def test_a_cashier_without_a_cap_cannot_value_old_goods(self):
        big = self.big_item()
        stored = self.con.execute("SELECT allowed, limit_value FROM user_permissions WHERE user_id=? "
                                  "AND perm='sales.trade_in'", (self.cashier.id,)).fetchone()
        self.assertEqual(stored, (1, None))          # the role template, as every upgraded cashier holds it
        self.assertTrue(users.has_permission(self.con, self.cashier, "sales.trade_in"))
        self.assertEqual(users.permission_limit(self.con, self.cashier, "sales.trade_in"), 0)
        self.assertIsNone(users.permission_limit(self.con, self.admin, "sales.trade_in"))
        before = self.row_counts()
        with self.assertRaisesRegex(SaleError, "للمدير فقط"):
            self.sell_big(self.cashier, big, 999900)
        with self.assertRaisesRegex(SaleError, "للمدير فقط"):
            self.sell(by=self.cashier)
        self.assertEqual(self.row_counts(), before)
        self.assertEqual((self.bal("1110"), self.bal("1420")), (0, 0))

    def test_a_cashier_cap_limits_the_valuation_of_one_invoice(self):
        big = self.big_item()
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.trade_in", True, 150000)
        self.sell_big(self.cashier, big, 150000)
        self.assertEqual(self.bal("1420"), 150000)
        before = self.row_counts()
        with self.assertRaisesRegex(SaleError, "حدك المسموح"):
            self.sell_big(self.cashier, big, 150001)
        with self.assertRaisesRegex(SaleError, "حدك المسموح"):      # the cap counts every line of the invoice
            sales.post_sale(
                self.con, self.cashier, request_key="big-lines-01", customer_id=None, sale_date="2026-11-10",
                lines=[SaleLineIn(big, 1, 1000000)], payments=[Payment("cash", 800000, received=800000)],
                trade_ins=[TradeIn("battery", "بطارية وهمية", 1, 100000),
                           TradeIn("tire", "إطار وهمي", 1, 100000)])
        self.assertEqual(self.row_counts(), before)
        self.assertEqual(self.bal("1420"), 150000)

    def test_a_manager_values_old_goods_without_a_cap(self):
        big = self.big_item()
        self.sell_big(self.admin, big, 999900)
        self.assertEqual((self.bal("1110"), self.bal("1420")), (100, 999900))
        self.assertEqual(old_goods.stock_value(self.con), 999900)

    def test_replaying_a_posted_old_goods_invoice_survives_a_lower_cap(self):
        big = self.big_item()
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.trade_in", True, 150000)
        first = self.sell_big(self.cashier, big, 150000, key="big-replay-01")
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.trade_in", True)
        again = self.sell_big(self.cashier, big, 150000, key="big-replay-01")
        self.assertTrue(again.replayed and again.id == first.id)
        self.assertEqual(self.bal("1420"), 150000)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_trade_ins").fetchone()[0], 1)

    def test_the_cap_follows_the_current_role_not_a_stale_user_object(self):
        big = self.big_item()
        users.set_role(self.con, self.admin, self.cashier.id, "manager")
        self.sell_big(self.cashier, big, 999900)          # self.cashier still carries the old role
        self.assertEqual(self.bal("1420"), 999900)
        users.set_role(self.con, self.admin, self.cashier.id, "cashier")
        before = self.row_counts()
        with self.assertRaisesRegex(SaleError, "للمدير فقط"):
            self.sell_big(self.cashier, big, 100)
        self.assertEqual(self.row_counts(), before)

    def test_a_cashier_still_sells_and_resells_old_goods_a_manager_valued(self):
        self.sell(by=self.admin)
        item = old_goods.stock(self.con)[0]
        self.sell(by=self.cashier, trade=[], cash=10000)
        with self.assertRaisesRegex(OldGoodsError, "أقل من تكلفة"):
            old_goods.sell(self.con, self.cashier, request_key="og-cash-0001", lines=[(item.id, 1, 1500)],
                           method="cash", sale_date="2026-11-15")
        done = old_goods.sell(self.con, self.cashier, request_key="og-cash-0002", lines=[(item.id, 1, 2500)],
                              method="cash", sale_date="2026-11-15")
        self.assertEqual((done.total, done.cost_total), (2500, 2000))
        self.assertEqual((self.bal("1420"), old_goods.stock(self.con)), (0, []))

    def test_a_cashier_with_the_return_right_still_returns_an_invoice_with_old_goods(self):
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.return", True)
        self.sell(trade=[], cash=10000)          # funds the drawer so a full refund can be paid
        sale = self.sell()
        self.give_back(sale.id, "value", by=self.cashier)
        self.assertEqual((self.bal("1110"), self.bal("1420")), (8000, 2000))

    def test_replay_returns_the_same_invoice_and_changed_old_goods_are_refused(self):
        first = self.sell(request_key=None) if False else None
        trade = [TradeIn("battery", "قديمة", 1, 2000)]
        a = sales.post_sale(self.con, self.admin, request_key="sale-replay-01", customer_id=None,
                            sale_date="2026-11-10", lines=[SaleLineIn(self.acc, 1, 10000)],
                            payments=[Payment("cash", 8000, received=8000)], trade_ins=trade)
        b = sales.post_sale(self.con, self.admin, request_key="sale-replay-01", customer_id=None,
                            sale_date="2026-11-10", lines=[SaleLineIn(self.acc, 1, 10000)],
                            payments=[Payment("cash", 8000, received=8000)], trade_ins=trade)
        self.assertTrue(b.replayed and a.id == b.id)
        self.assertEqual(self.bal("1420"), 2000)
        with self.assertRaisesRegex(SaleError, "محتوى مختلف"):
            sales.post_sale(self.con, self.admin, request_key="sale-replay-01", customer_id=None,
                            sale_date="2026-11-10", lines=[SaleLineIn(self.acc, 1, 10000)],
                            payments=[Payment("cash", 7000, received=7000)],
                            trade_ins=[TradeIn("battery", "قديمة", 1, 3000)])
        self.assertIsNone(first)

    def test_selling_the_old_goods_shows_cost_and_profit(self):
        self.sell()
        item = old_goods.stock(self.con)[0]
        done = old_goods.sell(self.con, self.admin, request_key="og-sale-0001", lines=[(item.id, 1, 2500)],
                              method="cash", sale_date="2026-11-15")
        self.assertEqual((done.total, done.cost_total), (2500, 2000))
        self.assertEqual(self.bal("4150"), -2500)
        self.assertEqual(self.bal("5130"), 2000)
        self.assertEqual(self.bal("1420"), 0)
        self.assertEqual(old_goods.stock(self.con), [])
        again = old_goods.sell(self.con, self.admin, request_key="og-sale-0001", lines=[(item.id, 1, 2500)],
                               method="cash", sale_date="2026-11-15")
        self.assertTrue(again.replayed)
        with self.assertRaisesRegex(OldGoodsError, "غير متاح"):
            old_goods.sell(self.con, self.admin, request_key="og-sale-0002", lines=[(item.id, 1, 2500)], method="cash",
                           sale_date="2026-11-15")

    def test_old_goods_sale_carries_vat_at_the_general_rate(self):
        self.sell()
        settings.put(self.con, "tax.enabled", "1")
        item = old_goods.stock(self.con)[0]
        old_goods.sell(self.con, self.admin, request_key="og-sale-0003", lines=[(item.id, 1, 2280)], method="cash",
                       sale_date="2026-11-15")
        self.assertEqual(self.bal("2350"), -280)
        self.assertEqual(self.bal("4150"), -2000)

    def test_selling_below_cost_needs_its_permission(self):
        self.sell()
        item = old_goods.stock(self.con)[0]
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.below_cost", False)
        with self.assertRaisesRegex(OldGoodsError, "أقل من تكلفة"):
            old_goods.sell(self.con, self.cashier, request_key="og-sale-0004", lines=[(item.id, 1, 1500)], method="cash",
                           sale_date="2026-11-15")

    def test_return_gives_back_the_item_and_only_the_cash_paid(self):
        sale = self.sell()
        self.give_back(sale.id, "item")
        self.assertEqual(self.bal("1110"), 0)
        self.assertEqual(self.bal("1420"), 0)
        self.assertEqual(old_goods.stock(self.con), [])

    def test_return_refunds_the_value_and_keeps_the_old_goods(self):
        self.sell(trade=[], cash=10000)          # funds the drawer so a full refund can be paid
        sale = self.sell()
        self.give_back(sale.id, "value")
        self.assertEqual(self.bal("1110"), 8000)
        self.assertEqual(self.bal("1420"), 2000)
        self.assertEqual(old_goods.stock_value(self.con), 2000)

    def test_never_both_and_choice_is_required(self):
        self.sell(trade=[], cash=10000)
        sale = self.sell()
        with self.assertRaisesRegex(ReturnError, "اختر رد القديم"):
            self.give_back(sale.id, None)
        self.give_back(sale.id, "value")
        with self.assertRaises(ReturnError):
            self.give_back(sale.id, "item")
        plain = self.sell(trade=[], cash=10000)
        with self.assertRaisesRegex(ReturnError, "لم تستلم"):
            self.give_back(plain.id, "item")

    def test_sold_old_goods_cannot_be_handed_back_only_valued(self):
        self.sell(trade=[], cash=10000)
        sale = self.sell()
        item = old_goods.stock(self.con)[0]
        old_goods.sell(self.con, self.admin, request_key="og-sale-0005", lines=[(item.id, 1, 2500)], method="cash",
                       sale_date="2026-11-11")
        with self.assertRaisesRegex(ReturnError, "بِيع"):
            self.give_back(sale.id, "item")
        self.give_back(sale.id, "value")

    def test_one_unit_of_a_received_line_can_be_sold_and_costs_add_up(self):
        self.sell(trade=[TradeIn("tire", "إطار قديم 15", 4, 1000)], cash=9000)
        row = old_goods.stock(self.con)[0]
        self.assertEqual((row.qty, row.value), (4, 1000))
        with self.assertRaisesRegex(OldGoodsError, "أكبر من المتاح"):
            old_goods.sell(self.con, self.admin, request_key="og-sale-0008", lines=[(row.id, 5, 900)], method="cash",
                           sale_date="2026-11-15")
        one = old_goods.sell(self.con, self.admin, request_key="og-sale-0009", lines=[(row.id, 1, 400)],
                             method="cash", sale_date="2026-11-15")
        self.assertEqual(one.cost_total, 250)
        left = old_goods.stock(self.con)[0]
        self.assertEqual((left.qty, left.value), (3, 750))
        rest = old_goods.sell(self.con, self.admin, request_key="og-sale-0010", lines=[(row.id, 3, 900)],
                              method="cash", sale_date="2026-11-15")
        self.assertEqual(rest.cost_total, 750)
        self.assertEqual((old_goods.stock(self.con), self.bal("1420")), ([], 0))

    def test_partial_returns_are_allowed_and_old_value_shares_add_up(self):
        self.sell(trade=[], cash=10000)
        self.n += 1
        sale = sales.post_sale(self.con, self.admin, request_key="sale-two-0001", customer_id=None,
                               sale_date="2026-11-10", lines=[SaleLineIn(self.acc, 2, 10000)],
                               payments=[Payment("cash", 18000, received=18000)],
                               trade_ins=[TradeIn("battery", "قديمة", 1, 2000)])
        line = self.line_id(sale.id)

        def back(key, handling):
            return sale_returns.post_return(self.con, self.admin, request_key=key, sale_id=sale.id,
                                            lines=[ReturnLineIn(line, 1, "sound")], reason="إرجاع",
                                            return_date="2026-11-12", old_goods_handling=handling)
        with self.assertRaisesRegex(ReturnError, "ردّ قيمته"):
            back("ret-part-0001", "item")
        back("ret-part-0002", "value")
        back("ret-part-0003", "value")
        shares = [r[0] for r in self.con.execute("SELECT value FROM sale_return_trade_ins ORDER BY id")]
        self.assertEqual((shares, sum(shares)), ([1000, 1000], 2000))
        self.assertEqual(self.bal("1420"), 2000)

    def details(self, return_id):
        doc = whatsapp_returns._sale_document(self.con, return_id, historical=True)
        return dict(whatsapp_returns.settlement_details(doc))

    def test_return_document_separates_item_from_value_and_value_is_not_returned_twice(self):
        self.sell(trade=[], cash=10000)
        item_sale = self.sell()
        got = self.details(self.give_back(item_sale.id, "item").id)
        self.assertEqual((got["مبلغ مردود — نقدًا"], got["رد القديم بعينه بقيمته"], got["إجمالي مرتجع البيع"]),
                         (8000, 2000, 10000))
        value_sale = self.sell()
        posted = self.give_back(value_sale.id, "value")
        got = self.details(posted.id)
        self.assertEqual((got["مبلغ مردود — نقدًا"], got["منها قيمة القديم (يبقى القديم لدى المحل)"]), (10000, 2000))
        self.assertNotIn("رد القديم بعينه بقيمته", got)
        with self.assertRaises(ReturnError):
            self.give_back(value_sale.id, "value")

    def test_partial_value_returns_show_each_share_in_the_document(self):
        self.sell(trade=[], cash=10000)
        sale = sales.post_sale(self.con, self.admin, request_key="sale-two-0003", customer_id=None,
                               sale_date="2026-11-10", lines=[SaleLineIn(self.acc, 2, 10000)],
                               payments=[Payment("cash", 18000, received=18000)],
                               trade_ins=[TradeIn("battery", "قديمة", 1, 2000)])
        shares = []
        for key in ("ret-doc-0001", "ret-doc-0002"):
            posted = sale_returns.post_return(
                self.con, self.admin, request_key=key, sale_id=sale.id, return_date="2026-11-12", reason="إرجاع",
                lines=[ReturnLineIn(self.line_id(sale.id), 1, "sound")], old_goods_handling="value")
            got = self.details(posted.id)
            self.assertEqual(got["مبلغ مردود — نقدًا"], 10000)
            shares.append(got["منها قيمة القديم (يبقى القديم لدى المحل)"])
        self.assertEqual(shares, [1000, 1000])

    def test_vat_report_recognises_old_goods_sales(self):
        settings.put(self.con, "tax.enabled", "1")
        self.sell(prices_tax_inclusive=True)
        item = old_goods.stock(self.con)[0]
        old_goods.sell(self.con, self.admin, request_key="og-sale-0011", lines=[(item.id, 1, 2280)], method="cash",
                       sale_date="2026-11-15")
        table = reports.vat(self.con, "2026-11-01", "2026-11-30")
        self.assertIn(("ضريبة بيع القديم", 280), [r[1] for r in table.rows if r[0] == "line"])
        self.assertEqual(reports.vat_differences(self.con, "2026-11-01", "2026-11-30").rows, ())

    def test_the_search_ignores_hamza_and_final_letter_shapes_like_every_other_search(self):
        self.sell(trade=[TradeIn("battery", "بطارية قديمة", 1, 2000)])
        self.sell(trade=[TradeIn("tire", "إطار قديم", 4, 1000)], cash=9000)
        for typed, found in (("بطاريه", ["بطارية قديمة"]), ("اطار", ["إطار قديم"]), ("إطار", ["إطار قديم"]),
                             ("قديمه", ["بطارية قديمة"]), ("قديم", ["بطارية قديمة", "إطار قديم"]), ("BAT", [])):
            with self.subTest(typed=typed):
                self.assertEqual(sorted(r[1] for r in old_goods.rows(self.con, typed)), sorted(found))
        number = old_goods.rows(self.con)[0][5]
        self.assertEqual(len(old_goods.rows(self.con, number.lower())), 1)

    def test_stock_view_helpers_for_the_tab_the_preview_and_the_return_choice(self):
        self.sell(trade=[TradeIn("tire", "إطار قديم", 4, 1000)], cash=9000)
        self.sell(trade=[TradeIn("battery", "بطارية قديمة", 1, 2000)])
        self.assertEqual(len(old_goods.rows(self.con)), 2)
        self.assertEqual([r[1] for r in old_goods.rows(self.con, "بطارية")], ["بطارية قديمة"])
        self.assertEqual([r[1] for r in old_goods.rows(self.con, "", "tire")], ["إطار قديم"])
        self.assertEqual(old_goods.totals(self.con), {"qty": 5, "value": 3000, "battery": 1, "tire": 4})
        first = self.con.execute("SELECT id FROM sales ORDER BY id").fetchone()[0]
        self.assertEqual(old_goods.for_sale(self.con, first), [("tire", "إطار قديم", 4, 1000)])
        self.assertEqual(old_goods.return_choice(self.con, first), (1000, True))
        plain = self.sell(trade=[], cash=10000)
        self.assertIsNone(old_goods.return_choice(self.con, plain.id))
        old_goods.sell(self.con, self.admin, request_key="og-sale-0012", lines=[(old_goods.stock(self.con)[0].id, 1, 300)],
                       method="cash", sale_date="2026-11-15")
        self.assertEqual(old_goods.return_choice(self.con, first), (1000, False))

    def test_invoice_view_carries_old_goods_and_partial_return_share_is_exact(self):
        self.sell(trade=[], cash=10000)
        sale = sales.post_sale(self.con, self.admin, request_key="sale-two-0002", customer_id=None,
                               sale_date="2026-11-10", lines=[SaleLineIn(self.acc, 2, 10000)],
                               payments=[Payment("cash", 18000, received=18000)],
                               trade_ins=[TradeIn("battery", "قديمة", 1, 2000)])
        view = sale_view.get_sale(self.con, sale.id)
        self.assertEqual((view.old_goods_value, view.total, view.old_goods[0][1]), (2000, 20000, "قديمة"))
        self.assertEqual(old_goods.return_share(self.con, sale.id, 10000), 1000)
        sale_returns.post_return(self.con, self.admin, request_key="ret-share-0001", sale_id=sale.id,
                                 lines=[ReturnLineIn(self.line_id(sale.id), 1, "sound")], reason="إرجاع",
                                 return_date="2026-11-12", old_goods_handling="value")
        self.assertEqual(old_goods.return_share(self.con, sale.id, 10000), 1000)

    def test_rows_are_append_only(self):
        self.sell()
        for sql in ("UPDATE sale_trade_ins SET value=1", "DELETE FROM sale_trade_ins"):
            with self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(sql)
        item = old_goods.stock(self.con)[0]
        old_goods.sell(self.con, self.admin, request_key="og-sale-0006", lines=[(item.id, 1, 2500)], method="cash",
                       sale_date="2026-11-15")
        for sql in ("UPDATE old_goods_sales SET total=1", "DELETE FROM old_goods_sale_lines"):
            with self.assertRaises(sqlite3.DatabaseError):
                self.con.execute(sql)

    def test_ledger_ties_after_a_mixed_history(self):
        a = self.sell()
        b = self.sell(trade=[TradeIn("tire", "إطار قديم", 2, 1000)], cash=9000)
        old_goods.sell(self.con, self.admin, request_key="og-sale-0007",
                       lines=[(old_goods.stock(self.con)[0].id, 1, 2200)], method="cash", sale_date="2026-11-15")
        self.give_back(b.id, "value")
        self.assertEqual(self.bal("1420"), old_goods.stock_value(self.con))
        self.assertEqual(ledger.account_balance(self.con, "1420"), old_goods.stock_value(self.con))
        self.assertIsNotNone(a)


if __name__ == "__main__":
    unittest.main()
