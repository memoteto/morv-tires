"""Verify opt-in native credentials, safe fallback, restored data and Arabic attachment names."""
import json
import smtplib
import socket
import ssl
import unittest
from contextlib import closing
from dataclasses import replace
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch

from morv.core.email_policy import EmailError
from morv.infra import backup, email_config, email_credentials, email_delivery, email_documents
from morv.infra import email_transport, users
from morv.infra.db.connection import db_path, open_db, open_reader
from tests.qt_app import get_app, own_widget, require_qt
from tests.test_email_delivery import DeliveryFixture
from tests.test_email_foundation import config


PDF = b"%PDF-1.7\n%%EOF\n"
SECRET = "synthetic-app-password"


class FakeStore:
    def __init__(self):
        self.values = {}

    def set_password(self, service, key, value):
        self.values[service, key] = value

    def get_password(self, service, key):
        return self.values.get((service, key))

    def delete_password(self, service, key):
        del self.values[service, key]


class CredentialFixture(DeliveryFixture):
    def setUp(self):
        super().setUp()
        self.store = FakeStore()
        backend = patch.object(email_credentials, "_backend", return_value=self.store)
        self.backend = backend.start()
        self.addCleanup(backend.stop)

    def remember(self):
        with patch.object(email_config, "check_connection", return_value=True):
            self.assertTrue(email_credentials.test_and_remember(
                self.con, self.admin, email_config.load(self.con), SECRET))

    def preview(self):
        return email_documents.prepare(self.con, self.admin, self.ref)

    def saved_send(self, actor=None, data=None):
        with closing(open_reader(db_path(self.con))) as reader:
            return email_delivery.send_saved_from_worker(
                reader, actor or self.admin, data or self.preview(), "Subject", "Body", PDF, prior=None)


