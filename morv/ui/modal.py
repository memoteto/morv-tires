"""The one modal window of the app, without an OS title bar."""
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractScrollArea, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QToolButton, QVBoxLayout, QWidget)

from morv.ui import icons, tokens
from morv.ui.widgets import Notice, primary_button


class Modal(QDialog):
    def __init__(self, title: str, parent=None, width: int = 560, *,
                 table_mode: bool = False, height: int = 680, keep_on_screen: bool = True):
        super().__init__(parent)
        self.table_mode = table_mode
        self.keep_on_screen = keep_on_screen
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)   # so the rounded corners show
        self.setObjectName("modal")
        self._drag: QPoint | None = None
        anchor = self.parentWidget().window() if self.parentWidget() else None
        screen = (anchor.screen() if anchor else self.screen()) or QGuiApplication.primaryScreen()
        if screen:                       # never wider than the opening screen
            width = min(width, screen.availableGeometry().width() - 40)
        self.setFixedWidth(width)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        frame = QFrame()
        frame.setObjectName("modalFrame")
        outer.addWidget(frame)
        col = QVBoxLayout(frame)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        self.header = QWidget()
        self.header.setObjectName("modalHeader")
        self.header.setFixedHeight(52)
        h = QHBoxLayout(self.header)
        h.setContentsMargins(18, 0, 10, 0)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("modalTitle")
        self.close_btn = QToolButton()
        self.close_btn.setObjectName("topButton")
        self.close_btn.setIcon(icons.icon("close", tokens.ICON_MUTED, 16))
        self.close_btn.setToolTip("إغلاق (Esc)")
        self.close_btn.clicked.connect(self.reject)
        h.addWidget(self.title_label, 1)
        h.addWidget(self.close_btn)
        col.addWidget(self.header)

        self.scroll = None
        self._content_fit_timer = QTimer(self, singleShot=True, interval=0)
        self._content_fit_timer.timeout.connect(self._refit_visible_content)
        if not table_mode:
            self.scroll = QScrollArea()
            self.scroll.setWidgetResizable(True)
            self.scroll.setFrameShape(QFrame.Shape.NoFrame)
            self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            # Prefers the content size; the maximum height then brings the scrollbar
            self.scroll.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents)
        body_widget = QWidget()
        body_widget.setObjectName("modalBody")
        self.body = QVBoxLayout(body_widget)
        self.body.setContentsMargins(22, 16, 22, 16)
        self.body.setSpacing(12)
        if table_mode:
            # The table scrolls itself; the other body controls must remain stationary.
            col.addWidget(body_widget, 1)
        else:
            self.scroll.setWidget(body_widget)
            col.addWidget(self.scroll, 1)

        self.notice = Notice()
        notice_wrap = QWidget()
        nl = QVBoxLayout(notice_wrap)
        nl.setContentsMargins(22, 0, 22, 8)
        nl.addWidget(self.notice)
        col.addWidget(notice_wrap)

        self.footer = QWidget()
        self.footer.setObjectName("modalFooter")
        self.footer_layout = QHBoxLayout(self.footer)
        self.footer_layout.setContentsMargins(22, 12, 22, 12)
        self.footer_layout.addStretch(1)
        self.footer.hide()
        col.addWidget(self.footer)

        # Use the same opening screen for both dimension limits.
        if screen:
            self.setMaximumHeight(screen.availableGeometry().height() - 60)
        if table_mode:
            self.setFixedHeight(min(height, self.maximumHeight()))
        QShortcut(QKeySequence("Esc"), self, activated=self.reject)

    def add_footer(self, primary_text: str, on_primary, secondary_text: str = "إلغاء") -> QPushButton:
        btn = primary_button(primary_text)
        btn.clicked.connect(on_primary)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=on_primary)
        cancel = QPushButton(secondary_text)
        cancel.clicked.connect(self.reject)
        self.footer_layout.insertWidget(0, btn)
        self.footer_layout.insertWidget(1, cancel)
        self.footer.show()
        return btn

    def add_footer_widget(self, w) -> None:
        self.footer_layout.insertWidget(self.footer_layout.count() - 1, w)
        self.footer.show()

    def _fit_height(self) -> None:
        """Grow to the content up to the screen limit; Qt alone caps a scroll area at 2/3 of the screen."""
        # Size hints, not geometry: a shown window's geometry may not be updated yet
        self.scroll.setMinimumHeight(0)
        chrome = self.sizeHint().height() - self.scroll.sizeHint().height()
        wanted = self.scroll.widget().sizeHint().height()
        self.scroll.setMinimumHeight(max(0, min(wanted, self.maximumHeight() - chrome)))
        self.resize(self.width(), min(self.sizeHint().height(), self.maximumHeight()))

    def request_content_fit(self, *_args) -> None:
        """Opt in after changing visible form content; coalesce layout updates."""
        if not self.table_mode and self.isVisible():
            self._content_fit_timer.start()

    def _refit_visible_content(self) -> None:
        if self.table_mode or not self.isVisible():
            return
        # The scroll area's sizeHint can retain the expanded content height after
        # folding. For an already displayed dialog use the measured non-scroll
        # chrome and the current body hint, not another cached dialog sizeHint.
        center_y = self.frameGeometry().center().y()
        chrome = max(0, self.height() - self.scroll.height())
        self.body.invalidate()
        self.body.activate()
        wanted = self.scroll.widget().sizeHint().height()
        available = self.screen().availableGeometry()
        limit = min(self.maximumHeight(), available.height())
        body_height = max(0, min(wanted, limit - chrome))
        self.scroll.setMinimumHeight(body_height)
        # Clear the previous propagated minimum before applying the explicit target.
        frame_layout = self.scroll.parentWidget().layout()
        frame_layout.invalidate()
        frame_layout.activate()
        self.layout().invalidate()
        self.layout().activate()
        self.resize(self.width(), min(limit, chrome + body_height))
        y = max(available.top(), min(center_y - self.height() // 2,
                                     available.bottom() - self.height() + 1))
        self.move(self.x(), y)

    # ---------- Dragging by the header ----------
    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.header.geometry().contains(e.position().toPoint()):
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._drag is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        self._drag = None
        super().mouseReleaseEvent(e)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not self.table_mode:
            self._fit_height()
        anchor = self.parentWidget().window() if self.parentWidget() else None
        geo = anchor.frameGeometry() if anchor else QGuiApplication.primaryScreen().availableGeometry()
        pos = geo.center() - self.rect().center()
        if self.keep_on_screen:
            available = self.screen().availableGeometry()
            pos.setX(max(available.left(), min(pos.x(), available.right() - self.width() + 1)))
            pos.setY(max(available.top(), min(pos.y(), available.bottom() - self.height() + 1)))
        self.move(pos)


class Confirm(Modal):
    def __init__(self, title: str, text: str, parent=None, danger: bool = False, yes_text: str = "نعم"):
        super().__init__(title, parent, width=460)
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        self.body.addWidget(lbl)
        btn = self.add_footer(yes_text, self.accept, "لا")
        if danger:
            btn.setObjectName("danger")


class Message(Modal):
    def __init__(self, title: str, text: str, parent=None, error: bool = False):
        super().__init__(title, parent, width=460)
        n = Notice()
        n.show_message(text, "error" if error else "success")
        self.body.addWidget(n)
        ok = primary_button("حسنًا")
        ok.clicked.connect(self.accept)
        self.footer_layout.insertWidget(0, ok)
        self.footer.show()


def ask(parent, title: str, text: str, danger: bool = False) -> bool:
    return Confirm(title, text, parent, danger).exec() == QDialog.DialogCode.Accepted


def info(parent, title: str, text: str, error: bool = False) -> None:
    Message(title, text, parent, error).exec()
