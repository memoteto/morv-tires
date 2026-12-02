"""Verify party statement previews against posted balances, periods and current grants."""
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.core.whatsapp import WhatsAppError
from morv.infra import ledger, purchasing, purchase_returns, sales, shop, supplier_statement, users, whatsapp, whatsapp_consents
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.purchase_returns import ReturnLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn
from morv.infra.whatsapp_documents import prepare_statement_preview, statement_recipient


class WhatsAppStatementTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "wa-statements.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.customer = self.con.execute(
            "INSERT INTO customers(name,name_norm,mobile,credit_limit) "
            "VALUES('Customer A','customer a','01000000011',900000) RETURNING id").fetchone()[0]
        self.supplier = self.con.execute(
            "INSERT INTO suppliers(name,name_norm,mobile) "
            "VALUES('Supplier A','supplier a','01000000022') RETURNING id").fetchone()[0]
        self.other = self.con.execute(
            "INSERT INTO suppliers(name,name_norm,mobile) "
            "VALUES('Supplier B','supplier b','01000000033') RETURNING id").fetchone()[0]
        service = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('service','SV-WAS','Service','service',10000,10000,10000) RETURNING id").fetchone()[0]
        self.tire = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('tire','TR-WAS','Tire','tire',200000,200000,200000) RETURNING id").fetchone()[0]
        sales.post_sale(self.con, self.admin, request_key="wa-st-sale-01", customer_id=self.customer,
                        lines=[SaleLineIn(service, 1, 10000)], payments=[Payment("credit", 10000)],
                        sale_date="2026-11-01")
        self.invoice = self.buy(self.supplier, "wa-st-buy-01", "2026-11-02")
        self.other_invoice = self.buy(self.other, "wa-st-buy-02", "2026-11-03")
        shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        old = whatsapp.load(self.con)
        templates = dict(old.templates, customer_statement="{اسم_العميل} {الرصيد} {حالة_الرصيد}",
                         supplier_statement="{اسم_المورد} {الرصيد} {حالة_الرصيد}")
        self.config = replace(old, enabled=True, enabled_types=("customer_statement", "supplier_statement"),
                              templates=templates)
        whatsapp.save(self.con, self.admin, self.config, expected=old)
        self.grants = {}
        for kind, party, number in (("customer", self.customer, "01000000011"),
                                     ("supplier", self.supplier, "01000000022")):
            self.grants[kind] = whatsapp_consents.grant(
                self.con, self.admin, kind, party, f"{kind}_statement", number, confirmed=True, expected=None)

    def buy(self, supplier, key, day):
        return purchasing.post_invoice(self.con, self.admin, request_key=key, supplier_id=supplier,
                                       supplier_invoice_no=key, invoice_date=day,
                                       lines=[PurchaseLine(self.tire, 2, 100000, "2024")])

    def preview(self, kind, by=None, start="2026-11-01", end="2026-11-30", number=None):
        party, phone = ((self.customer, "01000000011") if kind == "customer"
                        else (self.supplier, "01000000022"))
        return prepare_statement_preview(self.con, by or self.admin, kind, party, number or phone, start, end)

    def test_both_previews_match_ledger_and_never_write(self):
        before = tuple(self.con.iterdump())
        customer = self.preview("customer")
        supplier = self.preview("supplier")
        self.assertEqual(customer.table.rows[-1][1][3:], (10000, 0, 10000))
        self.assertEqual(supplier.table.rows[-1][1][3:], (0, 200000, 200000))
        self.assertIn("مستحق للمحل", customer.message)
        self.assertIn("مستحق للمورد", supplier.message)
        self.assertNotIn("Supplier B", repr(supplier))
        self.assertNotIn(self.other_invoice.number, repr(supplier))
        self.assertEqual(supplier.table.rows[1][1][1], self.invoice.number)
        self.assertEqual(ledger.account_balance(self.con, "2110"), -400000)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_opening_period_and_settlement_value_not_book_cost(self):
        data = self.preview("supplier", start="2026-11-03")
        self.assertEqual(data.table.rows[0][1][-1], 200000)
        self.assertEqual(len(data.table.rows), 2)
        line = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?",
                                (self.invoice.id,)).fetchone()[0]
        result = purchase_returns.post_return(self.con, self.admin, request_key="wa-st-return",
                                              supplier_id=self.supplier, lines=[ReturnLine(line, 1)],
                                              reason="Test", return_date="2026-11-04",
                                              settlement_amount=80000, settlement_reason="Test settlement")
        after = self.preview("supplier")
        self.assertEqual(after.table.rows[-1][1][3:], (80000, 200000, 120000))
        self.assertNotEqual(data, after)
        purchase_returns.reverse_return(self.con, self.admin, request_key="wa-st-reverse",
                                         return_id=result.id, reason="Test correction")
        full = supplier_statement.statement(self.con, self.supplier, "2026-11-01", date.today().isoformat())
        self.assertEqual(full.closing, 200000)
        self.assertEqual(full.rows[-1].credit, 80000)
        self.assertEqual(full.rows[-1].text, "عكس مرتجع مورد")

    def test_both_permissions_and_exact_purpose_and_number(self):
        for kind in ("customer", "supplier"):
            with self.assertRaises(WhatsAppError):
                self.preview(kind, by=self.cashier)
        users.set_permission(self.con, self.admin, self.cashier.id, "reports.view", True)
        for kind in ("customer", "supplier"):
            with self.assertRaises(WhatsAppError):
                self.preview(kind, by=self.cashier)
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", True)
        for kind in ("customer", "supplier"):
            self.preview(kind, by=self.cashier)
            with self.assertRaises(WhatsAppError):
                self.preview(kind, number="01000000033")
        users.set_permission(self.con, self.admin, self.cashier.id, "reports.view", False)
        with self.assertRaises(WhatsAppError):
            self.preview("supplier", by=self.cashier)
        whatsapp_consents.revoke(self.con, self.admin, "customer", self.customer, "customer_statement",
                                 "01000000011", expected=self.grants["customer"])
        with self.assertRaises(WhatsAppError):
            self.preview("customer")
        self.con.execute("UPDATE suppliers SET active=0 WHERE id=?", (self.supplier,))
        with self.assertRaises(WhatsAppError):
            statement_recipient(self.con, self.admin, "supplier", self.supplier)

    def test_invalid_dates_and_unmapped_ledger_refuse_export(self):
        for kind in ("customer", "supplier"):
            for start, end in (("2026-11-30", "2026-11-01"), ("", "2026-11-30")):
                with self.assertRaises(WhatsAppError):
                    self.preview(kind, start=start, end=end)
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-05", "test", 987, "Unmapped",
                              [("1410", 100, 0), ("2110", 0, 100)])
        with self.assertRaisesRegex(WhatsAppError, "غير مرتبطة"):
            self.preview("supplier")
