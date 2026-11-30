"""Shared alert presentation and on-demand business notification center."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import business_alerts
from morv.ui.modal import Modal
from morv.ui.widgets import Notice, muted, primary_button
from morv.ui.workers import run_async

ALERT_LEVEL = {"bad": "error", "warn": "warn", "ok": "success"}


def alert_text(a) -> str:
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
    return a.detail

def alert_notice(alert):
    notice = Notice()
    notice.setTextFormat(Qt.TextFormat.PlainText)
    notice.show_message(alert_text(alert), ALERT_LEVEL[alert.tone])
    return notice


class AlertCenter(Modal):
    def __init__(self, session, parent=None):
        super().__init__("مركز الإشعارات", parent)
        self.session = session
        self.selected_key = None
        self._generation = 0
        self.rows = QWidget()
        self.rows_layout = QVBoxLayout(self.rows)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.body.addWidget(self.rows)
        self.refresh_button = QPushButton("تحديث")
        self.refresh_button.clicked.connect(self.reload)
        self.add_footer_widget(self.refresh_button)
        close = primary_button("إغلاق")
        close.clicked.connect(self.reject)
        self.add_footer_widget(close)
        self.reload()

    def _clear_rows(self):
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            widget = item.widget()
            widget.hide()
            widget.deleteLater()

    def reload(self):
        self._generation += 1
        generation = self._generation
        self._clear_rows()
        self.notice.show_message("")
        self.rows_layout.addWidget(muted("جارٍ تحميل التنبيهات…"))
        self.refresh_button.setEnabled(False)
        user = self.session.user

        def done(alerts, err):
            if generation != self._generation:
                return
            self._clear_rows()
            self.refresh_button.setEnabled(True)
            if err:
                self.notice.show_message("تعذر تحميل التنبيهات. أعد المحاولة.")
            else:
                active = sorted((a for a in alerts if a.tone != "ok"
                                 and business_alerts.can_open(self.session.con, self.session.user, a.nav_key)),
                                key=lambda a: 0 if a.tone == "bad" else 1)
                if not active:
                    self.rows_layout.addWidget(muted("لا توجد تنبيهات تحتاج إلى إجراء."))
                for alert in active:
                    row = QWidget()
                    layout = QVBoxLayout(row)
                    layout.setContentsMargins(0, 0, 0, 0)
                    layout.addWidget(alert_notice(alert))
                    action = QPushButton("عرض التفاصيل")
                    action.clicked.connect(lambda _checked=False, key=alert.nav_key: self._open(key))
                    layout.addWidget(action)
                    self.rows_layout.addWidget(row)
            self.request_content_fit()

        run_async(lambda con: business_alerts.get(con, by=user), done, self, self.session.con)

    def _open(self, key):
        if business_alerts.can_open(self.session.con, self.session.user, key):
            self.selected_key = key
            self.accept()
        else:
            self.reload()
