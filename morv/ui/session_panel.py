"""Sidebar session area: user identity, logout, theme switch and the backup status LED."""
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QRadialGradient
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QMenu, QToolButton, QVBoxLayout, QWidget

from morv.ui import icons

BUTTON_SIZE = 34
ICON_SIZE = 18
LED_DIAMETER = 12
TOP, TIGHT_TOP, BOTTOM = 8, 4, 4
ROOT_SPACING, GRID_SPACING, SEPARATOR_HEIGHT = 6, 4, 1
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
    """Four layouts: expanded/collapsed sidebar, each full or compact when the sidebar is too short."""

    def __init__(self, display_name: str, role: str, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionPanel")
        self.identity = f"{display_name} · {role}"
        self.collapsed = False
        self.compact = False
        self.root = QVBoxLayout(self)
        self.root.setSpacing(ROOT_SPACING)
        self.separator = QFrame()
        self.separator.setObjectName("sideSeparator")
        self.separator.setFixedHeight(SEPARATOR_HEIGHT)
        self.root.addWidget(self.separator)
        self.avatar = QLabel()
        self.avatar.setObjectName("sessionAvatar")
        self.avatar.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar.setToolTip(self.identity)
        self.avatar.setAccessibleName(self.identity)
        self.texts = QWidget()
        col = QVBoxLayout(self.texts)
        col.setContentsMargins(6, 0, 6, 0)
        col.setSpacing(0)
        self.name_label = QLabel(display_name)
        self.name_label.setObjectName("sessionName")
        self.role_label = QLabel(role)
        self.role_label.setObjectName("sessionRole")
        col.addWidget(self.name_label)
        col.addWidget(self.role_label)
        self.logout_button = _button("sessionButton", self)
        self.theme_button = _button("sessionButton", self)
        self.backup_led = StatusLed(self)
        self.user_menu_button = _button("sessionButton", self)
        self.user_menu_button.setToolTip(self.identity)
        self.user_menu_button.setAccessibleName(self.identity)
        self.user_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.user_menu = QMenu(self.user_menu_button)
        self.user_menu.addAction(self.identity).setEnabled(False)
        self.user_menu.addSeparator()
        self.theme_action = self.user_menu.addAction("تبديل المظهر", self.theme_button.click)
        self.logout_action = self.user_menu.addAction("تسجيل الخروج", self.logout_button.click)
        self.user_menu_button.setMenu(self.user_menu)
        self.action_buttons = (self.logout_button, self.theme_button, self.backup_led)
        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(GRID_SPACING)
        self.root.addLayout(self.grid)
        self.set_layout(False, False)

    def set_layout(self, collapsed: bool, compact: bool) -> None:
        """Expanded rows start at the right edge (the grid mirrors under RTL); collapsed stacks in one column."""
        self.collapsed, self.compact = collapsed, compact
        for w in (self.avatar, self.texts, self.user_menu_button, *self.action_buttons):
            self.grid.removeWidget(w)
        centre = Qt.AlignmentFlag.AlignHCenter if collapsed else Qt.AlignmentFlag.AlignLeading
        shown = set(self.action_buttons)
        if collapsed and compact:
            shown = {self.user_menu_button, self.backup_led}
            places = ((self.user_menu_button, 0, 0), (self.backup_led, 1, 0))
        elif collapsed:
            shown |= {self.avatar}
            places = ((self.avatar, 0, 0), (self.logout_button, 1, 0), (self.theme_button, 2, 0),
                      (self.backup_led, 3, 0))
        elif compact:
            shown |= {self.avatar}
            places = ((self.avatar, 0, 0), (self.logout_button, 0, 1), (self.theme_button, 0, 2),
                      (self.backup_led, 0, 3))
        else:
            shown |= {self.avatar, self.texts}
            places = ((self.avatar, 0, 0), (self.logout_button, 1, 0), (self.theme_button, 1, 1),
                      (self.backup_led, 1, 2))
        for w, row, column in places:
            self.grid.addWidget(w, row, column, centre)
        if not collapsed and not compact:
            self.grid.addWidget(self.texts, 0, 1, 1, 3)
        for w in (self.avatar, self.texts, self.user_menu_button, *self.action_buttons):
            w.setVisible(w in shown)
        for column in range(5):
            self.grid.setColumnStretch(column, 0)
        if not collapsed:
            self.grid.setColumnStretch(4 if compact else 3, 1)
        self.separator.setVisible(not (collapsed and compact))
        top = TIGHT_TOP if collapsed and compact else TOP
        self.root.setContentsMargins(8 if collapsed else 12, top, 8 if collapsed else 12, BOTTOM)

    def height_for(self, collapsed: bool, compact: bool) -> int:
        """Layout height from the fixed button size and the current text height; no live layout is touched."""
        pinned = collapsed and compact
        rows = {(False, False): max(BUTTON_SIZE, self.texts.sizeHint().height()) + GRID_SPACING + BUTTON_SIZE,
                (False, True): BUTTON_SIZE,
                (True, False): 4 * BUTTON_SIZE + 3 * GRID_SPACING,
                (True, True): 2 * BUTTON_SIZE + GRID_SPACING}[(collapsed, compact)]
        return (TIGHT_TOP if pinned else TOP) + BOTTOM + rows + (0 if pinned else SEPARATOR_HEIGHT + ROOT_SPACING)

    def set_icons(self, dark: bool, colors: dict) -> None:
        tint = colors["side_text"]
        self.avatar.setPixmap(icons.icon("user", tint, 22).pixmap(22, 22))
        self.user_menu_button.setIcon(icons.icon("user", tint, ICON_SIZE))
        self.logout_button.setIcon(icons.icon("logout", tint, ICON_SIZE))
        self.theme_button.setIcon(icons.icon("sun" if dark else "moon", tint, ICON_SIZE))
