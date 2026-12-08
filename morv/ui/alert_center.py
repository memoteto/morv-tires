"""Shared alert presentation and on-demand business notification center."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import business_alerts
from morv.ui.modal import Modal
from morv.ui.widgets import Notice, muted
from morv.ui.alert_feed import feed_for
from morv.ui import icons, tokens

BELL_GAP = 6
MIN_HEIGHT = 240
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

    def set_count(self, count, error=False):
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
        super().__init__("مركز الإشعارات", parent, size="small")
        self.setWindowFlag(Qt.WindowType.Popup, True)
        self.session = session
        self.selected_key = None
        self.selected_alert = None
        self.feed = feed_for(session, parent or self)
        self.rows = QWidget()
        self.rows_layout = QVBoxLayout(self.rows)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(0)
        self.counter = muted("جارٍ تحميل الإشعارات…")
        self.body.addWidget(self.counter)
        self.body.addWidget(self.rows)
        self.body.addStretch(1)
        self.refresh_button = QPushButton("تحديث")
        self.refresh_button.clicked.connect(self.reload)
        self.add_close_footer(self.reject)
        self.add_footer_widget(self.refresh_button)
        self.feed.finished.connect(self._render)
        self.reload()

    def _bell_anchor(self):
        anchor = getattr(self.parentWidget(), "alert_button", None)
        return anchor.mapToGlobal(anchor.rect().bottomLeft()) if anchor is not None else None

    def _limit_height(self) -> None:
        """Never taller than the room under the bell, so the bell stays visible."""
        point, screen = self._bell_anchor(), self.screen()
        if point is not None and screen is not None:
            self.setMaximumHeight(max(MIN_HEIGHT, screen.availableGeometry().bottom() - point.y() - BELL_GAP + 1))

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
        content = max(self.counter.geometry().bottom(), self.rows.geometry().bottom())
        content += 1 + self.body.contentsMargins().bottom()
        chrome = self.header.height() + self.notice.parentWidget().sizeHint().height() + self.footer.sizeHint().height()
        height = min(self.maximumHeight(), chrome + content)
        self.scroll.setMinimumHeight(min(content, height - chrome))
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
        self.feed.refresh()
        if self.feed.busy:
            self.refresh_button.setEnabled(False)

    def _render(self):
        self._clear_rows()
        self.refresh_button.setEnabled(True)
        self.notice.show_message("تعذر تحميل التنبيهات. أعد المحاولة." if self.feed.error else "")
        alerts = self.feed.alerts
        self.counter.setText("تعذر تحميل الإشعارات" if self.feed.error else f"{len(alerts)} تنبيهات قائمة")
        if not alerts and not self.feed.error:
            self.rows_layout.addWidget(muted("لا توجد إشعارات تحتاج إلى إجراء"))
        for alert in alerts:
            row = QWidget()
            outer = QVBoxLayout(row)
            outer.setContentsMargins(0, 0, 0, 0)
            action = QPushButton()
            action.setObjectName("alertRow")
            action.setAccessibleName(_TITLES.get(alert.kind, alert.kind) + " · " + alert_text(alert))
            layout = QHBoxLayout(action)
            icon = QLabel()
            icon.setPixmap(icons.icon('fa6-' + _ICONS[alert.kind], tokens.ICON_PRIMARY, 22).pixmap(22, 22))
            layout.addWidget(icon)
            text = QVBoxLayout()
            title = QLabel(_TITLES.get(alert.kind, alert.kind))
            title.setObjectName("alertTitle")
            text.addWidget(title)
            text.addWidget(alert_notice(alert))
            layout.addLayout(text, 1)
            arrow = QLabel()
            arrow.setPixmap(icons.icon('fa6-chevron-left', tokens.ICON_MUTED, 12).pixmap(12, 12))
            layout.addWidget(arrow)
            for child in action.findChildren(QWidget):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            action.clicked.connect(lambda _checked=False, a=alert: self._open_alert(a))
            outer.addWidget(action)
            self.rows_layout.addWidget(row)
        self.request_content_fit()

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
