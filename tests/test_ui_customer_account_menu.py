"""One direct account entry; posting and document actions retain independent permissions."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, require_qt

ENTRIES = ["سند قبض", "عربون"]


@require_qt()
class CustomerAccountMenuTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import customers, users
        from morv.infra.customers import Customer
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        customers.create(self.con, self.admin, Customer(None, "أمين محمد", "01000000020"))
        self.app = get_app()

    def _preview(self, session=None):
        from morv.ui.customers_page import CustomersPage
        from morv.ui.widgets import dispose
        page = CustomersPage(session or self.session)
        self.addCleanup(dispose, page, self.app)
        page.show_preview(page.model.rows[0])
        self.app.processEvents()
        return page

    def test_account_opens_workspace_directly_with_statement_and_history(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QAbstractButton
        from morv.ui.party_documents import PartyDocumentsDialog

        page = self._preview()
        buttons = [b for b in page.preview_footer.findChildren(QAbstractButton) if b.text().strip()]
        self.assertEqual(sorted(b.text() for b in buttons), sorted(["تعديل", "إيقاف", "الحساب", "سجل التواصل"]))
        account = next(b for b in buttons if b.text() == "الحساب")
        self.assertIsNone(account.menu())
        self.assertFalse(account.icon().isNull())
        verified = []

        def inspect(dialog):
            self.assertEqual([dialog.tabs.tabText(i) for i in range(dialog.tabs.count())],
                             ["كشف الحساب", "سجل السندات"])
            self.assertIs(dialog.tabs.currentWidget(), dialog.statement_panel)
            self.assertTrue(dialog.statement_panel.embedded)
            self.assertTrue(dialog.history_panel.embedded)
            self.assertFalse(dialog.statement_panel.isWindow())
            self.assertFalse(dialog.history_panel.isWindow())
            self.assertEqual([a.text() for a in dialog.post_button.menu().actions()], ENTRIES)
            self.assertTrue(dialog.preview_button.isEnabled())
            self.assertTrue(dialog.download_button.isEnabled())
            self.assertTrue(dialog.send_button.isHidden())
            dialog.tabs.setCurrentWidget(dialog.history_panel)
            self.assertFalse(dialog.preview_button.isEnabled())
            self.assertFalse(dialog.download_button.isEnabled())
            verified.append(True)
            return 0

        with patch.object(PartyDocumentsDialog, "exec", autospec=True, side_effect=inspect) as opened:
            account.click()
            opened.assert_called_once()
        self.assertEqual(verified, [True])

    def test_statement_read_access_does_not_grant_report_export(self):
        from morv.infra import users
        from morv.ui.session import Session
        from morv.ui.party_documents import PartyDocumentsDialog
        from tests.qt_app import own_widget

        clerk = users.create_user(self.con, self.admin, "reader", "موظف", "Reader12345", "cashier")
        session = Session(self.con, clerk)
        identity = self.con.execute("SELECT id FROM customers").fetchone()[0]
        users.set_permission(self.con, self.admin, clerk.id, "reports.view", True)
        dialog = own_widget(self, PartyDocumentsDialog(session, "customer", identity))
        self.assertTrue(dialog.download_button.isEnabled())
        users.set_permission(self.con, self.admin, clerk.id, "reports.view", False)
        dialog._sync_actions()
        self.assertFalse(dialog.download_button.isEnabled())
        self.assertIsNotNone(dialog.statement_panel.statement)

    def test_contact_history_action_requires_current_communication_permission(self):
        from unittest.mock import patch

        from PySide6.QtWidgets import QAbstractButton

        from morv.infra import users
        from morv.ui.session import Session

        clerk = users.create_user(self.con, self.admin, "clerk", "موظف", "Clerk12345", "cashier")
        session = Session(self.con, clerk)
        page = self._preview(session)
        self.assertNotIn("سجل التواصل", [b.text() for b in page.preview_footer.findChildren(QAbstractButton)])
        users.set_permission(self.con, self.admin, clerk.id, "whatsapp.communicate", True)
        allowed = self._preview(session)
        actions = [b for b in allowed.preview_footer.findChildren(QAbstractButton) if b.text() == "سجل التواصل"]
        self.assertEqual(len(actions), 1)
        self.assertTrue(actions[0].isEnabled())
        with patch("morv.ui.customers_page.open_history") as opened:
            actions[0].click()
            opened.assert_called_once_with(allowed, session, "customer", allowed.model.rows[0][0], "أمين محمد")
        users.set_permission(self.con, self.admin, clerk.id, "whatsapp.communicate", False)
        denied = self._preview(session)
        self.assertNotIn("سجل التواصل", [b.text() for b in denied.preview_footer.findChildren(QAbstractButton)])

    def test_the_two_posting_entries_follow_the_receipts_permission(self):
        from morv.infra import users
        from morv.ui.session import Session
        clerk = users.create_user(self.con, self.admin, "clerk", "موظف", "Clerk12345", "cashier")
        from morv.ui.party_documents import PartyDocumentsDialog
        from tests.qt_app import own_widget
        identity = self.con.execute("SELECT id FROM customers").fetchone()[0]
        dialog = own_widget(self, PartyDocumentsDialog(Session(self.con, clerk), "customer", identity))
        by_text = {a.text(): a for a in dialog.post_button.menu().actions()}
        self.assertFalse(by_text["سند قبض"].isEnabled())
        self.assertFalse(by_text["عربون"].isEnabled())
        self.assertIsNotNone(dialog.statement_panel.statement, "reading the statement needs no posting permission")
