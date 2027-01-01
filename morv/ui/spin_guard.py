"""One application filter for input boxes: safe wheel, Arabic digits as Latin, Tab leaves text boxes."""
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit

_BOXES = (QAbstractSpinBox, QComboBox)
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _in_spin_box(widget) -> bool:
    """The box itself, or the line edit inside it that receives the real key presses."""
    return isinstance(widget, QAbstractSpinBox) or (
        isinstance(widget, QLineEdit) and isinstance(widget.parent(), QAbstractSpinBox))


class SpinGuard(QObject):
    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.KeyPress:
            return self._latin_digits(watched, event)
        if kind == QEvent.Type.Polish and isinstance(watched, (QPlainTextEdit, QTextEdit)):
            # A note box that swallows Tab traps the keyboard user; no form here needs a tab character.
            watched.setTabChangesFocus(True)
        if not isinstance(watched, _BOXES):
            return False
        if kind == QEvent.Type.Polish:
            # Qt focuses a WheelFocus box on the first wheel notch; StrongFocus leaves that to click and Tab.
            if watched.focusPolicy() == Qt.FocusPolicy.WheelFocus:
                watched.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        elif kind == QEvent.Type.Wheel and not watched.hasFocus():
            # An ignored wheel goes on to the parent, so the page scrolls instead.
            event.ignore()
            return True
        return False

    @staticmethod
    def _latin_digits(watched, event) -> bool:
        """An integer box refuses Arabic digits, so a key typed or pasted as one is sent again as Latin."""
        if not _in_spin_box(watched):
            return False
        if event.matches(QKeySequence.StandardKey.Paste):
            pasted = QApplication.clipboard().text()
            latin = pasted.translate(_DIGITS)
            if latin == pasted:
                return False
            edit = watched if isinstance(watched, QLineEdit) else watched.findChild(QLineEdit)
            edit.insert(latin)
            return True
        text = event.text()
        latin = text.translate(_DIGITS)
        if latin == text:
            return False
        key = Qt.Key.Key_0.value + int(latin) if len(latin) == 1 else event.key()
        QApplication.sendEvent(watched, QKeyEvent(QEvent.Type.KeyPress, key, event.modifiers(), latin,
                                                  event.isAutoRepeat(), event.count()))
        return True


def install(app):
    guard = getattr(app, "_morv_spin_guard", None)
    if guard is None:
        guard = SpinGuard(app)
        app._morv_spin_guard = guard
        app.installEventFilter(guard)
    return guard
