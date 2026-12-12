"""Verify independent consents, immutable installment projections and the consent-only upgrade."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from morv.core.whatsapp import WhatsAppError
from morv.core.whatsapp_policy import INSTALLMENT_DOCUMENT_LABELS
from morv.infra import installment_view, installments, shop, users, whatsapp
from morv.infra import whatsapp_consents as consents, whatsapp_history as history
from morv.infra import whatsapp_installments as documents
from morv.infra.db.connection import open_db, read_snapshot
from morv.infra.db.migrator import load_migrations, migrate
from tests.test_whatsapp_consents import seed_party
from tests import test_whatsapp_settings
from tests.whatsapp_history_checks import assert_contact_additions


class InstallmentDocumentTest(unittest.TestCase):
    def setUp(self):
        self.f = test_whatsapp_settings.WhatsAppSettingsTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.admin = self.f.con, self.f.admin
        self.cid = self.f.customer("11", True)
        self.contract = self.f.contract(self.cid)
        self.other = self.f.customer("22", False)
        shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        old = whatsapp.load(self.con)
        whatsapp.save(self.con, self.admin, replace(
            old, enabled=True, enabled_types=("installment_reminder", *INSTALLMENT_DOCUMENT_LABELS)), expected=old)

    def grant(self, kind):
        return consents.grant(self.con, self.admin, "customer", self.cid, kind, "01100000011",
                              confirmed=True, expected=None)

    def prepare(self, kind, *, by=None, customer=None, phone="01100000011"):
        return documents.prepare(self.con, by or self.admin, kind, self.contract,
                                 self.cid if customer is None else customer, phone)

    def test_distinct_current_consent_and_correct_read_only_projection(self):
        self.grant("installment_reminder")
        for kind in INSTALLMENT_DOCUMENT_LABELS:
            with self.subTest(kind=kind), self.assertRaises(WhatsAppError):
                self.prepare(kind)
        for kind in INSTALLMENT_DOCUMENT_LABELS:
            with self.subTest(kind=kind):
                self.grant(kind)
                before = tuple(self.con.iterdump())
                data = self.prepare(kind)
                expected = (installment_view.collection_view(self.con, self.contract)
                            if kind == "installment_schedule" else
                            installment_view.get_contract(self.con, self.contract))
                self.assertEqual(data.document, expected)
                self.assertEqual(data.customer_id, self.cid)
                self.assertEqual(documents.recipient(self.con, self.admin, kind, self.contract).phones,
                                 ("+201100000011",))
                self.assertIn(data.document.number, data.message)
                self.assertNotIn("29001011201234", data.message)
                self.assertEqual(tuple(self.con.iterdump()), before)
                for args in ({"customer": self.other}, {"phone": "01000000011"}):
                    with self.assertRaises(WhatsAppError):
                        self.prepare(kind, **args)
                for other in INSTALLMENT_DOCUMENT_LABELS:
                    if consents.status(self.con, self.admin, "customer", self.cid, other,
                                       "01100000011") is None:
                        with self.assertRaises(WhatsAppError):
                            self.prepare(other)
                attempt = history.begin(self.con, self.admin, data)
                history.finish(self.con, self.admin, attempt, True)
                contact = history.history(self.con, self.admin, "customer", self.cid)[0]
                self.assertEqual((contact.kind, contact.reference, contact.status),
                                 (kind, data.document.number, "opened"))
                assert_contact_additions(self, self.con, before, (kind, "opened"))

    def test_revocation_permission_and_stale_payment_state(self):
        kind = "installment_schedule"
        grant = self.grant(kind)
        old = self.prepare(kind)
        for permission in ("installments.manage", "whatsapp.communicate"):
            with self.assertRaises(WhatsAppError):
                self.prepare(kind, by=self.f.cashier)
            users.set_permission(self.con, self.admin, self.f.cashier.id, permission, True)
        self.assertEqual(self.prepare(kind, by=self.f.cashier), old)
        users.set_permission(self.con, self.admin, self.f.cashier.id, "installments.manage", False)
        with self.assertRaises(WhatsAppError):
            history.begin(self.con, self.f.cashier, old)
        installments.collect_payment(self.con, self.admin, request_key="wa-statement-change",
                                     contract_id=self.contract, amount=50000, method="cash")
        self.assertNotEqual(self.prepare(kind).document, old.document)
        before = tuple(self.con.iterdump())
        with self.assertRaises(WhatsAppError):
            history.begin(self.con, self.admin, old)
        self.assertEqual(tuple(self.con.iterdump()), before)
        fresh = self.prepare(kind)
        consents.revoke(self.con, self.admin, "customer", self.cid, kind, "01100000011", expected=grant)
        before = tuple(self.con.iterdump())
        with self.assertRaises(WhatsAppError):
            history.begin(self.con, self.admin, fresh)
        self.assertEqual(tuple(self.con.iterdump()), before)


class InstallmentDocumentUpgradeTest(unittest.TestCase):
    def test_upgrade_preserves_all_business_data_and_never_grants_new_purposes(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MORV_DATA_DIR": folder}), \
                closing(open_db(Path(folder) / "upgrade.db", create=True)) as con:
            migrations = load_migrations()
            self.assertEqual((migrations[72].version, migrations[72].name), (73, "whatsapp_installment_documents"))
            migrate(con, migrations[:72])
            admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
            cid = seed_party(con, "customer", "11")
            supplier = seed_party(con, "supplier", "22")
            key = ("customer", cid, "sale", "01100000011")
            grant = consents.grant(con, admin, *key, confirmed=True, expected=None)
            withdrawn = consents.revoke(con, admin, *key, expected=grant)
            active = consents.grant(con, admin, *key, confirmed=True, expected=withdrawn)
            removed = consents.grant(con, admin, "supplier", supplier, "supplier_statement",
                                     "01100000011", confirmed=True, expected=None)
            con.execute("DELETE FROM whatsapp_consents WHERE id=?", (removed.id,))
            grants = con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall()

            def business():
                return tuple(line for line in con.iterdump()
                             if not any(name in line for name in ("whatsapp_consents", "schema_migrations",
                                                                  "sqlite_sequence", "whatsapp_customer_consent",
                                                                  "whatsapp_supplier_consent")))

            before = business()
            self.assertEqual(migrate(con, migrations[:73]), [73])
            self.assertEqual(con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall(), grants)
            self.assertEqual(business(), before)
            self.assertEqual(consents.status(con, admin, *key), active)
            for kind in ("installment_contract", "installment_bundle", "installment_schedule"):
                with read_snapshot(con):
                    self.assertEqual(consents.consented_phones(con, "customer", cid, kind), ())
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute("INSERT INTO whatsapp_consents(supplier_id,phone,purpose,granted_by) VALUES(?,?,?,?)",
                                (supplier, "+201100000011", kind, admin.id))
                new = consents.grant(con, admin, "customer", cid, kind, "01100000011",
                                     confirmed=True, expected=None)
                self.assertGreater(new.id, removed.id)
            con.execute("UPDATE customers SET mobile2='01100000033' WHERE id=?", (cid,))
            for kind in ("installment_contract", "installment_bundle", "installment_schedule"):
                with read_snapshot(con):
                    self.assertEqual(consents.consented_phones(con, "customer", cid, kind), ())
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(migrate(con, migrations[:73]), [])