class CredentialTest(CredentialFixture, unittest.TestCase):
    def test_opt_in_secret_only_in_native_store_and_no_business_writes_on_send(self):
        self.assertFalse(email_config.credential_token(self.con))
        self.remember()
        token = email_config.credential_token(self.con)
        self.assertTrue(token)
        self.assertEqual(len(self.store.values), 1)
        record = json.loads(next(iter(self.store.values.values())))
        self.assertEqual((record["password"], record["token"]), (SECRET, token))
        self.assertNotIn(SECRET, "\n".join(self.con.iterdump()))
        before = self.snapshot()
        with patch("smtplib.SMTP") as smtp:
            smtp.return_value.send_message.return_value = {}
            self.assertEqual(self.saved_send().status, "accepted")
            smtp.return_value.login.assert_called_once_with("shop@example.com", SECRET)
            call = smtp.return_value.send_message.call_args
            self.assertEqual(call.kwargs["to_addrs"], ["buyer@example.com"])
            attachment = next(call.args[0].iter_attachments())
            self.assertEqual(attachment.get_filename(),
                             email_delivery.attachment_filename(self.preview()))
            self.assertEqual(attachment.get_payload(decode=True), PDF)
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn(SECRET, "\n".join(self.con.iterdump()))

    def test_failed_auth_and_unavailable_store_do_not_register_password(self):
        with patch.object(email_config, "check_connection", side_effect=EmailError("synthetic auth failure")):
            with self.assertRaises(EmailError):
                email_credentials.test_and_remember(self.con, self.admin, config(), SECRET)
        self.backend.assert_not_called()
        self.assertFalse(email_config.credential_token(self.con))
        with patch.object(email_config, "check_connection", return_value=True), \
                patch.object(self.store, "set_password", side_effect=RuntimeError(SECRET)):
            with self.assertRaisesRegex(email_credentials.CredentialUnavailable, email_credentials.UNAVAILABLE):
                email_credentials.test_and_remember(self.con, self.admin, config(), SECRET)
        self.assertFalse(email_config.credential_token(self.con))
        self.assertNotIn(SECRET, "\n".join(self.con.iterdump()))

    def test_store_missing_falls_back_before_intent_and_never_retries_automatically(self):
        self.remember()
        data = self.preview()
        self.store.values.clear()
        with patch("smtplib.SMTP") as smtp:
            self.assertIsNone(self.saved_send(data=data))
            smtp.assert_not_called()
            self.assertIsNone(email_delivery.previous(self.con, data))
            smtp.return_value.send_message.return_value = {}
            self.assertEqual(email_delivery.send(self.con, self.admin, data, "Subject", "Body",
                                                 PDF, SECRET, prior=None).status, "accepted")
            smtp.return_value.send_message.assert_called_once()

    def test_account_change_invalidates_and_returning_to_old_account_does_not_reactivate(self):
        self.remember()
        old = email_config.load(self.con)
        changed = replace(old, host="other.example.com")
        email_config.save(self.con, self.admin, changed, expected=old)
        self.assertFalse(email_config.credential_token(self.con))
        email_config.save(self.con, self.admin, old, expected=changed)
        with patch("smtplib.SMTP") as smtp:
            self.assertIsNone(self.saved_send())
            smtp.assert_not_called()
        self.assertTrue(email_credentials.forget(self.con, self.admin))
        self.assertEqual(self.store.values, {})

    def test_delete_failure_invalidates_token_and_blocks_saved_send(self):
        self.remember()
        with patch.object(self.store, "delete_password", side_effect=RuntimeError(SECRET)):
            with self.assertRaisesRegex(email_credentials.CredentialUnavailable, email_credentials.DELETE_FAILED):
                email_credentials.forget(self.con, self.admin)
        self.assertFalse(email_config.credential_token(self.con))
        with patch("smtplib.SMTP") as smtp:
            self.assertIsNone(self.saved_send())
            smtp.assert_not_called()

    def test_settings_and_document_permissions_checked_before_native_access(self):
        self.remember()
        self.backend.reset_mock()
        for op in (lambda: email_credentials.test_and_remember(self.con, self.cashier, config(), SECRET),
                   lambda: email_credentials.forget(self.con, self.cashier)):
            with self.assertRaises(EmailError):
                op()
        users.set_permission(self.con, self.admin, self.cashier.id, "email.communicate", True)
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.post", False)
        with self.assertRaises(EmailError):
            self.saved_send(actor=self.cashier)
        self.backend.assert_not_called()

    def test_removing_credential_during_login_blocks_data(self):
        self.remember()
        path = db_path(self.con)

        def revoke(*args):
            with closing(open_db(path)) as writer:
                email_credentials.forget(writer, self.admin)

        with patch("smtplib.SMTP") as smtp:
            smtp.return_value.login.side_effect = revoke
            self.assertEqual(self.saved_send().status, "not_sent")
            smtp.return_value.send_message.assert_not_called()
        self.assertFalse(email_config.credential_token(self.con))

    def test_restore_invalidates_marker_even_without_active_recipient_consent(self):
        self.remember()
        self.con.execute("UPDATE customers SET email_ok=0")
        self.con.execute("UPDATE suppliers SET email_ok=0")
        root = Path(db_path(self.con)).parent
        result = backup.create_backup(self.con, "manual", root / "copies", plain=True)
        self.assertTrue(result.ok)
        original = result.path.read_bytes()
        target = root / "restored.db"
        self.assertIsNone(backup.restore_file(target, result.path))
        self.assertEqual(result.path.read_bytes(), original)
        with closing(open_db(target)) as restored:
            self.assertFalse(email_config.credential_token(restored))
            self.assertEqual(email_config.load(restored), email_config.load(self.con))
            self.assertNotIn(SECRET, "\n".join(restored.iterdump()))
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(restored.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertTrue(email_config.credential_token(self.con))


class TransportPresentationTest(unittest.TestCase):
    def test_arabic_attachment_survives_mime_serialization_and_path_injection_fails(self):
        filename = "عرض سعر SQ-000001-R1.pdf"
        msg = email_transport.prepare_message(config(), "buyer@example.com", "Subject", "Body",
                                              pdf=PDF, filename=filename)
        parsed = BytesParser(policy=policy.default).parsebytes(msg.as_bytes())
        attachment = next(parsed.iter_attachments())
        self.assertEqual(attachment.get_filename(), filename)
        self.assertEqual(attachment.get_payload(decode=True), PDF)
        for name in ("../عرض.pdf", "a\\عرض.pdf", "a\nعرض.pdf", "a\u202e.pdf"):
            with self.subTest(name=name), self.assertRaises(EmailError):
                email_transport.prepare_message(config(), "buyer@example.com", "Subject", "Body",
                                                pdf=PDF, filename=name)

    def test_connection_errors_are_distinct_and_never_include_raw_server_reply(self):
        errors = ((smtplib.SMTPAuthenticationError(535, SECRET.encode()), email_transport._AUTH),
                  (socket.gaierror(1, SECRET), email_transport._DNS),
                  (ssl.SSLCertVerificationError(1, SECRET), email_transport._CERT),
                  (ssl.SSLError(1, SECRET), email_transport._TLS),
                  (TimeoutError(SECRET), email_transport._TIMEOUT))
        for error, expected in errors:
            with self.subTest(expected=expected), patch("smtplib.SMTP", side_effect=error):
                with self.assertRaises(EmailError) as caught:
                    email_transport.check_connection(config(), SECRET)
                self.assertEqual(str(caught.exception), expected)
                self.assertNotIn(SECRET, str(caught.exception))


@require_qt()
class CredentialUiTest(CredentialFixture, unittest.TestCase):
    def test_settings_opt_in_save_and_remove_then_manual_input_returns(self):
        from morv.ui import workers
        from morv.ui.email_settings import EmailSettings
        from morv.ui.session import Session

        self.app = get_app()
        page = own_widget(self, EmailSettings(Session(self.con, self.admin)))
        self.assertFalse(page.remember.isChecked())
        page.password.setText(SECRET)
        page.remember.setChecked(True)
        with patch.object(workers, "SYNC", True), patch.object(email_config, "check_connection", return_value=True):
            page.test_connection()
        self.assertTrue(email_config.credential_token(self.con))
        self.assertEqual(page.password.text(), "")
        with patch.object(workers, "SYNC", True), patch("morv.ui.email_settings.ask", return_value=True):
            page.forget_password()
        self.assertFalse(email_config.credential_token(self.con))
        self.assertEqual(self.store.values, {})

    def test_saved_composer_and_missing_store_manual_fallback_close_and_alignment(self):
        from PySide6.QtCore import Qt
        from morv.ui import printing, workers
        from morv.ui.email_documents import EmailComposeDialog
        from morv.ui.session import Session

        self.app = get_app()
        self.remember()
        dialog = own_widget(self, EmailComposeDialog(Session(self.con, self.admin), self.ref))
        self.assertTrue(dialog.password_field.isHidden())
        self.assertFalse(dialog.saved_hint.isHidden())
        self.assertTrue(dialog.message.document().defaultTextOption().alignment() & Qt.AlignmentFlag.AlignRight)
        self.assertIn("فاتورة بيع", dialog.attachment.text())
        with patch.object(printing.PrintPreview, "exec", return_value=0):
            dialog.review_attachment()
        self.assertTrue(dialog.send_btn.isEnabled())
        self.store.values.clear()
        with patch.object(workers, "SYNC", True), patch("morv.ui.email_documents.ask", return_value=True), \
                patch("smtplib.SMTP") as smtp:
            dialog.send()
            smtp.assert_not_called()
            self.assertIsNone(email_delivery.previous(self.con, dialog.data))
            self.assertFalse(dialog.password_field.isHidden())
            self.assertTrue(dialog.send_btn.isEnabled())
            dialog.password.setText(SECRET)
            smtp.return_value.send_message.return_value = {}
            dialog.send()
            smtp.return_value.send_message.assert_called_once()
        self.assertTrue(dialog.password_field.isHidden())
        self.assertTrue(dialog.send_btn.isHidden())
        self.assertEqual(dialog.cancel_btn.text(), "إغلاق")
        self.assertEqual(email_delivery.previous(self.con, dialog.data).status, "accepted")
