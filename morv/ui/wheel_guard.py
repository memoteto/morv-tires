"""One application filter: the wheel never changes a value box that has no focus."""
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox

_BOXES = (QAbstractSpinBox, QComboBox)


class WheelGuard(QObject):
    """Qt gives focus to a box on the first wheel notch; StrongFocus keeps focus to click and Tab."""

    def eventFilter(self, watched, event):
        if not isinstance(watched, _BOXES):
            return False
        kind = event.type()
        if kind == QEvent.Type.Polish:
            if watched.focusPolicy() == Qt.FocusPolicy.WheelFocus:
                watched.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        elif kind == QEvent.Type.Wheel and not watched.hasFocus():
            # An ignored wheel goes on to the parent, so the page scrolls instead.
            event.ignore()
            return True
        return False


def install(app):
    guard = getattr(app, "_morv_wheel_guard", None)
    if guard is None:
        guard = WheelGuard(app)
        app._morv_wheel_guard = guard
        app.installEventFilter(guard)
    return guard
