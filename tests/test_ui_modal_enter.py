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
        from PySide6.QtWidgets import QDialog, QPushButton
        from morv.ui.modal import Confirm
        dialog = self.shown(Confirm("حذف", "هل تريد المتابعة؟", danger=True))
        yes = next(button for button in dialog.footer.findChildren(QPushButton) if button is not dialog.cancel_btn)
        self.press_enter(yes)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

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
