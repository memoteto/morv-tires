"""Shared alert presentation and on-demand business notification center."""
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import business_alerts
from morv.ui.modal import Modal
from morv.ui.widgets import Notice, muted
from morv.ui.alert_feed import feed_for
from morv.ui import icons, theme, tokens

BELL_GAP = tokens.LAYOUT['alert_popup_gap']
ALERT_LEVEL = {"bad": "error", "warn": "warn", "ok": "success"}


def alert_text(a) -> str:
    if a.kind == "whatsapp_reminders":
        return "عقد واحد مؤهل للتذكير" if a.count == 1 else f"{ltr(str(a.count))} عقود مؤهلة للتذكير"
    if a.kind == "late":
        return f"{a.count} عقود متأخرة · {ltr(fmt(a.amount))} — {a.detail}"
    if a.kind == "due_today":
        head = "قسط مستحق اليوم" if a.count == 1 else f"{a.count} أقساط مستحقة اليوم"
        tail = f" · {a.detail}" if a.detail else ""
        return f"{head} · {ltr(fmt(a.amount))}{tail}"
    if a.kind == "old_dot":
        head = "إطار عمره 3 سنوات فأكثر" if a.count == 1 else f"{a.count} إطارات عمرها 3 سنوات فأكثر"
        return f"{head} — {a.detail}" if a.detail else head
    if a.kind == "safe_count":
        when = "لم تُجرد الخزنة بعد" if a.count < 0 else f"مضت {a.count} أيام على آخر جرد للخزنة"
        return f"{when} · رصيدها {ltr(fmt(a.amount))}"
    if a.kind in ('interest', 'supplier_due', 'credit_due'):
        return f'{a.detail} · {ltr(fmt(a.amount))}'
    return a.detail

def alert_notice(alert):
    notice = Notice()
    notice.setTextFormat(Qt.TextFormat.PlainText)
    notice.show_message(alert_text(alert), ALERT_LEVEL[alert.tone])
    return notice


class NotificationBell(QToolButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("topButton")
        self.setIconSize(QSize(18, 18))
        self.badge = QLabel(self)
        self.badge.setObjectName("alertBadge")
        self.badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setFixedSize(22, 18)
        self.badge.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.badge.move(self.width() - self.badge.width(), 0)

    def set_count(self, count, error=False, *, urgent=False):
        self.badge.setProperty("alertTone", "bad" if error or urgent else "warn")
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)
        self.badge.setText("!" if error else str(count))
        self.badge.setVisible(error or count > 0)
        self.setAccessibleName("تعذر تحميل الإشعارات" if error else f"مركز الإشعارات · {count}")


_TITLES = {"whatsapp_reminders": "تذكيرات واتساب اليوم", "late": "أقساط متأخرة", "due_today": "أقساط اليوم", "old_dot": "إطارات قديمة",
           "safe_count": "جرد الخزنة", "backup": "النسخ الاحتياطي", "cash_close": "الإقفال اليومي",
           "period_lock": "قفل الفترة المالية", "interest": "مراجعة فوائد التقسيط",
           "low_stock": "نقص المخزون", "supplier_due": "مستحقات الموردين", "credit_due": "مديونيات العملاء"}
_ICONS = {"whatsapp_reminders": "whatsapp", "late": "clock", "due_today": "calendar", "old_dot": "circle-dot", "safe_count": "vault",
          "backup": "shield-halved", "cash_close": "cash-register", "period_lock": "lock", "interest": "percent",
          "low_stock": "boxes-stacked", "supplier_due": "truck", "credit_due": "users"}


