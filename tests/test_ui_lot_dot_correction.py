"""The DOT correction action and dialog, and the sale form and draft refusing to post a stale DOT unseen."""
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QAbstractButton, QDialog

from morv.infra import drafts, inventory, lot_dot, users
from morv.ui import pos_drafts, theme
from tests.draft_fixture import ShopFixture
from tests.qt_app import own_widget, require_qt


@require_qt()
class LotDotCorrectionUiTest(ShopFixture):
    def lot_of(self, dot):
        return self.con.execute("SELECT id FROM stock_lots WHERE item_id=? AND dot=?", (self.ids["tire"], dot)).fetchone()[0]

    def lots_page(self, session=None):
        from morv.ui.stock_pages import LotsPage
        from morv.ui.widgets import dispose
        page = LotsPage(session or self.session)
        self.addCleanup(dispose, page, self.app)
        page.resize(1366, 700)
        page.show()
        self.app.processEvents()
        return page

    def action(self, page, row_id):
        page.show_preview_id(row_id)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        found = [b for b in page.preview_footer.findChildren(QAbstractButton) if "تصحيح DOT" in b.text()]
        for button in page.preview_footer.findChildren(QAbstractButton):
            menu = button.menu() if hasattr(button, "menu") else None
            found += [a for a in menu.actions() if a.text() == "تصحيح DOT"] if menu else []
        return found

    def test_the_action_is_offered_to_a_manager_on_a_tyre_lot_only(self):
        page = self.lots_page()
        self.assertEqual(len(self.action(page, self.lot_of("2324"))), 1)
        battery = self.con.execute("SELECT id FROM stock_lots WHERE item_id=?", (self.ids["battery"],)).fetchone()[0]
        self.assertEqual(self.action(page, battery), [])

    def test_the_lot_preview_lists_its_corrections(self):
        from PySide6.QtWidgets import QLabel
        lot = self.lot_of("2324")
        lot_dot.correct(self.con, self.admin, lot, "2222", "أُدخل مقلوبًا", expected_dot="2324")
        page = self.lots_page()
        page.show_preview_id(lot)
        self.app.processEvents()
        texts = " ".join(label.text() for label in page.preview_body.findChildren(QLabel))
        self.assertIn("تصحيح DOT", texts)
        self.assertIn("2324 → 2222", texts)

    def test_a_cashier_is_not_offered_the_action(self):
        from morv.ui.session import Session
        cashier = Session(self.con, users.get_user(self.con, self.cashier.id))
        self.assertEqual(self.action(self.lots_page(cashier), self.lot_of("2324")), [])

    def test_the_dialog_shows_the_lot_and_saves_after_a_confirmation(self):
        from morv.ui.lot_dot_dialog import LotDotDialog
        lot = self.lot_of("2324")
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, LotDotDialog(self.session, lot, "إطار", "PUR-1/1", "2324"))
                dlg.show()
                self.app.processEvents()
                self.assertTrue(dlg.footer.isVisible())
                dlg.close()
        theme.apply(self.app)
        dlg = own_widget(self, LotDotDialog(self.session, lot, "إطار", "PUR-1/1", "2324"))
        dlg.new_dot.setText("٢٢٢٢")
        with mock.patch("morv.ui.lot_dot_dialog.ask", return_value=False) as ask:
            dlg.reason.setText("أُدخل مقلوبًا")
            dlg.save()
        ask.assert_called_once()
        self.assertEqual(self.con.execute("SELECT dot FROM stock_lots WHERE id=?", (lot,)).fetchone()[0], "2324")
        with mock.patch("morv.ui.lot_dot_dialog.ask", return_value=True):
            dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.con.execute("SELECT dot FROM stock_lots WHERE id=?", (lot,)).fetchone()[0], "2222")

    def test_the_dialog_refuses_a_bad_code_or_a_missing_reason_before_asking(self):
        from morv.ui.lot_dot_dialog import LotDotDialog
        lot = self.lot_of("2324")
        dlg = own_widget(self, LotDotDialog(self.session, lot, "إطار", "PUR-1/1", "2324"))
        with mock.patch("morv.ui.lot_dot_dialog.ask") as ask:
            dlg.new_dot.setText("5426")
            dlg.reason.setText("سبب")
            dlg.save()
            self.assertIn("DOT", dlg.notice.text())
            dlg.new_dot.setText("2222")
            dlg.reason.setText("")
            dlg.save()
            self.assertIn("سبب", dlg.notice.text())
        ask.assert_not_called()
        self.assertEqual(self.con.execute("SELECT dot FROM stock_lots WHERE id=?", (lot,)).fetchone()[0], "2324")

    def test_a_sale_open_with_the_old_code_is_not_posted_until_the_user_has_seen_the_new_one(self):
        form = self.page()
        row = self.add(form, "tire", 1)
        form.pay1_received.setText("5000.00")
        form._settle(self.ids["tire"])
        self.assertIn("2324", row["dot_btn"].text())
        lot_dot.correct(self.con, self.admin, self.lot_of("2324"), "2222", "أُدخل مقلوبًا", expected_dot="2324")
        form.post_btn.click()
        self.app.processEvents()
        self.assertIsNone(form.posted)
        self.assertIn("2222", row["dot_btn"].text())
        self.assertIn("صُحّح", row["widget"].toolTip())
        form.post_btn.click()
        self.assertIsNotNone(form.posted, form.notice.text())

    def test_a_resumed_draft_that_showed_the_old_code_flags_the_row_for_review(self):
        page = self.page()
        self.add(page, "tire", 1)
        page.pay1_received.setText("5000.00")
        page._settle(self.ids["tire"])
        saved = pos_drafts.capture(page)
        self.assertEqual(saved["rows"][0]["dot"], "2324")
        self.assertTrue(page.drafts.suspend())
        lot_dot.correct(self.con, self.admin, self.lot_of("2324"), "2222", "أُدخل مقلوبًا", expected_dot="2324")
        draft = drafts.list_mine(self.con, self.admin, "sale")[0]
        self.assertTrue(page.drafts.resume(draft.id))
        notes = " ".join(self.reviews.call_args.args[1])
        self.assertIn("صُحّح", notes)
        self.assertIn("2222", page._rows[0]["dot_btn"].text())
        self.assertIn("صُحّح", page._rows[0]["widget"].toolTip())
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_a_draft_saved_before_this_field_existed_still_resumes_without_a_dot_note(self):
        page = self.page()
        self.add(page, "tire", 1)
        state = pos_drafts.capture(page)
        del state["rows"][0]["dot"]
        self.assertIsNone(pos_drafts._parse_row(state["rows"][0])["dot"])


if __name__ == "__main__":
    unittest.main()
