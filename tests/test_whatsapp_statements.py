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
from morv.infra import (customer_receipts, ledger, opening_balances, purchasing, purchase_returns, sales, shop,
                        supplier_statement, treasury, users, whatsapp, whatsapp_consents)
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import transaction
from morv.infra.opening_balances import OpeningLine
from morv.infra.purchase_returns import ReturnLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn
from morv.infra.whatsapp_documents import prepare_statement_preview, statement_recipient


class WhatsAppStatementTest(unittest.TestCase):
    def setUp(self, *, post_documents=True):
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
        if post_documents:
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

    def test_receipts_payments_advances_and_reversals_tie_to_ledger(self):
        partner = treasury.add_partner(self.con, self.admin, "Test partner")
        treasury.post_movement(self.con, self.admin, request_key="wa-st-capital", kind="partner_capital",
                               amount=300000, memo="Test funding", partner_id=partner.id,
                               money_account="1110", movement_date="2026-11-01")
        receipt = customer_receipts.post_receipt(
            self.con, self.admin, request_key="wa-st-receipt", customer_id=self.customer,
            amount=4000, method="cash", receipt_date="2026-11-04")
        data = self.preview("customer")
        self.assertEqual(data.table.rows[-1][1][3:], (10000, 4000, 6000))
        self.assertEqual(data.table.rows[-2][1][1:3], (receipt.number, "سند قبض"))
        final_receipt = customer_receipts.post_receipt(
            self.con, self.admin, request_key="wa-st-receipt-final", customer_id=self.customer,
            amount=6000, method="cash", receipt_date="2026-11-05")
        self.assertEqual(self.preview("customer").table.rows[-1][1][3:], (10000, 10000, 0))
        self.assertIn("لا يوجد رصيد مستحق", self.preview("customer").message)
        self.assertEqual(ledger.account_balance(self.con, "1310"), 0)

        def pay(key, amount, day, confirmed=False):
            return treasury.post_movement(
                self.con, self.admin, request_key=key, kind="supplier_payment", amount=amount,
                memo="Test payment", money_account="1110", supplier_id=self.supplier,
                movement_date=day, confirmed=confirmed)

        partial = pay("wa-st-pay-part", 75000, "2026-11-06")
        data = self.preview("supplier")
        self.assertEqual(data.table.rows[-1][1][3:], (75000, 200000, 125000))
        self.assertEqual(data.table.rows[-2][1][1:3], (partial.number, "سداد مورد"))
        final = pay("wa-st-pay-final", 125000, "2026-11-07")
        self.assertEqual(self.preview("supplier").table.rows[-1][1][3:], (200000, 200000, 0))
        self.assertIn("لا يوجد رصيد مستحق", self.preview("supplier").message)
        advance = pay("wa-st-pay-advance", 25000, "2026-11-08", confirmed=True)
        data = self.preview("supplier")
        self.assertEqual(data.table.rows[-1][1][3:], (225000, 200000, -25000))
        self.assertIn("مستحق للمحل", data.message)
        self.assertIn("250.00", data.message)
        self.assertEqual(treasury.supplier_owed(self.con, self.supplier), -25000)
        self.assertEqual(ledger.account_balance(self.con, "2110"), -175000)

        today = date.today().isoformat()
        for index, document in enumerate((advance, final, partial)):
            reversal = treasury.reverse_movement(
                self.con, self.admin, request_key=f"wa-st-pay-rev-{index}", movement_id=document.id,
                memo="Test reversal")
            row = self.preview("supplier", end=today).table.rows[-2][1]
            self.assertEqual(row[1:5], (reversal.number, "عكس سداد مورد", 0, document.amount))
        for index, document in enumerate((final_receipt, receipt)):
            reversal = customer_receipts.reverse_receipt(
                self.con, self.admin, request_key=f"wa-st-rec-rev-{index}", receipt_id=document.id,
                reason="Test reversal")
            row = self.preview("customer", end=today).table.rows[-2][1]
            self.assertEqual(row[1:5], (reversal.number, "عكس سند قبض", document.amount, 0))

        before = tuple(self.con.iterdump())
        self.assertEqual(self.preview("supplier").table.rows[-1][1][3:], (225000, 200000, -25000))
        self.assertEqual(self.preview("customer").table.rows[-1][1][3:], (10000, 10000, 0))
        self.assertEqual(self.preview("supplier", end=today).table.rows[-1][1][3:], (225000, 425000, 200000))
        self.assertEqual(self.preview("customer", end=today).table.rows[-1][1][3:], (20000, 10000, 10000))
        self.assertEqual(treasury.supplier_owed(self.con, self.supplier), 200000)
        self.assertEqual(customer_receipts.customer_balance(self.con, self.customer), 10000)
        self.assertEqual(ledger.account_balance(self.con, "2110"), -400000)
        self.assertEqual(ledger.account_balance(self.con, "1310"), 10000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(tuple(self.con.iterdump()), before)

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


class WhatsAppOpeningStatementTest(unittest.TestCase):
    def test_opening_document_and_reversal_preserve_both_historical_balances(self):
        f = WhatsAppStatementTest()
        self.addCleanup(f.doCleanups)
        f.setUp(post_documents=False)
        con, by = f.con, f.admin
        partner = treasury.add_partner(con, by, "Opening partner")
        original = opening_balances.post_opening(
            con, by, request_key="wa-st-opening", opening_date="2026-11-01",
            lines=[OpeningLine("account", 500000, account="1110"),
                   OpeningLine("customer", 100000, customer_id=f.customer),
                   OpeningLine("supplier", 200000, supplier_id=f.supplier),
                   OpeningLine("partner_capital", 400000, partner_id=partner.id)])
        for kind, totals, opening in (("customer", (100000, 0, 100000), 100000),
                                      ("supplier", (0, 200000, 200000), 200000)):
            with self.subTest(kind=kind):
                data = f.preview(kind)
                self.assertEqual(data.table.rows[1][1][1:3], (original.number, "رصيد افتتاحي"))
                self.assertEqual(data.table.rows[-1][1][3:], totals)
                later = f.preview(kind, start="2026-11-02")
                self.assertEqual(later.table.rows[0][1][-1], opening)
                self.assertEqual(later.table.rows[-1][1][3:], (0, 0, opening))
                self.assertEqual(len(later.table.rows), 2)
        self.assertEqual(ledger.account_balance(con, "1310"), 100000)
        self.assertEqual(ledger.account_balance(con, "2110"), -200000)
        reversal = opening_balances.reverse_opening(
            con, by, request_key="wa-st-opening-rev", opening_id=original.id, reason="Test reversal")
        today = date.today().isoformat()
        before = tuple(con.iterdump())
        for kind, amount, expected in (("customer", 100000, (0, 100000)),
                                        ("supplier", 200000, (200000, 0))):
            with self.subTest(kind=kind):
                self.assertEqual(f.preview(kind).table.rows[-1][1][-1], amount)
                data = f.preview(kind, end=today)
                self.assertEqual(data.table.rows[-2][1][1:5],
                                 (reversal.number, "عكس رصيد افتتاحي", *expected))
                self.assertEqual(data.table.rows[-1][1][3:], (amount, amount, 0))
                self.assertIn("لا يوجد رصيد مستحق", data.message)
        self.assertEqual((ledger.account_balance(con, "1310"), ledger.account_balance(con, "2110")), (0, 0))
        self.assertEqual(ledger.account_balance(con, "3500"), 0)
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(tuple(con.iterdump()), before)
