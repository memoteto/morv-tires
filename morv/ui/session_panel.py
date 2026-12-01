"""Sidebar session area: user identity, logout, theme switch and the backup status LED."""
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QRadialGradient
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from morv.ui import icons

BUTTON_SIZE = 34
ICON_SIZE = 18
LED_DIAMETER = 12
LED_STATES = {"ok": "success", "warn": "warn", "danger": "danger", None: "muted"}


class StatusLed(QToolButton):
    """A static lamp: colour comes from the backup level, the text carries the meaning."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionButton")
        self.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.level: str | None = None
        self.colors: dict = {}

    def set_state(self, level: str | None, lines: tuple[str, ...], colors: dict) -> None:
        self.level, self.colors = level, colors
        self.setToolTip("\n".join(lines))
        self.setAccessibleName(lines[0])
        self.update()

    def recolor(self, colors: dict) -> None:
        self.colors = colors
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self.colors:
            return
        color = QColor(self.colors[LED_STATES[self.level]])
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(self.width() / 2, self.height() / 2)
        if self.level is not None:
            glow = QRadialGradient(center, LED_DIAMETER * 1.1)
            soft = QColor(color)
            soft.setAlpha(90)
            clear = QColor(color)
            clear.setAlpha(0)
            glow.setColorAt(0.4, soft)
            glow.setColorAt(1.0, clear)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(center, LED_DIAMETER * 1.1, LED_DIAMETER * 1.1)
        p.setBrush(color)
        p.drawEllipse(QRectF(center.x() - LED_DIAMETER / 2, center.y() - LED_DIAMETER / 2, LED_DIAMETER, LED_DIAMETER))


def _button(name: str, parent) -> QToolButton:
    b = QToolButton(parent)
    b.setObjectName(name)
    b.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
    b.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


class SessionPanel(QWidget):
    def __init__(self, display_name: str, role: str, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionPanel")
        self.identity = f"{display_name} · {role}"
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 4)
        root.setSpacing(6)
        line = QFrame()
        line.setObjectName("sideSeparator")
        line.setFixedHeight(1)
        root.addWidget(line)
        self.user_row = QHBoxLayout()
        self.user_row.setSpacing(10)
        self.avatar = QLabel()
        self.avatar.setObjectName("sessionAvatar")
        self.avatar.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar.setToolTip(self.identity)
        self.avatar.setAccessibleName(self.identity)
        self.texts = QWidget()
        col = QVBoxLayout(self.texts)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.name_label = QLabel(display_name)
        self.name_label.setObjectName("sessionName")
        self.role_label = QLabel(role)
        self.role_label.setObjectName("sessionRole")
        col.addWidget(self.name_label)
        col.addWidget(self.role_label)
        self.user_row.addWidget(self.avatar)
        self.user_row.addWidget(self.texts, 1)
        root.addLayout(self.user_row)
        self.actions = QGridLayout()
        self.actions.setContentsMargins(0, 0, 0, 0)
        self.actions.setSpacing(4)
        self.logout_button = _button("sessionButton", self)
        self.theme_button = _button("sessionButton", self)
        self.backup_led = StatusLed(self)
        self.action_buttons = (self.logout_button, self.theme_button, self.backup_led)
        root.addLayout(self.actions)
        self.set_collapsed(False)

    def set_collapsed(self, collapsed: bool) -> None:
        """Expanded: one row, first button at the right (the grid mirrors under RTL); collapsed: one column."""
        self.texts.setVisible(not collapsed)
        centre = Qt.AlignmentFlag.AlignHCenter if collapsed else Qt.AlignmentFlag.AlignLeading
        for i, b in enumerate(self.action_buttons):
            self.actions.removeWidget(b)
            self.actions.addWidget(b, i if collapsed else 0, 0 if collapsed else i, centre)
        self.actions.setColumnStretch(len(self.action_buttons), 0 if collapsed else 1)
        self.user_row.setAlignment(self.avatar, centre)

    def set_icons(self, dark: bool, colors: dict) -> None:
        tint = colors["side_text"]
        self.avatar.setPixmap(icons.icon("user", tint, 22).pixmap(22, 22))
        self.logout_button.setIcon(icons.icon("logout", tint, ICON_SIZE))
        self.theme_button.setIcon(icons.icon("sun" if dark else "moon", tint, ICON_SIZE))
