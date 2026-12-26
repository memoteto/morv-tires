"""Short, non-blocking notifications attached to an existing application window."""
from PySide6.QtCore import QElapsedTimer, QEvent, Qt, QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QToolButton, QVBoxLayout, QWidget

from morv.ui import icons, tokens


class Toast(QFrame):
    """One transient notification per host; actionable messages use persistent Notice."""

    def __init__(self, host):
        super().__init__(host)
        self.setObjectName("centralToast")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._message = None
        self._section = None                 # the page section that raised the message; leaving it ends the toast
        self._elapsed = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._duration = tokens.LAYOUT["toast_duration_ms"]

        layout = QVBoxLayout(self)
        padding = tokens.LAYOUT["toast_padding"]
        layout.setContentsMargins(padding, padding, padding, padding)
        layout.setSpacing(tokens.LAYOUT["toast_gap"])
        row = QHBoxLayout()
        row.setSpacing(tokens.LAYOUT["toast_gap"])
        self.icon_label = QLabel()
        size = tokens.LAYOUT["toast_icon"]
        self.icon_label.setFixedSize(size, size)
        row.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(tokens.LAYOUT["toast_gap"])
        self.title = QLabel()
        self.title.setObjectName("toastTitle")
        self.details = QLabel()
        self.details.setObjectName("toastDetails")
        for label in (self.title, self.details):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
            text.addWidget(label)
        row.addLayout(text, 1)
        self.close_button = QToolButton()
        self.close_button.setObjectName("toastClose")
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_button.setFixedSize(tokens.LAYOUT["toast_close_size"], tokens.LAYOUT["toast_close_size"])
        self.close_button.setIcon(icons.icon("close", tokens.ICON_MUTED, 16))
        self.close_button.setToolTip("إغلاق الإشعار")
        self.close_button.setAccessibleName("إغلاق الإشعار")
        self.close_button.clicked.connect(self.dismiss)
        row.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setObjectName("toastProgress")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(tokens.LAYOUT["toast_progress_height"])
        layout.addWidget(self.progress)
        for widget in (self, self.icon_label, self.title, self.details, self.progress):
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   # never blocks the fields below
        self.hide()
        host.installEventFilter(self)

    def bind_section(self, section: QWidget | None) -> None:
        """Tie the message to the page section that raised it, so it never follows the user to another screen."""
        if self._section is not None:
            self._section.removeEventFilter(self)
        self._section = section
        if section is not None:
            section.installEventFilter(self)

    def present(self, title: str, details: str = "", level: str = "success") -> None:
        """Display a short success/info message; identical visible messages do not restart."""
        if level not in ("success", "info"):
            raise ValueError("Use a persistent Notice for errors and warnings")
        if not title.strip():
            raise ValueError("Notification title is required")
        message = (title, details, level)
        if self.isVisible() and message == self._message:
            return
        self._message = message
        self.title.setText(title)
        self.details.setText(details)
        self.details.setVisible(bool(details))
        size = tokens.LAYOUT["toast_icon"]
        name = "check" if level == "success" else "chat"
        dark = self.palette().color(QPalette.ColorRole.Base) == QColor(tokens.DARK["surface"])
        colors = tokens.DARK if dark else tokens.LIGHT
        tint = colors["success"] if level == "success" else colors["primary"]
        self.icon_label.setPixmap(icons.icon(name, tint, size).pixmap(size, size))
        for widget in (self, self.progress):
            widget.setProperty("toastLevel", level)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self._duration = tokens.LAYOUT["toast_duration_ms"]
        self.progress.setRange(0, self._duration)
        self.progress.setValue(self._duration)
        if not self.parentWidget().isVisible():
            self.dismiss()
            return
        self._position()
        self.show()
        self.raise_()
        self._elapsed.start()
        self._timer.start(tokens.LAYOUT["toast_tick_ms"])

    def _position(self) -> None:
        host = self.parentWidget()
        margin = tokens.LAYOUT["toast_margin"]
        width = max(1, min(tokens.LAYOUT["toast_width"], host.width() - 2 * margin))
        self.setFixedWidth(width)
        self.layout().activate()
        height = max(self.sizeHint().height(), self.layout().totalHeightForWidth(width))
        self.resize(width, height)
        self.move(margin, max(margin, host.height() - height - margin))      # the low corner: no field or action lives there

    def _tick(self) -> None:
        left = max(0, self._duration - self._elapsed.elapsed())
        self.progress.setValue(left)
        if left == 0:
            self.dismiss()

    def dismiss(self) -> None:
        self.bind_section(None)
        self._timer.stop()
        self._message = None
        self.hide()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        self._message = None
        super().hideEvent(event)

    def eventFilter(self, watched, event) -> bool:
        if watched is self._section and event.type() in (QEvent.Type.Hide, QEvent.Type.Close):
            self.dismiss()
        elif watched is self.parentWidget():
            if event.type() in (QEvent.Type.Hide, QEvent.Type.Close):
                self.dismiss()
            elif event.type() == QEvent.Type.Resize and self.isVisible():
                self._position()
        return super().eventFilter(watched, event)


def notify(parent, title: str, details: str = "", level: str = "success") -> Toast:
    """Reuse the host's single child toast; never create an independent system window."""
    if parent is None:
        raise ValueError("Notification requires a window")
    host = parent.window()
    toast = host.findChild(Toast, "centralToast", Qt.FindChildOption.FindDirectChildrenOnly)
    if toast is None:
        toast = Toast(host)
    toast.present(title, details, level)
    toast.bind_section(_section_of(parent, host))
    return toast


def _section_of(widget, host):
    """The main-window screen (a direct child of its page stack) holding the widget, else None."""
    stack = getattr(host, "stack", None)
    while widget is not None and stack is not None:
        if widget.parentWidget() is stack:
            return widget
        widget = widget.parentWidget()
    return None


def route_message(notice, text: str, level: str = "error") -> None:
    """Success and information go to the central toast; warnings and errors stay in the page's Notice."""
    if level in ("success", "info") and text.strip():
        notify(notice, text, level=level)
    else:
        notice.show_message(text, level)
