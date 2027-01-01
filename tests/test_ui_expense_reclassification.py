"""Expense reclassification UI: the action shows for a manager on an expense row, and the dialog posts."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.qt_app import get_app, require_qt


@require_qt()
class ExpenseReclassificationUiTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import ledger, treasury, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.db.connection import transaction
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        cashier = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        users.set_permission(self.con, self.admin, cashier.id, "treasury.manage", True)
        users.set_permission(self.con, self.admin, cashier.id, "expenses.reclassify", True)
        users.set_permission(self.con, self.admin, cashier.id, "treasury.view", True)
        self.session, self.cashier_session = Session(self.con, self.admin), Session(self.con, cashier)
        self.app = get_app()
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-01", "sale", 1, "فاتورة بيع 1",
                              [("1110", 900000, 0), ("4110", 0, 900000)])
        self.movement = treasury.post_movement(
            self.con, self.admin, request_key="k-ui-expense-1", kind="expense", amount=25000, memo="نجارة",
            money_account="1110", other_account="5210", movement_date="2026-11-02").id

    def actions(self, session):
        from morv.ui.treasury_page import TreasuryPage
        from morv.ui.widgets import dispose
        from tools.record_action_checks import record_actions
        page = TreasuryPage(session)
        self.addCleanup(dispose, page, self.app)
        page.show()
        row = next(r for r in page.model.rows if r[1] == "2026-11-02")
        page.show_preview_id(row[0])
        return page, row[0], set(record_actions(page))

    def test_the_action_shows_only_for_an_active_manager(self):
        self.assertIn("إعادة تصنيف المصروف", self.actions(self.session)[2])
        self.assertNotIn("إعادة تصنيف المصروف", self.actions(self.cashier_session)[2])

    def test_dialog_previews_posts_and_the_page_offers_the_reversal(self):
        from morv.infra import expense_reclassification as erc
        from morv.ui.expense_reclassification_dialog import ExpenseReclassifyDialog, ExpenseReclassifyReverseDialog
        from morv.ui.widgets import dispose
        dlg = ExpenseReclassifyDialog(self.session, self.movement)
        self.addCleanup(dispose, dlg, self.app)
        dlg.target.setCurrentIndex(dlg.target.findData("5250"))
        self.assertTrue(dlg.save_btn.isEnabled())
        self.assertIn("5210", dlg.before.findChild(type(dlg.reason)).text())
        self.assertIn("5250", dlg.after.findChild(type(dlg.reason)).text())
        dlg.save()                                                      # no reason: nothing posted
        self.assertEqual(erc.history(self.con, self.movement), [])
        dlg.reason.setText("نجارة وليست إيجارًا")
        dlg.save()                                                      # no confirmation: nothing posted
        self.assertEqual(erc.history(self.con, self.movement), [])
        dlg.confirm.setChecked(True)
        dlg.show()
        self.assertLessEqual(dlg.scroll.widget().minimumSizeHint().width(), dlg.scroll.viewport().width())
        self.assertTrue(dlg._preview.period_differs)                    # the expense is in an earlier month than today
        with mock.patch("morv.ui.expense_reclassification_dialog.ask", return_value=True):
            dlg.save()                                                  # the effect on the period is not confirmed yet
        self.assertEqual(erc.history(self.con, self.movement), [])
        dlg.period_confirm.setChecked(True)
        with mock.patch("morv.ui.expense_reclassification_dialog.ask", return_value=True):
            dlg.save()
        self.assertEqual(len(erc.history(self.con, self.movement)), 1)
        page, _, found = self.actions(self.session)
        self.assertIn("عكس إعادة التصنيف", found)
        self.assertNotIn("إعادة تصنيف المصروف", found)
        undo = ExpenseReclassifyReverseDialog(self.session, self.movement)
        self.addCleanup(dispose, undo, self.app)
        undo.reason.setText("خطأ")
        undo.show()
        self.assertLessEqual(undo.scroll.widget().minimumSizeHint().width(), undo.scroll.viewport().width())
        if undo._preview.period_differs:
            undo.save()
            self.assertEqual(len(erc.history(self.con, self.movement)), 1)   # the period effect is confirmed first
            undo.period_confirm.setChecked(True)
        undo.save()
        self.assertEqual(len(erc.history(self.con, self.movement)), 2)

    def test_the_original_movement_cannot_be_reversed_while_a_reclassification_is_active(self):
        from PySide6.QtWidgets import QPushButton

        from morv.infra import expense_reclassification as erc

        def reverse_buttons(page):
            return [b for b in page.findChildren(QPushButton) if b.text() == "عكس الحركة"]

        self.assertTrue(reverse_buttons(self.actions(self.session)[0]))
        p = erc.preview(self.con, self.movement, "5250")
        posted = erc.post_reclassification(
            self.con, self.admin, request_key="k-ui-erc-hide-1", movement_id=self.movement, to_account="5250",
            reason="نجارة", expected_from=p.from_account, expected_amount=p.amount, confirmed=True,
            posting_date=p.posting_date, period_effect_confirmed=True)
        self.assertFalse(reverse_buttons(self.actions(self.session)[0]))
        q = erc.reversal_preview(self.con, posted.id)
        erc.reverse_reclassification(self.con, self.admin, request_key="k-ui-err-hide-1", reclassification_id=posted.id,
                                     reason="خطأ", posting_date=q.posting_date, period_effect_confirmed=True)
        self.assertTrue(reverse_buttons(self.actions(self.session)[0]))

    def test_changing_the_target_clears_the_confirmation(self):
        from morv.ui.expense_reclassification_dialog import ExpenseReclassifyDialog
        from morv.ui.widgets import dispose
        dlg = ExpenseReclassifyDialog(self.session, self.movement)
        self.addCleanup(dispose, dlg, self.app)
        dlg.confirm.setChecked(True)
        dlg.target.setCurrentIndex(dlg.target.count() - 1)
        self.assertFalse(dlg.confirm.isChecked())
