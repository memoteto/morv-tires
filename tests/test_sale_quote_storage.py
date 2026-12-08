"""Test append-only quotation storage, permissions, communication and migration safety."""
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from morv.core.email_policy import EmailError
from morv.core.whatsapp import WhatsAppError
from morv.infra import backup, email_delivery, email_documents, sale_quotes, users, whatsapp_history
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import load_migrations, migrate
from tests import test_email_delivery, test_sale_quotes, test_whatsapp_sale_quotes


class QuoteStorageTest(unittest.TestCase):
    def setUp(self):
        self.f = test_sale_quotes.SaleQuotesTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.admin = self.f.con, self.f.admin
        self.q = self.f.save()

    def quote(self):
        return sale_quotes.get_quote(self.con, self.admin, self.q.quote_id)

    def move(self, location, key, by=None, **changes):
        q = self.quote()
        args = dict(quote_id=q["quote_id"], expected_revision=q["revision_id"], expected_state=q["state"],
                    expected_storage_event=q["storage_event_id"], request_key=key,
                    location=location, reason="Synthetic storage test")
        args.update(changes)
        return sale_quotes.move_quote(self.con, by or self.admin, **args)

    def state(self, state):
        q = self.quote()
        return sale_quotes.set_state(self.con, self.admin, quote_id=q["quote_id"],
                                     expected_revision=q["revision_id"], request_key="state-" + state,
                                     state=state, reason="Synthetic state test", expected_state=q["state"])

    def test_trash_restore_replay_and_no_number_reuse(self):
        before = self.f.financial_rows()
        original = self.quote()
        event = self.move("trash", "trash-0001")
        self.assertEqual(self.move("trash", "trash-0001", expected_storage_event=0), event)
        with self.assertRaises(sale_quotes.QuoteError):
            self.move("trash", "trash-0001", expected_storage_event=0, reason="Different")
        self.assertEqual(sale_quotes.list_quotes(self.con, self.admin), [])
        self.assertEqual(sale_quotes.list_quotes(self.con, self.admin, location="trash")[0][0], self.q.quote_id)
        self.assertEqual(self.quote()["state"], "draft")
        with self.assertRaises(sale_quotes.QuoteError):
            self.state("sent")
        with self.assertRaises(sale_quotes.QuoteError):
            self.f.save(key="hidden-edit", quote_id=self.q.quote_id,
                        expected_revision=self.q.revision_id, reason="Refused")
        with self.assertRaises(sale_quotes.QuoteError):
            self.move("active", "stale-0001", expected_storage_event=0)
        restored = self.move("active", "restore-0001")
        self.assertGreater(restored, event)
        self.assertEqual({k: v for k, v in self.quote().items() if k != "storage_event_id"},
                         {k: v for k, v in original.items() if k != "storage_event_id"})
        self.assertEqual(len(sale_quotes.storage_history(self.con, self.admin, self.q.quote_id)), 2)
        newer = self.f.save(key="another-quote")
        self.assertGreater(newer.quote_id, self.q.quote_id)
        self.assertEqual(self.f.financial_rows(), before)

    def test_permissions_and_archive_state(self):
        for location in ("trash", "archive", "active"):
            with self.assertRaises(sale_quotes.QuoteError):
                self.move(location, "denied-" + location, by=self.f.cashier)
        with self.assertRaises(sale_quotes.QuoteError):
            self.move("archive", "archive-0001")
        self.state("accepted")
        with self.assertRaises(sale_quotes.QuoteError):
            self.move("archive", "archive-0001")
        self.state("cancelled")
        self.move("archive", "archive-0001")
        self.assertEqual(sale_quotes.list_quotes(self.con, self.admin, location="archive")[0][8], "cancelled")
        self.assertEqual(sale_quotes.list_quotes(self.con, self.admin, state="cancelled"), [])
        self.move("active", "restore-0001")
        self.assertEqual(self.quote()["state"], "cancelled")
        self.assertEqual(sale_quotes.allowed_states(self.quote()["state"]), ())

    def test_independent_permissions_and_atomic_audit_failure(self):
        users.set_permission(self.con, self.admin, self.f.cashier.id, "sales.quote.delete", True)
        before = tuple(self.con.iterdump())
        with patch("morv.infra.sale_quotes.audit", side_effect=RuntimeError("audit failure")):
            with self.assertRaisesRegex(RuntimeError, "audit failure"):
                self.move("trash", "trash-0001", by=self.f.cashier)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.move("trash", "trash-0001", by=self.f.cashier)
        with self.assertRaises(sale_quotes.QuoteError):
            self.move("active", "restore-0001", by=self.f.cashier)
        users.set_permission(self.con, self.admin, self.f.cashier.id, "sales.quote.restore", True)
        self.move("active", "restore-0001", by=self.f.cashier)
        users.set_permission(self.con, self.admin, self.f.cashier.id, "sales.quote.delete", False)
        with self.assertRaises(sale_quotes.QuoteError):
            self.move("trash", "trash-0002", by=self.f.cashier)

    def test_previous_acceptance_blocks_trash_of_new_draft(self):
        self.state("accepted")
        first = self.q
        self.q = self.f.save(key="new-revision", quote_id=first.quote_id,
                             expected_revision=first.revision_id, reason="New terms")
        self.assertEqual(self.quote()["state"], "draft")
        self.assertEqual(sale_quotes.storage_actions(self.con, self.admin, self.q.quote_id), ())
        with self.assertRaises(sale_quotes.QuoteError):
            self.move("trash", "trash-0001")
        self.assertEqual(sale_quotes.history(self.con, self.admin, self.q.quote_id)[1][-1], "accepted")

    def test_expired_and_rejected_can_archive(self):
        self.state("rejected")
        self.move("archive", "archive-0001")
        self.move("active", "restore-0001")
        self.assertEqual(self.quote()["state"], "rejected")
        yesterday = date.today() - timedelta(days=1)
        with patch("morv.infra.sale_quotes.date") as clock:
            clock.today.return_value = yesterday
            clock.fromisoformat.side_effect = date.fromisoformat
            self.q = self.f.save(key="expires-yesterday", issued=yesterday.isoformat(),
                                 expires=yesterday.isoformat())
        self.assertEqual(self.quote()["state"], "expired")
        self.assertEqual(sale_quotes.storage_actions(self.con, self.admin, self.q.quote_id), ("archive",))
        with self.assertRaises(sale_quotes.QuoteError):
            self.move("trash", "trash-0002")
        self.move("archive", "archive-0002")
        self.move("active", "restore-0002")
        self.assertEqual(self.quote()["state"], "expired")

    def test_database_guards_and_integrity(self):
        event = self.move("trash", "trash-0001")
        before = tuple(self.con.iterdump())
        for sql, params in (
            ("DELETE FROM sale_quote_storage_events WHERE id=?", (event,)),
            ("UPDATE sale_quote_storage_events SET reason='changed' WHERE id=?", (event,)),
            ("DELETE FROM sale_quotes WHERE id=?", (self.q.quote_id,)),
            ("DELETE FROM sale_quote_revisions WHERE id=?", (self.q.revision_id,)),
            ("INSERT INTO sale_quote_events(revision_id,request_key,state,reason,user_id) VALUES(?,?,?,?,?)",
             (self.q.revision_id, "raw-state", "sent", "Raw attempt", self.admin.id)),
            ("INSERT INTO sale_quote_revisions(quote_id,revision_no,request_key,payload_hash,issued,expires,"
             "customer_id,customer_snapshot,lines_snapshot,totals_snapshot,total,notes,reason,user_id) "
             "SELECT quote_id,revision_no+1,'raw-revision',payload_hash,issued,expires,customer_id,"
             "customer_snapshot,lines_snapshot,totals_snapshot,total,notes,reason,user_id "
             "FROM sale_quote_revisions WHERE id=?", (self.q.revision_id,)),
        ):
            with self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(sql, params)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchone(), ("ok",))


