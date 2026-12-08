"""Supplier RFQ WhatsApp text: consent, invitation scope, refusals, old configs and the 0058 upgrade."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from morv.core.rfq import RequestLine
from morv.core.whatsapp import WhatsAppError
from morv.infra import rfq, settings, shop, users, whatsapp, whatsapp_consents as consents
from morv.infra.db.connection import open_db, read_snapshot
from morv.infra.db.migrator import load_migrations, migrate
from morv.infra.whatsapp_documents import prepare_rfq_preview, rfq_recipients

PHONE = "01000000001"


class RfqWhatsAppTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = open_db(Path(tmp.name) / "wa-rfq.db", create=True)
        self.addCleanup(self.con.close)
        migrate(self.con)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.supplier = self.add_supplier("Alpha", PHONE)
        self.rival = self.add_supplier("Rival", "01000000002")
        self.outsider = self.add_supplier("Outsider", "01000000003")
        item = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('tire','TR-1','Tire One','tire one',100,100,100)").lastrowid
        today = date.today()
        self.request = rfq.save_request(
            self.con, self.admin, request_key="wa-rfq-request-1", issued=today.isoformat(),
            expires=(today + timedelta(days=7)).isoformat(),
            lines=(RequestLine("a", item, 4, 2024, "no retreads"),), supplier_ids=(self.supplier, self.rival))
        shop.save_identity(self.con, self.admin, shop.Shop(name="Test Shop", phone="01000000099"))
        base = whatsapp.load(self.con)
        self.config = replace(base, enabled=True, enabled_types=("supplier_rfq",))
        whatsapp.save(self.con, self.admin, self.config, expected=base)
        self.grant(self.supplier)

    def add_supplier(self, name, mobile):
        return self.con.execute("INSERT INTO suppliers(name,name_norm,mobile) VALUES(?,?,?)",
                                (name, name.lower(), mobile)).lastrowid

    def grant(self, supplier, mobile=None, purpose="supplier_rfq"):
        phone = mobile or self.con.execute("SELECT mobile FROM suppliers WHERE id=?", (supplier,)).fetchone()[0]
        previous = consents.status(self.con, self.admin, "supplier", supplier, purpose, phone)
        return consents.grant(self.con, self.admin, "supplier", supplier, purpose, phone, confirmed=True,
                              expected=previous)

    def preview(self, supplier=None, phone=PHONE, by=None, revision=None):
        return prepare_rfq_preview(self.con, by or self.admin, self.request.request_id,
                                   revision or self.request.revision_id, supplier or self.supplier, phone)

    def test_text_lists_sealed_lines_and_names_only_the_selected_supplier(self):
        text = self.preview().message
        for part in ("Alpha", "Tire One", "4", "2024", "no retreads", "Test Shop"):
            self.assertIn(part, text)
        self.assertNotIn("Rival", text)
        self.assertEqual(self.preview().phone, "+201000000001")

    def test_only_invited_suppliers_with_current_grant_are_offered(self):
        self.grant(self.outsider)
        offered = rfq_recipients(self.con, self.admin, self.request.request_id)
        self.assertEqual([(s[0], s[2]) for s in offered.suppliers], [(self.supplier, ("+201000000001",))])
        self.assertEqual(offered.revision_id, self.request.revision_id)
        with self.assertRaises(WhatsAppError):
            self.preview(self.outsider, "01000000003")

    def test_other_purpose_or_missing_grant_never_authorizes(self):
        self.grant(self.rival, purpose="supplier_statement")
        for supplier, phone in ((self.rival, "01000000002"), (self.outsider, "01000000003")):
            with self.subTest(supplier=supplier), self.assertRaises(WhatsAppError):
                self.preview(supplier, phone)
        with self.assertRaises(WhatsAppError):
            self.preview(phone="01000000002")

    def test_revoked_grant_and_phone_change_refuse(self):
        current = consents.status(self.con, self.admin, "supplier", self.supplier, "supplier_rfq", PHONE)
        consents.revoke(self.con, self.admin, "supplier", self.supplier, "supplier_rfq", PHONE, expected=current)
        with self.assertRaises(WhatsAppError):
            self.preview()
        self.grant(self.supplier)
        self.assertIn("Alpha", self.preview().message)
        self.con.execute("UPDATE suppliers SET mobile='01000000077' WHERE id=?", (self.supplier,))
        with self.assertRaises(WhatsAppError):
            self.preview()
        with self.assertRaises(WhatsAppError):
            self.preview(phone="01000000077")

    def test_permission_type_state_and_expiry_gates(self):
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", True)
        users.set_permission(self.con, self.admin, self.cashier.id, "purchases.rfq.view", False)
        with self.assertRaises(WhatsAppError):
            self.preview(by=self.cashier)
        with self.assertRaises(WhatsAppError):
            rfq_recipients(self.con, self.cashier, self.request.request_id)
        disabled = replace(whatsapp.load(self.con), enabled_types=())
        whatsapp.save(self.con, self.admin, disabled, expected=whatsapp.load(self.con))
        with self.assertRaises(WhatsAppError):
            self.preview()
        whatsapp.save(self.con, self.admin, self.config, expected=whatsapp.load(self.con))
        with patch("morv.infra.whatsapp_documents.date") as today:
            today.today.return_value = date.today() + timedelta(days=8)
            with self.assertRaises(WhatsAppError):
                self.preview()
        with self.assertRaises(WhatsAppError):
            self.preview(revision=self.request.revision_id + 99)
        rfq.cancel_request(self.con, self.admin, request_id=self.request.request_id,
                           expected_revision=self.request.revision_id, request_key="wa-rfq-cancel-1",
                           reason="cancelled")
        with self.assertRaises(WhatsAppError):
            rfq_recipients(self.con, self.admin, self.request.request_id)
        with self.assertRaises(WhatsAppError):
            self.preview()

    def test_handoff_records_only_the_selected_supplier_and_rejects_stale_revision(self):
        from morv.infra import whatsapp_history

        preview = self.preview()
        self.assertNotIn("Rival", str(preview.table))
        attempt = whatsapp_history.begin(self.con, self.admin, preview)
        whatsapp_history.finish(self.con, self.admin, attempt, True)
        rows = whatsapp_history.history(self.con, self.admin, "supplier", self.supplier)
        self.assertEqual([(r.kind, r.status, r.phone_suffix) for r in rows],
                         [("supplier_rfq", "opened", "0001")])
        self.assertEqual(whatsapp_history.history(self.con, self.admin, "supplier", self.rival), ())
        whatsapp_history.confirm(self.con, self.admin, attempt)
        self.assertEqual(whatsapp_history.history(self.con, self.admin, "supplier", self.supplier)[0].status,
                         "confirmed")
        rfq.cancel_request(self.con, self.admin, request_id=self.request.request_id,
                           expected_revision=self.request.revision_id, request_key="wa-rfq-cancel-history",
                           reason="cancelled")
        before = tuple(self.con.iterdump())
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.admin, preview)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_braces_in_item_name_are_refused_not_sent(self):
        item = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('tire','TR-2','Tire {x}','tire {x}',100,100,100)").lastrowid
        today = date.today()
        saved = rfq.save_request(
            self.con, self.admin, request_key="wa-rfq-request-2", issued=today.isoformat(),
            expires=(today + timedelta(days=7)).isoformat(), lines=(RequestLine("a", item, 1),),
            supplier_ids=(self.supplier,))
        with self.assertRaises(WhatsAppError):
            prepare_rfq_preview(self.con, self.admin, saved.request_id, saved.revision_id, self.supplier, PHONE)

    def test_supplier_purposes_are_independent_and_reads_do_not_write(self):
        options = consents.recipient_options(self.con, self.admin, "supplier", self.supplier)
        self.assertEqual(options.purposes, ("supplier_statement", "supplier_rfq", "purchase_return", "purchase_request"))
        before = self.con.execute("SELECT count(*) FROM whatsapp_consents").fetchone()[0]
        with read_snapshot(self.con):
            self.assertEqual(consents.consented_phones(self.con, "supplier", self.supplier, "supplier_rfq"),
                             ("+201000000001",))
            self.assertEqual(consents.consented_phones(self.con, "supplier", self.supplier, "purchase_return"), ())
        self.assertEqual(self.con.execute("SELECT count(*) FROM whatsapp_consents").fetchone()[0], before)
        with self.assertRaises(WhatsAppError):
            consents.grant(self.con, self.admin, "customer", 1, "supplier_rfq", PHONE, confirmed=True, expected=None)

    def test_configuration_saved_before_the_new_kind_still_loads(self):
        old = replace(self.config, enabled_types=("sale",))
        stored = json.loads(settings.get(self.con, "whatsapp.config.v1", ""))
        del stored["templates"]["supplier_rfq"]
        stored["enabled_types"] = ["sale"]
        settings.put(self.con, "whatsapp.config.v1", json.dumps(stored, ensure_ascii=False))
        loaded = whatsapp.load(self.con)
        self.assertEqual(loaded, replace(old, templates=loaded.templates))
        self.assertIn("supplier_rfq", loaded.templates)
        with self.assertRaises(WhatsAppError):
            self.preview()

    def test_independent_communication_permission_for_rfq(self):
        self.assertTrue(users.has_permission(self.con, self.cashier, "purchases.rfq.view"))
        self.assertFalse(users.has_permission(self.con, self.cashier, "whatsapp.communicate"))

        def check_denied():
            before = tuple(self.con.iterdump())
            with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
                rfq_recipients(self.con, self.cashier, self.request.request_id)
            with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
                self.preview(by=self.cashier)
            self.assertEqual(tuple(self.con.iterdump()), before)

        check_denied()
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", True)
        offered = rfq_recipients(self.con, self.cashier, self.request.request_id)
        self.assertEqual(offered.suppliers[0][0], self.supplier)
        self.assertEqual(self.preview(by=self.cashier).phone, "+201000000001")
        users.set_permission(self.con, self.admin, self.cashier.id, "purchases.rfq.view", False)
        check_denied()
        users.set_permission(self.con, self.admin, self.cashier.id, "purchases.rfq.view", True)
        users.set_permission(self.con, self.admin, self.cashier.id, "whatsapp.communicate", False)
        self.assertTrue(users.has_permission(self.con, self.cashier, "purchases.rfq.view"))
        check_denied()


class UpgradeTest(unittest.TestCase):
    def test_0058_keeps_grants_and_allows_only_supplier_rfq_for_suppliers(self):
        with tempfile.TemporaryDirectory() as folder, closing(open_db(Path(folder) / "up.db", create=True)) as con:
            migrations = load_migrations()
            migrate(con, migrations[:57])
            admin = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
            supplier = con.execute("INSERT INTO suppliers(name,name_norm,mobile) VALUES('S','s','01000000001')").lastrowid
            grant = consents.grant(con, admin, "supplier", supplier, "supplier_statement", PHONE, confirmed=True,
                                   expected=None)
            before = con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall()
            self.assertEqual(migrate(con, migrations[:58]), [58])
            self.assertEqual(con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall(), before)
            self.assertEqual(consents.status(con, admin, "supplier", supplier, "supplier_statement", PHONE), grant)
            added = consents.grant(con, admin, "supplier", supplier, "supplier_rfq", PHONE, confirmed=True,
                                   expected=None)
            self.assertGreater(added.id, grant.id)
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
            for purpose in ("sale", "marketing"):
                with self.subTest(purpose=purpose), self.assertRaises(sqlite3.IntegrityError):
                    con.execute("INSERT INTO whatsapp_consents(supplier_id,phone,purpose,granted_by) "
                                "VALUES(?,?,?,?)", (supplier, "+201000000001", purpose, admin.id))
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("INSERT INTO whatsapp_consents(customer_id,phone,purpose,granted_by) "
                            "VALUES(1,'+201000000001','supplier_rfq',?)", (admin.id,))


if __name__ == "__main__":
    unittest.main()
