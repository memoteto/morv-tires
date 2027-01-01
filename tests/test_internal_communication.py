"""Internal report and voucher communication: no implicit party grants, live approval and exact scope."""
import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from morv.core.email_policy import EmailError
from morv.core.whatsapp import WhatsAppError
from morv.infra import (backup, email_delivery, email_documents, internal_documents, internal_recipients,
                        reports, treasury, users, whatsapp, whatsapp_history, whatsapp_shared_documents)
from tests.test_email_delivery import DeliveryFixture


class InternalCommunicationTest(DeliveryFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        old = whatsapp.load(self.con)
        whatsapp.save(self.con, self.admin, replace(old, enabled=True, enabled_types=("internal_document",)),
                      expected=old)
        self.scope = internal_documents.ReportScope("income", self.today, self.today)
        self.internal_ref = email_documents.Ref("internal_report", 1, report_scope=self.scope)

    def approve(self):
        return internal_recipients.save(self.con, self.admin, "Approved accountant", "internal@example.com",
                                        "01000000088", expected=internal_recipients.load(self.con), confirmed=True)

    def wa(self, kind, identity, scope=None):
        return whatsapp_shared_documents.prepare(self.con, self.admin, kind, identity, 1, "+201000000088",
                                                  report_scope=scope)

    def test_all_reports_use_one_authorized_full_scope_and_both_channels(self):
        treasury.add_partner(self.con, self.admin, "Test partner")
        self.approve()
        before = self.snapshot()
        for key in reports.KEYS:
            with self.subTest(report=key):
                account = reports.param_choices(self.con, key)[0][0] if key in reports.NEEDS_PARAM else ""
                scope = internal_documents.ReportScope(key, self.today, self.today, account)
                ref = email_documents.Ref("internal_report", 1, report_scope=scope)
                email = email_documents.prepare(self.con, self.admin, ref)
                wa = self.wa("internal_report", 1, scope)
                expected = reports.build_for(self.con, self.admin, key, self.today, self.today, account,
                                             full=key == "journal")
                self.assertEqual(email.document, expected)
                self.assertEqual(wa.document, expected)
                self.assertEqual(email.party_kind, "internal")
                self.assertEqual(email.recipient, "internal@example.com")
                self.assertEqual(wa.phone, "+201000000088")
        self.assertEqual(self.snapshot(), before)
        with patch.object(reports, "JOURNAL_LIMIT", 0):
            scope = replace(self.scope, key="journal")
            email = email_documents.prepare(self.con, self.admin, email_documents.Ref(
                "internal_report", 1, report_scope=scope))
            self.assertNotIn("عُرضت أول", email.document.subtitle)
            self.assertTrue(any(kind == "line" for kind, _ in email.document.rows))

    def test_explicit_approval_and_live_manager_permission_and_revocation(self):
        with self.assertRaises(EmailError):
            email_documents.prepare(self.con, self.admin, self.internal_ref)
        with self.assertRaises(WhatsAppError):
            self.wa("internal_report", 1, self.scope)
        with self.assertRaises(ValueError):
            internal_recipients.save(self.con, self.admin, "Approved accountant", "internal@example.com",
                                     "01000000088", expected=internal_recipients.load(self.con), confirmed=False)
        approved = self.approve()
        email = email_documents.prepare(self.con, self.admin, self.internal_ref)
        wa = self.wa("internal_report", 1, self.scope)
        for permission in ("settings.edit", "reports.view", "email.communicate", "whatsapp.communicate"):
            users.set_permission(self.con, self.admin, self.cashier.id, permission, True)
        with self.assertRaises(EmailError):
            email_documents.prepare(self.con, self.cashier, self.internal_ref)
        with self.assertRaises(WhatsAppError):
            whatsapp_shared_documents.prepare(self.con, self.cashier, "internal_report", 1, 1, wa.phone,
                                               report_scope=self.scope)
        with self.assertRaises(WhatsAppError):
            whatsapp_shared_documents.prepare(self.con, self.admin, "internal_report", 1, 1, "+201000000011",
                                               report_scope=self.scope)
        before = self.snapshot()
        attempt = whatsapp_history.begin(self.con, self.admin, wa)
        whatsapp_history.finish(self.con, self.admin, attempt, True)
        whatsapp_history.confirm(self.con, self.admin, attempt)
        self.assertEqual(whatsapp_history.history(self.con, self.admin, "internal", 1)[0].kind, "internal_report")
        with self.assertRaises(WhatsAppError):
            whatsapp_history.history(self.con, self.cashier, "internal", 1)
        self.assertEqual(self.snapshot(), before)
        # Even identical destination reapproval invalidates an open review.
        renewed = self.approve()
        self.assertNotEqual(approved.version, renewed.version)
        with self.assertRaises(EmailError):
            email_delivery._review(self.con, self.admin, email)
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.admin, wa)
        internal_recipients.save(self.con, self.admin, "", "", "", expected=renewed, confirmed=True)
        with self.assertRaises(EmailError):
            email_documents.prepare(self.con, self.admin, self.internal_ref)

    def test_internal_treasury_voucher_and_restore_remove_authorization(self):
        self.approve()
        doc = treasury.post_movement(self.con, self.admin, request_key="internal-transfer-test", kind="transfer",
                                     amount=1000, memo="Internal transfer", money_account="1110",
                                     other_account="1210", confirmed=True)
        expected = internal_documents.treasury_voucher(self.con, self.admin, doc.id)
        ref = email_documents.Ref("treasury_internal", doc.id)
        self.assertEqual(email_documents.prepare(self.con, self.admin, ref).document, expected)
        self.assertEqual(self.wa("treasury_internal", doc.id).document, expected)
        staged = Path(self.con.execute("PRAGMA database_list").fetchone()[2]).parent / "staged.db"
        with closing(sqlite3.connect(staged)) as copy:
            self.con.backup(copy)
        backup._protect_restored_email(staged)
        with closing(sqlite3.connect(staged)) as copy:
            self.assertFalse(internal_recipients.load(copy).version)
            self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertTrue(internal_recipients.load(self.con).version)
