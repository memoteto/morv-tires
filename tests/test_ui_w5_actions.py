"""W5 diagnostics for central action availability and keyboard dispatch."""
import unittest
from types import SimpleNamespace

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt


@require_qt()
class CentralActionTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme

        self.app = get_app()
        assert_no_widget_leaks(self)
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)

    def shortcut(self, widget, key):
        from PySide6.QtGui import QKeySequence, QShortcut

        matches = [s for s in widget.findChildren(QShortcut) if s.key() == QKeySequence(key)]
        self.assertEqual(len(matches), 1)
        return matches[0]

    def test_save_shortcut_follows_the_primary_button_state(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit

        from morv.ui.modal import Modal

        dlg = own_widget(self, Modal("معاينة الإجراء المركزي"))
        dlg.body.addWidget(QLineEdit())
        calls = []
        button = dlg.add_footer("حفظ", lambda: calls.append("save"))
        dlg.show()
        QTest.qWait(80)
        self.assertTrue(button.isVisible())
        shortcut = self.shortcut(dlg, "Ctrl+S")
        for state in ("disabled", "hidden", "enabled"):
            with self.subTest(state=state):
                calls.clear()
                button.setVisible(state != "hidden")
                button.setEnabled(state != "disabled")
                # Exercise the registered dispatch independently of native window focus.
                shortcut.activated.emit()
                self.assertEqual(calls, ["save"] if state == "enabled" else [])
        calls.clear()
        button.click()
        self.assertEqual(calls, ["save"])

    def test_new_shortcut_respects_the_button_and_current_permission(self):
        from PySide6.QtTest import QTest

        from morv.ui.listpage import ListPage

        class NeutralPage(ListPage):
            columns = ["الاسم"]

            def __init__(self, add_label):
                self.allowed = True
                self.add_label = add_label
                self.opened = []
                super().__init__(SimpleNamespace(con=None))

            def reload(self, keep_id=None):
                pass

            def can_edit(self):
                return self.allowed

            def open_dialog(self, row_id):
                self.opened.append(row_id)

        for state in ("absent", "disabled", "hidden", "permission_denied", "enabled"):
            with self.subTest(state=state):
                page = own_widget(self, NeutralPage(None if state == "absent" else "جديد"))
                page.resize(1100, 600)
                page.show()
                QTest.qWait(60)
                if page.add_btn is not None:
                    page.add_btn.setEnabled(state != "disabled")
                    page.add_btn.setVisible(state != "hidden")
                page.allowed = state != "permission_denied"
                self.shortcut(page, "Ctrl+N").activated.emit()
                self.assertEqual(page.opened, [None] if state == "enabled" else [])
                if state in ("permission_denied", "enabled"):
                    page.opened.clear()
                    page.add_btn.click()
                    self.assertEqual(page.opened, [None] if state == "enabled" else [])
                page.close()

    def test_modal_footer_primary_is_physically_right_of_cancel(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton

        from morv.ui import theme
        from morv.ui.modal import Modal

        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, Modal("نموذج الأزرار"))
                save = dlg.add_footer("حفظ", lambda: None)
                dlg.show()
                QTest.qWait(80)
                cancel = next(b for b in dlg.footer.findChildren(QPushButton) if b.text() == "إلغاء")
                self.assertGreater(save.x(), cancel.x())
                self.assertTrue(dlg.footer.rect().contains(save.geometry()))
                self.assertTrue(dlg.footer.rect().contains(cancel.geometry()))
                self.assertEqual(save.styleSheet(), "")
                self.assertEqual(cancel.styleSheet(), "")
                dlg.close()
