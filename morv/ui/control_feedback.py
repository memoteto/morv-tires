"""Central, paint-only feedback for push and tool buttons."""
from PySide6.QtCore import QEasingCurve, QEvent, QObject, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QToolButton, QWidget

HOVER_DURATION_MS = 150
_PRIMARY = {"primary", "primaryLarge", "qaMain"}
_DANGER = {"danger", "dangerLink"}


class ButtonHighlight(QWidget):
    """A mouse-transparent child; only its outline is animated, never the layout."""
    def __init__(self, button, controller):
        super().__init__(button)
        self.controller = controller
        self.level = 0.0
        self.keyboard_focus = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(HOVER_DURATION_MS)
        self.animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self.animation.valueChanged.connect(self._set_level)
        self.animation.finished.connect(self._visibility)
        self.hide()

    def _set_level(self, value):
        self.level = float(value)
        self.update()

    def _visibility(self):
        if self.level == 0.0 and not self.keyboard_focus:
            self.hide()

    def sync_geometry(self):
        self.setGeometry(self.parentWidget().rect())

    def hover(self, active):
        self.animation.stop()
        target = float(active)
        if target == self.level:
            self._visibility()
            return
        self.sync_geometry()
        self.show()
        self.raise_()
        self.animation.setStartValue(self.level)
        self.animation.setEndValue(target)
        self.animation.start()

    def focus(self, active):
        self.keyboard_focus = active
        if active:
            self.sync_geometry()
            self.show()
            self.raise_()
        elif self.animation.state() != QVariantAnimation.State.Running:
            self._visibility()
        self.update()

    def reset(self):
        self.animation.stop()
        self.level = 0.0
        self.keyboard_focus = False
        self.hide()

    def paintEvent(self, event):
        button = self.parentWidget()
        if not button.isEnabled():
            return
        name = button.objectName()
        t = self.controller.colors
        key = ("on_primary" if name in _PRIMARY else
               "danger" if name in _DANGER else
               "success" if name == "success" else "primary")
        color = QColor(t[key])
        color.setAlphaF(0.95 if self.keyboard_focus else self.level * 0.65)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color, 2.0 if self.keyboard_focus else 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        rect = QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -2.0)
        if not rect.isEmpty():
            radius = min(6.0, rect.width() / 2, rect.height() / 2)
            painter.drawRoundedRect(rect, radius, radius)


class ControlFeedback(QObject):
    """One application filter; no running animation on idle buttons."""
    def __init__(self, app, colors):
        super().__init__(app)
        self.colors = colors

    def _highlight(self, button):
        highlight = button.findChild(ButtonHighlight)
        return highlight if highlight is not None else ButtonHighlight(button, self)

    @staticmethod
    def _restore_cursor(button):
        if getattr(button, "_morv_feedback_cursor", False):
            if button.cursor().shape() == Qt.CursorShape.PointingHandCursor:
                button.unsetCursor()
            button._morv_feedback_cursor = False

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind not in (QEvent.Type.Enter, QEvent.Type.Leave, QEvent.Type.FocusIn,
                        QEvent.Type.FocusOut, QEvent.Type.Hide, QEvent.Type.Resize,
                        QEvent.Type.EnabledChange):
            return False
        if not isinstance(watched, (QPushButton, QToolButton)):
            return False
        highlight = watched.findChild(ButtonHighlight)
        if kind == QEvent.Type.Hide or not watched.isEnabled():
            self._restore_cursor(watched)
            if highlight is not None:
                highlight.reset()
        elif kind == QEvent.Type.Enter:
            if not watched.testAttribute(Qt.WidgetAttribute.WA_SetCursor):
                watched.setCursor(Qt.CursorShape.PointingHandCursor)
                watched._morv_feedback_cursor = True
            self._highlight(watched).hover(True)
        elif kind == QEvent.Type.Leave:
            self._restore_cursor(watched)
            if highlight is not None:
                highlight.hover(False)
        elif kind == QEvent.Type.FocusIn:
            if event.reason() in (Qt.FocusReason.TabFocusReason,
                                  Qt.FocusReason.BacktabFocusReason,
                                  Qt.FocusReason.ShortcutFocusReason):
                self._highlight(watched).focus(True)
        elif kind == QEvent.Type.FocusOut and highlight is not None:
            highlight.focus(False)
        elif kind == QEvent.Type.Resize and highlight is not None:
            highlight.sync_geometry()
        return False


def install(app, colors):
    controller = getattr(app, "_morv_control_feedback", None)
    if controller is None:
        controller = ControlFeedback(app, colors)
        app._morv_control_feedback = controller
        app.installEventFilter(controller)
    else:
        controller.colors = colors
    return controller
