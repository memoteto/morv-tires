"""Prove independent supplier grants and preservation during the consent-only upgrade."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from morv.core.whatsapp import WhatsAppError
from morv.infra import email_documents, purchasing, treasury, users, whatsapp, whatsapp_consents, whatsapp_history
from morv.infra import whatsapp_supplier_documents as documents
from morv.infra.db.connection import open_db, read_snapshot
from morv.infra.db.migrator import load_migrations, migrate
from tests.test_email_delivery import DeliveryFixture
from tests.test_whatsapp_consents import seed_party


class SupplierDocumentTest(DeliveryFixture, unittest.TestCase):
    def test_documents_require_independent_current_consent_and_keep_business_data(self):
        con, by = self.con, self.admin
        supplier = self.suppliers[0]
        inv = purchasing.post_invoice(con, by, request_key="wa-purchase", supplier_id=supplier.id,
            supplier_invoice_no="WA-1", invoice_date=self.today,
            lines=[purchasing.PurchaseLine(self.battery, 2, 20000)])
        partner = treasury.add_partner(con, by, "Supplier test funding")
        treasury.post_movement(con, by, request_key="wa-funding", kind="partner_capital",
            amount=300000, memo="Funding", partner_id=partner.id, money_account="1110", movement_date=self.today)
        payment = treasury.post_movement(con, by, request_key="wa-payment", kind="supplier_payment",
            amount=10000, memo="Payment", supplier_id=supplier.id, money_account="1110", movement_date=self.today)
        old = whatsapp.load(con)
        whatsapp.save(con, by, replace(old, enabled=True,
            enabled_types=("purchase_invoice", "supplier_payment", "supplier_statement")), expected=old)
        whatsapp_consents.grant(con, by, "supplier", supplier.id, "supplier_statement", supplier.mobile,
                                confirmed=True, expected=None)
        for kind, identity in (("purchase_invoice", inv.id), ("supplier_payment", payment.id)):
            with self.subTest(kind=kind):
                with self.assertRaises(WhatsAppError):
                    documents.recipient(con, by, kind, identity)
                grant = whatsapp_consents.grant(con, by, "supplier", supplier.id, kind, supplier.mobile,
                                                confirmed=True, expected=None)
                before = self.snapshot()
                data = documents.prepare(con, by, kind, identity, supplier.id, supplier.mobile)
                self.assertEqual(data.document, email_documents.prepare(con, by, email_documents.Ref(kind, identity)).document)
                self.assertEqual(documents.recipient(con, by, kind, identity).party_id, supplier.id)
                with self.assertRaises(WhatsAppError):
                    documents.prepare(con, by, kind, identity, self.suppliers[1].id, supplier.mobile)
                with self.assertRaises(WhatsAppError):
                    documents.prepare(con, self.cashier, kind, identity, supplier.id, supplier.mobile)
                attempt = whatsapp_history.begin(con, by, data)
                whatsapp_history.finish(con, by, attempt, True)
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(whatsapp_history.history(con, by, "supplier", supplier.id)[0].kind, kind)
                whatsapp_consents.revoke(con, by, "supplier", supplier.id, kind, supplier.mobile, expected=grant)
                with self.assertRaises(WhatsAppError):
                    whatsapp_history.begin(con, by, data)


class ExternalDocumentMigrationTest(unittest.TestCase):
    def test_0074_preserves_existing_grants_and_business_rows_without_granting_new_purposes(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MORV_DATA_DIR": folder}), \
                closing(open_db(Path(folder) / "upgrade.db", create=True)) as con:
            migrations = load_migrations()
            self.assertEqual((migrations[73].version, migrations[73].name), (74, "whatsapp_external_documents"))
            migrate(con, migrations[:73])
            by = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
            cid = seed_party(con, "customer", "11")
            sid = seed_party(con, "supplier", "22")
            old = whatsapp_consents.grant(con, by, "customer", cid, "installment_contract",
                                          "01100000011", confirmed=True, expected=None)
            revoked = whatsapp_consents.revoke(con, by, "customer", cid, "installment_contract",
                                                "01100000011", expected=old)
            active = whatsapp_consents.grant(con, by, "supplier", sid, "supplier_statement",
                                             "01100000011", confirmed=True, expected=None)
            removed = whatsapp_consents.grant(con, by, "supplier", sid, "supplier_rfq",
                                              "01100000011", confirmed=True, expected=None)
            con.execute("DELETE FROM whatsapp_consents WHERE id=?", (removed.id,))
            grants = con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall()

            def business():
                return tuple(line for line in con.iterdump()
                             if not any(name in line for name in ("whatsapp_consents", "schema_migrations",
                                                                  "sqlite_sequence", "whatsapp_customer_consent",
                                                                  "whatsapp_supplier_consent")))

            before = business()
            self.assertEqual(migrate(con, migrations[:74]), [74])
            self.assertEqual(con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall(), grants)
            self.assertEqual(business(), before)
            self.assertEqual(whatsapp_consents.status(con, by, "customer", cid, "installment_contract",
                                                     "01100000011"), revoked)
            self.assertEqual(whatsapp_consents.status(con, by, "supplier", sid, "supplier_statement",
                                                     "01100000011"), active)
            for kind, party, purpose in (("customer", cid, "installment_original_schedule"),
                                         ("supplier", sid, "purchase_invoice"),
                                         ("supplier", sid, "supplier_payment")):
                with read_snapshot(con):
                    self.assertEqual(whatsapp_consents.consented_phones(con, kind, party, purpose), ())
                grant = whatsapp_consents.grant(con, by, kind, party, purpose, "01100000011",
                                                confirmed=True, expected=None)
                self.assertGreater(grant.id, removed.id)
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("INSERT INTO whatsapp_consents(customer_id,phone,purpose,granted_by) VALUES(?,?,?,?)",
                            (cid, "+201100000011", "purchase_invoice", by.id))
            con.execute("UPDATE suppliers SET phone2='01100000033' WHERE id=?", (sid,))
            with read_snapshot(con):
                self.assertEqual(whatsapp_consents.consented_phones(con, "supplier", sid, "purchase_invoice"), ())
                self.assertEqual(whatsapp_consents.consented_phones(con, "supplier", sid, "supplier_payment"), ())
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(migrate(con, migrations[:74]), [])
