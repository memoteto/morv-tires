"""Closing the window or logging out asks first while a sale or purchase invoice is unposted."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class LeaveWithDraftTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        from morv.ui.shell import MainWindow
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        os.environ["MORV_DATA_DIR"] = str(tmp)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.con = open_main_db(tmp / "morv_tires.db")
        self.addCleanup(self.con.close)
        admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.logged_out = []
        # main.do_logout closes the window from inside the callback and ignores the result
        session = Session(self.con, admin, on_logout=lambda: (self.logged_out.append(1), self.win.close()))
        self.app = get_app()
        self.win = own_widget(self, MainWindow(session, self.app))
        self.win.health_timer.stop()
        self.win.alert_feed.timer.stop()
        self.asked = []
        self.answer = False

        def fake_ask(parent, title, text, **_kwargs):
            self.asked.append(title)
            return self.answer

        patcher = mock.patch("morv.ui.widgets.ask", fake_ask)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.win.show()
        self.app.processEvents()

    def _sale_draft(self):
        self.win.go_key("pos")
        pos = self.win.pages["sales"].form_page
        pos.note.setText("ملاحظة غير مرحلة")
        self.assertTrue(pos.has_draft())
        return pos

    def _purchase_draft(self):
        self.win.go_key("purchases")
        purchases = self.win.pages["purchases"]
        purchases.open_form()
        purchases.form_page.notes.setText("ملاحظة غير مرحلة")
        self.assertTrue(purchases.form_page.has_draft())
        return purchases.form_page

    def test_closing_with_an_unposted_sale_asks_and_stays_open_when_refused(self):
        self._sale_draft()
        self.assertFalse(self.win.close())
        self.assertEqual(len(self.asked), 1)
        self.assertTrue(self.win.isVisible())

    def test_closing_with_an_unposted_sale_closes_when_confirmed(self):
        self._sale_draft()
        self.answer = True
        self.assertTrue(self.win.close())
        self.assertEqual(len(self.asked), 1)
        self.assertFalse(self.win.isVisible())

    def test_closing_with_an_unposted_purchase_asks_too(self):
        self._purchase_draft()
        self.assertFalse(self.win.close())
        self.assertEqual(len(self.asked), 1)
        self.assertTrue(self.win.isVisible())

    def test_two_unposted_invoices_are_one_question(self):
        self._sale_draft()
        self._purchase_draft()
        self.answer = True
        self.assertTrue(self.win.close())
        self.assertEqual(len(self.asked), 1)

    def test_closing_with_nothing_unposted_asks_nothing(self):
        self.win.go_key("pos")
        self.win.go_key("purchases")
        self.assertTrue(self.win.close())
        self.assertEqual(self.asked, [])

    def test_a_refused_logout_never_reaches_the_session_callback(self):
        self._sale_draft()
        self.win.logout()
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.logged_out, [])
        self.assertTrue(self.win.isVisible())

    def test_a_confirmed_logout_asks_once_and_logs_out(self):
        self._sale_draft()
        self.answer = True
        self.win.logout()
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.logged_out, [1])
        self.assertFalse(self.win.isVisible())

    def test_a_logout_with_nothing_unposted_asks_nothing(self):
        self.win.logout()
        self.assertEqual(self.asked, [])
        self.assertEqual(self.logged_out, [1])

    def test_a_sale_being_posted_blocks_leaving_without_a_question(self):
        pos = self._sale_draft()
        pos._busy = True
        self.assertFalse(self.win.close())
        self.win.logout()
        self.assertEqual(self.asked, [])
        self.assertEqual(self.logged_out, [])
        pos._busy = False

    def test_a_logout_that_left_the_window_open_does_not_skip_the_next_question(self):
        pos = self._sale_draft()
        self.answer = True
        self.win.session.on_logout = lambda: None
        self.win.logout()
        self.assertTrue(self.win.isVisible())
        self.answer = False
        self.assertFalse(self.win.close())
        self.assertEqual(len(self.asked), 2)
        self.assertTrue(pos.has_draft())


if __name__ == "__main__":
    unittest.main()
