"""The customer preview groups its four account actions behind one button instead of stacking them."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, require_qt
from tools.record_action_checks import invoke_record_action, record_actions, record_buttons

ENTRIES = ["سند قبض", "عربون", "حساب العميل"]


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

    def test_account_actions_sit_in_one_menu(self):
        page = self._preview()
        menu = record_buttons(page)[1].menu()
        self.assertIsNotNone(menu, "the secondary button opens no menu")
        self.assertEqual([a.text() for a in menu.actions() if a.text() in ENTRIES], ENTRIES)

    def test_preview_keeps_account_actions_grouped_without_separate_consent_action(self):
        page = self._preview()
        shown = record_buttons(page)
        self.assertEqual([b.text() for b in shown], ["تعديل", "المزيد"])
        self.assertEqual(shown[0].objectName(), "primary")
        self.assertEqual(set(record_actions(page)), {"تعديل", "إيقاف", "سجل التواصل", *ENTRIES})

    def test_account_opens_register_and_preserves_ledger_statement(self):
        from unittest.mock import patch
        from morv.ui.party_account_dialog import PartyAccountDialog, PartyStatementDialog

        page = self._preview()
        checked = []
        def inspect(dialog):
            self.assertEqual(dialog.party, "customer")
            self.assertIsNone(dialog.selected())
            self.assertFalse(hasattr(dialog, "preview_button"))
            self.assertFalse(dialog.reverse_btn.isEnabled())
            original_table = dialog.view
            dialog.mode_filter.setCurrentIndex(dialog.mode_filter.findData("1310"))
            self.assertIs(dialog.view, original_table)
            self.assertEqual(dialog._data.period.closing, 0)
            self.assertTrue(dialog.print_button.isEnabled())
            with patch.object(PartyStatementDialog, "exec") as obsolete, patch("morv.ui.printing.ReportPreview") as preview:
                report = dialog.statement_report_actions()
                report._review_document()
                self.assertEqual(report.table.rows[-1][1][-1], 0)
                obsolete.assert_not_called()
                preview.assert_not_called()
            checked.append(True)
            return 0

        with patch.object(PartyAccountDialog, "exec", inspect):
            invoke_record_action(record_actions(page)["حساب العميل"])
        self.assertEqual(checked, [True])

    def test_contact_history_action_requires_current_communication_permission(self):
        from unittest.mock import patch

        from morv.infra import users
        from morv.ui.session import Session

        clerk = users.create_user(self.con, self.admin, "clerk", "موظف", "Clerk12345", "cashier")
        session = Session(self.con, clerk)
        page = self._preview(session)
        self.assertNotIn("سجل التواصل", record_actions(page))
        users.set_permission(self.con, self.admin, clerk.id, "whatsapp.communicate", True)
        allowed = self._preview(session)
        action = record_actions(allowed)["سجل التواصل"]
        self.assertTrue(action.isEnabled())
        with patch("morv.ui.customers_page.open_history") as opened:
            invoke_record_action(action)
            opened.assert_called_once_with(allowed, session, "customer", allowed.model.rows[0][0], "أمين محمد")
        users.set_permission(self.con, self.admin, clerk.id, "whatsapp.communicate", False)
        denied = self._preview(session)
        self.assertNotIn("سجل التواصل", record_actions(denied))

    def test_the_two_posting_entries_follow_the_receipts_permission(self):
        from morv.infra import users
        from morv.ui.session import Session
        clerk = users.create_user(self.con, self.admin, "clerk", "موظف", "Clerk12345", "cashier")
        page = self._preview(Session(self.con, clerk))
        by_text = record_actions(page)
        self.assertFalse(by_text["سند قبض"].isEnabled())
        self.assertFalse(by_text["عربون"].isEnabled())
        self.assertTrue(by_text["حساب العميل"].isEnabled(), "reading the statement needs no posting permission")
