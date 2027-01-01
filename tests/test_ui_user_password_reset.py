"""The user admin screen shows the engine's refusal when a delegate resets a stronger user."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.core import security
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt

REFUSAL = "لا يمكن تعيين كلمة مرور لمستخدم صلاحياته أعلى من صلاحياتك"
NEW_PASSWORD = "Reset-Pass-7788"


@require_qt()
class TempPasswordRefusalTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui import theme

        self.app = get_app()
        assert_no_widget_leaks(self)
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "reset-test.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "مدير تجريبي", "Admin12345", "manager")
        self.delegate = users.create_user(self.con, self.admin, "delegate", "مفوض", "Delegate12345",
                                          "cashier")
        users.set_permission(self.con, self.admin, self.delegate.id, "users.manage", True)
        self.equal = users.create_user(self.con, self.admin, "equal", "مساوٍ", "Equal12345", "cashier")
        self.strong = users.create_user(self.con, self.admin, "strong", "أقوى", "Strong12345", "cashier")
        users.set_permission(self.con, self.admin, self.strong.id, "backup.restore", True)

    def dialog(self, by, target):
        from morv.ui.session import Session
        from morv.ui.settings_page import TempPasswordDialog

        return own_widget(self, TempPasswordDialog(Session(self.con, by), target))

    def stored_hash(self, user) -> str:
        return self.con.execute("SELECT pw_hash FROM users WHERE id=?", (user.id,)).fetchone()[0]

    def test_refusal_is_shown_in_the_dialog_notice_and_nothing_changes(self):
        from PySide6.QtWidgets import QDialog

        before = self.stored_hash(self.strong)
        dlg = self.dialog(self.delegate, self.strong)
        dlg.password.setText(NEW_PASSWORD)
        dlg.save()
        self.assertEqual(dlg.notice.text(), REFUSAL)
        self.assertNotEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.stored_hash(self.strong), before)
        dlg.close()

    def test_equal_rights_user_is_reset_and_the_dialog_accepts(self):
        from PySide6.QtWidgets import QDialog

        dlg = self.dialog(self.delegate, self.equal)
        dlg.password.setText(NEW_PASSWORD)
        dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertTrue(security.verify_password(NEW_PASSWORD, self.stored_hash(self.equal)))

    def test_manager_resets_the_stronger_user(self):
        from PySide6.QtWidgets import QDialog

        dlg = self.dialog(self.admin, self.strong)
        dlg.password.setText(NEW_PASSWORD)
        dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertTrue(security.verify_password(NEW_PASSWORD, self.stored_hash(self.strong)))


if __name__ == "__main__":
    unittest.main()
