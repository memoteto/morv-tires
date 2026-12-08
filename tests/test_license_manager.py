"""Test owner-only issuance history, backup isolation and manager controls."""
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from morv.core.licensing import verify_token
from tests.qt_app import get_app, own_widget, require_qt
from tools import license_owner
from tools.license_manager_store import OwnerHistory, latest_by_device, search_history

PASSWORD = "Fake-Owner-Password-123"
DEVICE = "a" * 64


class OwnerManagerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = OwnerHistory(self.root / "owner")
        self.public = self.store.generate_key(PASSWORD)
        self.now = int(time.time())

    def test_issuance_renewal_history_and_persistence(self):
        first = self.store.issue(PASSWORD, "عميل وهمي", "01000000000", DEVICE, 14, now=self.now)
        self.assertEqual(verify_token(first.token, self.public, DEVICE).expires_at, self.now + 14 * 86400)
        second = self.store.issue(PASSWORD, first.customer, first.phone, DEVICE, None, now=self.now + 1)
        self.assertEqual(verify_token(second.token, self.public, DEVICE).kind, "permanent")
        self.assertEqual(first.state(self.now + 14 * 86400), "expired")
        reopened = OwnerHistory(self.store.folder)
        self.assertEqual(reopened.history(), [second, first])
        self.assertEqual(latest_by_device(reopened.history()), [second])
        self.assertEqual(search_history(reopened.history(), "010000"), [second, first])
        self.assertEqual(search_history(reopened.history(), DEVICE), [second, first])
        self.assertEqual(search_history(reopened.history(), "missing"), [])
        with self.assertRaises(ValueError):
            reopened.issue(PASSWORD, first.customer, first.phone, DEVICE, 7, now=self.now + 2)
        self.assertEqual(reopened.history(), [second, first])

    def test_invalid_input_wrong_password_and_changed_key_do_not_record(self):
        for password, device, days in (("wrong", DEVICE, 7), (PASSWORD, "invalid", 7), (PASSWORD, DEVICE, 0)):
            with self.assertRaises(ValueError):
                self.store.issue(password, "Fake", "", device, days, now=self.now)
        self.assertEqual(self.store.history(), [])
        self.store.issue(PASSWORD, "Fake", "", DEVICE, 7, now=self.now)
        original = self.store.key_path.read_bytes()
        with self.assertRaises(ValueError):
            self.store.generate_key(PASSWORD)
        self.assertEqual(self.store.key_path.read_bytes(), original)
        self.store.key_path.unlink()
        license_owner.generate_key(self.store.key_path, PASSWORD)
        with self.assertRaises(ValueError):
            self.store.issue(PASSWORD, "Fake", "", "b" * 64, 7, now=self.now)
        with self.assertRaises(ValueError):
            self.store.public_key(PASSWORD)
        self.assertEqual(len(self.store.history()), 1)

    def test_backup_is_consistent_and_does_not_contain_private_key(self):
        row = self.store.issue(PASSWORD, "Fake", "", DEVICE, 7, now=self.now)
        snapshot = self.store.backup()
        self.assertEqual(snapshot.parent, self.store.folder / "backups")
        with closing(sqlite3.connect(snapshot)) as con:
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(con.execute("SELECT token FROM issuance").fetchall(), [(row.token,)])
        self.assertNotIn(b"ENCRYPTED PRIVATE KEY", snapshot.read_bytes())
        self.assertNotIn(PASSWORD.encode(), snapshot.read_bytes())
        self.assertNotEqual(snapshot, self.store.backup())

    def test_unrelated_database_is_refused_without_write(self):
        folder = self.root / "other"
        folder.mkdir(mode=0o700)
        path = folder / "license_history.sqlite3"
        with closing(sqlite3.connect(path)) as con:
            con.execute("CREATE TABLE unrelated (value TEXT)")
        path.chmod(0o600)
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            OwnerHistory(folder)
        self.assertEqual(path.read_bytes(), before)


