"""Leaving the application with an unposted invoice can suspend it instead of discarding it."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class DraftShellLeaveTest(unittest.TestCase):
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
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.app = get_app()
        self.win = own_widget(self, MainWindow(Session(self.con, self.admin), self.app))
        self.win.health_timer.stop()
        self.win.alert_feed.timer.stop()
        self.win.show()
        self.app.processEvents()
        self.win.go_key("pos")
        self.pos = self.win.pages["sales"].form_page
        self.pos.note.setText("ملاحظة غير مرحلة")
        self.assertTrue(self.pos.has_draft())

    def drafts(self):
        from morv.infra import drafts
        return drafts.list_mine(self.con, self.admin, "sale")

    def test_the_question_offers_suspend_and_choosing_it_keeps_a_draft(self):
        def choose_suspend(parent, title, text, **kwargs):
            return kwargs["alternative"][1]()

        with mock.patch("morv.ui.widgets.ask", choose_suspend), mock.patch("morv.ui.draft_ui.notify"):
            self.assertTrue(self.win.close())
        self.assertEqual(len(self.drafts()), 1)
        self.assertFalse(self.pos.drafts.timer.isActive())

    def test_discarding_removes_a_draft_the_autosave_had_already_written(self):
        self.assertTrue(self.pos.drafts.autosave())
        self.assertEqual(len(self.drafts()), 1)
        with mock.patch("morv.ui.widgets.ask", return_value=True):
            self.assertTrue(self.win.close())
        self.assertEqual(self.drafts(), [])

    def test_staying_keeps_the_draft_and_the_autosave_running(self):
        self.assertTrue(self.pos.drafts.autosave())
        with mock.patch("morv.ui.widgets.ask", return_value=False):
            self.assertFalse(self.win.close())
        self.assertEqual(len(self.drafts()), 1)
        self.assertTrue(self.pos.drafts.timer.isActive())

    def test_restoring_a_backup_keeps_its_own_wording_and_no_suspend_choice(self):
        with mock.patch("morv.ui.widgets.ask", return_value=False) as ask:
            self.assertFalse(self.win.confirm_leave(restore=True))
        self.assertNotIn("alternative", ask.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()
