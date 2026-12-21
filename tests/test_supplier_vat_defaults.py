"""Explicit supplier VAT defaults and safe additive upgrade from v35."""
import tempfile
import unittest
from pathlib import Path

from morv.infra import suppliers, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import current_version, load_migrations, migrate


class SupplierVatDefaultsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="morv_supplier_vat_")
        self.addCleanup(self.temp.cleanup)
        self.con = open_db(Path(self.temp.name) / "old.db", create=True)
        self.addCleanup(self.con.close)
        self.migrations = load_migrations()
        self.assertEqual(self.migrations[35].version, 36)
        migrate(self.con, self.migrations[:35])
        self.supplier_id = self.con.execute(
            "INSERT INTO suppliers (name, name_norm, mobile, tax_id) "
            "VALUES ('قديم', 'قديم', '01000000001', '123456789') RETURNING id").fetchone()[0]

    def test_upgrade_does_not_infer_registration_from_tax_number(self):
        migrate(self.con, self.migrations[:36])
        self.assertEqual(current_version(self.con), 36)
        self.assertEqual(self.con.execute("SELECT vat_status, vat_prices_inclusive FROM suppliers").fetchone(),
                         ("unknown", 0))
        migrate(self.con, self.migrations)
        supplier = suppliers.get(self.con, self.supplier_id)
        self.assertIsNone(supplier.vat_deductible)
        self.assertEqual(supplier.tax_id, "123456789")
        self.assertEqual(supplier.vat_mode, "unknown")
        self.assertEqual(supplier.name, "قديم")

    def test_profile_create_update_and_validation(self):
        migrate(self.con, self.migrations)
        admin = users.create_user(self.con, None, "admin", "مدير", "Admin12345", "manager")
        supplier = suppliers.create(self.con, admin, suppliers.Supplier(
            None, "جديد", "01000000002", vat_status="registered", vat_prices_inclusive=True))
        self.assertEqual(supplier.vat_mode, "inclusive")
        supplier.vat_status = "unregistered"
        supplier = suppliers.update(self.con, admin, supplier)
        self.assertEqual(supplier.vat_mode, "none")
        supplier.vat_status = "invalid"
        with self.assertRaises(suppliers.SupplierError):
            suppliers.update(self.con, admin, supplier)
        self.assertEqual(suppliers.get(self.con, supplier.id).vat_mode, "none")

    def test_new_deduction_default_roundtrips_without_overwriting_email(self):
        migrate(self.con, self.migrations)
        admin = users.create_user(self.con, None, "admin", "مدير", "Admin12345", "manager")
        supplier = suppliers.create(self.con, admin, suppliers.Supplier(
            None, "جديد", "01000000002", vat_status="registered", vat_prices_inclusive=True,
            email="supplier@example.com", vat_deductible=True))
        self.assertIs(supplier.vat_deductible, True)
        self.assertEqual(supplier.email, "supplier@example.com")
        supplier.vat_deductible = False
        saved = suppliers.update(self.con, admin, supplier)
        self.assertIs(saved.vat_deductible, False)
        self.assertEqual(saved.email, supplier.email)
        saved.vat_status = "unregistered"
        with self.assertRaises(suppliers.SupplierError):
            suppliers.update(self.con, admin, saved)
        self.assertIs(suppliers.get(self.con, saved.id).vat_deductible, False)

    def test_v75_to_v76_keeps_existing_supplier_choices_unconfirmed(self):
        migrate(self.con, self.migrations[:75])
        self.assertEqual(current_version(self.con), 75)
        self.con.execute(
            "UPDATE suppliers SET vat_status='registered', vat_prices_inclusive=1, email=?, email_ok=1 WHERE id=?",
            ("legacy@example.com", self.supplier_id),
        )
        old_fields = "id, name, tax_id, vat_status, vat_prices_inclusive, email, email_ok"
        before = self.con.execute(f"SELECT {old_fields} FROM suppliers ORDER BY id").fetchall()
        self.assertEqual(migrate(self.con, self.migrations[:76]), [76])
        self.assertEqual(self.con.execute(f"SELECT {old_fields} FROM suppliers ORDER BY id").fetchall(), before)
        self.assertIsNone(suppliers.get(self.con, self.supplier_id).vat_deductible)
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