@require_qt()
class OwnerManagerUITest(unittest.TestCase):
    def test_issue_dialog_history_search_renewal_and_copy(self):
        from PySide6.QtCore import Qt
        from morv.ui import theme
        from tools.license_manager import IssueDialog, LicenseManager

        app = get_app()
        previous_direction = app.layoutDirection()
        self.addCleanup(app.setLayoutDirection, previous_direction)
        app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        theme.load_bundled_fonts()
        theme.apply(app)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = OwnerHistory(Path(folder.name) / "owner")
        store.generate_key(PASSWORD)
        win = own_widget(self, LicenseManager(store))
        win.show()
        app.processEvents()
        self.assertEqual(win.model.rowCount(), 0)
        self.assertFalse(win.copy_button.isEnabled())
        dlg = own_widget(self, IssueDialog(store, win))
        dlg.customer.setText("عميل وهمي")
        dlg.phone.setText("01000000000")
        dlg.device.setText(DEVICE)
        dlg.password.setText(PASSWORD)
        dlg.days.setValue(7)
        dlg.submit()
        self.assertIsNotNone(dlg.record)
        self.assertEqual(dlg.password.text(), "")
        win.refresh()
        self.assertEqual(win.model.rowCount(), 1)
        from PySide6.QtTest import QTest

        app.processEvents()
        QTest.mouseClick(win.table.viewport(), Qt.MouseButton.LeftButton,
                         pos=win.table.visualRect(win.model.index(0, 0)).center())
        self.assertEqual(win.selected(), dlg.record)
        self.assertTrue(win.copy_button.isEnabled())
        win.refresh()
        self.assertEqual(win.selected(), dlg.record)
        self.assertTrue(win.copy_button.isEnabled())
        app.clipboard().clear()
        win.copy_button.click()
        self.assertEqual(app.clipboard().text(), dlg.record.token)
        win.copy_message()
        self.assertIn(dlg.record.token, app.clipboard().text())
        win.search.setText("missing")
        self.assertEqual(win.model.rowCount(), 0)
        self.assertFalse(win.renew_button.isEnabled())
        win.search.clear()
        self.assertEqual(win.model.rowCount(), 1)
        renewal = own_widget(self, IssueDialog(store, win, dlg.record))
        self.assertTrue(renewal.device.isReadOnly())
        renewal.kind.setCurrentIndex(1)
        renewal.password.setText(PASSWORD)
        renewal.submit()
        win.refresh()
        self.assertEqual(win.model.rowCount(), 1)
        self.assertEqual(win.model.rows[0].kind, "permanent")
        win.scope.setCurrentIndex(1)
        self.assertEqual(win.model.rowCount(), 2)
        win.toggle_theme()
        self.assertTrue(win.dark)
        win.toggle_theme()

    def test_issue_new_selects_saved_license_and_keeps_copy_available(self):
        from unittest.mock import patch

        from PySide6.QtCore import Qt
        from morv.ui import theme
        from tools.license_manager import IssueDialog, LicenseManager

        app = get_app()
        self.addCleanup(app.setLayoutDirection, app.layoutDirection())
        app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        theme.apply(app)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = OwnerHistory(Path(folder.name) / "owner")
        store.generate_key(PASSWORD)
        win = own_widget(self, LicenseManager(store))
        win.show()
        app.processEvents()
        self.assertFalse(win.copy_button.isEnabled())

        def submit_dialog(dialog):
            dialog.customer.setText("عميل وهمي")
            dialog.device.setText(DEVICE)
            dialog.password.setText(PASSWORD)
            dialog.submit()
            return dialog.result()

        with patch.object(IssueDialog, "exec", autospec=True, side_effect=submit_dialog):
            win.new_button.click()
        saved = store.history()[0]
        self.assertEqual(win.selected(), saved)
        self.assertTrue(win.copy_button.isEnabled())
        self.assertTrue(win.renew_button.isEnabled())
        self.assertEqual(app.clipboard().text(), saved.token)
        app.clipboard().clear()
        win.copy_button.click()
        self.assertEqual(app.clipboard().text(), saved.token)
