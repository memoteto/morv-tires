"""Enter in a modal reaches the footer's primary action only, never a button inside the form."""
import unittest

from tests.qt_app import get_app, require_qt


@require_qt()
class ModalEnterTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()

    def shown(self, dialog):
        from morv.ui.widgets import dispose
        self.addCleanup(dispose, dialog, self.app)
        dialog.show()
        dialog.activateWindow()
        self.app.processEvents()
        return dialog

    def press_enter(self, widget):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        widget.setFocus()
        QTest.keyClick(widget, Qt.Key.Key_Return)
        self.app.processEvents()

    def form(self, *, primary_default=True):
        from PySide6.QtWidgets import QLineEdit, QPushButton
        from morv.ui.modal import Modal
        dialog = Modal("اختبار")
        hits = []
        segment = QPushButton("قطاع")
        segment.clicked.connect(lambda: hits.append("segment"))
        field = QLineEdit()
        dialog.body.addWidget(segment)
        dialog.body.addWidget(field)
        primary = dialog.add_footer("حفظ", lambda: hits.append("primary"))
        if not primary_default:
            primary.setAutoDefault(False)
        return self.shown(dialog), field, hits

    def test_enter_in_a_field_presses_the_primary_not_a_button_in_the_form(self):
        _dialog, field, hits = self.form()
        self.press_enter(field)
        self.assertEqual(hits, ["primary"])

    def test_a_primary_that_opts_out_of_enter_leaves_enter_doing_nothing(self):
        dialog, field, hits = self.form(primary_default=False)
        self.press_enter(field)
        self.assertEqual(hits, [])
        self.assertTrue(dialog.isVisible())

    def test_enter_on_a_danger_confirmation_cancels_it(self):
        from PySide6.QtWidgets import QDialog
        from morv.ui.modal import Confirm
        dialog = self.shown(Confirm("حذف", "هل تريد المتابعة؟", danger=True))
        self.press_enter(dialog)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

    def test_enter_on_an_ordinary_confirmation_still_accepts_it(self):
        from PySide6.QtWidgets import QDialog
        from morv.ui.modal import Confirm
        dialog = self.shown(Confirm("حفظ", "هل تريد المتابعة؟"))
        self.press_enter(dialog)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_enter_on_focused_danger_yes_still_rejects(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton
        from morv.ui.modal import Confirm
        from tests.qt_app import wait_until

        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            for native_default in (False, True):
                with self.subTest(key=key, native_default=native_default):
                    dialog = self.shown(Confirm("حذف", "هل تريد المتابعة؟", danger=True))
                    yes = next(b for b in dialog.footer.findChildren(QPushButton) if b is not dialog.cancel_btn)
                    QApplication.setActiveWindow(dialog)
                    self.assertTrue(wait_until(dialog.isActiveWindow))
                    yes.setFocus()
                    self.assertTrue(wait_until(yes.hasFocus))
                    if native_default:
                        yes.setDefault(True)  # Exercise a platform assigning Yes its dialog default.
                        self.assertTrue(yes.isDefault())
                    accepted, rejected = [], []
                    dialog.accepted.connect(lambda log=accepted: log.append(1))
                    dialog.rejected.connect(lambda log=rejected: log.append(1))
                    QTest.keyClick(yes, key)
                    self.app.processEvents()
                    self.assertEqual(accepted, [])
                    self.assertEqual(rejected, [1])
                    self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
                    self.assertFalse(dialog.isVisible())

    def test_danger_confirm_preserves_explicit_mouse_and_space(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog, QPushButton
        from morv.ui.modal import Confirm

        for method in ("mouse", "space"):
            with self.subTest(method=method):
                dialog = self.shown(Confirm("حذف", "هل تريد المتابعة؟", danger=True))
                yes = next(b for b in dialog.footer.findChildren(QPushButton) if b is not dialog.cancel_btn)
                yes.setFocus()
                if method == "mouse":
                    QTest.mouseClick(yes, Qt.MouseButton.LeftButton)
                else:
                    QTest.keyClick(yes, Qt.Key.Key_Space)
                self.app.processEvents()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                self.assertFalse(dialog.isVisible())

    def test_danger_confirm_tab_esc_and_focused_cancel(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog, QPushButton
        from morv.ui.modal import Confirm

        for key in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            with self.subTest(key=key):
                dialog = self.shown(Confirm("حذف", "هل تريد المتابعة؟", danger=True))
                yes = next(b for b in dialog.footer.findChildren(QPushButton) if b is not dialog.cancel_btn)
                yes.setFocus()
                QTest.keyClick(yes, Qt.Key.Key_Tab)
                self.app.processEvents()
                self.assertTrue(dialog.isVisible())
                target = yes if key == Qt.Key.Key_Escape else dialog.cancel_btn
                target.setFocus()
                QTest.keyClick(target, key)
                self.app.processEvents()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
                self.assertFalse(dialog.isVisible())

    def test_ordinary_confirm_focused_yes_accepts_return_and_keypad(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog, QPushButton
        from morv.ui.modal import Confirm

        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            with self.subTest(key=key):
                dialog = self.shown(Confirm("حفظ", "هل تريد المتابعة؟"))
                yes = next(b for b in dialog.footer.findChildren(QPushButton) if b is not dialog.cancel_btn)
                yes.setFocus()
                QTest.keyClick(yes, key)
                self.app.processEvents()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                self.assertFalse(dialog.isVisible())

    def test_enter_on_focused_in_form_button_activates_only_it(self):
        from PySide6.QtWidgets import QPushButton
        dialog, _field, hits = self.form()
        button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "قطاع")
        self.press_enter(button)
        self.assertEqual(hits, ["segment"])

    def test_esc_cancels_without_activating_primary(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog
        dialog, field, hits = self.form()
        field.setFocus()
        QTest.keyClick(field, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertEqual(hits, [])
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertFalse(dialog.isVisible())

if __name__ == "__main__":
    unittest.main()
