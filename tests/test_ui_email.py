"""Exercise the real party fields and keep the event loop responsive during a mail connection test."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import get_app, own_widget, require_qt, wait_until


@require_qt()
class EmailUiTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "email-ui.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()

    def test_create_edit_and_consent_reset_in_both_dialogs(self):
        from morv.ui.customers_page import CustomerDialog
        from morv.ui.suppliers_page import SupplierDialog

        for dialog_type, phone in ((CustomerDialog, "01000000011"), (SupplierDialog, "01000000022")):
            with self.subTest(dialog=dialog_type.__name__):
                dialog = own_widget(self, dialog_type(self.session, None))
                dialog.name.setText("Test party")
                dialog.mobile.setText(phone)
                dialog.email_contact.address.setText("old@example.com")
                dialog.email_contact.consent.setChecked(True)
                dialog.save()
                self.assertIsNotNone(dialog.saved)
                self.assertEqual((dialog.saved.email, dialog.saved.email_ok), ("old@example.com", True))
                edit = own_widget(self, dialog_type(self.session, dialog.saved))
                edit.email_contact.address.setText("new@example.com")
                self.assertFalse(edit.email_contact.consent.isChecked())
                edit.save()
                self.assertIsNotNone(edit.saved)
                self.assertEqual((edit.saved.email, edit.saved.email_ok), ("new@example.com", False))

    def test_connection_check_uses_worker_and_never_persists_password(self):
        from PySide6.QtCore import QTimer
        from morv.infra import email_transport
        from morv.ui import workers
        from morv.ui.email_settings import EmailSettings

        page = own_widget(self, EmailSettings(self.session))
        page.host.setText("smtp.example.com")
        page.sender.setText("shop@example.com")
        page.username.setText("shop@example.com")
        page.password.setText("fake-password")
        before = tuple(self.con.iterdump())
        started = threading.Event()
        release = threading.Event()
        ticks = []

        def slow_connection(_config, _password):
            started.set()
            return release.wait(5)

        def heartbeat():
            ticks.append(page.testing)

        timer = QTimer(page)
        timer.timeout.connect(heartbeat)
        timer.start(10)
        with patch.object(workers, "SYNC", False), patch.object(email_transport, "check_connection",
                                                                 side_effect=slow_connection):
            try:
                page.test_connection()
                self.assertTrue(wait_until(lambda: started.is_set() and any(ticks)))
                self.assertTrue(page.testing)
                self.assertFalse(page.test_btn.isEnabled())
                self.assertEqual(page.password.text(), "")
            finally:
                release.set()
                self.assertTrue(wait_until(lambda: not page.testing))
                workers.wait_all()
                timer.stop()
        self.assertTrue(page.test_btn.isEnabled())
        self.assertEqual(tuple(self.con.iterdump()), before)
