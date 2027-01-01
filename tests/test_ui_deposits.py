"""Customer deposit dialogs: post a deposit, list documents and reverse the selected one."""
import os
import shutil
import tempfile
import unittest

from PySide6.QtCore import QItemSelectionModel
from pathlib import Path

from tests.qt_app import get_app, require_qt


@require_qt()
class DepositDialogsUiTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, admin)
        self.app = get_app()
        self.cust = self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) "
            "VALUES ('عميل وهمي','عميل وهمي','01000000011',0) RETURNING id").fetchone()[0]

    def test_deposit_dialog_posts_and_the_documents_list_offers_a_reversal(self):
        from morv.infra import customer_receipts
        from morv.ui.deposit_dialogs import CustomerDocumentsDialog, DepositDialog
        from morv.ui.widgets import dispose
        dlg = DepositDialog(self.session, self.cust, "عميل وهمي")
        self.addCleanup(dispose, dlg, self.app)
        dlg.amount.setText("500")
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        self.assertEqual(customer_receipts.deposit_balance(self.con, self.cust), 50000)
        docs = CustomerDocumentsDialog(self.session, self.cust, "عميل وهمي")
        self.addCleanup(dispose, docs, self.app)
        self.assertEqual(docs.model.rowCount(), 1)
        self.assertFalse(docs.reverse_btn.isEnabled())
        docs.view.selectionModel().select(
                            docs.proxy.index(0, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect |
                            QItemSelectionModel.SelectionFlag.Rows)
        self.assertTrue(docs.reverse_btn.isEnabled())
        self.assertFalse(docs.reverse_btn.isHidden())
        self.assertIs(docs.reverse_btn.parentWidget(), docs.footer)

    def test_focused_cancel_enter_does_not_post_deposit(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog

        from morv.infra import customer_receipts
        from morv.ui.deposit_dialogs import DepositDialog
        from tests.qt_app import own_widget, wait_until

        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            with self.subTest(key=key):
                dlg = own_widget(self, DepositDialog(self.session, self.cust, "عميل وهمي"))
                dlg.amount.setText("250")
                dlg.show()
                QApplication.setActiveWindow(dlg)
                self.assertTrue(wait_until(dlg.isActiveWindow))
                dlg.cancel_btn.setFocus()
                self.assertTrue(dlg.cancel_btn.hasFocus())
                before = tuple(self.con.iterdump())
                QTest.keyClick(dlg.cancel_btn, key)
                self.app.processEvents()
                self.assertEqual(dlg.result(), QDialog.DialogCode.Rejected)
                self.assertFalse(dlg.isVisible())
                self.assertIsNone(dlg.saved)
                self.assertEqual(customer_receipts.deposit_balance(self.con, self.cust), 0)
                self.assertEqual(tuple(self.con.iterdump()), before)

    def test_deposit_preview_is_local_and_rechecks_historical_state(self):
        from unittest.mock import patch
        from morv.infra import customer_deposits
        from morv.ui.deposit_dialogs import CustomerDocumentsDialog
        from morv.ui.session import Session
        from tests.qt_app import own_widget

        session = Session(self.con, self.session.user, trial_demo=True)
        posted = customer_deposits.post_document(
            self.con, self.session.user, request_key="local-deposit", customer_id=self.cust,
            kind="deposit", amount=12345, method="cash")
        dialog = own_widget(self, CustomerDocumentsDialog(session, self.cust, "عميل وهمي"))
        dialog.view.selectionModel().select(dialog.proxy.index(0, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
        self.assertTrue(dialog.document_button.isEnabled())
        before = tuple(self.con.iterdump())
        with patch("morv.ui.printing.PrintPreview") as preview:
            dialog.document_button.click()
            preview.assert_called_once()
            self.assertEqual(preview.call_args.args[2].number, posted.number)
            self.assertEqual(preview.call_args.args[2].title, "إيداع عربون")
            self.assertTrue(preview.call_args.kwargs["allow_export"])
            preview.return_value.exec.assert_called_once()
            preview.return_value.add_document_menu.assert_called_once_with("إرسال", "fa6-share-nodes", [])
            review = preview.call_args.kwargs["review"]
        self.assertEqual(tuple(self.con.iterdump()), before)
        customer_deposits.reverse_document(self.con, self.session.user, request_key="local-deposit-reverse",
                                           document_id=posted.id, reason="اختبار العكس")
        with self.assertRaisesRegex(ValueError, "تغير المستند"):
            review()
        with patch("morv.ui.printing.PrintPreview") as preview:
            dialog.document_button.click()
            self.assertIn(("الحالة", "معكوس"), preview.call_args.args[2].info)
            preview.return_value.add_document_menu.assert_called_once_with("إرسال", "fa6-share-nodes", [])

    def test_financial_dialogs_use_central_fields_and_empty_footer(self):
        from PySide6.QtWidgets import QPushButton

        from morv.ui.deposit_dialogs import CustomerDocumentsDialog, DepositDialog
        from morv.ui.interest_dialogs import InterestRecognitionDialog, ReverseInterestDialog
        from morv.ui.receipt_dialogs import ReceiptDialog
        from morv.ui.widgets import Field, dispose

        for cls in (ReceiptDialog, DepositDialog):
            dlg = cls(self.session, self.cust, "عميل وهمي")
            self.addCleanup(dispose, dlg, self.app)
            self.assertIsInstance(dlg.amount.parentWidget(), Field)
            self.assertIsInstance(dlg.date.parentWidget(), Field)
        for dlg in (CustomerDocumentsDialog(self.session, self.cust, "عميل وهمي"),
                    InterestRecognitionDialog(self.session), ReverseInterestDialog(self.session)):
            self.addCleanup(dispose, dlg, self.app)
            self.assertFalse(dlg.footer.isHidden())
            buttons = dlg.footer.findChildren(QPushButton)
            if isinstance(dlg, (CustomerDocumentsDialog, ReverseInterestDialog)):
                # The shared history footer owns the reversal even when there are no records.
                self.assertEqual(set(buttons), {dlg.close_button, dlg.reverse_btn})
                self.assertTrue(dlg.reverse_btn.isHidden())
                self.assertFalse(dlg.reverse_btn.isEnabled())
                self.assertEqual([btn.text() for btn in buttons if not btn.isHidden()], ["إغلاق"])
            else:
                self.assertEqual([btn.text() for btn in buttons], ["إغلاق"])
        docs = CustomerDocumentsDialog(self.session, self.cust, "عميل وهمي")
        self.addCleanup(dispose, docs, self.app)
        self.assertTrue(docs.search_field.isHidden())
        self.assertTrue(docs.reverse_btn.isHidden())
        docs.reverse_selected()

    def test_interest_review_uses_shared_table_without_changing_review_items(self):
        from unittest.mock import patch

        from morv.infra import interest_review as review
        from morv.ui.interest_dialogs import InterestRecognitionDialog
        from morv.ui.widgets import dispose

        items = [review.Item(1, "IC-1", "2026-09", 1000, review.READY),
                 review.Item(2, "IC-2", "2026-10", 2000, review.BLOCKED, "مراجعة")]
        with patch.object(review, "review", return_value=items):
            dlg = InterestRecognitionDialog(self.session, through="2026-10-31")
        self.addCleanup(dispose, dlg, self.app)
        from PySide6.QtWidgets import QTableView
        table = dlg.findChild(QTableView, "summaryTable")
        self.assertIsNotNone(table)
        self.assertEqual(table.model().rowCount(), 2)
        self.assertIs(dlg.items, items)
        self.assertFalse(dlg.footer.isHidden())

    def test_deposit_uses_two_responsive_rows_and_retains_values(self):
        from unittest.mock import Mock, patch

        from PySide6.QtCore import QRect

        from morv.ui import theme
        from morv.ui.adaptive_layout import AdaptiveFields
        from morv.ui.deposit_dialogs import DepositDialog
        from morv.ui.widgets import dispose

        screen = Mock()
        screen.availableGeometry.return_value = QRect(0, 0, 1093, 614)
        self.addCleanup(theme.apply, self.app)
        with patch.object(DepositDialog, "screen", return_value=screen):
            for dark in (False, True):
                with self.subTest(dark=dark):
                    theme.apply(self.app, dark=dark)
                    dlg = DepositDialog(self.session, self.cust, "عميل وهمي")
                    self.addCleanup(dispose, dlg, self.app)
                    dlg.amount.setText("25.00")
                    dlg.notes.setText("اختبار")
                    dlg.show()
                    for _ in range(8):
                        self.app.processEvents()
                    grid = dlg.findChild(AdaptiveFields)
                    self.assertEqual(grid.columns, 2)
                    self.assertEqual(grid.fields[0].y(), grid.fields[1].y())
                    self.assertEqual(grid.fields[2].y(), grid.fields[3].y())
                    self.assertGreater(grid.fields[0].x(), grid.fields[1].x())
                    self.assertGreater(grid.fields[2].x(), grid.fields[3].x())
                    self.assertLess(grid.fields[0].y(), grid.fields[2].y())
                    self.assertTrue(dlg.footer.isVisible())
                    dlg.kind.setCurrentIndex(dlg.kind.findData("apply"))
                    for _ in range(8):
                        self.app.processEvents()
                    self.assertTrue(dlg.method_field.isHidden())
                    dlg.kind.setCurrentIndex(dlg.kind.findData("deposit"))
                    for _ in range(8):
                        self.app.processEvents()
                    self.assertFalse(dlg.method_field.isHidden())
                    self.assertEqual(dlg.amount.text(), "25.00")
                    self.assertEqual(dlg.notes.text(), "اختبار")
                    dlg.close()

    def test_kind_switch_hides_the_payment_method_for_an_application(self):
        from morv.ui.deposit_dialogs import DepositDialog
        from morv.ui.widgets import dispose
        dlg = DepositDialog(self.session, self.cust, "عميل وهمي")
        self.addCleanup(dispose, dlg, self.app)
        self.assertFalse(dlg.method.isHidden())
        self.assertEqual(dlg.save_btn.text(), "إيداع العربون")
        dlg.kind.setCurrentIndex(dlg.kind.findData("refund"))
        self.assertEqual(dlg.save_btn.text(), "رد العربون")
        self.assertFalse(dlg.method.isHidden())
        dlg.kind.setCurrentIndex(dlg.kind.findData("apply"))
        self.assertEqual(dlg.save_btn.text(), "اعتماد التسوية")
        self.assertTrue(dlg.method.isHidden())
        dlg.amount.setText("10")
        dlg.save()
        self.assertIsNone(dlg.saved)                       # no deposit and no debt: refused, nothing posted
