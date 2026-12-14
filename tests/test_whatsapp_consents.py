"""Verify explicit WhatsApp consent, invalidation, permissions and nonfinancial schema upgrade."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.core.whatsapp import WhatsAppError
from morv.infra import backup, customers, sales, suppliers, users, whatsapp_consents as consents
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_db, read_snapshot, transaction
from morv.infra.db.migrator import applied, current_version, load_migrations, migrate
from morv.infra.sales import SaleLineIn


def seed_party(con, kind, suffix):
    table, alternate = ("customers", "mobile2") if kind == "customer" else ("suppliers", "phone2")
    return con.execute(f"INSERT INTO {table}(name,name_norm,mobile,{alternate}) VALUES(?,?,?,?) RETURNING id",
                       (kind, kind, f"010000000{suffix}", "01100000011")).fetchone()[0]


class ConsentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "wa-consents.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.customer = seed_party(self.con, "customer", "11")
        self.other = seed_party(self.con, "customer", "22")
        self.supplier = seed_party(self.con, "supplier", "11")

    def key(self, kind="customer", party_id=None, purpose="sale", phone="01100000011"):
        return kind, self.customer if party_id is None else party_id, purpose, phone

    def grant(self, key=None, *, by=None, expected=None, confirmed=True):
        return consents.grant(self.con, by or self.admin, *(key or self.key()),
                              confirmed=confirmed, expected=expected)

    def status(self, key=None, by=None):
        return consents.status(self.con, by or self.admin, *(key or self.key()))

    def revoke(self, expected, key=None, by=None):
        return consents.revoke(self.con, by or self.admin, *(key or self.key()), expected=expected)

    def allowed(self, key=None):
        with read_snapshot(self.con):
            return consents.require_current(self.con, *(key or self.key()))

    def test_no_implicit_consent_and_recipient_number_purpose_isolation(self):
        self.con.execute("UPDATE customers SET whatsapp_ok=1 WHERE id=?", (self.customer,))
        self.assertIsNone(self.status())
        with self.assertRaises(WhatsAppError):
            self.allowed()
        for value in (False, 1, None):
            with self.subTest(confirmed=value), self.assertRaises(WhatsAppError):
                self.grant(confirmed=value)
        granted = self.grant()
        self.assertEqual(granted.granted_by, self.admin.id)
        self.assertTrue(granted.active)
        self.assertTrue(granted.granted_at.endswith("Z"))
        self.assertEqual(self.allowed(self.key(phone="+20 1100000011")), "+201100000011")
        for key in (self.key(party_id=self.other), self.key(purpose="customer_statement"),
                    self.key(purpose="installment_reminder"), self.key(phone="01000000011"),
                    self.key("supplier", self.supplier, "supplier_statement")):
            with self.subTest(key=key), self.assertRaises(WhatsAppError):
                self.allowed(key)
        for key in (self.key("supplier", self.supplier, "sale"), self.key(party_id=True),
                    self.key(party_id=99999), self.key(phone="01100000099"), self.key(purpose="marketing")):
            with self.subTest(key=key), self.assertRaises(WhatsAppError):
                self.grant(key)
        self.assertEqual(self.con.execute("SELECT count(*) FROM whatsapp_consents").fetchone()[0], 1)

    def test_recipient_options_are_current_scoped_and_valid(self):
        options = consents.recipient_options(self.con, self.admin, "customer", self.customer)
        self.assertEqual(options.phones, ("+201000000011", "+201100000011"))
        self.assertEqual(options.purposes, ("sale", "customer_statement", "installment_reminder",
                                            "customer_receipt", "installment_receipt", "sale_return", "sale_quote",
                                            "installment_contract", "installment_original_schedule",
                                            "installment_bundle", "installment_schedule", "customer_deposit",
                                            "customer_operations", "customer_installment_statement",
                                            "customer_deposit_statement", "customer_opening_balance"))
        supplier = consents.recipient_options(self.con, self.admin, "supplier", self.supplier)
        self.assertEqual(supplier.purposes, ("supplier_statement", "supplier_rfq", "purchase_return",
                                             "purchase_request", "supplier_offer", "supplier_award", "supplier_payment",
                                             "supplier_operations", "purchase_invoice",
                                              "supplier_direct", "supplier_opening_balance"))
        with self.assertRaises(WhatsAppError):
            consents.recipient_options(self.con, self.cashier, "supplier", self.supplier)
        self.con.execute("UPDATE customers SET mobile2='00201000000011' WHERE id=?", (self.customer,))
        self.assertEqual(consents.recipient_options(self.con, self.admin, "customer", self.customer).phones,
                         ("+201000000011",))
        self.con.execute("UPDATE customers SET mobile='01900000011',mobile2='invalid' WHERE id=?",
                         (self.customer,))
        self.assertEqual(consents.recipient_options(self.con, self.admin, "customer", self.customer).phones, ())

    def test_recipient_snapshot_is_rechecked_by_status_grant_and_revoke(self):
        key = self.key()
        options = consents.recipient_options(self.con, self.admin, "customer", self.customer)
        first = self.grant()
        self.con.execute("UPDATE customers SET name='Changed' WHERE id=?", (self.customer,))
        before = tuple(self.con.iterdump())
        for action in (lambda: consents.status(self.con, self.admin, *key, expected_recipient=options),
                       lambda: consents.grant(self.con, self.admin, *key, confirmed=True, expected=first,
                                              expected_recipient=options),
                       lambda: consents.revoke(self.con, self.admin, *key, expected=first,
                                               expected_recipient=options)):
            with self.assertRaisesRegex(WhatsAppError, "تغيرت بيانات المستلم"):
                action()
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(self.status(), first)
        current = consents.recipient_options(self.con, self.admin, "customer", self.customer)
        self.assertFalse(consents.revoke(self.con, self.admin, *key, expected=first,
                                        expected_recipient=current).active)

    def test_withdrawal_history_and_stale_dialogs(self):
        first = self.grant()
        self.assertEqual(self.grant(expected=first), first)
        with self.assertRaises(WhatsAppError):
            self.grant()
        withdrawn = self.revoke(first)
        self.assertFalse(withdrawn.active)
        self.assertEqual(withdrawn.id, first.id)
        self.assertEqual(withdrawn.revoked_by, self.admin.id)
        self.assertEqual(withdrawn.reason, "withdrawn")
        with self.assertRaises(WhatsAppError):
            self.allowed()
        with self.assertRaises(WhatsAppError):
            self.grant(expected=first)
        with self.assertRaises(WhatsAppError):
            self.revoke(first)
        second = self.grant(expected=withdrawn)
        self.assertGreater(second.id, first.id)
        with self.assertRaises(WhatsAppError):
            self.revoke(first)
        self.assertEqual(self.allowed(), "+201100000011")
        rows = self.con.execute("SELECT id,reason FROM whatsapp_consents ORDER BY id").fetchall()
        self.assertEqual(rows, [(first.id, "withdrawn"), (second.id, None)])
        actions = self.con.execute("SELECT action,detail FROM audit_log WHERE action LIKE 'whatsapp.consent.%' "
                                   "ORDER BY id").fetchall()
        self.assertEqual([r[0] for r in actions], ["whatsapp.consent.grant", "whatsapp.consent.revoke",
                                                   "whatsapp.consent.grant"])
        self.assertTrue(all("01100000011" not in r[1] and "+201100000011" not in r[1] for r in actions))

    def test_phone_edit_away_and_back_and_reactivation_do_not_revive_consent(self):
        first = self.grant()
        self.grant(self.key(phone="01000000011"))
        self.grant(self.key(party_id=self.other))
        self.con.execute("UPDATE customers SET name='Renamed' WHERE id=?", (self.customer,))
        self.assertEqual(self.status(), first)
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            with transaction(self.con):
                self.con.execute("UPDATE customers SET mobile2='01100000033' WHERE id=?", (self.customer,))
                raise RuntimeError("rollback")
        self.assertEqual(self.status(), first)
        self.con.execute("UPDATE customers SET mobile2='01100000033' WHERE id=?", (self.customer,))
        with self.assertRaises(WhatsAppError):
            self.allowed(self.key(phone="01100000033"))
        self.con.execute("UPDATE customers SET mobile2='01100000011' WHERE id=?", (self.customer,))
        self.assertEqual(self.status().reason, "party_changed")
        self.assertEqual(self.status(self.key(phone="01000000011")).reason, "party_changed")
        with self.assertRaises(WhatsAppError):
            self.allowed()
        self.assertEqual(self.allowed(self.key(party_id=self.other)), "+201100000011")
        renewed = self.grant(expected=self.status())
        customers.set_active(self.con, self.admin, self.customer, False)
        with self.assertRaises(WhatsAppError):
            self.allowed()
        customers.set_active(self.con, self.admin, self.customer, True)
        self.assertEqual(self.status().id, renewed.id)
        self.assertFalse(self.status().active)
        with self.assertRaises(WhatsAppError):
            self.allowed()

    def test_reminder_opt_out_revokes_reminder_only(self):
        self.con.execute("UPDATE customers SET whatsapp_ok=1 WHERE id=?", (self.customer,))
        self.grant()
        key = self.key(purpose="installment_reminder")
        self.grant(key)
        self.con.execute("UPDATE customers SET whatsapp_ok=0 WHERE id=?", (self.customer,))
        self.con.execute("UPDATE customers SET whatsapp_ok=1 WHERE id=?", (self.customer,))
        self.assertEqual(self.status(key).reason, "reminder_disabled")
        with self.assertRaises(WhatsAppError):
            self.allowed(key)
        self.assertEqual(self.allowed(), "+201100000011")

    def test_supplier_phone_and_delete_cascade_preserve_customer_grant(self):
        key = self.key("supplier", self.supplier, "supplier_statement")
        self.grant(key)
        customer = self.grant()
        self.con.execute("UPDATE suppliers SET phone2='01100000033' WHERE id=?", (self.supplier,))
        self.con.execute("UPDATE suppliers SET phone2='01100000011' WHERE id=?", (self.supplier,))
        self.assertEqual(self.status(key).reason, "party_changed")
        renewed = self.grant(key, expected=self.status(key))
        suppliers.set_active(self.con, self.admin, self.supplier, False)
        suppliers.set_active(self.con, self.admin, self.supplier, True)
        self.assertEqual(self.status(key).id, renewed.id)
        self.assertFalse(self.status(key).active)
        suppliers.delete(self.con, self.admin, self.supplier)
        self.assertEqual(self.con.execute("SELECT count(*) FROM whatsapp_consents WHERE supplier_id=?",
                                          (self.supplier,)).fetchone()[0], 0)
        self.assertEqual(self.status(), customer)
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_live_permissions_and_audit_rollback(self):
        supplier = self.key("supplier", self.supplier, "supplier_statement")
        with self.assertRaises(WhatsAppError):
            self.grant(supplier, by=self.cashier)
        users.set_permission(self.con, self.admin, self.cashier.id, "customers.manage", True)
        first = self.grant(by=self.cashier)
        users.set_permission(self.con, self.admin, self.cashier.id, "customers.manage", False)
        for action in (lambda: self.status(by=self.cashier),
                       lambda: self.revoke(first, by=self.cashier),
                       lambda: self.grant(expected=first, by=self.cashier)):
            with self.assertRaises(WhatsAppError):
                action()
        def fail_after_audit(*args, **kwargs):
            users.audit(*args, **kwargs)
            raise WhatsAppError("audit failed")

        before = tuple(self.con.iterdump())
        with patch.object(consents, "audit", side_effect=fail_after_audit):
            with self.assertRaises(WhatsAppError):
                self.revoke(first)
            with self.assertRaises(WhatsAppError):
                self.grant(supplier)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(self.status(), first)
        self.assertIsNone(self.status(supplier))
        self.assertFalse(self.con.in_transaction)

    def test_sql_constraints_reject_duplicate_and_cross_party_grants(self):
        self.grant()
        insert = "INSERT INTO whatsapp_consents(customer_id,supplier_id,phone,purpose,granted_by) VALUES(?,?,?,?,?)"
        for vals in ((self.customer, None, "+201100000011", "sale", self.admin.id),
                     (self.customer, self.supplier, "+201100000011", "sale", self.admin.id),
                     (None, None, "+201100000011", "sale", self.admin.id),
                     (99999, None, "+201100000011", "sale", self.admin.id),
                     (None, self.supplier, "+201100000011", "sale", self.admin.id),
                     (self.customer, None, "+2011000000x1", "sale", self.admin.id)):
            with self.subTest(vals=vals), self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(insert, vals)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE whatsapp_consents SET revoked_at='now',reason=NULL")
        self.assertEqual(self.allowed(), "+201100000011")


    def test_card_checkbox_batches_grants_and_withdrawal_without_expanding_legacy_consent(self):
        first = self.grant()
        c = customers.get(self.con, self.customer)
        snap = consents.card_state(self.con, self.admin, "customer", c.id)
        self.assertTrue(snap.partial)
        self.assertFalse(snap.checked)
        customers.update(self.con, self.admin, c, expected_consent=snap)
        self.assertEqual(consents.card_state(self.con, self.admin, "customer", c.id), snap)
        saved = customers.update(self.con, self.admin, c, whatsapp_consent=True, expected_consent=snap)
        state = consents.card_state(self.con, self.admin, "customer", c.id)
        self.assertTrue(state.checked)
        self.assertEqual(len(state.grants), 32)
        self.assertEqual({purpose for _, _, purpose in state.grants},
                         {"sale", "customer_statement", "installment_reminder",
                          "customer_receipt", "installment_receipt", "sale_return", "sale_quote",
                          "installment_contract", "installment_original_schedule", "installment_bundle",
                          "installment_schedule", "customer_deposit", "customer_operations",
                          "customer_installment_statement", "customer_deposit_statement", "customer_opening_balance"})
        self.assertTrue(saved.whatsapp_ok)
        self.assertEqual(self.status(), first)
        with self.assertRaises(WhatsAppError):
            customers.update(self.con, self.admin, saved, whatsapp_consent=False, expected_consent=snap)
        saved = customers.update(self.con, self.admin, saved, whatsapp_consent=False, expected_consent=state)
        self.assertFalse(saved.whatsapp_ok)
        self.assertFalse(consents.card_state(self.con, self.admin, "customer", c.id).grants)
        self.assertEqual(self.status().reason, "withdrawn")
        self.assertIsNone(self.status(self.key(party_id=self.other)))

    def test_card_create_update_and_audit_are_atomic(self):
        before = tuple(self.con.iterdump())
        def fail(*args, **kwargs):
            users.audit(*args, **kwargs)
            raise RuntimeError("forced audit failure")
        with patch.object(consents, "audit", side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, "forced audit"):
                suppliers.create(self.con, self.admin, suppliers.Supplier(
                    None, "Test supplier", "01000000044"), whatsapp_consent=True)
            c = customers.get(self.con, self.customer)
            snap = consents.card_state(self.con, self.admin, "customer", c.id)
            c.name = "Changed"
            with self.assertRaisesRegex(RuntimeError, "forced audit"):
                customers.update(self.con, self.admin, c, whatsapp_consent=True, expected_consent=snap)
        self.assertEqual(tuple(self.con.iterdump()), before)
        created = suppliers.create(self.con, self.admin, suppliers.Supplier(
            None, "Test supplier", "01000000044", "01100000044"), whatsapp_consent=True)
        state = consents.card_state(self.con, self.admin, "supplier", created.id)
        self.assertTrue(state.checked)
        self.assertEqual(len(state.grants), 22)
        self.assertEqual({purpose for _, _, purpose in state.grants},
                         {"supplier_statement", "supplier_rfq", "purchase_return", "purchase_request",
                                      "supplier_offer", "supplier_award", "supplier_payment", "supplier_operations",
                                      "purchase_invoice", "supplier_direct", "supplier_opening_balance"})
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_card_snapshot_rejects_stale_even_after_grant_and_withdraw(self):
        c = customers.get(self.con, self.customer)
        snap = consents.card_state(self.con, self.admin, "customer", c.id)
        first = self.grant()
        self.revoke(first)
        with self.assertRaises(WhatsAppError):
            customers.update(self.con, self.admin, c, whatsapp_consent=True, expected_consent=snap)
        self.assertFalse(self.status().active)


class ConsentMigrationTest(unittest.TestCase):
    def test_upgrade_from_53_preserves_real_posted_history_and_takes_backup(self):
        tables = ("customers", "suppliers", "users", "accounts", "journal_entries", "journal_lines",
                  "sales", "sale_lines", "stock_movements", "cost_layers", "stock_lots")
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MORV_DATA_DIR": folder}):
            root = Path(folder)
            with closing(open_db(root / "old.db", create=True)) as con:
                migrations = load_migrations()
                self.assertEqual((migrations[53].version, migrations[53].name), (54, "whatsapp_consents"))
                migrate(con, migrations[:53])
                self.assertEqual(current_version(con), 53)
                admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
                customer = seed_party(con, "customer", "11")
                seed_party(con, "supplier", "11")
                con.execute("UPDATE customers SET whatsapp_ok=1 WHERE id=?", (customer,))
                item = con.execute(
                    "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                    "VALUES('service','SV','service','service',10000,10000,10000) RETURNING id").fetchone()[0]
                sales.post_sale(con, admin, request_key="consent-migration-sale", customer_id=customer,
                                lines=[SaleLineIn(item, 1, 10000)], payments=[Payment("cash", 10000, received=10000)],
                                sale_date=date.today().isoformat())

                def snapshot(conn):
                    return {table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in tables}

                before = snapshot(con)
                backups = []
                self.assertEqual(migrate(con, migrations[:54], before_apply=lambda: backups.append(
                    backup.create_backup(con, "pre_migration", root / "backups", plain=True))), [54])
                self.assertEqual(len(backups), 1)
                self.assertTrue(backups[0].ok)
                with closing(sqlite3.connect(backups[0].path)) as old:
                    self.assertEqual(current_version(old), 53)
                    self.assertEqual(snapshot(old), before)
                self.assertEqual(current_version(con), 54)
                self.assertEqual(snapshot(con), before)
                self.assertEqual(con.execute("SELECT count(*) FROM whatsapp_consents").fetchone()[0], 0)
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(applied(con), {m.version: m.checksum for m in migrations[:54]})
                self.assertEqual(migrate(con, migrations[:54]), [])
                self.assertEqual(migrate(con), [m.version for m in migrations[54:]])
                self.assertEqual(applied(con), {m.version: m.checksum for m in migrations})
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(migrate(con), [])

    def test_upgrade_from_72_keeps_all_consent_rows_and_high_water_mark(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MORV_DATA_DIR": folder}):
            root = Path(folder)
            with closing(open_db(root / "old.db", create=True)) as con:
                migrations = load_migrations()
                migrate(con, migrations[:72])
                self.assertEqual(current_version(con), 72)
                admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
                cid = seed_party(con, "customer", "11")
                sid = seed_party(con, "supplier", "22")
                active = consents.grant(con, admin, "customer", cid, "sale", "01100000011",
                                        confirmed=True, expected=None)
                previous = consents.grant(con, admin, "supplier", sid, "supplier_statement", "01100000011",
                                          confirmed=True, expected=None)
                consents.revoke(con, admin, "supplier", sid, "supplier_statement", "01100000011",
                                expected=previous)
                deleted = consents.grant(con, admin, "customer", cid, "sale_quote", "01100000011",
                                         confirmed=True, expected=None)
                con.execute("DELETE FROM whatsapp_consents WHERE id=?", (deleted.id,))
                item = con.execute(
                    "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                    "VALUES('service','SV','service','service',10000,10000,10000) RETURNING id").fetchone()[0]
                sales.post_sale(con, admin, request_key="consent-73-sale", customer_id=cid,
                                lines=[SaleLineIn(item, 1, 10000)], payments=[Payment("cash", 10000, received=10000)],
                                sale_date=date.today().isoformat())

                def snapshot(db):
                    return {table: sorted(db.execute(f"SELECT * FROM {table}").fetchall(), key=repr)
                            for table in ("whatsapp_consents", "journal_entries", "journal_lines",
                                          "sales", "sale_lines", "customers", "suppliers", "audit_log")}

                before = snapshot(con)
                backups = []
                self.assertEqual(migrate(con, migrations[:73], before_apply=lambda: backups.append(
                    backup.create_backup(con, "pre_migration", root / "backups", plain=True))), [73])
                self.assertTrue(backups[0].ok)
                with closing(sqlite3.connect(backups[0].path)) as old:
                    self.assertEqual(current_version(old), 72)
                    self.assertEqual(snapshot(old), before)
                self.assertEqual(snapshot(con), before)
                self.assertEqual(consents.status(con, admin, "customer", cid, "sale", "01100000011"), active)
                for purpose in ("installment_contract", "installment_original_schedule",
                                "installment_bundle", "installment_schedule", "customer_deposit"):
                    self.assertIsNone(consents.status(con, admin, "customer", cid, purpose, "01100000011"))
                    grant = consents.grant(con, admin, "customer", cid, purpose, "01100000011",
                                           confirmed=True, expected=None)
                    self.assertGreater(grant.id, deleted.id)
                self.assertIsNone(consents.status(con, admin, "supplier", sid, "supplier_payment", "01100000011"))
                consents.grant(con, admin, "supplier", sid, "supplier_payment", "01100000011",
                               confirmed=True, expected=None)
                con.execute("UPDATE customers SET mobile2='01100000099' WHERE id=?", (cid,))
                self.assertFalse(con.execute("SELECT 1 FROM whatsapp_consents WHERE customer_id=? "
                                             "AND revoked_at IS NULL", (cid,)).fetchone())
                self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_upgrade_from_73_extends_party_account_purposes_without_granting_consent(self):
        self._assert_scope_upgrade(74, ("customer_operations", "customer_installment_statement",
                                        "customer_deposit_statement"),
                                   ("supplier_operations", "purchase_invoice"))

    def test_upgrade_from_74_extends_voucher_purposes_without_granting_consent(self):
        self._assert_scope_upgrade(75, ("customer_opening_balance",),
                                   ("supplier_direct", "supplier_opening_balance"),
                                   existing_customer_purpose="customer_operations",
                                   existing_supplier_purpose="purchase_invoice")

    def _assert_scope_upgrade(self, target, customer_scopes, supplier_scopes,
                              *, existing_customer_purpose="sale", existing_supplier_purpose="supplier_statement"):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MORV_DATA_DIR": folder}):
            root = Path(folder)
            with closing(open_db(root / "old.db", create=True)) as con:
                migrations = load_migrations()
                migrate(con, migrations[:target - 1])
                self.assertEqual(current_version(con), target - 1)
                admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
                cid = seed_party(con, "customer", "11")
                sid = seed_party(con, "supplier", "22")
                active = consents.grant(con, admin, "customer", cid, existing_customer_purpose, "01100000011",
                                        confirmed=True, expected=None)
                previous = consents.grant(con, admin, "supplier", sid, existing_supplier_purpose,
                                          "01100000011", confirmed=True, expected=None)
                consents.revoke(con, admin, "supplier", sid, existing_supplier_purpose, "01100000011",
                                expected=previous)
                deleted = consents.grant(con, admin, "customer", cid, "sale_quote", "01100000011",
                                         confirmed=True, expected=None)
                con.execute("DELETE FROM whatsapp_consents WHERE id=?", (deleted.id,))
                item = con.execute(
                    "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                    "VALUES('service','SV','service','service',10000,10000,10000) RETURNING id").fetchone()[0]
                sales.post_sale(con, admin, request_key=f"consent-{target}-sale", customer_id=cid,
                                lines=[SaleLineIn(item, 1, 10000)], payments=[Payment("cash", 10000, received=10000)],
                                sale_date=date.today().isoformat())

                def snapshot(db):
                    return {table: sorted(db.execute(f"SELECT * FROM {table}").fetchall(), key=repr)
                            for table in ("whatsapp_consents", "journal_entries", "journal_lines",
                                          "sales", "sale_lines", "customers", "suppliers", "audit_log")}

                phone = "+201100000011"
                scopes = (tuple((cid, None, phone, purpose, admin.id) for purpose in customer_scopes)
                          + tuple((None, sid, phone, purpose, admin.id) for purpose in supplier_scopes))
                insert = ("INSERT INTO whatsapp_consents(customer_id,supplier_id,phone,purpose,granted_by) "
                          "VALUES(?,?,?,?,?)")
                before = snapshot(con)
                for values in scopes:
                    with self.subTest(before_upgrade=values), self.assertRaises(sqlite3.IntegrityError):
                        con.execute(insert, values)
                backups = []
                self.assertEqual(migrate(con, migrations[:target], before_apply=lambda: backups.append(
                    backup.create_backup(con, "pre_migration", root / "backups", plain=True))), [target])
                self.assertEqual(current_version(con), target)
                self.assertEqual(len(backups), 1)
                self.assertTrue(backups[0].ok)
                with closing(sqlite3.connect(backups[0].path)) as old:
                    self.assertEqual(current_version(old), target - 1)
                    self.assertEqual(snapshot(old), before)
                self.assertEqual(snapshot(con), before)
                self.assertEqual(consents.status(con, admin, "customer", cid, existing_customer_purpose, "01100000011"), active)
                self.assertEqual(con.execute(
                    "SELECT seq FROM sqlite_sequence WHERE name='whatsapp_consents'").fetchone()[0], deleted.id)
                for values in scopes:
                    with self.subTest(after_upgrade=values):
                        self.assertGreater(con.execute(insert, values).lastrowid, deleted.id)
                        with self.assertRaises(sqlite3.IntegrityError):
                            con.execute(insert, values)
                        wrong_party = (None, sid) if values[0] is not None else (cid, None)
                        with self.assertRaises(sqlite3.IntegrityError):
                            con.execute(insert, (*wrong_party, *values[2:]))
                con.execute("UPDATE customers SET mobile2='01100000099' WHERE id=?", (cid,))
                con.execute("UPDATE suppliers SET phone2='01100000099' WHERE id=?", (sid,))
                self.assertFalse(con.execute(
                    "SELECT 1 FROM whatsapp_consents WHERE revoked_at IS NULL").fetchone())
                self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(migrate(con, migrations[:target]), [])
