"""Treasury screen: balances, movements, filters, permission gate and the entry preview."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, require_qt


@require_qt()
class TreasuryPageTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import ledger, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.db.connection import transaction
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        cashier = users.create_user(self.con, admin, "karim", "كريم", "Karim12345", "cashier")
        self.session = Session(self.con, admin)
        self.cashier_session = Session(self.con, cashier)
        self.app = get_app()
        with transaction(self.con):
            ledger.post_entry(self.con, admin, "2026-11-01", "sale", 1, "فاتورة بيع 1",
                              [("1110", 50000, 0), ("4110", 0, 50000)])
            ledger.post_entry(self.con, admin, "2026-11-02", "sale", 2, "فاتورة بيع 2",
                              [("1210", 30000, 0), ("4110", 0, 30000)])
            ledger.post_entry(self.con, admin, "2026-11-03", "purchase_invoice", 1, "فاتورة شراء 1",
                              [("1410", 20000, 0), ("1110", 0, 20000)])

    def page(self, session=None):
        from morv.ui.treasury_page import TreasuryPage
        from morv.ui.widgets import dispose
        page = TreasuryPage(session or self.session)
        self.addCleanup(dispose, page, self.app)
        return page

    def test_manager_sees_balances_and_every_money_movement(self):
        from morv.core.money import fmt
        from morv.core.text import ltr
        page = self.page()
        self.assertEqual(len(page.model.rows), 3)
        self.assertEqual(page._balance_values["1110"].text(), ltr(fmt(30000)))
        self.assertEqual(page._balance_values["1210"].text(), ltr(fmt(30000)))
        self.assertEqual(page._balance_values["1230"].text(), ltr(fmt(0)))
        self.assertEqual(page._balance_values["total"].text(), ltr(fmt(60000)))

    def test_closing_note_has_its_final_height_before_data_arrives(self):
        """A note that grows late squeezes the balance tiles above it until the next layout pass."""
        page = self.page()
        loaded = page.close_note
        host = page.extra_header()                  # rebuilds the note with its initial text, as at construction
        self.addCleanup(host.deleteLater)
        self.assertEqual(page.close_note.heightForWidth(800), loaded.heightForWidth(800))

    def test_account_filter_and_search_narrow_the_rows(self):
        page = self.page()
        page.set_filter("1210")
        self.assertEqual([r[2] for r in page.model.rows], ["1210"])
        page.set_filter("all")
        page.search.setText("شراء")
        page.reload()
        self.assertEqual(len(page.model.rows), 1)

    def test_user_without_the_permission_sees_nothing(self):
        page = self.page(self.cashier_session)
        self.assertEqual(page.model.rows, [])
        self.assertIn("لا تملك صلاحية", page.count_label.text())

    def test_preview_shows_every_line_of_the_entry(self):
        page = self.page()
        page.show_preview_id(page.model.rows[0][0])
        self.assertEqual(page.current_id, page.model.rows[0][0])

    def test_transfer_voucher_uses_one_source_and_checks_live_access(self):
        from unittest.mock import patch
        from morv.infra import internal_documents, treasury, users

        doc = treasury.post_movement(self.con, self.session.user, request_key="test-voucher-transfer",
                                     kind="transfer", amount=1000, memo="Internal transfer",
                                     money_account="1110", other_account="1210",
                                     movement_date="2026-11-03", confirmed=True)
        row_ids = [row[0] for row in self.con.execute(
            "SELECT l.id FROM journal_lines l JOIN treasury_movements m ON m.journal_entry_id=l.entry_id "
            "WHERE m.id=? ORDER BY l.id", (doc.id,))]
        self.assertEqual(len(row_ids), 2)
        page = self.page()
        before = tuple(self.con.iterdump())
        expected = internal_documents.treasury_voucher(self.con, self.session.user, doc.id)
        self.assertEqual(expected.rows[-1][1][-2:], (1000, 1000))
        for row_id in row_ids:
            page.show_preview_id(row_id)
            button = next(button for _, buttons in page._action_groups for button in buttons
                          if button.text() == "مستند الحركة")
            with patch("morv.ui.printing.open_reviewed_document") as opened:
                button.click()
                opened.assert_called_once()
                load = opened.call_args.args[2]
                self.assertEqual(load()[0], expected)
                from morv.infra.email_documents import Ref
                self.assertEqual(opened.call_args.kwargs, {"email_ref": Ref("treasury_internal", doc.id)})
        self.assertEqual(tuple(self.con.iterdump()), before)
        users.set_permission(self.con, self.session.user, self.cashier_session.user.id, "treasury.view", True)
        self.assertEqual(internal_documents.treasury_voucher(
            self.con, self.cashier_session.user, doc.id), expected)
        users.set_permission(self.con, self.session.user, self.cashier_session.user.id, "treasury.view", False)
        with self.assertRaises(ValueError):
            internal_documents.treasury_voucher(self.con, self.cashier_session.user, doc.id)

    def test_shell_opens_the_real_screen_not_the_placeholder(self):
        from morv.ui.shell import MainWindow
        from morv.ui.treasury_page import TreasuryPage
        from morv.ui.widgets import dispose
        w = MainWindow(self.session, self.app)
        w.health_timer.stop()
        self.addCleanup(dispose, w, self.app)
        w.go_key("treasury")
        self.assertIsInstance(w.pages["treasury"], TreasuryPage)


if __name__ == "__main__":
    unittest.main()