class QuoteStorageCommunicationTest(unittest.TestCase):
    @staticmethod
    def move(con, by, q, location, key):
        row = sale_quotes.get_quote(con, by, q.quote_id)
        return sale_quotes.move_quote(con, by, quote_id=q.quote_id, expected_revision=q.revision_id,
                                      expected_state=row["state"], expected_storage_event=row["storage_event_id"],
                                      request_key=key, location=location, reason="Synthetic audit")

    def test_whatsapp_intent_and_hidden_refusal(self):
        f = test_whatsapp_sale_quotes.QuoteWhatsAppTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.grant()
        data = f.prepare()
        self.move(f.con, f.by, f.saved, "trash", "trash-quote")
        with self.assertRaises(WhatsAppError):
            f.prepare()
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(f.con, f.by, data)
        self.move(f.con, f.by, f.saved, "active", "restore-quote")
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(f.con, f.by, data)
        attempt = whatsapp_history.begin(f.con, f.by, f.prepare())
        whatsapp_history.finish(f.con, f.by, attempt, True)
        whatsapp_history.confirm(f.con, f.by, attempt)
        self.assertEqual(sale_quotes.get_quote(f.con, f.by, f.saved.quote_id)["state"], "draft")
        with self.assertRaises(sale_quotes.QuoteError):
            self.move(f.con, f.by, f.saved, "trash", "trash-again")

    def test_email_intent_blocks_trash_and_real_posting_is_unchanged(self):
        f = test_email_delivery.EmailDeliveryTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        lines = (sale_quotes.QuoteLine(f.item, 1, 10000),)
        q = sale_quotes.save_quote(f.con, f.admin, request_key="storage-email-quote",
                                   issued=f.today, expires=(date.today() + timedelta(days=7)).isoformat(),
                                   lines=lines, customer_id=f.c.id,
                                   expected_totals=sale_quotes.preview(f.con, f.admin, lines))
        f.ref = email_documents.Ref("sale_quote", q.quote_id, q.revision_id)
        data = f.prepare()
        before = f.snapshot()
        self.move(f.con, f.admin, q, "trash", "trash-email")
        with self.assertRaises(EmailError):
            f.prepare()
        self.move(f.con, f.admin, q, "active", "restore-email")
        with self.assertRaises(EmailError):
            email_delivery.begin(f.con, f.admin, data, f.pdf, "<stale@example.com>", prior=None, confirmed=False)
        fresh = f.prepare()
        email_delivery.begin(f.con, f.admin, fresh, f.pdf, "<test@example.com>", prior=None, confirmed=False)
        with self.assertRaises(sale_quotes.QuoteError):
            self.move(f.con, f.admin, q, "trash", "trash-email-again")
        after = f.snapshot()
        before.pop("sale_quote_storage_events")
        after.pop("sale_quote_storage_events")
        self.assertEqual(after, before)
        self.assertEqual(f.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(f.con.execute("PRAGMA integrity_check").fetchone(), ("ok",))


class QuoteStorageMigrationTest(unittest.TestCase):
    def test_upgrade_preserves_quote_and_backup_and_old_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            con = open_db(root / "old.db", create=True)
            try:
                migrations = load_migrations()
                prior = [m for m in migrations if m.version <= 66]
                current = [m for m in migrations if m.version <= 67]
                self.assertEqual(current[-1].name, "sale_quote_storage")
                migrate(con, prior)
                by = users.create_user(con, None, "admin", "Admin", "Admin12345", "manager")
                cashier = users.create_user(con, by, "cashier", "Cashier", "Cash12345", "cashier")
                for permission in ("sales.quote.delete", "sales.quote.archive", "sales.quote.restore"):
                    con.execute("DELETE FROM user_permissions WHERE perm=?", (permission,))
                item = con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,"
                                   "price_super) VALUES('service','SQ-S','Service','service',10000,10000,10000)"
                                   ).lastrowid
                lines = (sale_quotes.QuoteLine(item, 1, 10000),)
                day = date.today().isoformat()
                q = sale_quotes.save_quote(con, by, request_key="migration-quote", issued=day, expires=day,
                                           lines=lines, customer_name="Synthetic customer",
                                           expected_totals=sale_quotes.preview(con, by, lines))
                original = sale_quotes.get_quote(con, by, q.quote_id)
                before = {t: con.execute(f"SELECT * FROM {t}").fetchall() for t in
                          ("sale_quotes", "sale_quote_revisions", "sale_quote_events",
                           "sales", "journal_entries", "journal_lines", "stock_lots", "stock_issues")}
                copies = []
                def preserve():
                    copies.append(backup.create_backup(con, "pre_migration", root / "backups", plain=True))
                self.assertEqual(migrate(con, current, before_apply=preserve), [67])
                self.assertTrue(copies[0].ok)
                self.assertTrue(backup.verify_db_file(copies[0].path)[0])
                self.assertEqual(sale_quotes.get_quote(con, by, q.quote_id), original)
                self.assertEqual(sale_quotes.storage_history(con, by, q.quote_id), [])
                for table, rows in before.items():
                    self.assertEqual(con.execute(f"SELECT * FROM {table}").fetchall(), rows)
                for permission in ("sales.quote.delete", "sales.quote.archive", "sales.quote.restore"):
                    self.assertTrue(users.has_permission(con, by, permission))
                    self.assertFalse(users.has_permission(con, cashier, permission))
                self.assertEqual(migrate(con, current), [])
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(con.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            finally:
                con.close()
