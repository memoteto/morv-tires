"""Accessory item kind: central kind table, migration, and a full buy/sell/return/count cycle."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from morv.core import item_kinds
from morv.core.sales_rules import Payment
from morv.infra import inventory, items, ledger, opening_balances, profit_report, purchase_requests, purchase_returns
from morv.infra import purchasing, rfq, sale_quotes, sale_returns, sales, settings, stock_adjustments, stock_view, users
from datetime import date, timedelta

from morv.core.rfq import QuoteLine, QuoteTerms, RequestLine, RfqError
from morv.infra.db import migrator
from morv.infra.db.connection import open_db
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
        service = items.create(self.con, self.admin, items.Item(
            None, "service", "SV-9", "خدمة", price_retail=1000, price_wholesale=900, price_super=800)).id
        with self.assertRaisesRegex(PurchaseError, "الخدمات"):
            purchasing.post_invoice(self.con, self.admin, request_key="buy-serv-0001", supplier_id=self.sup,
                                    supplier_invoice_no="V-1", invoice_date="2026-11-01",
                                    lines=[PurchaseLine(service, 1, 500)])
        tire = items.create(self.con, self.admin, items.Item(
            None, "tire", "TR-9", "إطار", brand="X", price_retail=9000, price_wholesale=8000, price_super=7000,
            attrs={"size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial"})).id
        with self.assertRaisesRegex(PurchaseError, "DOT"):
            purchasing.post_invoice(self.con, self.admin, request_key="buy-tire-0001", supplier_id=self.sup,
                                    supplier_invoice_no="T-1", invoice_date="2026-11-01",
                                    lines=[PurchaseLine(tire, 1, 5000)])

    def test_supplier_return_and_purchase_request_accept_the_accessory(self):
        invoice = self.buy(5, 5000)
        line = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (invoice.id,)).fetchone()[0]
        self.n += 1
        purchase_returns.post_return(self.con, self.admin, request_key=f"pret-key-{self.n:04d}", supplier_id=self.sup,
                                     lines=[purchase_returns.ReturnLine(line, 2)], reason="إرجاع للمورد",
                                     return_date="2026-11-05")
        self.assertEqual(inventory.on_hand(self.con, self.acc), 3)
        self.assertEqual(self.bal("1410"), self.layers_value())
        self.n += 1
        purchase_requests.save(self.con, self.admin, request_key=f"preq-key-{self.n:04d}", day="2026-11-06",
                               lines=((self.acc, 4),), supplier_id=self.sup)

    def test_opening_stock_and_defective_return_use_the_accessory_accounts(self):
        self.n += 1
        opening_balances.post_opening(self.con, self.admin, request_key=f"open-key-{self.n:04d}",
                                      opening_date="2026-11-01",
                                      lines=[opening_balances.OpeningLine("inventory", item_id=self.acc, qty=5,
                                                                          unit_cost=5000),
                                             opening_balances.OpeningLine("retained", amount=25000)])
        self.assertEqual(inventory.on_hand(self.con, self.acc), 5)
        sale = self.sell(2, 9000)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        self.n += 1
        sale_returns.post_return(self.con, self.admin, request_key=f"ret-key-{self.n:04d}", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "defective")], reason="عيب", return_date="2026-11-12")
        self.assertEqual(self.bal("1430"), 5000)
        self.assertEqual(inventory.on_hand(self.con, self.acc), 3)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_vat_enabled_sale_posts_revenue_and_tax_separately(self):
        self.buy(5, 5000)
        settings.put(self.con, "tax.enabled", "1")
        self.n += 1
        lines = [SaleLineIn(self.acc, 1, 10000)]
        sales.post_sale(self.con, self.admin, request_key=f"sale-key-{self.n:04d}", customer_id=None,
                        sale_date="2026-11-10", lines=lines, prices_tax_inclusive=False,
                        payments=[Payment("cash", 11400, received=11400)])
        self.assertEqual((self.bal("4160"), self.bal("2350"), self.bal("5170")), (-10000, -1400, 5000))
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_rfq_supplier_quote_and_sale_quote_accept_the_accessory_without_dot(self):
        issued, expires = date.today().isoformat(), (date.today() + timedelta(days=7)).isoformat()
        saved = rfq.save_request(self.con, self.admin, request_key="rfq-acc-00000001", issued=issued, expires=expires,
                                 lines=(RequestLine("acc", self.acc, 5),), supplier_ids=(self.sup,))
        line = rfq.get_request(self.con, self.admin, saved.request_id)["lines"][0]
        rfq.save_quote(self.con, self.admin, request_key="rfq-acc-00000002", rfq_revision_id=saved.revision_id,
                       supplier_id=self.sup, reference="Offer", issued=issued, expires=expires,
                       terms=QuoteTerms(price_mode="none"),
                       lines=(QuoteLine(line["id"], "lot1", 4, 10000, conformity="match"),))
        quote_lines = (sale_quotes.QuoteLine(self.acc, 2, 9000),)
        totals = sale_quotes.preview(self.con, self.admin, quote_lines, 0, prices_tax_inclusive=None)
        sale_quotes.save_quote(self.con, self.admin, request_key="squote-acc-0001", issued=issued, expires=expires,
                               lines=quote_lines, expected_totals=totals, customer_name="عميل وهمي")

    def test_engine_refuses_dot_on_an_accessory(self):
        with self.assertRaisesRegex(PurchaseError, "DOT"):
            purchasing.post_invoice(self.con, self.admin, request_key="buy-dot-00001", supplier_id=self.sup,
                                    supplier_invoice_no="D-1", invoice_date="2026-11-01",
                                    lines=[PurchaseLine(self.acc, 1, 5000, "0124")])
        with self.assertRaises(stock_adjustments.StockAdjustError):
            stock_adjustments.post_adjustment(
                self.con, self.admin, request_key="adj-dot-00001", adjust_date="2026-11-13", reason="جرد فعلي",
                lines=[stock_adjustments.AdjustLine(self.acc, "gain", 1, dot="0124", manual_unit_cost=5000)])
        with self.assertRaises(opening_balances.OpeningError):
            opening_balances.post_opening(self.con, self.admin, request_key="open-dot-00001", opening_date="2026-11-01",
                                          lines=[opening_balances.OpeningLine("inventory", item_id=self.acc, qty=1,
                                                                              unit_cost=5000, dot="0124")])
        self.assertEqual(inventory.on_hand(self.con, self.acc), 0)

    def test_reversing_an_accessory_adjustment_restores_stock(self):
        self.buy(5, 5000)
        self.n += 1
        adj = stock_adjustments.post_adjustment(
            self.con, self.admin, request_key=f"adj-key-{self.n:04d}", adjust_date="2026-11-13", reason="جرد فعلي",
            lines=[stock_adjustments.AdjustLine(self.acc, "loss", 2)])
        self.n += 1
        stock_adjustments.reverse_adjustment(self.con, self.admin, request_key=f"adj-key-{self.n:04d}",
                                             adjustment_id=adj.id, reason="تصحيح")
        self.assertEqual(inventory.on_hand(self.con, self.acc), 5)
        self.assertEqual(self.bal("1410"), self.layers_value())


class AccessoryRfqCycleTest(unittest.TestCase):
    """Request, supplier quote, award and receipt of an accessory, with DOT refused at every step."""

    def setUp(self):
        from morv.infra import rfq_awards, rfq_purchase
        self.awards, self.purchase = rfq_awards, rfq_purchase
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = open_db(Path(tmp.name) / "rfq.db", create=True)
        self.addCleanup(self.con.close)
        migrator.migrate(self.con)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.sup = self.con.execute("INSERT INTO suppliers(name,name_norm,mobile,payment_days) "
                                    "VALUES('Supplier','supplier','01000000000',5)").lastrowid
        self.acc = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('accessory','AC-1','Mat','mat',100,100,100)").lastrowid
        self.today = date.today()
        self.issued = (self.today - timedelta(days=2)).isoformat()
        self.expires = (self.today + timedelta(days=10)).isoformat()
        self.seq = 0

    def key(self):
        self.seq += 1
        return f"acc-rfq-test-{self.seq:08d}"

    def request(self, **line):
        return rfq.save_request(self.con, self.admin, request_key=self.key(), issued=self.issued, expires=self.expires,
                                lines=(RequestLine("a", self.acc, 10, **line),), supplier_ids=(self.sup,))

    def test_request_with_minimum_year_and_quote_with_dot_are_refused(self):
        with self.assertRaisesRegex(RfqError, "سنة التصنيع"):
            self.request(minimum_year=2024)
        saved = self.request()
        line = rfq.get_request(self.con, self.admin, saved.request_id)["lines"][0]["id"]
        with self.assertRaisesRegex(RfqError, "DOT"):
            rfq.save_quote(self.con, self.admin, request_key=self.key(), rfq_revision_id=saved.revision_id,
                           supplier_id=self.sup, reference="Q", issued=self.issued, expires=self.expires,
                           terms=QuoteTerms(price_mode="none"),
                           lines=(QuoteLine(line, "l1", 10, 5000, dot="2324", conformity="match"),))

    def test_quote_award_and_receipt_reach_stock_without_dot(self):
        saved = self.request()
        line = rfq.get_request(self.con, self.admin, saved.request_id)["lines"][0]["id"]
        quote = rfq.save_quote(self.con, self.admin, request_key=self.key(), rfq_revision_id=saved.revision_id,
                               supplier_id=self.sup, reference="Q", issued=self.issued, expires=self.expires,
                               terms=QuoteTerms(price_mode="none"),
                               lines=(QuoteLine(line, "l1", 10, 5000, conformity="match"),)).revision_id
        quote_line = self.con.execute("SELECT id FROM supplier_quote_lines WHERE quote_revision_id=?",
                                      (quote,)).fetchone()[0]
        award = self.awards.approve(self.con, self.admin, request_id=saved.request_id,
                                    expected_revision=saved.revision_id, expected_award=None,
                                    request_key=self.key(), method="manual", picks=[(quote_line, 10)],
                                    reason="test reason").award_id
        award_line = self.con.execute("SELECT id FROM rfq_award_lines WHERE award_id=?", (award,)).fetchone()[0]
        args = dict(award_id=award, quote_id=quote, supplier_invoice_no="S-1", invoice_date=self.today.isoformat(),
                    received_date=self.today.isoformat(), receipts=[(award_line, 4)])
        with self.assertRaisesRegex(RfqError, "DOT"):
            self.purchase.convert(self.con, self.admin, request_key=self.key(), dots={award_line: "2324"}, **args)
        self.assertEqual(self.con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0], 0)
        self.purchase.convert(self.con, self.admin, request_key=self.key(), **args)
        self.assertEqual(inventory.on_hand(self.con, self.acc), 4)
        self.assertEqual(self.con.execute("SELECT dot, mfg_key FROM stock_lots").fetchall(), [(None, None)])
        self.assertEqual(self.con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines "
                                          "WHERE account_code='1410'").fetchone()[0],
                         self.con.execute("SELECT sum(cost_remaining) FROM cost_layers").fetchone()[0])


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
        self.assertEqual(migrator.migrate(con, migrator.load_migrations()[:77]), [77])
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
