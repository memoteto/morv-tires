"""The customer preview groups its four account actions behind one button instead of stacking them."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, require_qt

ENTRIES = ["سند قبض", "عربون", "سجل السندات", "كشف الحساب"]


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

    def test_the_four_account_actions_sit_in_one_menu(self):
        page = self._preview()
        menu = page.account_btn.menu()
        self.assertIsNotNone(menu, "the account button opens no menu")
        self.assertEqual([a.text() for a in menu.actions()], ENTRIES)

    def test_preview_keeps_account_actions_grouped_without_separate_consent_action(self):
        from PySide6.QtWidgets import QAbstractButton
        page = self._preview()
        shown = [b.text() for b in page.preview_footer.findChildren(QAbstractButton) if b.text().strip()]
        self.assertEqual(sorted(shown), sorted(["تعديل", "إيقاف", "الحساب", "سجل التواصل", "عرض المستند"]),
                         f"found {shown}")
        self.assertEqual([a.text() for a in page.account_btn.menu().actions()], ENTRIES)
        # The document entry is intentional; it must open this customer's document workspace,
        # not add a separate communication or consent action to the preview.
        from unittest.mock import patch
        documents = [b for b in page.preview_footer.findChildren(QAbstractButton)
                     if b.text() == "عرض المستند"]
        self.assertEqual(len(documents), 1)
        self.assertTrue(documents[0].isEnabled())
        self.assertFalse(documents[0].icon().isNull())
        with patch("morv.ui.customers_page.open_party_documents") as opened:
            documents[0].click()
            opened.assert_called_once_with(page, self.session, "customer", page.model.rows[0][0])

    def test_document_entry_requires_read_or_eligible_email_access(self):
        from PySide6.QtWidgets import QAbstractButton
        from morv.infra import users
        from morv.ui.session import Session

        clerk = users.create_user(self.con, self.admin, "reader", "موظف", "Reader12345", "cashier")
        session = Session(self.con, clerk)
        # The fixture has no email recipient/consent; reading reports alone must suffice.
        users.set_permission(self.con, self.admin, clerk.id, "reports.view", True)
        allowed = self._preview(session)
        self.assertEqual(sum(b.text() == "عرض المستند"
                             for b in allowed.preview_footer.findChildren(QAbstractButton)), 1)
        users.set_permission(self.con, self.admin, clerk.id, "reports.view", False)
        denied = self._preview(session)
        self.assertNotIn("عرض المستند", [b.text() for b in denied.preview_footer.findChildren(QAbstractButton)])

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
        page = self._preview(Session(self.con, clerk))
        by_text = {a.text(): a for a in page.account_btn.menu().actions()}
        self.assertFalse(by_text["سند قبض"].isEnabled())
        self.assertFalse(by_text["عربون"].isEnabled())
        self.assertTrue(by_text["كشف الحساب"].isEnabled(), "reading the statement needs no posting permission")