class AlertCenter(Modal):
    def __init__(self, session, parent=None):
        super().__init__("الإشعارات", parent, width=tokens.LAYOUT["alert_popup_width"])
        self.setWindowFlag(Qt.WindowType.Popup, True)
        self.session = session
        self.selected_key = None
        self.selected_alert = None
        self.feed = feed_for(session, parent or self)
        self.rows = QWidget()
        self.rows_layout = QVBoxLayout(self.rows)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(0)
        self._rendered = None
        self._actions = {}
        self._scroll_value = 0
        self._restore_timer = QTimer(self, singleShot=True, interval=0)
        self._restore_timer.timeout.connect(self._restore_scroll)
        self.counter = muted("جارٍ تحميل الإشعارات…")
        self.counter.setWordWrap(True)
        self.body.setContentsMargins(12, tokens.LAYOUT["alert_padding"], 12, tokens.LAYOUT["alert_padding"])
        self.body.setSpacing(4)
        self.body.addWidget(self.counter)
        self.body.addWidget(self.rows)
        self.body.addStretch(1)
        self.refresh_button = QToolButton()
        self.refresh_button.setObjectName("topButton")
        self.refresh_button.setIcon(icons.icon("fa6-rotate", theme.current_colors()["muted"], 16))
        self.refresh_button.setToolTip("تحديث الإشعارات")
        self.refresh_button.setAccessibleName("تحديث الإشعارات")
        self.refresh_button.clicked.connect(self.reload)
        self.close_btn.setIcon(icons.icon("fa6-xmark", theme.current_colors()["muted"], 16))
        self.header.layout().insertWidget(1, self.refresh_button)
        self.feed.finished.connect(self._render)
        if self.feed.loaded:
            self._render()
        self.reload()

    def _bell_anchor(self):
        anchor = getattr(self.parentWidget(), "alert_button", None)
        return anchor.mapToGlobal(anchor.rect().bottomLeft()) if anchor is not None else None

    def _limit_height(self) -> None:
        """Never taller than the room under the bell, so the bell stays visible."""
        point, screen = self._bell_anchor(), self.screen()
        if point is not None and screen is not None:
            available = screen.availableGeometry()
            room = available.bottom() - point.y() - BELL_GAP + 1
            # If the bell is near the bottom, use the available screen instead.
            self.setMaximumHeight(max(1, min(available.height(), room if room >= 180 else available.height())))

    def _anchor(self) -> None:
        point = self._bell_anchor()
        if point is not None:
            self.move(point.x(), point.y() + BELL_GAP)
            self._clamp_position()

    def _fit_to_rows(self) -> None:
        """Size to the laid-out rows; the shared fit trusts word-wrap hints that are taller than the rows."""
        if not self.isVisible():
            return
        self._limit_height()
        self.layout().activate()
        self.body.activate()
        content = self.rows.geometry().bottom() + 1 + self.body.contentsMargins().bottom()
        chrome = self.header.height() + self.notice.parentWidget().sizeHint().height()
        height = min(self.maximumHeight(), chrome + content)
        self.scroll.setMinimumHeight(max(0, min(content, height - chrome)))
        self.scroll.parentWidget().layout().invalidate()
        self.layout().invalidate()
        self.layout().activate()
        self.resize(self.width(), height)
        self._anchor()

    def _fit_height(self) -> None:
        self._fit_to_rows()

    def _refit_visible_content(self) -> None:
        self._fit_to_rows()

    def showEvent(self, event):
        self._limit_height()
        super().showEvent(event)
        self._anchor()

    def _clear_rows(self):
        while self.rows_layout.count():
            widget = self.rows_layout.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()

    def reload(self):
        self.refresh_button.setEnabled(False)
        self.feed.refresh()
        if self.feed.busy:
            self.counter.setText("جارٍ تحديث الإشعارات…" if self.feed.loaded else "جارٍ تحميل الإشعارات…")
            self.counter.show()

    def _restore_scroll(self):
        self.scroll.verticalScrollBar().setValue(self._scroll_value)

    def _render(self):
        self.refresh_button.setEnabled(True)
        alerts = self.feed.alerts
        state = alerts, self.feed.error
        self.counter.setText("تعذر تحميل الإشعارات. أعد المحاولة." if self.feed.error else
                             "لا توجد إشعارات تحتاج إلى إجراء" if not alerts else "")
        self.counter.setVisible(bool(self.counter.text()))
        self.title_label.setText("الإشعارات" if self.feed.error else f"الإشعارات · {len(alerts)}")
        if self._rendered == state:
            self.request_content_fit()
            return
        self.notice.show_message("تعذر تحميل التنبيهات. أعد المحاولة." if self.feed.error else "")
        if self.feed.error:
            self.counter.hide()
        self._scroll_value = self.scroll.verticalScrollBar().value()
        focused = next((kind for kind, action in self._actions.items() if action.hasFocus()), None)
        self._clear_rows()
        self._actions = {}
        self._rendered = state
        previous = None
        for alert in alerts:
            group = "bad" if alert.tone == "bad" else "warn"
            if previous != group:
                count = sum((a.tone == "bad") == (group == "bad") for a in alerts)
                label = QLabel(f"{'تحتاج اهتمامًا عاجلًا' if group == 'bad' else 'متابعة الأعمال'} · {count}")
                label.setObjectName("alertGroup")
                label.setProperty("alertTone", group)
                self.rows_layout.addWidget(label)
                previous = group
            row = QWidget()
            outer = QVBoxLayout(row)
            outer.setContentsMargins(0, 0, 0, 0)
            action = QPushButton()
            action.setObjectName("alertRow")
            action.setProperty("alertTone", group)
            self._actions[alert.kind] = action
            action.setAccessibleName(_TITLES.get(alert.kind, alert.kind) + " · " + alert_text(alert))
            layout = QHBoxLayout(action)
            icon = QLabel()
            colors = theme.current_colors()
            size = tokens.LAYOUT["alert_icon_size"]
            icon.setPixmap(icons.icon("fa6-" + _ICONS[alert.kind],
                                     colors["danger" if group == "bad" else "warn"], size).pixmap(size, size))
            layout.addWidget(icon)
            text = QVBoxLayout()
            text.setSpacing(2)
            title = QLabel(_TITLES.get(alert.kind, alert.kind))
            title.setObjectName("alertTitle")
            title.setWordWrap(True)
            title.setTextFormat(Qt.TextFormat.PlainText)
            text.addWidget(title)
            detail_text = alert_text(alert)
            if alert.kind in ("late", "due_today", "safe_count", "interest", "supplier_due", "credit_due"):
                amount_text = ltr(fmt(alert.amount))
                # Preserve the full accessible description, but separate the financial value visually.
                if alert.kind == "safe_count":
                    detail_text = detail_text.removesuffix(" · رصيدها " + amount_text)
                    amount_text = "رصيد الخزنة: " + amount_text
                else:
                    detail_text = detail_text.replace(" · " + amount_text, "", 1)
                amount = QLabel(amount_text + " ج.م")
                amount.setObjectName("alertAmount")
                amount.setTextFormat(Qt.TextFormat.PlainText)
                amount.setWordWrap(True)
                text.addWidget(amount)
            detail = muted(detail_text)
            detail.setTextFormat(Qt.TextFormat.PlainText)
            detail.setWordWrap(True)
            text.addWidget(detail)
            layout.addLayout(text, 1)
            arrow = QLabel()
            arrow.setPixmap(icons.icon('fa6-chevron-left', tokens.ICON_MUTED, 12).pixmap(12, 12))
            layout.addWidget(arrow)
            for child in action.findChildren(QWidget):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            action.clicked.connect(lambda _checked=False, a=alert: self._open_alert(a))
            outer.addWidget(action)
            self.rows_layout.addWidget(row)
        if focused in self._actions:
            self._actions[focused].setFocus()
        self.request_content_fit()
        self._restore_timer.start()

    def _open_alert(self, alert):
        if business_alerts.allowed(self.session.con, self.session.user, alert.kind):
            self.selected_alert = alert
            self._open(alert.nav_key)
        else:
            self.reload()

    def _open(self, key):
        kind = self.selected_alert.kind if self.selected_alert else None
        if business_alerts.can_open(self.session.con, self.session.user, key, kind=kind):
            self.selected_key = key
            self.accept()
        else:
            self.reload()
