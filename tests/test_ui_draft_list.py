"""Drafts list dialog and header actions: ownership, confirmed delete, stale copies and fit on screen."""
import unittest
from unittest import mock
from unittest.mock import Mock

from morv.infra import drafts, users
from morv.ui import draft_ui, placement
from tests.draft_fixture import PurchaseFixture, ledger_rows
from tests.qt_app import own_widget, require_qt

SIZES = ((1024, 640), (1366, 768), (1920, 1080))


@require_qt()
class DraftListTest(PurchaseFixture):
    def three_drafts(self, page):
        for note, kind in (("أ", "service"), ("ب", "tire"), ("ج", "service")):
            self.add(page, kind, 1)
            page.note.setText(note)
            page.drafts.suspend()

    def dialog(self, flow, size=None):
        dlg = own_widget(self, draft_ui.DraftListDialog(flow, flow.page))
        if size:
            from PySide6.QtCore import QRect
            from tools.ui_audit import _settle
            screen = Mock()
            screen.availableGeometry.return_value = QRect(0, 0, *size)
            dlg.show()
            dlg._apply_screen_limits(screen)
            _settle(self.app)
        return dlg

    @staticmethod
    def select(dlg, row):
        from PySide6.QtCore import QItemSelectionModel
        dlg.view.selectionModel().select(dlg.proxy.index(row, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect
                                         | QItemSelectionModel.SelectionFlag.Rows)

    def test_lists_only_my_drafts_newest_first_with_title_and_time(self):
        page = self.page()
        self.three_drafts(page)
        other = users.create_user(self.con, self.admin, "cash2", "كاشير2", "Cash12345", "cashier")
        drafts.save(self.con, other, kind="sale", payload={"schema": 1}, request_key="other-owner-key")
        dlg = self.dialog(page.drafts)
        rows = dlg.model.rows
        self.assertEqual([r.key for r in rows], sorted((r.key for r in rows), reverse=True))
        self.assertEqual(len(rows), 3)
        self.assertIn("عميل نقدي", rows[0].cells[0])
        self.assertIn("سطر", rows[0].cells[0])
        self.assertRegex(rows[0].cells[1], r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")
        self.assertEqual(page.drafts.count, 3)
        self.assertIn("3", page.drafts.list_button.text())

    def test_delete_needs_a_clear_confirmation_and_removes_only_that_draft(self):
        page = self.page()
        self.three_drafts(page)
        dlg = self.dialog(page.drafts)
        self.select(dlg, 0)
        target = dlg.selected_record().key
        before = ledger_rows(self.con)
        with mock.patch("morv.ui.draft_ui.ask", return_value=False) as confirm:
            dlg.reverse_btn.click()
        self.assertIn("نهائيًا", confirm.call_args.args[2])
        self.assertTrue(confirm.call_args.kwargs["danger"])
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "sale")), 3)
        with mock.patch("morv.ui.draft_ui.ask", return_value=True):
            dlg.reverse_btn.click()
        left = [i.id for i in drafts.list_mine(self.con, self.admin, "sale")]
        self.assertEqual((len(left), target in left), (2, False))
        self.assertEqual(ledger_rows(self.con), before)
        self.assertEqual(page.drafts.count, 2)

    def test_a_stale_listing_cannot_delete_a_draft_saved_since(self):
        page = self.page()
        self.add(page, "service", 1)
        page.drafts.suspend()
        dlg = self.dialog(page.drafts)
        info = drafts.list_mine(self.con, self.admin, "sale")[0]
        drafts.save(self.con, self.admin, kind="sale", payload=drafts.load(self.con, self.admin, info.id,
                    "sale").payload | {"notes": "جديد"}, draft_id=info.id, expected_version=info.version)
        self.select(dlg, 0)
        with mock.patch("morv.ui.draft_ui.ask", return_value=True):
            dlg.reverse_btn.click()
        self.assertEqual(len(drafts.list_mine(self.con, self.admin, "sale")), 1)
        self.assertIn("نافذة أخرى", dlg.notice.text())

    def test_resume_button_and_double_click_choose_the_draft(self):
        page = self.page()
        self.three_drafts(page)
        dlg = self.dialog(page.drafts)
        self.assertFalse(dlg.resume_btn.isEnabled())
        self.select(dlg, 1)
        self.assertTrue(dlg.resume_btn.isEnabled())
        wanted = dlg.selected_record().key
        dlg.resume_selected()
        self.assertEqual(dlg.resume_id, wanted)

    def test_open_list_resumes_the_chosen_draft_into_the_page(self):
        page = self.page()
        self.three_drafts(page)
        chosen = page.drafts.others()[-1].id

        def run(dialog):
            dialog.resume_id = chosen
            return 1

        with mock.patch.object(draft_ui.DraftListDialog, "exec", run):
            self.assertTrue(page.drafts.open_list())
        self.assertEqual(page.note.text(), "أ")

    def test_the_drafts_actions_are_declared_and_hidden_without_the_right(self):
        for feature in ("pos.draft.suspend", "pos.draft.list", "purchase.draft.suspend", "purchase.draft.list"):
            self.assertEqual(placement.FEATURE_SLOT[feature], "page_actions")
        from morv.ui.pos_page import PosPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.post", False)
        page = PosPage(Session(self.con, users.get_user(self.con, self.cashier.id)))
        self.addCleanup(dispose, page, self.app)
        page.show()
        self.assertFalse(page.drafts.list_button.isVisible())
        self.assertFalse(page.drafts.suspend_button.isVisible())

    def test_header_actions_stay_inside_both_pages_at_common_sizes(self):
        for width, height in ((1024, 640), (1366, 768), (1920, 1080)):
            with self.subTest(size=(width, height)):
                page = self.page(width, height)
                purchases = self.purchases_page()
                purchases.resize(width, height)
                self.app.processEvents()
                for host, flow in ((page, page.drafts), (purchases, purchases.form_page.drafts)):
                    for button in (flow.suspend_button, flow.list_button):
                        self.assertTrue(button.isVisible())
                        self.assertTrue(self.inside_page(host, button), (type(host).__name__, button.text()))

    def test_list_dialog_fits_every_screen_in_both_themes(self):
        from morv.ui import theme
        page = self.page()
        self.three_drafts(page)
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for size in SIZES:
                with self.subTest(dark=dark, size=size):
                    dlg = self.dialog(page.drafts, size)
                    self.assertLessEqual(dlg.width(), size[0] - 40)
                    self.assertLessEqual(dlg.height(), size[1] - 60)
                    header, viewport = dlg.view.horizontalHeader(), dlg.view.viewport()
                    self.assertFalse(dlg.view.horizontalScrollBar().isVisible())
                    self.assertLessEqual(sum(header.sectionSize(i) for i in range(header.count())),
                                         viewport.width() + 1)
                    footer_bottom = dlg.footer.mapTo(dlg, dlg.footer.rect().bottomLeft()).y()
                    self.assertLessEqual(footer_bottom, dlg.height())
                    self.assertTrue(dlg.resume_btn.isVisible() and dlg.reverse_btn.isVisible())
                    dlg.close()
        theme.apply(self.app, dark=False)

    def test_empty_list_dialog_fits_too(self):
        page = self.page()
        dlg = self.dialog(page.drafts, (1024, 640))
        self.assertIn("لا توجد مسودات", dlg.note.text())
        self.assertLessEqual(dlg.height(), 640 - 60)


if __name__ == "__main__":
    unittest.main()
