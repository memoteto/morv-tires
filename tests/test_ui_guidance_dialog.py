"""UX01 guidance dialog: content, keyboard safety, fit without scrolling, and the treasury confirmation."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from morv.core.guidance import Fact, Guidance
from tests.qt_app import assert_no_widget_leaks, get_app, require_qt

STOCK = Guidance("error", "تعذّر اعتماد الفاتورة", "الكمية المتاحة غير كافية", subject="بطارية تجريبية 70 أمبير",
                 facts=(Fact("المتاح", "2"), Fact("المطلوب", "3"), Fact("العجز", "1", True)),
                 action="خفّض الكمية إلى 2 أو استلم مخزونًا إضافيًا.", primary_label="مراجعة الكمية", item_id=1)
CASH = Guidance("warning", "تأكيد حركة الخزينة", "رصيد الصندوق غير كافٍ", summary="تحويل داخلي إلى «بنك»",
                facts_layout="rows",
                facts=(Fact("الرصيد المتاح", "3,500.00 ج.م"), Fact("المبلغ المطلوب", "5,000.00 ج.م"),
                       Fact("العجز", "1,500.00 ج.م", True)),
                action="إذا تابعت سيصبح رصيد الصندوق سالبًا.", primary_label="مراجعة الحركة",
                proceed_label="متابعة رغم العجز", notes=("التاريخ يقع في فترة مُقفلة",))


@require_qt()
class GuidanceDialogTest(unittest.TestCase):
    def setUp(self):
        from PySide6.QtCore import Qt
        self.app = get_app()
        assert_no_widget_leaks(self)
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

    def dialog(self, detail):
        from morv.ui.guidance_dialog import GuidanceDialog
        from morv.ui.widgets import dispose
        dlg = GuidanceDialog(detail)
        self.addCleanup(dispose, dlg, self.app)
        dlg.show()
        self.app.processEvents()
        return dlg

    def texts(self, dlg):
        from PySide6.QtWidgets import QLabel
        return [label.text() for label in dlg.findChildren(QLabel)]

    def test_the_stock_dialog_shows_title_item_three_tiles_and_one_button(self):
        from PySide6.QtWidgets import QFrame, QPushButton
        dlg = self.dialog(STOCK)
        self.assertEqual(dlg.title_label.text(), "تعذّر اعتماد الفاتورة")
        texts = self.texts(dlg)
        for part in ("الكمية المتاحة غير كافية", "بطارية تجريبية 70 أمبير", "المتاح", "المطلوب", "العجز"):
            self.assertIn(part, texts)
        tiles = [f for f in dlg.findChildren(QFrame) if f.objectName() == "guidanceTile"]
        self.assertEqual([bool(t.property("emphasis")) for t in tiles], [False, False, True])
        self.assertEqual(sorted((t.x() for t in tiles), reverse=True), [t.x() for t in tiles],
                         "RTL: the first fact (available) sits at the right")
        buttons = [b.text() for b in dlg.footer.findChildren(QPushButton)]
        self.assertEqual(buttons, ["مراجعة الكمية"])

    def test_the_cash_dialog_lists_rows_notes_and_two_actions_with_the_safe_one_default(self):
        from PySide6.QtWidgets import QPushButton
        dlg = self.dialog(CASH)
        texts = self.texts(dlg)
        for part in ("رصيد الصندوق غير كافٍ", "تحويل داخلي إلى «بنك»", "الرصيد المتاح", "• التاريخ يقع في فترة مُقفلة"):
            self.assertIn(part, texts)
        buttons = {b.text(): b for b in dlg.footer.findChildren(QPushButton)}
        self.assertEqual(set(buttons), {"مراجعة الحركة", "متابعة رغم العجز"})
        self.assertTrue(buttons["مراجعة الحركة"].isDefault())
        self.assertFalse(buttons["متابعة رغم العجز"].autoDefault())
        self.assertTrue(buttons["مراجعة الحركة"].hasFocus())

    def test_enter_escape_and_close_never_proceed_and_the_proceed_button_does(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
            dlg = self.dialog(CASH)
            QTest.keyClick(dlg, key)
            self.assertFalse(dlg.proceeded, key)
            self.assertFalse(dlg.isVisible(), key)
        dlg = self.dialog(CASH)
        dlg.close_btn.click()
        self.assertFalse(dlg.proceeded)
        dlg = self.dialog(CASH)
        dlg.proceed.click()
        self.assertTrue(dlg.proceeded)

    def test_a_short_message_fits_without_a_scrollbar_or_clipped_text(self):
        from PySide6.QtWidgets import QLabel
        for detail in (STOCK, CASH):
            dlg = self.dialog(detail)
            self.app.processEvents()
            self.assertFalse(dlg.scroll.verticalScrollBar().isVisible(), detail.headline)
            for label in dlg.findChildren(QLabel):
                if label.wordWrap() and label.isVisible() and label.width() > 0:
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), label.text())

    def test_a_three_line_plain_confirmation_fits_without_a_scrollbar(self):
        from morv.ui.modal import Confirm
        from morv.ui.widgets import dispose
        text = ("• رصيد الحساب الدافع لا يكفي: «الصندوق» رصيده 3,500.00 والمطلوب 5,000.00 والعجز 1,500.00؛ "
                "ألغِ واختر حسابًا آخر أو عدّل المبلغ، أو تابع ليصبح الرصيد سالبًا\n\nهل تريد المتابعة؟")
        dlg = Confirm("تأكيد الحركة", text, None, danger=True)
        self.addCleanup(dispose, dlg, self.app)
        dlg.show()
        self.app.processEvents()
        self.assertFalse(dlg.scroll.verticalScrollBar().isVisible())

    def test_tab_moves_from_the_safe_button_to_the_proceed_button(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        dlg = self.dialog(CASH)
        QTest.keyClick(dlg, Qt.Key.Key_Tab)
        self.assertTrue(dlg.proceed.hasFocus())
        QTest.keyClick(dlg, Qt.Key.Key_Backtab)
        self.assertTrue(dlg.primary.hasFocus())

    def test_a_long_item_name_and_large_amounts_keep_every_value_visible(self):
        from dataclasses import replace
        long = replace(STOCK, subject="إطار سيارة ملاكي راديال بدون كاميرا 205/60R16 92V موسم صيفي إصدار خاص طويل جدًا")
        dlg = self.dialog(long)
        self.assertFalse(dlg.scroll.verticalScrollBar().isVisible())
        big = replace(CASH, facts=(Fact("الرصيد المتاح", "123,456,789.00 ج.م"), Fact("المبلغ المطلوب", "223,456,789.00 ج.م"),
                                   Fact("العجز", "100,000,000.00 ج.م", True)))
        dlg = self.dialog(big)
        self.assertFalse(dlg.scroll.verticalScrollBar().isVisible())


@require_qt()
class TreasuryConfirmationTest(unittest.TestCase):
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
        self.session = Session(self.con, admin)
        self.app = get_app()
        with transaction(self.con):
            ledger.post_entry(self.con, admin, "2026-11-01", "sale", 1, "فاتورة بيع 1",
                              [("1110", 350_000, 0), ("4110", 0, 350_000)])

    def movement(self):
        from morv.ui.treasury_dialogs import MovementDialog
        from morv.ui.widgets import dispose
        dlg = MovementDialog(self.session)
        self.addCleanup(dispose, dlg, self.app)
        dlg.kind.setCurrentIndex(dlg.kind.findData("transfer"))
        bank = dlg.other.findData("1210")
        self.assertGreaterEqual(bank, 0)
        dlg.other.setCurrentIndex(bank)
        dlg.amount.setText("5000")
        dlg.memo.setText("تحويل اختبار")
        return dlg

    def count(self):
        return self.con.execute("SELECT count(*) FROM treasury_movements").fetchone()[0]

    def test_funding_action_is_left_of_review_and_never_default(self):
        from dataclasses import replace
        detail = replace(CASH, kind="error", proceed_label="تغطية العجز", split_actions=True)
        from morv.ui.guidance_dialog import GuidanceDialog
        from morv.ui.widgets import dispose
        from PySide6.QtCore import Qt
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dlg = GuidanceDialog(detail)
        self.addCleanup(dispose, dlg, self.app)
        dlg.show()
        self.app.processEvents()
        self.assertGreater(dlg.primary.x(), dlg.proceed.x())
        self.assertTrue(dlg.primary.isDefault())
        self.assertFalse(dlg.proceed.autoDefault())

    def test_supplemental_funding_dialog_posts_both_movements_once(self):
        from unittest import mock
        from PySide6.QtWidgets import QDialog
        from morv.infra import ledger, treasury
        partner = treasury.add_partner(self.con, self.session.user, "ممول الاختبار")
        dlg = self.movement()

        def select(dialog):
            self.assertIsNone(dialog.selected)
            self.assertFalse(dialog.confirm_btn.isEnabled())
            dialog.source.setCurrentIndex(1)
            self.assertFalse(dialog.confirm_btn.isEnabled())
            dialog.actual.setChecked(True)
            self.assertTrue(dialog.confirm_btn.isEnabled())
            dialog.confirm_btn.click()
            return QDialog.DialogCode.Accepted

        with mock.patch("morv.ui.guidance_dialog.show_guidance", return_value=True) as shown, \
                mock.patch("morv.ui.funding_dialog.FundingDialog.exec", autospec=True, side_effect=select):
            dlg.save()
        self.assertEqual(shown.call_args.args[1].proceed_label, "تغطية العجز")
        self.assertIsNotNone(dlg.saved.funding_id)
        self.assertEqual(self.count(), 2)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)
        self.assertEqual(treasury.partner_balance(self.con, partner.id), 150_000)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_registered_personal_creditor_is_selectable_and_creates_named_claim(self):
        from unittest import mock
        from PySide6.QtWidgets import QDialog
        from morv.infra import ledger, treasury
        person = treasury.add_personal_creditor(self.con, self.session.user, "مسؤول اختبار")
        dlg = self.movement()

        def select(dialog):
            self.assertEqual(len(dialog.options), 1)
            self.assertEqual(dialog.options[0][1].creditor_id, person)
            dialog.source.setCurrentIndex(1)
            dialog.actual.setChecked(True)
            dialog.confirm_btn.click()
            return QDialog.DialogCode.Accepted

        with mock.patch("morv.ui.guidance_dialog.show_guidance", return_value=True), \
                mock.patch("morv.ui.funding_dialog.FundingDialog.exec", autospec=True, side_effect=select):
            dlg.save()
        self.assertIsNotNone(dlg.saved.personal_funding_id)
        self.assertEqual(treasury.personal_claims(self.con, self.session.user), [(person, "مسؤول اختبار", 150_000)])
        self.assertEqual(self.count(), 1)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_cancel_funding_selector_preserves_draft_and_writes_nothing(self):
        from unittest import mock
        from PySide6.QtWidgets import QDialog
        from morv.infra import treasury
        treasury.add_partner(self.con, self.session.user, "ممول الاختبار")
        dlg = self.movement()
        with mock.patch("morv.ui.guidance_dialog.show_guidance", return_value=True), \
                mock.patch("morv.ui.funding_dialog.FundingDialog.exec", return_value=QDialog.DialogCode.Rejected):
            dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertEqual(self.count(), 0)
        self.assertEqual((dlg.amount.text(), dlg.memo.text()), ("5000", "تحويل اختبار"))

    def test_review_keeps_the_form_and_only_actual_funding_allows_posting(self):
        from unittest import mock
        from morv.infra import ledger, treasury
        dlg = self.movement()
        with mock.patch("morv.ui.guidance_dialog.show_guidance", return_value=False) as shown:
            dlg.save()
        shown.assert_called_once()
        detail = shown.call_args.args[1]
        self.assertEqual((detail.kind, detail.window_title, detail.headline), ("error", "تعذّر تسجيل حركة الخزينة",
                                                                              "رصيد الصندوق غير كافٍ"))
        self.assertEqual([f.value for f in detail.facts], ["3,500.00 ج.م", "5,000.00 ج.م", "1,500.00 ج.م"])
        self.assertIsNone(dlg.saved)
        self.assertEqual(self.count(), 0)
        self.assertEqual((dlg.amount.text(), dlg.memo.text()), ("5000", "تحويل اختبار"))
        self.assertEqual(detail.proceed_label, "")
        with mock.patch("morv.ui.guidance_dialog.show_guidance", return_value=True):
            dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertEqual(self.count(), 0)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 350_000)
        partner = treasury.add_partner(self.con, self.session.user, "ممول الاختبار")
        treasury.post_movement(self.con, self.session.user, request_key="ui-funding-0001",
                               kind="partner_deposit", amount=150_000, memo="تمويل اختبار",
                               money_account="1110", partner_id=partner.id)
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        self.assertEqual(self.count(), 2)
        self.assertEqual(ledger.account_balance(self.con, "1110"), 0)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])


if __name__ == "__main__":
    unittest.main()
