"""The one modal window of the app, without an OS title bar."""
from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from shiboken6 import isValid
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractScrollArea, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget)

from morv.ui import icons, tokens
from morv.ui.adaptive_layout import AdaptiveFields
from morv.ui.notifications import notify
from morv.ui.widgets import Notice, activate_button, danger_button, primary_button, section_card


class _ContentFitFilter(QObject):
    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self.parent().request_content_fit()
        return False


class _FocusedEnterFilter(QObject):
    def watch(self, button):
        button.setAutoDefault(False)
        button.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if (event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and watched.hasFocus() and watched.window() is self.parent() and not watched.autoDefault()):
            # An explicit button choice must not become a click on the dialog's default action.
            event.accept()
            if not event.isAutoRepeat():
                activate_button(watched)
            return True
        return False


class Modal(QDialog):
    release_on_close = False

    def __init__(self, title: str, parent=None, width: int | None = None, *,
                 size: str = "medium", table_mode: bool = False, height: int | None = None,
                 keep_on_screen: bool = True):
        widths = {key: tokens.LAYOUT[f"modal_{key}_width"] for key in ("small", "medium", "large")}
        widths["table"] = tokens.LAYOUT["document_dialog_width"]
        widths["print_preview"] = tokens.LAYOUT["print_preview_width"]
        if size not in widths:
            raise ValueError(f"Unknown modal size: {size}")
        super().__init__(parent)
        self._focused_enter_filter = _FocusedEnterFilter(self)
        self.table_mode = table_mode = table_mode or size in ("table", "print_preview")
        self._preferred_width = widths[size] if width is None else width
        height_key = "print_preview_height" if size == "print_preview" else "document_dialog_height"
        self._preferred_height = tokens.LAYOUT[height_key] if height is None else height
        self._watched_screen = None
        self._screen_connected = False
        self.keep_on_screen = keep_on_screen
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)   # so the rounded corners show
        self.setObjectName("modal")
        self._drag: QPoint | None = None
        anchor = self.parentWidget().window() if self.parentWidget() else None
        screen = (anchor.screen() if anchor else self.screen()) or QGuiApplication.primaryScreen()
        self.setFixedWidth(self._preferred_width)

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
        self._content_filter = _ContentFitFilter(self)
        body_widget.installEventFilter(self._content_filter)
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
        # A notice changes the fixed chrome, not the scroll body's layout.
        # Observe its own layout requests without watching the frame that
        # _refit_visible_content invalidates itself.
        notice_wrap.installEventFilter(self._content_filter)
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

        self._apply_screen_limits(screen)
        QShortcut(QKeySequence("Esc"), self, activated=self.reject)

    def exec(self):
        try:
            return super().exec()
        finally:
            if self.release_on_close:
                self.deleteLater()

    def _apply_screen_limits(self, screen) -> None:
        if screen is None:
            return
        available = screen.availableGeometry()
        self.setFixedWidth(max(1, min(self._preferred_width,
                                     available.width() - tokens.LAYOUT["modal_screen_margin_x"])))
        limit = max(1, available.height() - tokens.LAYOUT["modal_screen_margin_y"])
        if self.table_mode:
            self.setFixedHeight(min(self._preferred_height, limit))
        else:
            self.setMaximumHeight(limit)

    def set_table_content_size(self, width, height):
        if not self.table_mode:
            raise ValueError('Table content sizing requires a table modal')
        if (width, height)==(self._preferred_width, self._preferred_height):
            return
        center = self.frameGeometry().center()
        self._preferred_width, self._preferred_height = width, height
        self._apply_screen_limits(self.screen())
        if self.isVisible():
            self.move(center-self.rect().center())
            self._clamp_position()

    def set_form_size(self, size: str) -> None:
        if self.table_mode or size not in ("small", "medium", "large"):
            raise ValueError(f"Unknown form modal size: {size}")
        center_x = self.frameGeometry().center().x()
        self._preferred_width = tokens.LAYOUT[f"modal_{size}_width"]
        self._apply_screen_limits(self.screen())
        if self.isVisible():
            self.move(center_x - self.width() // 2, self.y())
            self._clamp_position()
            self.request_content_fit()

    def _screen_changed(self, screen) -> None:
        if screen is None:
            return
        if self._watched_screen is not screen:
            if self._watched_screen is not None:
                self._watched_screen.availableGeometryChanged.disconnect(self._screen_geometry_changed)
            self._watched_screen = screen
            screen.availableGeometryChanged.connect(self._screen_geometry_changed)
        self._apply_screen_limits(screen)
        if self.isVisible():
            if not self.table_mode:
                self._refit_visible_content()
            self._clamp_position()

    def _screen_geometry_changed(self, _geometry) -> None:
        self._screen_changed(self.screen())

    def _clamp_position(self) -> None:
        if self.keep_on_screen and self.screen():
            available = self.screen().availableGeometry()
            self.move(max(available.left(), min(self.x(), available.right() - self.width() + 1)),
                      max(available.top(), min(self.y(), available.bottom() - self.height() + 1)))

    def add_footer(self, primary_text: str, on_primary, secondary_text: str = "إلغاء", *,
                   danger: bool = False) -> QPushButton:
        btn = danger_button(primary_text) if danger else primary_button(primary_text)
        btn.clicked.connect(on_primary)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=lambda: activate_button(btn))
        cancel = QPushButton(secondary_text)
        self._focused_enter_filter.watch(cancel)
        self.cancel_btn = cancel
        cancel.clicked.connect(self.reject)
        self.footer_layout.insertWidget(0, btn)
        self.footer_layout.insertWidget(1, cancel)
        self.footer.show()
        return btn

    def add_close_footer(self, on_close=None, *, text: str = "إغلاق", primary=True) -> QPushButton:
        btn = primary_button(text) if primary else QPushButton(text)
        btn.clicked.connect(self.accept if on_close is None else on_close)
        self.add_footer_widget(btn)
        return btn

    def show_missing(self, widget, text: str) -> None:
        """Shows what is missing and scrolls that control into view."""
        self.notice.show_message(text)
        if self.scroll is not None:
            # The notice shrinks the scroll area a moment later, so the control is brought into view after that
            QTimer.singleShot(0, lambda: self._reveal(widget))
            QTimer.singleShot(80, lambda: self._reveal(widget))
        widget.setFocus()

    def _reveal(self, widget) -> None:
        if self.scroll is not None and isValid(widget):
            self.scroll.ensureWidgetVisible(widget)

    def notify(self, title: str, details: str = "", level: str = "success"):
        """Show a short non-blocking notification without changing the fixed notice."""
        return notify(self, title, details, level)

    def add_footer_widget(self, w, *, trailing=False) -> None:
        if trailing:
            self.footer_layout.addWidget(w)
        else:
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

    def fit_wrapped_text(self) -> None:
        """Give each wrapped label its height at the real width; sizeHint under-reports it."""
        if self.table_mode:
            return
        self.layout().activate()
        self.scroll.widget().layout().activate()
        for lbl in self.scroll.widget().findChildren(QLabel):
            if lbl.wordWrap() and lbl.width() > 0:
                lbl.setMinimumHeight(max(lbl.minimumHeight(), lbl.heightForWidth(lbl.width())))
        self.request_content_fit()

    def request_content_fit(self, *_args) -> None:
        """Coalesce content changes; retained for existing explicit callers."""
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
        # Content changes already invalidate this layout; invalidating it here
        # emits another LayoutRequest and keeps the zero-delay timer running.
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
        for button in self.findChildren(QPushButton):
            if (button.window() is self and button.autoDefault() and not button.isDefault()
                    and not self.footer.isAncestorOf(button)):
                self._focused_enter_filter.watch(button)
        super().showEvent(e)
        self._screen_changed(self.screen())
        if not self._screen_connected and self.windowHandle():
            self.windowHandle().screenChanged.connect(self._screen_changed)
            self._screen_connected = True
        if not self.table_mode:
            self._fit_height()
        anchor = self.parentWidget().window() if self.parentWidget() else None
        geo = anchor.frameGeometry() if anchor else self.screen().availableGeometry()
        pos = geo.center() - self.rect().center()
        self.move(pos)
        self._clamp_position()


