"""Check consent isolation, migration preservation and quotation handoff without posting."""
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.core.whatsapp import WhatsAppError
from morv.infra import backup, sale_quotes, shop, users, whatsapp, whatsapp_consents, whatsapp_history, whatsapp_quote
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import applied, load_migrations, migrate
from morv.infra.sales import SaleLineIn
from morv.infra import sales
from tests import test_sale_quotes
from tests.whatsapp_history_checks import assert_contact_additions


class QuoteWhatsAppTest(unittest.TestCase):
    def setUp(self):
        self.f = test_sale_quotes.SaleQuotesTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.by = self.f.con, self.f.admin
        self.cid = self.con.execute(
            "INSERT INTO customers(name,name_norm,mobile,mobile2) VALUES('عميل','عميل','01000000011','01100000011')"
        ).lastrowid
        self.saved = self.f.save(customer_id=self.cid, customer_name="")
        shop.save_identity(self.con, self.by, shop.Shop(name="مورف", phone="01000000099"))
        old = whatsapp.load(self.con)
        whatsapp.save(self.con, self.by, replace(old, enabled=True, enabled_types=("sale_quote",)), expected=old)

    def grant(self, purpose="sale_quote", phone="01000000011"):
        return whatsapp_consents.grant(self.con, self.by, "customer", self.cid, purpose, phone,
                                        confirmed=True, expected=None)

    def prepare(self, *, phone="01000000011", by=None):
        return whatsapp_quote.prepare(self.con, by or self.by, self.saved.quote_id, self.saved.revision_id, phone)

    def change(self, state, expected=None):
        return sale_quotes.set_state(self.con, self.by, quote_id=self.saved.quote_id,
                                     expected_revision=self.saved.revision_id, request_key="event-quote-" + state,
                                     state=state, reason="اختبار", expected_state=expected)

    def test_old_grant_is_not_quote_consent_and_number_is_checked(self):
        self.grant("sale")
        with self.assertRaises(WhatsAppError):
            self.prepare()
        self.grant()
        self.assertEqual(self.prepare().phone, "+201000000011")
        self.assertEqual(whatsapp_quote.recipient(self.con, self.by, self.saved.quote_id,
                                                  self.saved.revision_id).phones, ("+201000000011",))
        with self.assertRaises(WhatsAppError):
            self.prepare(phone="01100000011")
        self.con.execute("UPDATE customers SET mobile='01000000022' WHERE id=?", (self.cid,))
        with self.assertRaises(WhatsAppError):
            self.prepare()

    def test_handoff_is_audit_only_and_does_not_mark_sent(self):
        self.grant()
        data = self.prepare()
        before = tuple(self.con.iterdump())
        attempt = whatsapp_history.begin(self.con, self.by, data)
        whatsapp_history.finish(self.con, self.by, attempt, True)
        whatsapp_history.confirm(self.con, self.by, attempt)
        contact, = whatsapp_history.history(self.con, self.by, "customer", self.cid)
        self.assertEqual((contact.kind, contact.status), ("sale_quote", "confirmed"))
        self.assertEqual(sale_quotes.get_quote(self.con, self.by, self.saved.quote_id)["state"], "draft")
        assert_contact_additions(self, self.con, before, ("sale_quote", "opened", "confirmed"))

    def test_live_permission_revision_and_consent_are_rechecked(self):
        grant = self.grant()
        data = self.prepare()
        users.set_permission(self.con, self.by, self.f.cashier.id, "whatsapp.communicate", True)
        users.set_permission(self.con, self.by, self.f.cashier.id, "sales.quote.view", False)
        with self.assertRaises(WhatsAppError):
            self.prepare(by=self.f.cashier)
        whatsapp_consents.revoke(self.con, self.by, "customer", self.cid, "sale_quote", "01000000011",
                                 expected=grant)
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.by, data)
        whatsapp_consents.grant(self.con, self.by, "customer", self.cid, "sale_quote", "01000000011",
                                confirmed=True, expected=whatsapp_consents.status(
                                    self.con, self.by, "customer", self.cid, "sale_quote", "01000000011"))
        self.f.save(key="new-quote-version", quote_id=self.saved.quote_id, expected_revision=self.saved.revision_id,
                    reason="New terms", customer_id=self.cid, customer_name="")
        with self.assertRaises(WhatsAppError):
            self.prepare()
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.by, data)

    def test_stale_state_refused_and_cancelled_quote_cannot_share(self):
        self.grant()
        self.change("sent", "draft")
        with self.assertRaisesRegex(sale_quotes.QuoteError, "تغيرت حالة العرض"):
            self.change("accepted", "draft")
        self.change("accepted", "sent")
        self.change("cancelled", "accepted")
        with self.assertRaises(WhatsAppError):
            self.prepare()
        self.assertEqual(sale_quotes.allowed_states("cancelled"), ())


