"""Home dashboard: quick actions, period KPIs, 7-day sales line chart, recent invoices, top sellers."""
from typing import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import dashboard_view
from morv.ui import icons, tokens
from morv.ui.line_chart import ChartPoint, LineChart
from morv.ui.sales_presentation import POS_PAYMENT_LABELS
from morv.ui.widgets import card, ICON_PRIMARY, kpi_tile, muted
from morv.ui.workers import run_async

PERIODS = dashboard_view.PERIODS
DENIED = "غير مصرح بالعرض"
LOADING = "جارٍ التحميل…"
LOAD_FAILED = "تعذر التحميل — أعد اختيار الفترة"
KPI_TIPS = {
    "daily_sales": "فتح ملخص المبيعات لنفس الفترة",
    "sales": "فتح قائمة فواتير البيع والمرتجعات",
    "collections": "فتح تقرير السندات والأقساط والعربون (جزء من صافي المقبوضات)",
    "installments": "فتح التقسيط — المستحق اليوم والمتأخر",
    "treasury": "فتح حركة الأموال في الخزينة",
}


def kpi_destination(session, key: str) -> str | None:
    if key not in dashboard_view.visible_groups(session.con, session.user):
        return None
    if key == "sales":
        return "daily_sales" if session.can("reports.view") else "sales"
    if key == "coll":
        return "treasury" if session.can("treasury.view") else "collections"
    if key == "due":
        return "installments"
    if key == "cash":
        return "treasury"
    return None

# Collect.dc.html/Purchase.dc.html/Statement.dc.html have no standalone search-first entry point yet,
# so these route to the nearest existing screen instead of a deep link; see design_decisions.md #15.
# The icon name is one of morv.ui.icons.PATHS, matching the sidebar icon for that same screen.
CHART_HEIGHT = 120     # keeps the whole chart card inside the approved 140-160 px band
QUICK_ACTIONS = (("pos", "pos", "فاتورة بيع جديدة", "نقطة البيع", True),
                 ("installments", "installments", "تحصيل قسط", "بالاسم أو الموبايل", False),
                 ("purchases", "purchases", "استلام بضاعة", "فاتورة شراء", False),
                 ("customers", "customers", "كشف حساب عميل", "الحركات والرصيد", False))


