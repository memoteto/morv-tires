"""Prove that restoring a historical backup cannot reactivate a WhatsApp grant."""
import os
import sqlite3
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
from morv.infra.db.migrator import MigrationError, applied, current_version, load_migrations, migrate
from morv.infra.whatsapp_documents import prepare_sale_preview, sale_recipient
from tests.test_whatsapp_consents import seed_party


class WhatsAppRestoreTest(unittest.TestCase):
    def test_plain_backup_cannot_restore_active_grants(self):
        self.check_restore(encrypted=False)

    def test_encrypted_backup_cannot_restore_active_grants(self):
        self.check_restore(encrypted=True)

    def test_first_consent_schema_restored_on_new_device(self):
        self.check_restore(encrypted=False, version=54, new_device=True)

    def test_current_schema_backup_cannot_restore_active_grants(self):
        self.check_restore(encrypted=True, version=57)

    def test_receipt_schema_plain_backup_cannot_restore_active_grants(self):
        self.check_restore(encrypted=False, version=60)

    def test_receipt_schema_encrypted_backup_cannot_restore_active_grants(self):
        self.check_restore(encrypted=True, version=60)

    def test_return_schema_plain_backup_cannot_restore_active_grants(self):
        self.check_restore(encrypted=False, version=61)

    def test_return_schema_encrypted_backup_cannot_restore_active_grants(self):
        self.check_restore(encrypted=True, version=61)

    def check_restore(self, *, encrypted, version=55, new_device=False):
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
                self.assertEqual((migrations[53].version, migrations[53].name), (54, "whatsapp_consents"))
                self.assertEqual((migrations[54].version, migrations[54].name), (55, "rfq_awards"))
                self.assertEqual((migrations[55].version, migrations[55].name), (56, "rfq_purchase_links"))
                self.assertEqual((migrations[56].version, migrations[56].name), (57, "whatsapp_restore_reason"))
                migrate(con, migrations[:version])
                self.assertEqual(current_version(con), version)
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
                if version >= 60:
                    self.assertEqual((migrations[59].version, migrations[59].name), (60, "whatsapp_receipts"))
                    keys.extend(("customer", customer, purpose, "01100000011")
                                for purpose in ("customer_receipt", "installment_receipt"))
                if version >= 61:
                    self.assertEqual((migrations[60].version, migrations[60].name), (61, "whatsapp_returns"))
                    keys.extend((("customer", customer, "sale_return", "01100000011"),
                                 ("supplier", supplier, "purchase_return", "01100000011")))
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

            target = root / "new-device.db" if new_device else live
            safety = backup.restore_file(target, source, secret=password if encrypted else None,
                                         by=None if new_device else admin)
            if new_device:
                self.assertIsNone(safety)
            else:
                self.assertTrue(safety and safety.is_file())
            self.assertEqual(source.read_bytes(), source_bytes)
            with closing(open_db(target)) as con:
                restored = consents.status(con, admin, *keys[0])
                self.assertIsNotNone(restored)
                self.assertFalse(restored.active, "RESTORE REVIVED THE WITHDRAWN SALE GRANT")
                # Historical invoices gain two nullable columns in 0056; all original values must match.
                if version < 56:
                    expected_business["purchase_invoices"] = [
                        (*row, None, None) for row in expected_business["purchase_invoices"]]
                self.assertEqual(business_snapshot(con), expected_business)
                restored_version = max(version, 57)
                self.assertEqual(current_version(con), restored_version)
                self.assertEqual(applied(con), {mig.version: mig.checksum for mig in migrations[:restored_version]})
                self.assertEqual(con.execute(
                    "SELECT user_id,username,detail FROM audit_log WHERE action='whatsapp.consent.restore'"
                ).fetchall(), [(None, None, f"count={len(keys)}")])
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


