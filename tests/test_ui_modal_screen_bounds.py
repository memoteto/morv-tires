"""Regression: default modals must fit the actual available screen near parent edges."""
import unittest

from tests.qt_app import get_app, require_qt


@require_qt()
class ModalScreenBoundsTest(unittest.TestCase):
    def setUp(self):
        self.app = get_app()
        self.windows = []

    def tearDown(self):
        from PySide6.QtCore import QEvent

        for window in reversed(self.windows):
            window.close()
            window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_default_form_stays_inside_screen_near_parent_edges(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QLabel, QWidget

        from morv.ui.modal import Modal

        available = QGuiApplication.primaryScreen().availableGeometry()
        parent = QWidget(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.windows.append(parent)
        parent.setFixedSize(100, 100)
        parent.show()
        self.app.processEvents()
        for x, y in ((available.left(), available.top()),
                     (available.right() - 99, available.bottom() - 99)):
            with self.subTest(x=x, y=y):
                parent.move(x, y)
                self.app.processEvents()
                dialog = Modal("نموذج", parent, width=460)
                self.windows.append(dialog)
                for i in range(8):
                    dialog.body.addWidget(QLabel(f"حقل {i}"))
                dialog.add_footer("حفظ", dialog.accept)
                dialog.show()
                self.app.processEvents()
                # Verify the fixture really requires a clamp, not just a centered window.
                ideal = dialog.frameGeometry()
                ideal.moveCenter(parent.frameGeometry().center())
                self.assertFalse(available.contains(ideal), "fixture must exercise an edge")
                self.assertTrue(available.contains(dialog.frameGeometry()),
                                f"modal outside screen: {dialog.frameGeometry()} vs {available}")
                footer = dialog.footer
                self.assertTrue(footer.isVisibleTo(dialog))
                self.assertTrue(dialog.rect().contains(footer.geometry().translated(
                    footer.parentWidget().mapTo(dialog, footer.parentWidget().rect().topLeft()))))
                dialog.close()
