"""The mouse wheel scrolls the page and never changes a value box that has no focus."""
import unittest

from tests.qt_app import get_app, own_widget, require_qt, wait_until


@require_qt()
class WheelGuardTest(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QComboBox, QLabel, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget
        from morv.ui import theme
        self.app = get_app()
        theme.apply(self.app)
        body = QWidget()
        layout = QVBoxLayout(body)
        self.first = QPushButton("موافق")
        layout.addWidget(self.first)
        self.spin = QSpinBox()
        self.spin.setRange(1, 99)
        self.spin.setValue(4)
        self.combo = QComboBox()
        self.combo.addItems(["نقدي", "بطاقة", "تحويل"])
        layout.addWidget(self.spin)
        layout.addWidget(self.combo)
        for n in range(60):
            layout.addWidget(QLabel(f"سطر {n}"))
        self.area = own_widget(self, QScrollArea())
        self.area.setWidget(body)
        self.area.setWidgetResizable(True)
        self.area.resize(320, 240)
        self.area.show()
        self.area.activateWindow()
        wait_until(lambda: self.area.isVisible())
        self.first.setFocus()
        wait_until(self.first.hasFocus)

    def _wheel_over(self, widget, notches=1):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        pos = widget.mapTo(self.area, widget.rect().center())
        for _ in range(notches):
            QTest.wheelEvent(self.area.windowHandle(), pos.toPointF(), QPoint(0, -120))
            self.app.processEvents()

    def test_wheel_over_an_unfocused_quantity_box_scrolls_the_page_instead(self):
        self.assertFalse(self.spin.hasFocus())
        self._wheel_over(self.spin, notches=3)
        self.assertEqual(self.spin.value(), 4)
        self.assertGreater(self.area.verticalScrollBar().value(), 0)

    def test_wheel_over_an_unfocused_choice_box_scrolls_the_page_instead(self):
        self.assertFalse(self.combo.hasFocus())
        self._wheel_over(self.combo, notches=3)
        self.assertEqual(self.combo.currentIndex(), 0)
        self.assertGreater(self.area.verticalScrollBar().value(), 0)

    def test_the_wheel_does_not_give_the_box_focus_either(self):
        self._wheel_over(self.spin)
        self.assertFalse(self.spin.hasFocus())

    def test_a_focused_box_still_follows_the_wheel(self):
        self.spin.setFocus()
        self.assertTrue(wait_until(self.spin.hasFocus))
        self._wheel_over(self.spin)
        self.assertNotEqual(self.spin.value(), 4)
        self.combo.setFocus()
        self.assertTrue(wait_until(self.combo.hasFocus))
        self._wheel_over(self.combo)
        self.assertNotEqual(self.combo.currentIndex(), 0)

    def test_tab_and_click_still_reach_the_boxes(self):
        from PySide6.QtCore import Qt
        for box in (self.spin, self.combo):
            self.assertTrue(box.focusPolicy() & Qt.FocusPolicy.TabFocus)
            self.assertTrue(box.focusPolicy() & Qt.FocusPolicy.ClickFocus)


if __name__ == "__main__":
    unittest.main()