class SectionedFormModal(Modal):
    def __init__(self, title, parent=None, *, basic_icon, details_title="البيانات الإضافية",
                 details_icon="phone"):
        super().__init__(title, parent, size="medium")
        self.basic_card, self.basic_fields, _ = section_card("البيانات الأساسية", basic_icon, compact=True)
        self.extra_card, extra_layout, _ = section_card(details_title, details_icon, compact=True)
        self.more = QCheckBox(f"إظهار {details_title}")
        self.more_box = QWidget()
        self.detail_fields = QVBoxLayout(self.more_box)
        self.detail_fields.setContentsMargins(0, 0, 0, 0)
        self.detail_fields.setSpacing(tokens.LAYOUT["compact_card_spacing"])
        self.more_box.hide()
        extra_layout.addWidget(self.more_box)
        extra_layout.addStretch(1)

    def finish_sections(self, *, expanded=False):
        self.basic_fields.addWidget(self.more)
        self.basic_fields.addStretch(1)
        layout = tokens.LAYOUT
        panel_minimum = 2 * layout["form_field_min"] + layout["pane_gap"] + 2 * layout["compact_card_padding_x"]
        self.sections = AdaptiveFields([self.basic_card, self.extra_card], minimum_width=panel_minimum)
        self.body.addWidget(self.sections)
        self.extra_card.hide()
        self.more.toggled.connect(self._toggle_details)
        self.more.setChecked(bool(expanded))

    def _toggle_details(self, expanded: bool) -> None:
        self.more_box.setVisible(expanded)
        self.extra_card.setVisible(expanded)
        self.set_form_size("large" if expanded else "medium")


