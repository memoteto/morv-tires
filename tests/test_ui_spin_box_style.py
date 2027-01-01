"""Every spin box with buttons gets the approved stepper, not only a box that is named for it."""
import unittest

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class SpinBoxStepperTest(unittest.TestCase):
    def _button_widths(self, box):
        from PySide6.QtWidgets import QStyle, QStyleOptionSpinBox
        box.setFixedWidth(130)
        box.show()
        get_app().processEvents()
        option = QStyleOptionSpinBox()
        option.initFrom(box)
        option.buttonSymbols = box.buttonSymbols()
        option.subControls = QStyle.SubControl.SC_All
        option.frame = True
        style = box.style()
        return [style.subControlRect(QStyle.ComplexControl.CC_SpinBox, option, part, box).width()
                for part in (QStyle.SubControl.SC_SpinBoxUp, QStyle.SubControl.SC_SpinBoxDown)]

    def test_a_plain_spin_box_has_full_width_buttons_in_both_themes(self):
        from PySide6.QtWidgets import QSpinBox
        from morv.ui import theme
        app = get_app()
        self.addCleanup(theme.apply, app)
        for dark in (False, True):
            theme.apply(app, dark)
            box = own_widget(self, QSpinBox())
            with self.subTest(dark=dark):
                self.assertTrue(all(width >= 26 for width in self._button_widths(box)))

    def test_a_box_without_buttons_keeps_its_full_edit_width(self):
        from PySide6.QtWidgets import QSpinBox
        from morv.ui import theme
        theme.apply(get_app())
        plain = own_widget(self, QSpinBox())
        bare = own_widget(self, QSpinBox())
        bare.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.assertLess(bare.sizeHint().width(), plain.sizeHint().width())


if __name__ == "__main__":
    unittest.main()