class DashboardPage(QWidget):
    def __init__(self, session, on_navigate: Callable[[str], None] | None = None, parent=None):
        super().__init__(parent)
        self.session = session
        self.on_navigate = on_navigate
        self.period = "today"
        self.kpi_values: dict[str, tuple] = {}
        self.kpi_buttons: dict[str, QPushButton] = {}
        self.period_buttons: dict[str, QPushButton] = {}
        self._fetch_gen = 0
        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.timeout.connect(self.reload)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        scroll.setWidget(inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        root = QVBoxLayout(inner)
        root.setContentsMargins(24, 16, 24, 16)
        root.setSpacing(14)
        root.addWidget(self._header())
        root.addLayout(self._quick_actions())
        root.addLayout(self._kpis())
        root.addWidget(self._chart_card())

        row2 = QHBoxLayout()
        row2.setSpacing(14)
        row2.addWidget(self._recent_card(), 1)
        row2.addWidget(self._breakdown_card(), 1)
        root.addLayout(row2)
        root.addStretch(1)
        # Data loaded in showEvent only; no eager reload here to avoid blocking startup.

    def _header(self) -> QFrame:
        w = QFrame()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        title = QLabel("لوحة التحكم")
        title.setObjectName("pageTitle")
        h.addWidget(title)
        h.addStretch(1)
        for key, label in PERIODS:
            b = QPushButton(label)
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setChecked(key == self.period)
            b.setToolTip("اختيار الفترة أو إعادة تحميلها")
            b.clicked.connect(lambda _c=False, k=key: self._pick_period(k))
            self.period_buttons[key] = b
            h.addWidget(b)
        return w

    def _pick_period(self, key: str) -> None:
        self.period = key
        for k, b in self.period_buttons.items():
            b.setChecked(k == key)
        self.reload()

    def _quick_actions(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setSpacing(10)
        for i, (key, icon_name, title, sub, main) in enumerate(QUICK_ACTIONS):
            btn = QPushButton()
            btn.setObjectName("qaMain" if main else "qaTile")
            outer = QHBoxLayout(btn)
            outer.setContentsMargins(14, 10, 14, 10)
            outer.setSpacing(12)
            ic = QLabel()
            ic.setObjectName("qaIcon")
            ic.setFixedSize(38, 38)
            ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ic.setPixmap(icons.icon(icon_name, tokens.ICON_ON_PRIMARY if main else ICON_PRIMARY, 20).pixmap(20, 20))
            outer.addWidget(ic)
            col = QVBoxLayout()
            col.setSpacing(2)
            title_lbl = QLabel(title)
            title_lbl.setObjectName("qaTitle")
            col.addWidget(title_lbl)
            sub_lbl = QLabel(sub)
            sub_lbl.setObjectName("qaSub")
            col.addWidget(sub_lbl)
            outer.addLayout(col, 1)
            if key == "pos":
                self.first_action = btn
                self._first_action_icon = ic
                self.first_action_title = title_lbl
                self._first_action_sub = sub_lbl
                self._first_action_route = key
                if self.on_navigate:
                    btn.clicked.connect(lambda: self.on_navigate(self._first_action_route))
            elif self.on_navigate:
                btn.clicked.connect(lambda _c=False, k=key: self.on_navigate(k))
            grid.addWidget(btn, 0, i)
        return grid

    def _set_first_action(self, needs_first_item: bool) -> None:
        first_item = needs_first_item and self.session.can("sales.post") and self.session.can("items.manage")
        self._first_action_route = "first-item" if first_item else "pos"
        title = "إعداد الأصناف" if first_item else "فاتورة بيع جديدة"
        self.first_action_title.setText(title)
        icon_name = "inventory" if first_item else "pos"
        self._first_action_icon.setPixmap(icons.icon(icon_name, tokens.ICON_ON_PRIMARY, 20).pixmap(20, 20))
        self.first_action.setAccessibleName(title)
        self._first_action_sub.setText("أضف أول صنف" if first_item else "نقطة البيع")

    def _kpis(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setSpacing(10)
        specs = (("sales", "صافي المبيعات"), ("coll", "صافي المقبوضات"),
                 ("due", "أقساط مستحقة ومتأخرة"), ("cash", "إجمالي الأموال الآن"))
        for i, (key, title) in enumerate(specs):
            box, value, sub = kpi_tile(title, clickable=self.on_navigate is not None)
            self.kpi_values[key] = (value, sub)
            if self.on_navigate is not None:
                box.setCheckable(False)
                box.setAccessibleName(title)
                box.setEnabled(False)
                box.clicked.connect(lambda _c=False, k=key: self._open_kpi(k))
                self.kpi_buttons[key] = box
            grid.addWidget(box, 0, i)
        return grid

    def _open_kpi(self, key: str) -> None:
        if self.on_navigate and kpi_destination(self.session, key):
            self.on_navigate("kpi:" + key)
        else:
            self._mask_denied(dashboard_view.visible_groups(self.session.con, self.session.user))

    def _refresh_kpi_actions(self, allowed) -> None:
        for key, button in self.kpi_buttons.items():
            destination = kpi_destination(self.session, key) if key in allowed else None
            button.setEnabled(destination is not None)
            button.setToolTip(KPI_TIPS[destination] if destination else "")

    def _chart_card(self) -> QFrame:
        box, lay = card(compact=True)
        row = QHBoxLayout()
        row.setSpacing(18)
        side = QVBoxLayout()
        side.setSpacing(2)
        title = QLabel("صافي مبيعات آخر 7 أيام")
        title.setObjectName("cardTitle")
        self.chart_total = QLabel("—")
        self.chart_total.setObjectName("chartTotal")
        self.chart_total.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
        side.addWidget(title)
        side.addWidget(self.chart_total)
        self.chart_hint = muted("")
        self.chart_hint.hide()
        side.addWidget(self.chart_hint)
        side.addStretch(1)
        row.addLayout(side)
        self.chart = LineChart()
        self.chart.setFixedHeight(CHART_HEIGHT)
        row.addWidget(self.chart, 1)
        lay.addLayout(row)
        return box

    def _recent_card(self) -> QFrame:
        box, lay = card("آخر فواتير البيع")
        self.recent_col = QVBoxLayout()
        self.recent_col.setSpacing(6)
        lay.addLayout(self.recent_col)
        return box

    def _breakdown_card(self) -> QFrame:
        box, lay = card("صافي المقبوضات اليوم حسب الوسيلة")
        self.pay_col = QVBoxLayout()
        self.pay_col.setSpacing(6)
        lay.addLayout(self.pay_col)
        lay.addWidget(muted("الأكثر مبيعًا هذا الشهر (صافي الكمية)"))
        self.top_col = QVBoxLayout()
        self.top_col.setSpacing(6)
        lay.addLayout(self.top_col)
        return box

    def _clear_groups(self, groups, message: str) -> None:
        for key, (value, sub) in self.kpi_values.items():
            if key in groups:
                value.setText("—")
                sub.setText(message)
        if "due" in groups:
            self._set_due_tone(False)
        if "sales" in groups:
            self.chart.set_points(())
            self.chart_total.setText("—")
            self.chart_hint.setText(message)
            self.chart_hint.show()
        for key, layout in (("recent", self.recent_col), ("coll", self.pay_col), ("coll", self.top_col)):
            if key in groups:
                self._clear(layout)
                layout.addWidget(muted(message))

    def _set_due_tone(self, attention: bool) -> None:
        value = self.kpi_values["due"][0]
        name = "cardTitleDanger" if attention else "cardTitle"
        if value.objectName() != name:
            value.setObjectName(name)
            value.style().unpolish(value)
            value.style().polish(value)

    def _mask_denied(self, allowed) -> None:
        self._clear_groups(set(dashboard_view.KPI_PERMISSIONS) - allowed, DENIED)
        self._refresh_kpi_actions(allowed)

    def _show_state(self, allowed, message: str) -> None:
        self._set_first_action(False)
        self._clear_groups(set(dashboard_view.KPI_PERMISSIONS) - allowed, DENIED)
        self._clear_groups(allowed, message)
        self._refresh_kpi_actions(frozenset())

    def reload(self) -> None:
        allowed = dashboard_view.visible_groups(self.session.con, self.session.user)
        self._show_state(allowed, LOADING)
        self._fetch_gen += 1
        gen = self._fetch_gen
        period = self.period

        def on_done(view, err):
            if gen == self._fetch_gen:
                self._on_data(None if err else view)

        user = self.session.user
        run_async(lambda con: dashboard_view.get(con, period=period, by=user, include_alerts=False),
                  on_done, self, self.session.con)

    def _on_data(self, v) -> None:
        allowed = dashboard_view.visible_groups(self.session.con, self.session.user)
        if v is None:
            self._show_state(allowed, LOAD_FAILED)
            return
        if v.period != self.period:
            return
        allowed &= v.allowed
        self._mask_denied(allowed)
        self._set_first_action("recent" in allowed and v.needs_first_item)
        period_label = dict(PERIODS)[self.period]
        if "sales" in allowed:
            value, sub = self.kpi_values["sales"]
            value.setText("—" if v.sales_activity is False else ltr(fmt(v.sales_total)))
            sub.setText("لا توجد مبيعات أو مرتجعات" if v.sales_activity is False
                        else f"{v.sales_count} فاتورة · {period_label}")
            if v.chart_activity is False:
                self.chart.set_points(())
                self.chart_total.setText("—")
                self.chart_hint.setText("لا توجد حركات بيع")
                self.chart_hint.show()
            else:
                self.chart_hint.clear()
                self.chart_hint.hide()
                self._fill_chart(v)
        if "coll" in allowed:
            self.kpi_values["coll"][0].setText(ltr(fmt(v.collected_total)))
            self.kpi_values["coll"][1].setText(f"الصافي صفر · {period_label}" if v.collected_total == 0 else period_label)
            self._fill_breakdown(v.pay_today, v.top_month)
        if "due" in allowed:
            self._set_due_tone(v.due_amount > 0)
            self.kpi_values["due"][0].setText(ltr(fmt(v.due_amount)))
            self.kpi_values["due"][1].setText("لا أقساط مستحقة أو متأخرة" if not v.due_count else f"{v.due_count} عقدًا")
        if "cash" in allowed:
            self.kpi_values["cash"][0].setText(ltr(fmt(v.cash_balance)))
            self.kpi_values["cash"][1].setText(self._closing_text(v))
        if "recent" in allowed:
            self._fill_recent(v.recent)

    @staticmethod
    def _closing_text(v) -> str:
        if v.last_closing is None:
            text = "لم يُقفل الصندوق بعد"
        else:
            text = f"آخر إقفال {ltr(v.last_closing[0])} · {ltr(v.last_closing[1][11:16])}"
        return text + (f" · {v.unclosed_days} يوم بلا إقفال" if v.unclosed_days else "")

    def _fill_chart(self, v) -> None:
        self.chart_total.setText(ltr(fmt(v.chart_total)))
        self.chart.set_points(
            ChartPoint(day[5:], total, f"{ltr(day)}\nصافي المبيعات: {ltr(fmt(total))}\nعدد الفواتير: {ltr(str(n))}")
            for (day, total), n in zip(v.chart_days, v.chart_counts, strict=True))

    def _fill_recent(self, recent: tuple) -> None:
        self._clear(self.recent_col)
        if not recent:
            self.recent_col.addWidget(muted("لا توجد فواتير بعد."))
            return
        for number, cust, methods, total, sale_date in recent:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(QLabel(ltr(number)))
            row.addWidget(QLabel(cust), 1)
            labels = "، ".join(POS_PAYMENT_LABELS.get(m, "أخرى") for m in (methods or "").split(",") if m)
            row.addWidget(muted(labels or "—"))
            row.addWidget(QLabel(ltr(fmt(total))))
            row.addWidget(muted(ltr(sale_date)))
            w = QWidget()
            w.setLayout(row)
            self.recent_col.addWidget(w)

    def _fill_breakdown(self, pay_today: tuple, top_month: tuple) -> None:
        self._clear(self.pay_col)
        pay_top = max((abs(amt) for _, amt in pay_today), default=0) or 1
        for method, amount in pay_today:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(QLabel(POS_PAYMENT_LABELS.get(method, method)), 1)
            bar = QFrame()
            bar.setObjectName("barFill")
            bar.setFixedHeight(10)
            bar.setFixedWidth(max(4, abs(amount) * 140 // pay_top))
            bar.setToolTip("صافي رد الأموال" if amount < 0 else "صافي المقبوضات")
            row.addWidget(bar)
            row.addWidget(muted(ltr(fmt(amount))))
            w = QWidget()
            w.setLayout(row)
            self.pay_col.addWidget(w)
        if not pay_today:
            self.pay_col.addWidget(muted("صافي المقبوضات اليوم صفر."))

        self._clear(self.top_col)
        for name, qty in top_month:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(QLabel(name), 1)
            row.addWidget(muted(ltr(str(qty))))
            w = QWidget()
            w.setLayout(row)
            self.top_col.addWidget(w)
        if not top_month:
            self.top_col.addWidget(muted("لا توجد كميات مبيعة صافية موجبة."))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Defer reload until after Qt finishes painting the frame, so the window is
        # responsive before the DB queries run. singleShot(0) posts to the event loop.
        self._show_timer.start(0)

    def hideEvent(self, event) -> None:
        self._show_timer.stop()
        self._fetch_gen += 1
        super().hideEvent(event)

    @staticmethod
    def _clear(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
