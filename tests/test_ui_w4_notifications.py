"""W4 acceptance tests for inherited, non-blocking notifications."""
import unittest
from unittest.mock import patch

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt


@require_qt()
class CentralNotificationTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()
        assert_no_widget_leaks(self)

    def test_new_modal_has_one_notification_without_stealing_focus(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit

        from morv.ui import theme
        from morv.ui.modal import Modal
        from morv.ui.notifications import Toast, notify
        from morv.ui.tokens import LAYOUT

        self.addCleanup(theme.apply, self.app)
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, Modal("إشعارات تجريبية", size="small"))
                editor = QLineEdit()
                dlg.body.addWidget(editor)
                dlg.add_footer("إغلاق", dlg.accept)
                dlg.show()
                editor.setFocus()
                QTest.qWait(50)
                self.assertIs(dlg.focusWidget(), editor)
                toast = dlg.notify("تم الحفظ", "تم اعتماد المستند بنجاح")
                QTest.qWait(80)
                self.assertIs(dlg.focusWidget(), editor)
                self.assertFalse(toast.isWindow())
                self.assertIs(toast.parentWidget(), dlg)
                self.assertTrue(toast.isVisible())
                self.assertEqual(toast.x(), LAYOUT["toast_margin"])
                self.assertTrue(dlg.rect().contains(toast.geometry()))
                self.assertEqual(toast.layoutDirection(), Qt.LayoutDirection.RightToLeft)
                self.assertEqual(toast.styleSheet(), "")
                self.assertEqual(toast.progress.maximum(), 4000)
                self.assertLess(toast.progress.value(), 4000)
                before = toast.progress.value()
                self.assertIs(notify(editor, "تم الحفظ", "تم اعتماد المستند بنجاح"), toast)
                self.assertLessEqual(toast.progress.value(), before)
                self.assertEqual(len(dlg.findChildren(Toast)), 1)
                self.assertIs(dlg.notify("معلومة", "تم تحديث القائمة", "info"), toast)
                self.assertEqual(toast.title.text(), "معلومة")
                self.assertEqual(toast.details.text(), "تم تحديث القائمة")
                self.assertTrue(dlg.footer.isVisible())
                toast.close_button.click()
                self.assertFalse(toast.isVisible())
                self.assertFalse(toast._timer.isActive())
                self.assertIs(dlg.focusWidget(), editor)
                dlg.close()

    def test_expiry_and_host_hide_stop_the_timer(self):
        from PySide6.QtTest import QTest

        from morv.ui import theme
        from morv.ui.modal import Modal
        from morv.ui.tokens import LAYOUT

        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        dlg = own_widget(self, Modal("اختبار التوقيت"))
        dlg.add_footer("إغلاق", dlg.accept)
        dlg.show()
        with patch.dict(LAYOUT, toast_duration_ms=200, toast_tick_ms=20):
            toast = dlg.notify("تم الحفظ")
            self.assertTrue(toast.isVisible())
            self.assertTrue(toast._timer.isActive())
            QTest.qWait(400)
            self.assertFalse(toast.isVisible())
            self.assertFalse(toast._timer.isActive())
            self.assertEqual(toast.progress.value(), 0)
            dlg.notify("تم التحديث")
            self.assertTrue(toast._timer.isActive())
            dlg.hide()
            self.assertFalse(toast._timer.isActive())
            dlg.show()
            self.assertFalse(toast.isVisible())
            self.assertFalse(toast._timer.isActive())

    def test_errors_and_warnings_stay_in_existing_notice(self):
        from PySide6.QtTest import QTest

        from morv.ui import theme
        from morv.ui.modal import Modal

        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        dlg = own_widget(self, Modal("رسالة ثابتة"))
        dlg.add_footer("إغلاق", dlg.accept)
        dlg.show()
        for level in ("warn", "error"):
            dlg.notice.show_message("تحقق من البيانات", level)
            with self.assertRaises(ValueError):
                dlg.notify("تحقق من البيانات", level=level)
            QTest.qWait(50)
            self.assertTrue(dlg.notice.isVisible())
            self.assertEqual(dlg.notice.text(), "تحقق من البيانات")
        dlg.notice.show_message("")
        self.assertTrue(dlg.notice.isHidden())
        dlg.close()
