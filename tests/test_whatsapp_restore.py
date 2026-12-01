"""Prove that restoring a historical backup cannot reactivate a WhatsApp grant."""
import os
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from morv.core import security
from morv.core.sales_rules import Payment
from morv.core.whatsapp import WhatsAppError
from morv.infra import backup, purchasing, sales, shop, users, whatsapp, whatsapp_consents as consents
from morv.infra.db.connection import open_db, read_snapshot
from morv.infra.db.migrator import current_version, load_migrations, migrate
from morv.infra.whatsapp_documents import prepare_sale_preview, sale_recipient
from tests.test_whatsapp_consents import seed_party


class WhatsAppRestoreTest(unittest.TestCase):
    def test_plain_backup_cannot_restore_active_grants(self):
        self.check_restore(encrypted=False)

    def test_encrypted_backup_cannot_restore_active_grants(self):
        self.check_restore(encrypted=True)

    def check_restore(self, *, encrypted):
        tables = ("accounts", "journal_entries", "journal_lines", "users", "customers", "suppliers",
                  "items", "sales", "sale_lines", "purchase_invoices", "purchase_lines",
                  "stock_movements", "cost_layers", "stock_lots")

        def business_snapshot(con):
            return {table: con.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                    for table in tables}

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MORV_DATA_DIR": folder}):
            root = Path(folder)
            live = root / "restore-test.db"
            password = "Backup-Test-2026"
            with closing(open_db(live, create=True)) as con:
                migrations = load_migrations()
                self.assertEqual((migrations[54].version, migrations[54].name), (55, "rfq_awards"))
                migrate(con, migrations[:55])
                self.assertEqual(current_version(con), 55)
                admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
                customer = seed_party(con, "customer", "11")
                supplier = seed_party(con, "supplier", "22")
                con.execute("UPDATE customers SET whatsapp_ok=1 WHERE id=?", (customer,))
                service = con.execute(
                    "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                    "VALUES('service','WA-SV','Service','service',10000,10000,10000) RETURNING id"
                ).fetchone()[0]
                battery = con.execute(
                    "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                    "VALUES('battery','WA-BT','Battery','battery',30000,30000,30000) RETURNING id"
                ).fetchone()[0]
                today = date.today().isoformat()
                purchasing.post_invoice(
                    con, admin, request_key="wa-restore-purchase", supplier_id=supplier,
                    supplier_invoice_no="WA-RESTORE", invoice_date=today,
                    lines=[purchasing.PurchaseLine(battery, 2, 20000)])
                sale = sales.post_sale(
                    con, admin, request_key="wa-restore-sale", customer_id=customer,
                    sale_date=today, lines=[sales.SaleLineIn(service, 1, 10000)],
                    payments=[Payment("cash", 10000, received=10000)])
                shop.save_identity(con, admin, shop.Shop(name="Test Shop", phone="01000000099"))
                config = whatsapp.load(con)
                whatsapp.save(con, admin, replace(config, enabled=True, enabled_types=("sale",)),
                              expected=config)
                keys = [("customer", customer, purpose, "01100000011")
                        for purpose in ("sale", "customer_statement", "installment_reminder")]
                keys.append(("supplier", supplier, "supplier_statement", "01100000011"))
                grants = [consents.grant(con, admin, *key, confirmed=True, expected=None) for key in keys]
                old_key = ("customer", customer, "sale", "01000000011")
                old = consents.grant(con, admin, *old_key, confirmed=True, expected=None)
                withdrawn = consents.revoke(con, admin, *old_key, expected=old)
                self.assertEqual(sale_recipient(con, admin, sale.id).phones, ("+201100000011",))
                self.assertTrue(prepare_sale_preview(con, admin, sale.id, customer, keys[0][3]).message)
                if encrypted:
                    backup.setup_encryption(con, password, security.new_recovery_key())
                result = backup.create_backup(con, "manual", root / "copies", plain=not encrypted)
                self.assertTrue(result.ok)
                source = result.path
                source_bytes = source.read_bytes()
                expected_business = business_snapshot(con)
                self.assertTrue(expected_business["journal_lines"])
                self.assertTrue(expected_business["stock_lots"])
                self.assertTrue(backup.restore_test(con, source, expected_sha256=result.sha256).ok)
                self.assertEqual([consents.status(con, admin, *key) for key in keys], grants)
                later = consents.revoke(con, admin, *keys[0], expected=grants[0])
                self.assertFalse(later.active)
                with self.assertRaises(WhatsAppError):
                    sale_recipient(con, admin, sale.id)

            safety = backup.restore_file(live, source, secret=password if encrypted else None)
            self.assertTrue(safety and safety.is_file())
            self.assertEqual(source.read_bytes(), source_bytes)
            with closing(open_db(live)) as con:
                restored = consents.status(con, admin, *keys[0])
                self.assertIsNotNone(restored)
                self.assertFalse(restored.active, "RESTORE REVIVED THE WITHDRAWN SALE GRANT")
                self.assertEqual(business_snapshot(con), expected_business)
                self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(consents.status(con, admin, *old_key), withdrawn)
                for key, original in zip(keys, grants, strict=True):
                    state = consents.status(con, admin, *key)
                    self.assertEqual((state.id, state.granted_by, state.granted_at),
                                     (original.id, original.granted_by, original.granted_at))
                    self.assertFalse(state.active)
                    self.assertEqual(state.reason, "backup_restored")
                    self.assertIsNone(state.revoked_by)
                    with read_snapshot(con), self.assertRaises(WhatsAppError):
                        consents.require_current(con, *key)
                with self.assertRaises(WhatsAppError):
                    sale_recipient(con, admin, sale.id)
                with self.assertRaises(WhatsAppError):
                    prepare_sale_preview(con, admin, sale.id, customer, keys[0][3])
                renewed = consents.grant(con, admin, *keys[0], confirmed=True, expected=restored)
                self.assertGreater(renewed.id, withdrawn.id)
                self.assertTrue(renewed.active)
                self.assertEqual(sale_recipient(con, admin, sale.id).phones, ("+201100000011",))
