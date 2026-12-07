"""Verify shared history ordering, isolation, live permissions and channel-specific outcomes."""
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from morv.core.email_policy import EmailError
from morv.core.whatsapp import WhatsAppError
from morv.infra import communication_history as history
from morv.infra import email_delivery, email_documents, users, whatsapp, whatsapp_consents, whatsapp_history
from morv.infra.whatsapp_documents import prepare_sale_preview
from tests.test_email_delivery import DeliveryFixture


class HistoryFixture(DeliveryFixture):
    def setUp(self):
        super().setUp()
        old = whatsapp.load(self.con)
        whatsapp.save(self.con, self.admin, replace(old, enabled=True, enabled_types=("sale",)), expected=old)
        whatsapp_consents.grant(self.con, self.admin, "customer", self.c.id, "sale",
                                self.c.mobile, confirmed=True, expected=None)
        data = prepare_sale_preview(self.con, self.admin, self.sale.id, self.c.id, self.c.mobile)
        self.wa_id = whatsapp_history.begin(self.con, self.admin, data)
        whatsapp_history.finish(self.con, self.admin, self.wa_id, True)
        self.preview = email_documents.prepare(self.con, self.admin, self.ref)
        self.email_id = self.record_email("accepted")

    def record_email(self, status):
        prior = email_delivery.previous(self.con, self.preview)
        identity = email_delivery.begin(self.con, self.admin, self.preview, b"%PDF-1.7\n%%EOF\n",
                                        "<history@example.com>", prior=prior, confirmed=True)
        if status is not None:
            email_delivery.finish(self.con, self.admin, identity, status)
        return identity

    def rows(self, **kwargs):
        return history.history(self.con, self.admin, "customer", self.c.id, **kwargs)


class CommunicationHistoryTest(HistoryFixture, unittest.TestCase):
    def test_mixed_history_order_channel_filter_and_no_writes(self):
        before = tuple(self.con.iterdump())
        rows = self.rows()
        self.assertEqual([(r.id, r.channel, r.status) for r in rows],
                         [(self.email_id, "email", "accepted"), (self.wa_id, "whatsapp", "opened")])
        self.assertEqual(rows[0].destination, "example.com")
        self.assertEqual(rows[1].destination, self.c.mobile[-4:])
        self.assertEqual(self.rows(limit=1), rows[:1])
        self.assertEqual(self.rows(limit=1, offset=1), rows[1:])
        self.assertEqual(self.rows(channel="email"), rows[:1])
        self.assertEqual(self.rows(channel="whatsapp"), rows[1:])
        self.assertNotIn(self.c.email, repr(rows))
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_statuses_and_confirmation_remain_channel_specific(self):
        with self.assertRaises(WhatsAppError):
            whatsapp_history.confirm(self.con, self.admin, self.email_id)
        whatsapp_history.confirm(self.con, self.admin, self.wa_id)
        for status in ("rejected", "not_sent", "unknown", None):
            identity = self.record_email(status)
            self.assertEqual(self.rows()[0].id, identity)
            self.assertEqual(self.rows()[0].status, status or "pending")
        with patch.object(email_delivery, "_PROCESS", "another-process"):
            self.assertEqual(self.rows()[0].status, "unknown")
        self.assertEqual(self.rows(channel="whatsapp")[0].status, "confirmed")
        self.assertTrue(self.rows(channel="whatsapp")[0].confirmed_at)

    def test_party_isolation_and_malformed_intent(self):
        for party, identity, kind in (("supplier", self.c.id, "supplier_statement"),
                                      ("customer", self.c.id + 100, "sale"),
                                      ("customer", True, "sale"),
                                      ("customer", self.c.id, "unknown_kind")):
            users.audit(self.con, self.admin, "email.send.begin", "email.delivery", "synthetic",
                        json.dumps(dict(party_kind=party, party_id=identity, kind=kind,
                                        reference="other", domain="example.net")))
        users.audit(self.con, self.admin, "email.send.begin", "email.delivery", "broken", "{invalid")
        self.assertEqual([r.id for r in self.rows()], [self.email_id, self.wa_id])
        supplier = history.history(self.con, self.admin, "supplier", self.c.id)
        self.assertEqual(len(supplier), 1)
        self.assertEqual(supplier[0].kind, "supplier_statement")
        self.assertEqual(supplier[0].status, "unknown")

    def test_live_permission_gates_channel_and_document_independently(self):
        by = self.cashier
        for perm, enabled in (("sales.post", True), ("email.communicate", True), ("whatsapp.communicate", False)):
            users.set_permission(self.con, self.admin, by.id, perm, enabled)
        self.assertEqual(history.channels(self.con, by, "customer"), ("email",))
        self.assertEqual([r.id for r in history.history(self.con, by, "customer", self.c.id)], [self.email_id])
        with self.assertRaises(EmailError):
            history.history(self.con, by, "customer", self.c.id, channel="whatsapp")
        users.set_permission(self.con, self.admin, by.id, "whatsapp.communicate", True)
        users.set_permission(self.con, self.admin, by.id, "email.communicate", False)
        self.assertEqual([r.id for r in history.history(self.con, by, "customer", self.c.id)], [self.wa_id])
        users.set_permission(self.con, self.admin, by.id, "sales.post", False)
        if history.can_view(self.con, by, "customer"):
            self.assertEqual(history.history(self.con, by, "customer", self.c.id), ())
        else:
            with self.assertRaises(EmailError):
                history.history(self.con, by, "customer", self.c.id)
        users.set_active(self.con, self.admin, by.id, False)
        self.assertFalse(history.can_view(self.con, by, "customer"))
        with self.assertRaises(EmailError):
            history.history(self.con, by, "customer", self.c.id)
