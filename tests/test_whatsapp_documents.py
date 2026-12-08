"""Posted-sale preview tests for identity, permissions, amounts and read-only operation."""
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from morv.core.money import fmt
from morv.core.sales_rules import Payment
from morv.core.whatsapp import WhatsAppError
from morv.infra import sales, shop, users, whatsapp, whatsapp_consents
from morv.infra.db.bootstrap import open_main_db
from morv.infra.sales import SaleLineIn
from morv.infra.whatsapp_documents import prepare_sale_preview, sale_recipient


class SalePreviewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "wa-preview.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.customer = self.add_customer("11", "Test A")
        self.other = self.add_customer("22", "Test B")
        item = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('service','SV-WA','Test service','test service',10000,10000,10000) RETURNING id").fetchone()[0]
        self.sale = self.post(item, self.customer, "wa-sale-key-1")
        self.other_sale = self.post(item, self.other, "wa-sale-key-2")
        self.anonymous = self.post(item, None, "wa-sale-key-3")
        shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        self.default = whatsapp.load(self.con)
        templates = dict(self.default.templates)
        templates["sale"] = "{اسم_العميل} {رقم_الفاتورة} {التاريخ} {الإجمالي} {اسم_المحل}"
        self.enabled = replace(self.default, enabled=True, enabled_types=("sale",), templates=templates)
        whatsapp.save(self.con, self.admin, self.enabled, expected=self.default)
        self.consent = whatsapp_consents.grant(self.con, self.admin, "customer", self.customer, "sale",
                                               "01100000011", confirmed=True, expected=None)

    def add_customer(self, suffix, name):
        return self.con.execute(
            "INSERT INTO customers(name,name_norm,mobile,mobile2) VALUES(?,?,?,?) RETURNING id",
            (name, name, f"010000000{suffix}", f"011000000{suffix}")).fetchone()[0]

    def post(self, item, customer_id, key):
        return sales.post_sale(
            self.con, self.admin, request_key=key, customer_id=customer_id,
            lines=[SaleLineIn(item, 2, 10000)], payments=[Payment("cash", 20000, received=20000)],
            sale_date=date.today().isoformat())

    def preview(self, sale_id=None, customer_id=None, selected="01100000011", by=None):
        return prepare_sale_preview(self.con, by or self.admin, self.sale.id if sale_id is None else sale_id,
                                    self.customer if customer_id is None else customer_id, selected)

    def test_preview_reads_posted_totals_and_does_not_write(self):
        before = tuple(self.con.iterdump())
        preview = self.preview()
        self.assertEqual(preview.customer_id, self.customer)
        self.assertEqual(preview.phone, "+201100000011")
        self.assertEqual(preview.sale.id, self.sale.id)
        self.assertEqual(preview.sale.total, self.sale.total)
        self.assertIn(fmt(self.sale.total), preview.message)
        self.assertIn(self.sale.number, preview.message)
        self.assertIn("Test A", preview.message)
        self.assertNotIn("Test B", preview.message)
        self.assertNotIn(self.other_sale.number, preview.message)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)

    def test_wrong_customer_anonymous_sale_and_invalid_number_are_refused(self):
        for args in (dict(customer_id=self.other), dict(sale_id=self.other_sale.id),
                     dict(sale_id=self.anonymous.id), dict(selected="01100000022"),
                     dict(sale_id=True), dict(customer_id=0)):
            with self.subTest(args=args), self.assertRaises(WhatsAppError):
                self.preview(**args)

    def test_latest_recipient_and_permission_are_checked(self):
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", True)
        self.assertEqual(self.preview(by=self.cashier).phone, "+201100000011")
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.post", False)
        with self.assertRaises(WhatsAppError):
            self.preview(by=self.cashier)
        self.con.execute("UPDATE customers SET mobile2='01100000033' WHERE id=?", (self.customer,))
        with self.assertRaises(WhatsAppError):
            self.preview()
        with self.assertRaises(WhatsAppError):
            self.preview(selected="01100000033")
        whatsapp_consents.grant(self.con, self.admin, "customer", self.customer, "sale",
                                "01100000033", confirmed=True, expected=None)
        self.assertEqual(self.preview(selected="01100000033").phone, "+201100000033")
        self.con.execute("UPDATE customers SET active=0 WHERE id=?", (self.customer,))
        with self.assertRaises(WhatsAppError):
            self.preview(selected="01100000033")

    def test_withdrawal_blocks_new_preview_without_changing_posted_sale(self):
        whatsapp_consents.revoke(self.con, self.admin, "customer", self.customer, "sale",
                                 "01100000011", expected=self.consent)
        before = tuple(self.con.iterdump())
        with self.assertRaises(WhatsAppError):
            self.preview()
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_disabled_and_unavailable_balance_variables_fail_closed(self):
        whatsapp.save(self.con, self.admin, self.default, expected=self.enabled)
        with self.assertRaises(WhatsAppError):
            self.preview()
        config = replace(self.enabled, templates=dict(self.enabled.templates, sale="{المتبقي}"))
        whatsapp.save(self.con, self.admin, config, expected=self.default)
        with self.assertRaises(WhatsAppError):
            self.preview()


    def test_recipient_options_are_sale_bound_and_only_current_grants(self):
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", True)
        before = tuple(self.con.iterdump())
        recipient = sale_recipient(self.con, self.cashier, self.sale.id)
        self.assertEqual(recipient.customer_id, self.customer)
        self.assertEqual(recipient.phones, ("+201100000011",))
        self.assertEqual(tuple(self.con.iterdump()), before)
        for invalid in (self.other_sale.id, self.anonymous.id, True, 0):
            with self.assertRaises(WhatsAppError):
                sale_recipient(self.con, self.admin, invalid)
        whatsapp_consents.revoke(self.con, self.admin, "customer", self.customer, "sale",
                                 "01100000011", expected=self.consent)
        with self.assertRaises(WhatsAppError):
            sale_recipient(self.con, self.admin, self.sale.id)

    def test_communication_permission_is_independent_and_default_denied(self):
        self.assertTrue(users.has_permission(self.con, self.cashier, "sales.post"))
        self.assertFalse(users.has_permission(self.con, self.cashier, "whatsapp.communicate"))
        self.assertTrue(users.has_permission(self.con, self.admin, "whatsapp.communicate"))
        self.assertEqual(self.preview().phone, "+201100000011")

        def check_denied():
            before = tuple(self.con.iterdump())
            with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
                sale_recipient(self.con, self.cashier, self.sale.id)
            with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
                self.preview(by=self.cashier)
            self.assertEqual(tuple(self.con.iterdump()), before)

        check_denied()
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", True)
        before = tuple(self.con.iterdump())
        self.assertEqual(sale_recipient(self.con, self.cashier, self.sale.id).phones, ("+201100000011",))
        self.assertEqual(self.preview(by=self.cashier).phone, "+201100000011")
        self.assertEqual(tuple(self.con.iterdump()), before)
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.post", False)
        check_denied()
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.post", True)
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", False)
        self.assertTrue(users.has_permission(self.con, self.cashier, "sales.post"))
        check_denied()