class RestoreBoundaryTest(unittest.TestCase):
    def test_legacy_or_empty_consent_backup_keeps_its_schema_until_normal_startup(self):
        for version in (53, 56):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                with patch.dict(os.environ, {"MORV_DATA_DIR": folder}):
                    source = root / "source.db"
                    with closing(open_db(source, create=True)) as con:
                        migrations = load_migrations()
                        migrate(con, migrations[:version])
                        self.assertEqual(current_version(con), version)
                        before = tuple(con.iterdump())
                    original = source.read_bytes()
                    target = root / "restored.db"
                    self.assertIsNone(backup.restore_file(target, source))
                    self.assertEqual(source.read_bytes(), original)
                    with closing(open_db(target)) as con:
                        self.assertEqual(current_version(con), version)
                        self.assertEqual(tuple(con.iterdump()), before)
                        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_migration_or_audit_failure_never_replaces_live_db(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MORV_DATA_DIR": folder}):
            root = Path(folder)
            live = root / "live.db"
            with closing(open_db(live, create=True)) as con:
                migrate(con, load_migrations()[:56])
                admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
                customer = seed_party(con, "customer", "11")
                key = ("customer", customer, "sale", "01100000011")
                granted = consents.grant(con, admin, *key, confirmed=True, expected=None)
                source = backup.create_backup(con, "manual", root / "copies", plain=True).path
                withdrawn = consents.revoke(con, admin, *key, expected=granted)
            original, old_live = source.read_bytes(), live.read_bytes()
            # Windows can already have an empty private snapshot directory from the export above.
            safety_dir = root / "backups"
            had_safety_dir = safety_dir.exists()
            self.assertEqual(list(safety_dir.iterdir()) if had_safety_dir else [], [])
            for module, attr, error in (
                    (backup.migrator, "migrate", MigrationError("forced migration failure")),
                    (backup, "audit", sqlite3.OperationalError("forced audit failure"))):
                with self.subTest(attr=attr), patch.object(module, attr, side_effect=error):
                    with self.assertRaisesRegex(backup.BackupError, "forced"):
                        backup.restore_file(live, source, by=admin)
                self.assertEqual(live.read_bytes(), old_live)
                self.assertEqual(source.read_bytes(), original)
                self.assertEqual(list(root.glob("live.db.restore-new*")), [])
                self.assertEqual(safety_dir.exists(), had_safety_dir)
                self.assertEqual(list(safety_dir.iterdir()) if safety_dir.exists() else [], [])
            with closing(open_db(live)) as con:
                self.assertEqual(consents.status(con, admin, *key), withdrawn)

    def test_normal_upgrade_preserves_active_grants_and_deleted_id_high_water(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MORV_DATA_DIR": folder}):
            with closing(open_db(Path(folder) / "upgrade.db", create=True)) as con:
                migrations = load_migrations()
                migrate(con, migrations[:56])
                admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
                customer = seed_party(con, "customer", "11")
                key = ("customer", customer, "sale", "01100000011")
                grant = consents.grant(con, admin, *key, confirmed=True, expected=None)
                other = ("customer", customer, "sale", "01000000011")
                removed = consents.grant(con, admin, *other, confirmed=True, expected=None)
                con.execute("DELETE FROM whatsapp_consents WHERE id=?", (removed.id,))
                before = con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall()
                objects = con.execute(
                    "SELECT name,sql FROM sqlite_master WHERE name LIKE 'whatsapp_%' "
                    "AND type IN ('index','trigger') ORDER BY name").fetchall()
                self.assertEqual(migrate(con, migrations[:57]), [57])
                self.assertEqual(con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall(), before)
                self.assertEqual(con.execute(
                    "SELECT name,sql FROM sqlite_master WHERE name LIKE 'whatsapp_%' "
                    "AND type IN ('index','trigger') ORDER BY name").fetchall(), objects)
                self.assertEqual(consents.status(con, admin, *key), grant)
                with read_snapshot(con):
                    self.assertEqual(consents.require_current(con, *key), "+201100000011")
                renewed = consents.grant(con, admin, *other, confirmed=True, expected=None)
                self.assertGreater(renewed.id, removed.id)
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(applied(con), {mig.version: mig.checksum for mig in migrations[:57]})
                self.assertEqual(migrate(con, migrations[:57]), [])
