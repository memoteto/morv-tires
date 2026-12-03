"""Verify contact evidence, explicit attestations, current permissions and fail-closed writes."""
import sqlite3
import unittest
from dataclasses import replace
from datetime import date
from unittest.mock import patch

from morv.core.whatsapp import WhatsAppError
from morv.infra import users, whatsapp, whatsapp_history
from morv.infra.whatsapp_reminders import prepare_reminder_preview
from tests import test_whatsapp_settings
from tests.whatsapp_history_checks import assert_contact_additions


class ContactHistoryTest(unittest.TestCase):
    def setUp(self):
        self.f = test_whatsapp_settings.WhatsAppSettingsTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.cid, self.contract, self.row, _ = self.f.reminder_fixture()
        self.con, self.admin = self.f.con, self.f.admin
        config = whatsapp.load(self.con)
        offset = (date.today() - date.fromisoformat(self.row.due_date)).days
        whatsapp.save(self.con, self.admin, replace(config, reminder_offsets=(offset,)), expected=config)
        self.data = prepare_reminder_preview(self.con, self.admin, self.contract, self.cid, self.row.no, "01100000011")

    def history(self):
        return whatsapp_history.history(self.con, self.admin, "customer", self.cid)

    def test_attempt_outcome_and_employee_confirmation_are_separate(self):
        before = tuple(self.con.iterdump())
        attempt = whatsapp_history.begin(self.con, self.admin, self.data)
        self.assertEqual(self.history()[0].status, "unknown")
        with self.assertRaises(WhatsAppError):
            whatsapp_history.confirm(self.con, self.admin, attempt)
        whatsapp_history.finish(self.con, self.admin, attempt, True)
        whatsapp_history.finish(self.con, self.admin, attempt, True)
        self.assertEqual(self.history()[0].status, "opened")
        with self.assertRaises(WhatsAppError):
            whatsapp_history.finish(self.con, self.admin, attempt, False)
        whatsapp_history.confirm(self.con, self.admin, attempt)
        whatsapp_history.confirm(self.con, self.admin, attempt)
        contact, = self.history()
        self.assertEqual((contact.id, contact.status, contact.phone_suffix), (attempt, "confirmed", "0011"))
        self.assertTrue(contact.confirmed_at)
        detail = self.con.execute("SELECT detail FROM audit_log WHERE id=?", (attempt,)).fetchone()[0]
        self.assertNotIn(self.data.phone, detail)
        self.assertNotIn(self.data.message, detail)
        assert_contact_additions(self, self.con, before, ("installment_reminder", "opened", "confirmed"))
        self.assertEqual(whatsapp_history.history(self.con, self.admin, "customer", self.cid,
                                                  reminder=(self.contract, self.row.no)), (contact,))
        self.assertEqual(whatsapp_history.history(self.con, self.admin, "customer", self.cid + 1), ())

    def test_failure_and_permissions_never_become_confirmation(self):
        attempt = whatsapp_history.begin(self.con, self.admin, self.data)
        whatsapp_history.finish(self.con, self.admin, attempt, False)
        self.assertEqual(self.history()[0].status, "failed")
        with self.assertRaises(WhatsAppError):
            whatsapp_history.confirm(self.con, self.admin, attempt)
        clerk = self.f.cashier
        users.set_permission(self.con, self.admin, clerk.id, "installments.manage", True)
        users.set_permission(self.con, self.admin, clerk.id, "whatsapp.communicate", True)
        self.assertEqual(whatsapp_history.history(self.con, clerk, "customer", self.cid)[0].status, "failed")
        with self.assertRaises(WhatsAppError):
            whatsapp_history.confirm(self.con, clerk, attempt)
        users.set_permission(self.con, self.admin, clerk.id, "whatsapp.communicate", False)
        with self.assertRaises(WhatsAppError):
            whatsapp_history.history(self.con, clerk, "customer", self.cid)
        before = tuple(self.con.iterdump())
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, clerk, self.data)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_audit_failure_and_stale_preview_are_atomic(self):
        before = tuple(self.con.iterdump())
        with patch.object(users, "audit", side_effect=sqlite3.OperationalError("test failure")):
            with self.assertRaises(WhatsAppError):
                whatsapp_history.begin(self.con, self.admin, self.data)
        self.assertEqual(tuple(self.con.iterdump()), before)
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.admin, replace(self.data, message="stale"))
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.assertFalse(self.con.in_transaction)
