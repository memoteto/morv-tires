"""Verify scoped settings, permissions, atomic audit and fresh reminder recipient checks."""
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import WhatsAppConfig
from morv.infra import installments, sales, settings, users, whatsapp, whatsapp_consents
from morv.infra.db.bootstrap import open_main_db
from morv.infra.sales import SaleLineIn


class WhatsAppSettingsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "wa-settings.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.default = whatsapp.load(self.con)

    def config(self):
        return replace(self.default, enabled=True, enabled_types=("installment_reminder",))

    def audits(self):
        return self.con.execute("SELECT detail FROM audit_log WHERE action='whatsapp.settings.save'").fetchall()

    def test_disabled_defaults_save_without_touching_shop_contact(self):
        self.assertEqual(self.default, WhatsAppConfig())
        self.assertIsNone(self.con.execute("SELECT value FROM settings WHERE key='whatsapp.config.v1'").fetchone())
        settings.put(self.con, "shop.whatsapp", "01000000099")
        config = self.config()
        self.assertEqual(whatsapp.save(self.con, self.admin, config, expected=self.default), config)
        self.assertEqual(whatsapp.load(self.con), config)
        self.assertEqual(settings.get(self.con, "shop.whatsapp"), "01000000099")
        self.assertEqual(self.audits(), [("configuration",)])
        with self.assertRaises(WhatsAppError):
            whatsapp.save(self.con, self.admin, self.default, expected=self.default)
        self.assertEqual(whatsapp.load(self.con), config)

    def test_permission_rechecked_and_failed_audit_rolls_back(self):
        config = self.config()
        with self.assertRaises(WhatsAppError):
            whatsapp.save(self.con, self.cashier, config, expected=self.default)
        users.set_permission(self.con, self.admin, self.cashier.id, "settings.edit", True)
        whatsapp.save(self.con, self.cashier, config, expected=self.default)
        users.set_permission(self.con, self.admin, self.cashier.id, "settings.edit", False)
        with self.assertRaises(WhatsAppError):
            whatsapp.save(self.con, self.cashier, self.default, expected=config)

        def fail(*args, **kwargs):
            users.audit(*args, **kwargs)
            raise WhatsAppError("Injected audit failure")

        with patch.object(whatsapp, "audit", side_effect=fail), self.assertRaises(WhatsAppError):
            whatsapp.save(self.con, self.admin, self.default, expected=config)
        self.assertEqual(whatsapp.load(self.con), config)
        self.assertEqual(self.audits(), [("configuration",)])
        self.assertFalse(self.con.in_transaction)

    def test_bad_persisted_configuration_fails_closed(self):
        for raw in ("{", "[]", "{}", '{"enabled": true}'):
            settings.put(self.con, "whatsapp.config.v1", raw)
            with self.subTest(raw=raw), self.assertRaises(WhatsAppError):
                whatsapp.load(self.con)

    def contract(self, consent, customer_id):
        item = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('service',?,?,?,1200000,1200000,1200000) RETURNING id",
            (f"SV-{customer_id}", "Test", "test")).fetchone()[0]
        today = date.today()
        sale = sales.post_sale(self.con, self.admin, request_key=f"sale-wa-{customer_id}", customer_id=customer_id,
                               lines=[SaleLineIn(item, 1, 1200000)], payments=[Payment("installment", 1200000)],
                               sale_date=today.isoformat())
        return installments.post_contract(
            self.con, self.admin, request_key=f"contract-wa-{customer_id}", sale_id=sale.id, down=200000,
            rate_bp=1500, months=10, first_due=(today + timedelta(days=30)).isoformat(),
            national_id="29001011201234", down_method="cash", contract_date=today.isoformat(),
            whatsapp_ok=consent).id

    def customer(self, suffix, consent):
        return self.con.execute(
            "INSERT INTO customers(name,name_norm,mobile,mobile2,whatsapp_ok) VALUES(?,?,?,?,?) RETURNING id",
            ("Test", "test", f"010000000{suffix}", f"011000000{suffix}", int(consent))).fetchone()[0]

    def test_reminder_requires_current_customer_contract_identity_phone_and_consent(self):
        customer_id = self.customer("11", True)
        contract_id = self.contract(True, customer_id)
        other = self.customer("22", True)
        other_contract = self.contract(False, other)
        whatsapp_consents.grant(self.con, self.admin, "customer", other, "installment_reminder",
                                "01100000022", confirmed=True, expected=None)

        def phone(by=self.admin, cid=customer_id, contract=contract_id, selected="01100000011"):
            return whatsapp.reminder_phone(self.con, by, contract, cid, selected)

        with self.assertRaises(WhatsAppError):
            phone()
        whatsapp.save(self.con, self.admin, self.config(), expected=self.default)
        with self.assertRaises(WhatsAppError):
            phone()
        whatsapp_consents.grant(self.con, self.admin, "customer", customer_id, "installment_reminder",
                                "01100000011", confirmed=True, expected=None)
        self.assertEqual(phone(), "+201100000011")
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", True)
        with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
            phone(by=self.cashier)
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", True)
        self.assertEqual(phone(by=self.cashier), "+201100000011")
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", False)
        with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
            phone(by=self.cashier)
        users.set_permission(self.con, self.admin, self.cashier.id, "installments.manage", True)
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", False)
        with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
            phone(by=self.cashier)
        self.assertTrue(users.has_permission(self.con, self.cashier, "installments.manage"))
        for args in (dict(cid=other), dict(by=self.cashier), dict(selected="01100000022"),
                     dict(cid=other, contract=other_contract, selected="01100000022")):
            with self.subTest(args=args), self.assertRaises(WhatsAppError):
                phone(**args)
        self.con.execute("UPDATE customers SET whatsapp_ok=0 WHERE id=?", (customer_id,))
        with self.assertRaises(WhatsAppError):
            phone()
        self.con.execute("UPDATE customers SET whatsapp_ok=1,mobile2='01100000033' WHERE id=?", (customer_id,))
        with self.assertRaises(WhatsAppError):
            phone()
        with self.assertRaises(WhatsAppError):
            phone(selected="01100000033")
        whatsapp_consents.grant(self.con, self.admin, "customer", customer_id, "installment_reminder",
                                "01100000033", confirmed=True, expected=None)
        self.assertEqual(phone(selected="01100000033"), "+201100000033")
        self.con.execute("UPDATE customers SET active=0 WHERE id=?", (customer_id,))
        with self.assertRaises(WhatsAppError):
            phone(selected="01100000033")
        self.assertFalse(self.con.in_transaction)