class QuoteConsentMigrationTest(unittest.TestCase):
    def test_0063_preserves_all_grants_sequences_and_business_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp})
            env.start()
            self.addCleanup(env.stop)
            con = open_db(root / "old.db", create=True)
            try:
                migrations = load_migrations()
                self.assertEqual((migrations[62].version, migrations[62].name), (63, "whatsapp_sale_quotes"))
                migrate(con, migrations[:62])
                by = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
                cid = con.execute(
                    "INSERT INTO customers(name,name_norm,mobile) VALUES('عميل','عميل','01000000011')").lastrowid
                sid = con.execute(
                    "INSERT INTO suppliers(name,name_norm,mobile) VALUES('مورد','مورد','01000000022')").lastrowid
                grant = whatsapp_consents.grant(con, by, "customer", cid, "sale", "01000000011",
                                                confirmed=True, expected=None)
                whatsapp_consents.revoke(con, by, "customer", cid, "sale", "01000000011", expected=grant)
                whatsapp_consents.grant(con, by, "customer", cid, "sale", "01000000011", confirmed=True,
                                        expected=whatsapp_consents.status(
                                            con, by, "customer", cid, "sale", "01000000011"))
                last = whatsapp_consents.grant(con, by, "supplier", sid, "supplier_rfq", "01000000022",
                                               confirmed=True, expected=None)
                con.execute("DELETE FROM whatsapp_consents WHERE id=?", (last.id,))
                item = con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                                   "VALUES('service','SV-Q','خدمة','خدمه',10000,10000,10000)").lastrowid
                lines = (sale_quotes.QuoteLine(item, 1, 10000),)
                day = date.today().isoformat()
                sales.post_sale(con, by, request_key="old-quote-sale", customer_id=cid, sale_date=day,
                                lines=[SaleLineIn(item, 1, 10000)],
                                payments=[Payment("cash", 10000, received=10000)])
                saved = sale_quotes.save_quote(con, by, request_key="old-quote-001", issued=day, expires=day,
                                               customer_id=cid, lines=lines,
                                               expected_totals=sale_quotes.preview(con, by, lines))
                def business():
                    return tuple(line for line in con.iterdump() if not any(
                        key in line for key in ("whatsapp_consents", "schema_migrations", "sqlite_sequence",
                                                "whatsapp_customer_consent", "whatsapp_supplier_consent")))
                before = business()
                grants = con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall()
                quote = sale_quotes.get_quote(con, by, saved.quote_id)
                backups = []
                after_backup = []
                old_runs = con.execute("SELECT * FROM backup_runs ORDER BY id").fetchall()

                def without_backup_metadata(dump):
                    return tuple(line for line in dump if not (
                        line.startswith('INSERT INTO "backup_runs" ') or
                        line.startswith('INSERT INTO "settings" VALUES(\'backup.last_ok_at\',') or
                        line.startswith('INSERT INTO "settings" VALUES(\'backup.auto_mark\',')))

                def before_apply():
                    result = backup.create_backup(con, "pre_migration", root / "backups", plain=True)
                    backups.append(result)
                    after_backup.append(business())
                    self.assertEqual(without_backup_metadata(after_backup[0]), without_backup_metadata(before))
                    with closing(sqlite3.connect(result.path)) as snapshot:
                        self.assertEqual(snapshot.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                        self.assertEqual(snapshot.execute(
                            "SELECT * FROM whatsapp_consents ORDER BY id").fetchall(), grants)
                        self.assertEqual(applied(snapshot), {m.version: m.checksum for m in migrations[:62]})
                    with self.assertRaises(sqlite3.ProgrammingError):
                        snapshot.execute("SELECT 1")

                self.assertEqual(migrate(con, migrations[:63], before_apply=before_apply), [63])
                self.assertEqual(len(backups), 1)
                self.assertTrue(backups[0].ok)
                self.assertEqual(con.execute("SELECT * FROM whatsapp_consents ORDER BY id").fetchall(), grants)
                self.assertEqual(business(), after_backup[0])
                new_runs = con.execute("SELECT * FROM backup_runs ORDER BY id").fetchall()
                self.assertEqual(new_runs[:-1], old_runs)
                self.assertEqual(len(new_runs), len(old_runs) + 1)
                self.assertEqual(con.execute(
                    "SELECT action,kind,status,file_name,sha256 FROM backup_runs ORDER BY id DESC LIMIT 1"
                ).fetchone(), ("backup", "pre_migration", "ok", backups[0].path.name, backups[0].sha256))
                self.assertTrue(con.execute(
                    "SELECT value FROM settings WHERE key='backup.last_ok_at'").fetchone()[0])
                self.assertEqual(sale_quotes.get_quote(con, by, saved.quote_id), quote)
                self.assertIsNone(whatsapp_consents.status(con, by, "customer", cid, "sale_quote", "01000000011"))
                new = whatsapp_consents.grant(con, by, "customer", cid, "sale_quote", "01000000011",
                                               confirmed=True, expected=None)
                self.assertGreater(new.id, last.id)
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute("INSERT INTO whatsapp_consents(supplier_id,phone,purpose,granted_by) VALUES(?,?,?,?)",
                                (sid, "+201000000022", "sale_quote", by.id))
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(applied(con), {m.version: m.checksum for m in migrations[:63]})
                self.assertEqual(migrate(con, migrations[:63]), [])
            finally:
                con.close()
