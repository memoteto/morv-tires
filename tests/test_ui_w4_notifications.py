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
        from PySide6.QtCore import QEventLoop, QTimer, Qt
        from PySide6.QtTest import QSignalSpy, QTest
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
                ticks = QSignalSpy(toast._timer.timeout)
                QTest.qWait(80)
                self.assertIs(dlg.focusWidget(), editor)
                self.assertFalse(toast.isWindow())
                self.assertIs(toast.parentWidget(), dlg)
                self.assertTrue(toast.isVisible())
                self.assertEqual(toast.x(), LAYOUT["toast_margin"])
                self.assertTrue(dlg.rect().contains(toast.geometry()))
                self.assertEqual(toast.layoutDirection(), Qt.LayoutDirection.RightToLeft)
                self.assertEqual(toast.styleSheet(), "")
                self.assertEqual(toast.property("toastLevel"), "success")
                self.assertEqual(toast.progress.property("toastLevel"), "success")
                self.assertEqual(toast.progress.maximum(), 4000)
                observed = toast.progress.value()
                if observed >= 4000:
                    initial = (f"elapsed={toast._elapsed.elapsed()}ms, active={toast._timer.isActive()}, "
                               f"remaining={toast._timer.remainingTime()}ms, timeouts={ticks.count()}, "
                               f"progress={observed}")
                    # Preserve the original failure even if a real event loop delivers a later timeout.
                    loop = QEventLoop()
                    QTimer.singleShot(250, loop.quit)
                    loop.exec()
                    later = (f"elapsed={toast._elapsed.elapsed()}ms, active={toast._timer.isActive()}, "
                             f"remaining={toast._timer.remainingTime()}ms, timeouts={ticks.count()}, "
                             f"progress={toast.progress.value()}")
                    self.assertLess(observed, 4000, f"after qWait: {initial}; after event loop: {later}")
                self.assertLess(toast.progress.value(), 4000)
                before = toast.progress.value()
                self.assertIs(notify(editor, "تم الحفظ", "تم اعتماد المستند بنجاح"), toast)
                self.assertLessEqual(toast.progress.value(), before)
                self.assertEqual(len(dlg.findChildren(Toast)), 1)
                self.assertIs(dlg.notify("معلومة", "تم تحديث القائمة", "info"), toast)
                self.assertEqual(toast.property("toastLevel"), "info")
                self.assertEqual(toast.progress.property("toastLevel"), "info")
                self.assertEqual(toast.title.text(), "معلومة")
                self.assertEqual(toast.details.text(), "تم تحديث القائمة")
                self.assertTrue(dlg.footer.isVisible())
                toast.close_button.click()
                self.assertFalse(toast.isVisible())
                self.assertFalse(toast._timer.isActive())
                self.assertIs(dlg.focusWidget(), editor)
                dlg.close()

    def test_shared_form_success_uses_a_toast_and_clears_the_previous_notice(self):
        from morv.ui import theme
        from morv.ui.adaptive_layout import FormBody
        from morv.ui.notifications import Toast

        class SampleForm(FormBody):
            def save(self):
                pass

        self.addCleanup(theme.apply, self.app)
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            form = own_widget(self, SampleForm())
            form.resize(600, 400)
            form.show()
            self.app.processEvents()
            form.notice.show_message("تحقق من البيانات")
            self.assertTrue(form.notice.isVisible())
            toast = form.notify_success("تم الحفظ")
            self.assertIsInstance(toast, Toast)
            self.assertTrue(toast.isVisible())
            self.assertTrue(form.notice.isHidden())
            self.assertEqual(toast.property("toastLevel"), "success")
            form.close()

    def test_first_notification_on_hidden_host_is_safe_and_not_queued(self):
        from PySide6.QtWidgets import QWidget

        from morv.ui.notifications import notify

        host = own_widget(self, QWidget())
        self.assertFalse(host.isVisible())
        toast = notify(host, "تم الحفظ")
        self.assertTrue(toast.isHidden())
        self.assertFalse(toast._timer.isActive())
        host.show()
        self.app.processEvents()
        self.assertFalse(toast.isVisible())
        self.assertIs(notify(host, "تم التحديث"), toast)
        self.assertTrue(toast.isVisible())
        host.close()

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


    def test_field_error_is_persistent_below_input_and_can_be_cleared(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel, QLineEdit

        from morv.ui import theme
        from morv.ui.modal import Modal
        from morv.ui.widgets import field

        self.addCleanup(theme.apply, self.app)
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, Modal("اختبار التحقق من الحقول"))
                editor = QLineEdit("100.00")
                wrapper = field("المبلغ", editor)
                dlg.body.addWidget(wrapper)
                dlg.body.addWidget(field("المرجع", QLineEdit("TEST-001"), locked=True))
                dlg.add_footer("إغلاق", dlg.accept)
                dlg.show()
                editor.setFocus()
                QTest.qWait(100)
                self.assertIsNone(wrapper.findChild(QLabel, "fieldError"))
                message = "أدخل مبلغًا صحيحًا لا يتجاوز الرصيد المستحق قبل اعتماد العملية المالية."
                wrapper.set_error(message)
                QTest.qWait(150)
                label = wrapper.findChild(QLabel, "fieldError")
                self.assertTrue(label.isVisible())
                self.assertTrue(label.wordWrap())
                self.assertEqual(label.text(), message)
                self.assertGreater(label.geometry().top(), editor.geometry().bottom())
                self.assertEqual(label.alignment() & Qt.AlignmentFlag.AlignHorizontal_Mask,
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
                self.assertEqual(label.styleSheet(), "")
                self.assertEqual(editor.text(), "100.00")
                self.assertIs(dlg.focusWidget(), editor)
                self.assertTrue(dlg.footer.isVisible())
                self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
                wrapper.set_error("راجع القيمة")
                self.assertEqual(wrapper.findChildren(QLabel, "fieldError"), [label])
                wrapper.set_error()
                QTest.qWait(100)
                self.assertTrue(label.isHidden())
                self.assertEqual(editor.text(), "100.00")
                dlg.close()

    def test_dangerous_confirmation_keeps_accept_and_reject_separate(self):
        from PySide6.QtWidgets import QDialog, QPushButton

        from morv.ui import theme
        from morv.ui.modal import Confirm

        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        dlg = own_widget(self, Confirm("تأكيد الإجراء", "هل تريد تنفيذ العملية؟", danger=True))
        dlg.show()
        yes = dlg.footer.findChild(QPushButton, "danger")
        no = next(b for b in dlg.footer.findChildren(QPushButton) if b.text() == "لا")
        self.assertTrue(yes.isVisible())
        no.click()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Rejected)
        dlg.show()
        yes.click()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)


    def test_dangerous_confirmation_uses_the_rendered_danger_style(self):
        from PySide6.QtGui import QColor
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton

        from morv.ui import theme, tokens
        from morv.ui.modal import Confirm

        self.addCleanup(theme.apply, self.app)
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, Confirm("تأكيد العملية", "هل تريد المتابعة؟", danger=True))
                dlg.show()
                QTest.qWait(80)
                button = dlg.footer.findChild(QPushButton, "danger")
                img = button.grab().toImage()
                colors = tokens.DARK if dark else tokens.LIGHT
                # Sample the centre of the upper straight border, not text or rounded corners.
                danger = QColor(colors["danger"])
                primary = QColor(colors["primary"])
                found = {img.pixelColor(img.width() // 2, y).name()
                         for y in range(min(4, img.height()))}
                self.assertIn(danger.name(), found, str(found))
                self.assertNotIn(primary.name(), found, str(found))
                dlg.close()
