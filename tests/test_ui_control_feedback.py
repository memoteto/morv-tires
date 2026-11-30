"""Runtime feedback checks, using Qt widgets rather than only stylesheet text."""
import unittest

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class ControlFeedbackUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme

        self.app = get_app()
        self.addCleanup(theme.apply, self.app)

    def test_animated_outline_and_cursor_preserve_button_geometry_and_click(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QFocusEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton, QToolButton, QWidget

        from morv.ui import theme
        from morv.ui.control_feedback import ButtonHighlight, HOVER_DURATION_MS

        theme.apply(self.app)
        controller = self.app._morv_control_feedback
        theme.apply(self.app, dark=True)
        self.assertIs(self.app._morv_control_feedback, controller)
        for cls in (QPushButton, QToolButton):
            with self.subTest(button=cls.__name__):
                # A standalone Qt window retains WA_SetCursor after unsetCursor().
                host = own_widget(self, QWidget())
                host.resize(260, 180)
                button = cls(host)
                self.assertFalse(button.isWindow())
                button.setText("تسجيل")
                button.resize(120, 40)
                button.move(20, 20)
                host.show()
                button.show()
                geometry = button.geometry()
                controller.eventFilter(button, QEvent(QEvent.Type.Leave))
                prior = button.findChild(ButtonHighlight)
                if prior is not None:
                    prior.reset()
                controller.eventFilter(button, QEvent(QEvent.Type.Enter))
                highlight = button.findChild(ButtonHighlight)
                self.assertIsNotNone(highlight)
                self.assertEqual(button.cursor().shape(), Qt.CursorShape.PointingHandCursor)
                self.assertTrue(highlight.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
                self.assertEqual(highlight.geometry(), button.rect())
                self.assertEqual(highlight.animation.duration(), HOVER_DURATION_MS)
                highlight.animation.setCurrentTime(HOVER_DURATION_MS // 2)
                self.assertGreater(highlight.level, 0)
                self.assertLess(highlight.level, 1)
                highlight.animation.setCurrentTime(HOVER_DURATION_MS)
                self.assertEqual(highlight.level, 1)
                self.assertEqual(button.geometry(), geometry)
                clicks = []
                button.clicked.connect(lambda _checked=False, sink=clicks: sink.append(True))
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                self.assertEqual(clicks, [True])
                controller.eventFilter(button, QEvent(QEvent.Type.Leave))
                highlight.animation.setCurrentTime(HOVER_DURATION_MS)
                self.assertEqual(highlight.level, 0)
                self.assertFalse(button.testAttribute(Qt.WidgetAttribute.WA_SetCursor))
                controller.eventFilter(button, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
                self.assertTrue(highlight.keyboard_focus)
                button.setEnabled(False)
                self.assertTrue(highlight.isHidden())
                self.assertEqual(highlight.level, 0)
                self.assertFalse(highlight.keyboard_focus)
                controller.eventFilter(button, QEvent(QEvent.Type.Enter))
                self.assertTrue(highlight.isHidden())
                button.close()

    def test_real_mouse_moves_restore_inherited_cursor_and_preserve_custom_cursor(self):
        from PySide6.QtCore import QPoint, Qt, QVariantAnimation
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton, QToolButton, QWidget

        from morv.ui import theme
        from morv.ui.control_feedback import ButtonHighlight, HOVER_DURATION_MS

        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for cls in (QPushButton, QToolButton):
                for custom in (None, Qt.CursorShape.CrossCursor):
                    with self.subTest(dark=dark, button=cls.__name__, custom=custom):
                        host = own_widget(self, QWidget())
                        host.resize(260, 180)
                        host.setCursor(Qt.CursorShape.WaitCursor)
                        button = cls(host)
                        button.setGeometry(20, 20, 120, 40)
                        if custom is not None:
                            button.setCursor(custom)
                        host.show()
                        self.app.processEvents()
                        geometry = button.geometry()
                        QTest.mouseMove(host, QPoint(230, 150))
                        self.app.processEvents()
                        QTest.mouseMove(button, button.rect().center())
                        self.app.processEvents()
                        self.assertTrue(button.underMouse())
                        expected = custom if custom is not None else Qt.CursorShape.PointingHandCursor
                        self.assertEqual(button.cursor().shape(), expected)
                        highlight = button.findChild(ButtonHighlight)
                        self.assertIsNotNone(highlight)
                        self.assertEqual(highlight.animation.duration(), 150)
                        highlight.animation.setCurrentTime(HOVER_DURATION_MS)
                        self.assertEqual(highlight.level, 1)
                        QTest.mouseMove(host, QPoint(230, 150))
                        self.app.processEvents()
                        self.assertFalse(button.underMouse())
                        highlight.animation.setCurrentTime(HOVER_DURATION_MS)
                        self.assertEqual(highlight.level, 0)
                        self.assertTrue(highlight.isHidden())
                        self.assertEqual(highlight.animation.state(), QVariantAnimation.State.Stopped)
                        expected = custom if custom is not None else Qt.CursorShape.WaitCursor
                        self.assertEqual(button.cursor().shape(), expected)
                        self.assertEqual(button.testAttribute(Qt.WidgetAttribute.WA_SetCursor), custom is not None)
                        self.assertFalse(getattr(button, '_morv_feedback_cursor', False))
                        self.assertEqual(button.geometry(), geometry)
                        host.close()

    def test_checkbox_indicator_dimensions_and_rendered_states(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QCheckBox, QStyle, QStyleOptionButton

        from morv.ui import theme
        from morv.ui.widgets import dispose
        from tests.test_theme import contrast

        for dark in (False, True):
            with self.subTest(dark=dark):
                t = theme.apply(self.app, dark=dark)
                box = QCheckBox("تفعيل")
                self.addCleanup(dispose, box, self.app)
                box.setTristate(True)
                box.resize(120, 40)
                box.show()
                option = QStyleOptionButton()
                box.initStyleOption(option)
                rect = box.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, box)
                self.assertEqual((rect.width(), rect.height()), (18, 18))
                images = []
                for state in (Qt.CheckState.Unchecked, Qt.CheckState.Checked, Qt.CheckState.PartiallyChecked):
                    box.setCheckState(state)
                    pix = box.grab()
                    scale = pix.devicePixelRatio()
                    image = pix.toImage()
                    region = image.copy(int(rect.x() * scale), int(rect.y() * scale),
                                        int(rect.width() * scale), int(rect.height() * scale))
                    images.append(region)
                self.assertNotEqual(images[0], images[1])
                self.assertNotEqual(images[0], images[2])
                self.assertNotEqual(images[1], images[2])
                # The rendered side border must be visible against the surrounding surface.
                pixel = images[0].pixelColor(0, images[0].height() // 2).name()
                self.assertGreaterEqual(contrast(pixel, t["surface"]), 3)
                box.close()