class Confirm(Modal):
    def __init__(self, title: str, text: str, parent=None, danger: bool = False, yes_text: str = "نعم",
                 alternative=None):
        super().__init__(title, parent, size="small")
        lbl = QLabel(text)
        lbl.setTextFormat(Qt.TextFormat.PlainText)
        lbl.setWordWrap(True)
        # A wrapped label's sizeHint is shorter than its height at the real width (measured 84 vs 105 px).
        lbl.setMinimumHeight(lbl.heightForWidth(self.width() - 44))
        self.body.addWidget(lbl)
        yes = self.add_footer(yes_text, self.accept, "لا", danger=danger)
        if alternative is not None:
            label, action = alternative
            other = QPushButton(label)
            other.setAutoDefault(False)
            other.clicked.connect(lambda: self.accept() if action() else None)
            self.add_footer_widget(other)
        if danger:
            yes.setAutoDefault(False)
            self.cancel_btn.setAutoDefault(True)
            for widget in (self, yes, self.cancel_btn, self.close_btn):
                widget.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # Native Qt may keep Yes as its default; Return must always reject a dangerous confirmation.
            event.accept()
            self.reject()
            return True
        return super().eventFilter(watched, event)


class Message(Modal):
    def __init__(self, title: str, text: str, parent=None, error: bool = False):
        super().__init__(title, parent, size="small")
        n = Notice()
        n.show_message(text, "error" if error else "success")
        self.body.addWidget(n)
        self.add_close_footer(text="حسنًا")


def ask(parent, title: str, text: str, danger: bool = False, alternative=None) -> bool:
    """True for yes; an optional alternative (label, action) also answers True once its action succeeds."""
    dialog = Confirm(title, text, parent, danger, alternative=alternative)
    try:
        return dialog.exec() == QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()


def info(parent, title: str, text: str, error: bool = False) -> None:
    dialog = Message(title, text, parent, error)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
