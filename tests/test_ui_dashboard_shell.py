"""Dashboard line chart, removed cards, relocated session controls and the backup status LED."""
import unittest
from unittest.mock import Mock, patch

from tests import test_ui_w6_customer_dialogs
from tests.qt_app import own_widget, require_qt, wait_until


def points(values):
    from morv.ui.line_chart import ChartPoint
    return [ChartPoint(f"11-{10 + i}", v, f"2026-11-{10 + i}\nالمبيعات: {v}") for i, v in enumerate(values)]


@require_qt()
class LineChartTest(unittest.TestCase):
    setUp = test_ui_w6_customer_dialogs.CustomerCentralDialogTest.setUp

    def chart(self, values, width=520):
        from morv.ui.line_chart import LineChart
        chart = own_widget(self, LineChart())
        chart.resize(width, 112)
        chart.set_points(points(values))
        chart.show()
        self.app.processEvents()
        return chart

    def test_zero_one_high_equal_and_large_values_keep_a_common_baseline(self):
        cases = {"zeros": [0] * 7, "one high": [0, 0, 0, 900, 0, 0, 0], "equal": [500] * 7,
                 "large": [10 ** 12, 5 * 10 ** 11, 0, 1, 10 ** 12, 7, 3]}
        for name, values in cases.items():
            with self.subTest(name):
                chart = self.chart(values)
                top = max(values)
                baseline = chart.plot_rect().bottom()
                ys = [chart.y_at(v, top) for v in values]
                self.assertTrue(all(chart.plot_rect().top() - 0.01 <= y <= baseline + 0.01 for y in ys))
                for v, y in zip(values, ys, strict=True):
                    self.assertEqual(y == baseline, v == 0)
                self.assertFalse(chart.grab().isNull())

    def test_negative_and_mixed_days_fit_around_the_zero_baseline(self):
        for values in ([-900, 0, 450, -100, 0, 1, 8], [-1, -2, -900, -3, -2, -7, -8]):
            with self.subTest(values=values):
                chart = self.chart(values)
                top, bottom = max(0, max(values)), min(0, min(values))
                zero = chart.y_at(0, top, bottom)
                for value in values:
                    y = chart.y_at(value, top, bottom)
                    self.assertTrue(chart.plot_rect().top() - 0.01 <= y <= chart.plot_rect().bottom() + 0.01)
                    self.assertEqual(y > zero, value < 0)
                    self.assertEqual(y < zero, value > 0)
                self.assertFalse(chart.grab().isNull())

    def test_days_run_oldest_left_to_newest_right_and_follow_the_width(self):
        for width in (320, 520, 1100):
            with self.subTest(width=width):
                chart = self.chart([1, 2, 3, 4, 5, 6, 7], width)
                xs = [chart.x_at(i) for i in range(7)]
                self.assertEqual(xs, sorted(xs))
                self.assertAlmostEqual(xs[0], 14)
                self.assertAlmostEqual(xs[-1], width - 14)
                self.assertEqual(chart.index_at(xs[0] - 5), 0)
                self.assertEqual(chart.index_at(xs[-1] + 5), 6)

    def test_hover_marks_the_day_shows_a_tooltip_and_leaving_clears_it(self):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication, QToolTip

        chart = self.chart([0, 100, 0, 250, 0, 0, 40])
        for index in (0, 3, 6):                      # zero-sales and non-zero days alike
            pos = QPointF(chart.x_at(index), 40)
            event = QMouseEvent(QEvent.Type.MouseMove, pos, chart.mapToGlobal(pos), Qt.MouseButton.NoButton,
                                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(chart, event)
            self.assertEqual(chart.hover, index)
            self.assertEqual(QToolTip.text(), chart.points[index].tip)
            self.assertTrue(chart.points[index].tip.startswith(f"2026-11-{10 + index}"))
        QApplication.sendEvent(chart, QEvent(QEvent.Type.Leave))
        self.assertEqual(chart.hover, -1)
        self.assertTrue(wait_until(lambda: QToolTip.text() == ""), "the tooltip stayed visible after leaving")

    def test_both_themes_paint_with_the_central_accent(self):
        from morv.ui import theme
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                chart = self.chart([0, 5, 9, 2, 0, 7, 3])
                self.assertEqual(chart.palette().color(chart.palette().ColorRole.Accent).name().upper(),
                                 theme.colors(dark)["primary"])
                self.assertFalse(chart.grab().isNull())


@require_qt()
class DashboardTest(unittest.TestCase):
    setUp = test_ui_w6_customer_dialogs.CustomerCentralDialogTest.setUp

    def view(self, totals=(0, 0, 0, 0, 0, 0, 125000)):
        from morv.infra.dashboard_view import DashboardView, KPI_PERMISSIONS
        days = tuple((f"2026-11-{10 + i}", t) for i, t in enumerate(totals))
        return DashboardView("today", 125000, 2, 125000, 0, 0, 90000, days, (), (), (), (), (("1110", 90000),),
                             None, 0, (0, 0, 0, 0, 0, 0, 2), sum(totals), frozenset(KPI_PERMISSIONS))

    def page(self):
        from morv.ui.dashboard_page import DashboardPage
        page = own_widget(self, DashboardPage(self.session))
        page.resize(1320, 640)
        page.show()
        self.app.processEvents()
        return page

    def test_first_run_distinguishes_no_sales_from_zero_net_activity(self):
        from dataclasses import replace

        from morv.core.money import fmt
        from morv.core.text import ltr
        from morv.infra import dashboard_view

        page = self.page()
        fresh = dashboard_view.get(self.con, by=self.session.user, include_alerts=False)
        page._on_data(fresh)
        self.assertEqual(page.kpi_values["sales"][0].text(), "—")
        self.assertIn("لا توجد مبيعات", page.kpi_values["sales"][1].text())
        self.assertFalse(page.chart_hint.isHidden())
        self.assertEqual(page.kpi_values["coll"][0].text(), ltr(fmt(0)))
        self.assertEqual(page.kpi_values["due"][1].text(), "لا أقساط مستحقة أو متأخرة")
        self.assertEqual(page.kpi_values["due"][0].objectName(), "cardTitle")
        page._on_data(replace(fresh, sales_activity=True, chart_activity=True))
        self.assertEqual(page.kpi_values["sales"][0].text(), ltr(fmt(0)))
        self.assertTrue(page.chart_hint.isHidden())

    def test_alert_and_balance_cards_are_gone_but_the_total_and_closing_line_remain(self):
        from PySide6.QtWidgets import QLabel
        from morv.core.money import fmt
        from morv.core.text import ltr
        page = self.page()
        page._on_data(self.view())
        texts = [label.text() for label in page.findChildren(QLabel)]
        for gone in ("تحتاج إجراء", "أرصدة الصندوق والحسابات الإلكترونية الآن", "بنك التحويلات"):
            self.assertFalse(any(gone in t for t in texts), gone)
        self.assertFalse(hasattr(page, "alert_feed") or hasattr(page, "balance_values"))
        self.assertEqual(page.kpi_values["cash"][0].text(), ltr(fmt(90000)))
        self.assertIn("لم يُقفل الصندوق بعد", page.kpi_values["cash"][1].text())

    def test_chart_card_shows_total_points_and_stays_within_the_height_band(self):
        from PySide6.QtWidgets import QFrame
        from morv.core.money import fmt
        from morv.core.text import ltr
        page = self.page()
        page._on_data(self.view((100, 0, 250, 0, 0, 30, 400)))
        self.assertEqual(page.chart_total.text(), ltr(fmt(780)))
        self.assertTrue(page.chart_hint.isHidden())
        self.assertEqual([p.value for p in page.chart.points], [100, 0, 250, 0, 0, 30, 400])
        self.assertEqual(page.chart.points[-1].label, "11-16")
        self.assertIn("عدد الفواتير: " + ltr("2"), page.chart.points[-1].tip)
        self.assertIn("صافي المبيعات: " + ltr(fmt(400)), page.chart.points[-1].tip)
        card = next(f for f in page.chart.window().findChildren(QFrame)
                    if f.objectName() == "card" and f.isAncestorOf(page.chart))
        self.assertTrue(140 <= card.height() <= 160, card.height())
        self.assertGreaterEqual(page.chart.width(), 300)

    def test_revocation_clears_all_denied_values_and_rejects_stale_results(self):
        from dataclasses import replace

        from morv.core.money import fmt
        from morv.core.text import ltr
        from morv.infra import dashboard_view, users

        admin = self.session.user
        cashier = users.create_user(self.con, admin, "dashcash", "كاشير", "Cashier123", "cashier")
        permissions = ("sales.post", "reports.view", "installments.manage", "treasury.view")
        for perm in permissions:
            users.set_permission(self.con, admin, cashier.id, perm, True)
        self.session.user = cashier
        page = self.page()
        view = replace(self.view(), due_amount=200000, due_count=1,
                       recent=(("SI-1", "عميل وهمي", "cash", 125000, "2026-11-16"),),
                       pay_today=(("cash", 125000),), top_month=(("خدمة", 1),))
        page._on_data(view)
        self.assertEqual(page.kpi_values["due"][0].text(), ltr(fmt(200000)))
        self.assertEqual(page.kpi_values["due"][0].objectName(), "cardTitleDanger")
        self.assertEqual(len(page.chart.points), 7)
        layouts = (page.recent_col, page.pay_col, page.top_col)
        old_rows = tuple(layout.itemAt(0).widget() for layout in layouts)
        # Qt delivers Show for newly inserted rows on its next event-loop turn.
        from shiboken6 import isValid

        self.assertTrue(wait_until(lambda: all(
            isValid(row) and not row.isHidden() and row.isVisible()
            and row.isVisibleTo(page) and layout.count() == 1 and layout.itemAt(0).widget() is row
            for layout, row in zip(layouts, old_rows, strict=True)), timeout_ms=1000),
            "authorized dashboard rows never became visible in their original layouts")
        for perm in permissions:
            users.set_permission(self.con, admin, cashier.id, perm, False)
        for result in (None, view):
            page._on_data(result)
            for value, sub in page.kpi_values.values():
                self.assertEqual((value.text(), sub.text()), ("—", "غير مصرح بالعرض"))
            self.assertEqual(page.chart.points, ())
            self.assertEqual(page.chart.accessibleName(), "")
            self.assertEqual(page.chart_total.text(), "—")
            self.assertEqual(page.chart_hint.text(), "غير مصرح بالعرض")
            for layout in layouts:
                self.assertEqual(layout.count(), 1)
                self.assertEqual(layout.itemAt(0).widget().text(), "غير مصرح بالعرض")
            self.assertTrue(all(row.isHidden() for row in old_rows))
        denied = dashboard_view.get(self.con, by=cashier, include_alerts=False)
        users.set_permission(self.con, admin, cashier.id, "reports.view", True)
        page._on_data(denied)
        self.assertEqual(page.kpi_values["coll"][0].text(), "—")
        fresh = dashboard_view.get(self.con, by=cashier, include_alerts=False)
        page._on_data(fresh)
        self.assertEqual(page.kpi_values["coll"][0].text(), ltr(fmt(0)))
        self.assertEqual(page.kpi_values["due"][0].text(), "—")
        self.assertEqual(page.recent_col.itemAt(0).widget().text(), "غير مصرح بالعرض")

    def test_loading_failure_and_retry_clear_values_and_ignore_old_results(self):
        from dataclasses import replace

        from morv.ui.dashboard_page import LOAD_FAILED, LOADING
        page = self.page()
        page._on_data(self.view())
        callbacks = []
        with patch("morv.ui.dashboard_page.run_async", side_effect=lambda _f, done, *_args: callbacks.append(done)):
            page.reload()
            self.assertEqual(page.kpi_values["sales"][0].text(), "—")
            self.assertEqual(page.kpi_values["sales"][1].text(), LOADING)
            self.assertEqual(page.chart.points, ())
            page._pick_period("week")
            callbacks[0](self.view(), "")
            self.assertEqual(page.kpi_values["sales"][1].text(), LOADING)
            callbacks[1](None, "private database failure")
            for value, sub in page.kpi_values.values():
                self.assertEqual((value.text(), sub.text()), ("—", LOAD_FAILED))
            self.assertEqual(page.chart_hint.text(), LOAD_FAILED)
            self.assertFalse(page.chart_hint.isHidden())
            self.assertEqual(page.chart.accessibleName(), "")
            page.period_buttons["week"].click()
            self.assertEqual(len(callbacks), 3)
            callbacks[2](replace(self.view(), period="week"), "")
            self.assertNotEqual(page.kpi_values["sales"][0].text(), "—")
            self.assertTrue(page.chart_hint.isHidden())

    def test_dashboard_fits_without_vertical_scroll_at_1366_by_768(self):
        from PySide6.QtWidgets import QScrollArea
        page = self.page()
        page.resize(1366 - 244 - 8, 768 - 60 - 40)
        page._on_data(self.view())
        self.app.processEvents()
        bar = page.findChild(QScrollArea).verticalScrollBar()
        self.assertEqual(bar.maximum(), 0, "the dashboard needs vertical scrolling")


@require_qt()
class ShellSessionTest(unittest.TestCase):
    setUp = test_ui_w6_customer_dialogs.CustomerCentralDialogTest.setUp

    def window(self, collapsed=False, size=(1366, 728)):
        from morv.infra import settings
        from morv.ui import workers
        from morv.ui.shell import MainWindow
        settings.put(self.con, "ui.sidebar_collapsed", "1" if collapsed else "0")
        patcher = patch.object(workers, "SYNC", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        win = own_widget(self, MainWindow(self.session, self.app))
        win.health_timer.stop()
        win.alert_feed.timer.stop()
        win.resize(*size)
        win.show()
        self.app.processEvents()
        return win

    def test_first_item_shortcut_uses_the_existing_inventory_and_live_permissions(self):
        from morv.infra import dashboard_view, users

        win = self.window()
        home = win.pages["home"]
        self.con.execute("UPDATE items SET active=0")
        fresh = dashboard_view.get(self.con, by=self.session.user, include_alerts=False)
        home._on_data(fresh)
        self.assertEqual(home.first_action_title.text(), "إعداد الأصناف")
        home.first_action.click()
        inventory = win.pages["inventory"]
        self.assertIs(win.stack.currentWidget(), inventory)
        self.assertIs(inventory.tabs.currentWidget(), inventory.items_tab)
        self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','START-1','خدمة','خدمه',100,100,100)"
        )
        populated = dashboard_view.get(self.con, by=self.session.user, include_alerts=False)
        home._on_data(populated)
        self.assertEqual(home.first_action_title.text(), "فاتورة بيع جديدة")

        admin = self.session.user
        cashier = users.create_user(self.con, admin, "startcash", "كاشير", "Cash12345", "cashier")
        users.set_permission(self.con, admin, cashier.id, "items.manage", False)
        self.session.user = cashier
        with patch.object(win, "go_key") as navigate:
            win.dashboard_navigate("first-item")
            navigate.assert_not_called()
        home._on_data(fresh)
        self.assertEqual(home.first_action_title.text(), "فاتورة بيع جديدة")

    def test_dashboard_kpi_navigation_uses_existing_destinations_and_live_rights(self):
        from morv.infra import dashboard_view, users
        from morv.ui.dashboard_page import kpi_destination

        win = self.window()
        home = win.pages["home"]
        home._pick_period("week")
        home.kpi_buttons["sales"].click()
        report = win.pages["reports"]
        self.assertIs(win.stack.currentWidget(), report)
        self.assertEqual(report.report_combo.currentData(), "daily_sales")
        self.assertEqual((report.from_edit.text(), report.to_edit.text()), dashboard_view.period_range("week"))
        win.go_key("home")
        home.kpi_buttons["due"].click()
        contracts = win.pages["installments"]
        self.assertIs(win.stack.currentWidget(), contracts)
        self.assertIs(contracts.currentWidget(), contracts.list_page)
        self.assertEqual(contracts.list_page.filter_key, "all")
        win.go_key("home")
        home.kpi_buttons["cash"].click()
        self.assertIs(win.stack.currentWidget(), win.pages["treasury"])
        cashier = users.create_user(self.con, self.session.user, "dashroute", "كاشير", "Cash12345", "cashier")
        users.set_permission(self.con, self.session.user, cashier.id, "reports.view", True)
        users.set_permission(self.con, self.session.user, cashier.id, "treasury.view", False)
        admin = self.session.user
        self.session.user = cashier
        self.assertEqual(kpi_destination(self.session, "coll"), "collections")
        self.assertIsNone(kpi_destination(self.session, "cash"))
        users.set_permission(self.con, admin, cashier.id, "reports.view", False)
        with patch.object(win, "go_key") as navigate:
            win.dashboard_navigate("kpi:coll")
            win.dashboard_navigate("kpi:cash")
            navigate.assert_not_called()

    def test_topbar_keeps_title_search_and_bell_with_the_bell_at_the_far_left(self):
        from PySide6.QtWidgets import QToolButton
        win = self.window()
        bar = win._topbar
        self.assertEqual(bar.height(), 60)
        self.assertCountEqual(bar.findChildren(QToolButton), [win.search_button, win.alert_button])
        self.assertTrue(win.alert_button.x() + win.alert_button.width() <= win.search_button.x())
        self.assertTrue(win.search_button.x() + win.search_button.width() <= win.title.x())
        self.assertTrue(win.search_button.isVisible())
        self.assertTrue(win.search_button.isEnabled())
        self.assertFalse(win.search_button.icon().isNull())
        self.assertEqual(win.search_button.toolTip(), "البحث العام (Ctrl+K)")
        self.assertLessEqual(win.alert_button.x(), bar.layout().contentsMargins().left() + 1)
        self.assertGreater(win.title.x() + win.title.width(), bar.width() - 60)
        for moved in (win.session_panel.logout_button, win.session_panel.theme_button, win.backup_led):
            self.assertTrue(win.side.isAncestorOf(moved))
            self.assertFalse(bar.isAncestorOf(moved))

    def test_commercial_topbar_keeps_bell_at_left_and_exposes_license_status(self):
        from PySide6.QtWidgets import QToolButton

        from morv.infra.license_gate import LicenseGate
        from tests import test_license_state
        from tests.test_licensing import DAY, START

        clock = test_license_state.LicenseStateTest()
        clock.setUp()
        self.addCleanup(clock.doCleanups)
        gate = LicenseGate(clock.store)
        gate.activate(clock.token(days=7))
        self.session.license_gate = gate
        win = self.window()
        win._license_timer.stop()
        bar = win._topbar
        self.assertEqual(bar.height(), 60)
        self.assertCountEqual(bar.findChildren(QToolButton),
                              [win.alert_button, win.search_button, win.license_button])
        self.assertTrue(win.license_button.isVisible())
        self.assertTrue(win.license_button.isEnabled())
        self.assertFalse(win.license_button.icon().isNull())
        self.assertLessEqual(win.alert_button.x() + win.alert_button.width(), win.search_button.x())
        self.assertLessEqual(win.search_button.x() + win.search_button.width(), win.license_button.x())
        self.assertLessEqual(win.license_button.x() + win.license_button.width(), win.title.x())
        self.assertLessEqual(win.alert_button.x(), bar.layout().contentsMargins().left() + 1)
        self.assertIn("7", win.license_button.toolTip())
        clock.wall = START + 7 * DAY
        clock.tick = 7 * DAY * 1_000_000_000
        win._sync_license_mode()
        self.assertIn("انتهت التجربة", win.license_button.toolTip())
        gate.activate(clock.token(permanent=True, start=clock.wall))
        win._sync_license_mode()
        self.assertEqual(win.license_button.toolTip(), "ترخيص دائم")

    def test_session_area_is_pinned_below_the_navigation_open_and_collapsed(self):
        from PySide6.QtCore import QPoint
        from morv.ui.shell import SIDE_NARROW, SIDE_WIDE
        for collapsed in (False, True):
            with self.subTest(collapsed=collapsed):
                win = self.window(collapsed)
                panel = win.session_panel
                self.assertEqual(win.side.width(), SIDE_NARROW if collapsed else SIDE_WIDE)
                top = panel.mapTo(win.side, QPoint(0, 0)).y()
                self.assertGreaterEqual(top, win.nav.mapTo(win.side, QPoint(0, 0)).y() + win.nav.height() - 1)
                self.assertLessEqual(top + panel.height(), win.side.height())
                self.assertGreater(top + panel.height(), win.side.height() - 20)
                rect = panel.rect()
                for w in (panel.avatar, panel.logout_button, panel.theme_button, win.backup_led):
                    self.assertTrue(rect.contains(w.geometry()), w.objectName())
                    self.assertTrue(w.isVisible())
                for w in (panel.logout_button, panel.theme_button, win.backup_led):
                    self.assertTrue(w.toolTip())
                    self.assertTrue(w.accessibleName())
                self.assertIn("مدير تجريبي", panel.avatar.toolTip())
                self.assertEqual(panel.texts.isVisible(), not collapsed)
                self.assertEqual(win.nav.verticalScrollBar().maximum(), 0)

    def test_open_row_runs_logout_theme_led_from_the_right_and_collapsed_stacks_them(self):
        win = self.window(collapsed=False)
        p = win.session_panel
        self.assertTrue(p.logout_button.x() > p.theme_button.x() > win.backup_led.x())
        self.assertEqual({p.logout_button.y(), p.theme_button.y(), win.backup_led.y()}.__len__(), 1)
        self.assertTrue(p.avatar.x() > p.texts.x())
        self.assertIn(p.role_label.text(), p.identity)
        win.toggle_sidebar()
        self.app.processEvents()
        self.assertEqual({p.logout_button.x(), p.theme_button.x(), win.backup_led.x()}.__len__(), 1)
        self.assertTrue(p.avatar.y() < p.logout_button.y() < p.theme_button.y() < win.backup_led.y())
        win.toggle_sidebar()
        self.app.processEvents()
        self.assertTrue(p.logout_button.x() > p.theme_button.x())

    def short_window(self, collapsed, height):
        win = self.window(collapsed, (1093, height))
        win.setMinimumSize(640, 400)
        win.resize(1093, height)
        self.app.processEvents()
        panel = win.session_panel
        wait_until(lambda: not win._session_timer.isActive()
                   and panel.height() == panel.layout().sizeHint().height(), 2000)
        return win

    def test_compact_session_layout_follows_the_measured_room_and_keeps_every_entry_reachable(self):
        for collapsed in (False, True):
            for height in range(560, 761, 20):
                with self.subTest(collapsed=collapsed, height=height):
                    win = self.short_window(collapsed, height)
                    p = win.session_panel
                    chrome = win.side.height() - win.nav.height() - p.height()
                    rows = win.nav.sizeHintForRow(0) * win.nav.count()
                    full = p.height_for(collapsed, False)
                    self.assertEqual(p.compact, win.side.height() < chrome + rows + full)
                    if height >= 640:
                        self.assertEqual(win.nav.verticalScrollBar().maximum(), 0,
                                     f"an entry needs scrolling: nav={win.nav.height()} rows={rows} panel={p.height()}")
                    self.assertTrue(win.backup_led.isVisible())
                    self.assertTrue(win.side.rect().contains(win.backup_led.mapTo(win.side, win.backup_led.rect().topLeft())))

    def test_analytic_panel_heights_match_the_real_layouts(self):
        from morv.ui.session_panel import SessionPanel
        panel = own_widget(self, SessionPanel("مدير تجريبي", "مدير"))
        panel.show()
        for collapsed in (False, True):
            for compact in (False, True):
                with self.subTest(collapsed=collapsed, compact=compact):
                    panel.set_layout(collapsed, compact)
                    panel.layout().activate()
                    self.assertEqual(panel.layout().sizeHint().height(), panel.height_for(collapsed, compact))

    def compact_window(self, collapsed):
        # Choose a height where the compact panel fits but the full panel cannot,
        # independently of the number of sidebar entries or the current font.
        win = self.short_window(collapsed, 760)
        panel = win.session_panel
        chrome = win.side.height() - win.nav.height() - panel.height()
        rows = win.nav.sizeHintForRow(0) * win.nav.count()
        minimum = chrome + rows + panel.height_for(collapsed, True)
        full = chrome + rows + panel.height_for(collapsed, False)
        self.assertLess(minimum, full)
        target = (minimum + full) // 2
        win.resize(win.width(), win.height() + target - win.side.height())
        self.app.processEvents()
        self.assertTrue(wait_until(lambda: not win._session_timer.isActive()
                                   and panel.height() == panel.layout().sizeHint().height(), 2000))
        self.assertGreaterEqual(win.side.height(), minimum)
        self.assertLess(win.side.height(), full)
        return win

    def test_compact_expanded_panel_is_one_row_and_collapsed_gathers_actions_in_a_user_menu(self):
        win = self.compact_window(False)
        p = win.session_panel
        self.assertTrue(p.compact)
        self.assertFalse(p.texts.isVisible())
        self.assertEqual({w.y() for w in (p.avatar, p.logout_button, p.theme_button, win.backup_led)}.__len__(), 1)
        self.assertTrue(p.avatar.x() > p.logout_button.x() > p.theme_button.x() > win.backup_led.x())
        self.assertEqual(win.nav.verticalScrollBar().maximum(), 0)

        self.session.on_logout = Mock()
        win = self.compact_window(True)
        p = win.session_panel
        self.assertTrue(p.compact)
        for hidden in (p.avatar, p.logout_button, p.theme_button):
            self.assertFalse(hidden.isVisible())
        self.assertTrue(p.user_menu_button.isVisible() and win.backup_led.isVisible())
        self.assertTrue(p.user_menu_button.y() < win.backup_led.y())
        self.assertEqual(win.nav.verticalScrollBar().maximum(), 0)
        self.assertIn("مدير تجريبي", p.user_menu_button.toolTip())
        labels = [a.text() for a in p.user_menu.actions() if a.text()]
        self.assertEqual(labels[1:], ["تبديل المظهر", "تسجيل الخروج"])
        self.assertFalse(p.user_menu.actions()[0].isEnabled())
        before = win.dark
        p.theme_action.trigger()
        self.assertNotEqual(win.dark, before)
        p.logout_action.trigger()
        self.session.on_logout.assert_called_once()
        win = self.short_window(True, 760)
        self.assertFalse(win.session_panel.compact)
        self.assertTrue(win.session_panel.logout_button.isVisible())

    def test_logout_and_theme_buttons_keep_their_behaviour_and_shortcuts(self):
        from PySide6.QtGui import QShortcut
        from morv.infra import settings
        self.session.on_logout = Mock()
        win = self.window()
        win.session_panel.logout_button.click()
        self.session.on_logout.assert_called_once()
        before = win.session_panel.theme_button.icon().pixmap(18, 18).toImage()
        win.session_panel.theme_button.click()
        self.assertTrue(win.dark)
        self.assertEqual(settings.get(self.con, "ui.theme"), "dark")
        self.assertNotEqual(win.session_panel.theme_button.icon().pixmap(18, 18).toImage(), before)
        keys = {s.key().toString() for s in win.findChildren(QShortcut)}
        self.assertTrue({"Ctrl+L", "Ctrl+D", "Ctrl+B", "Ctrl+Q"} <= keys)

    def test_led_levels_text_and_colours_in_both_themes(self):
        from PySide6.QtCore import QPoint
        from morv.infra.backup_status import BackupStatus
        cases = ((None, "muted", ("تعذر التحقق من حالة النسخ الاحتياطي",)),
                 ("ok", "success", ("حالة النسخ الاحتياطي: سليم", "النسخ الخارجي: سليم")),
                 ("warn", "warn", ("حالة النسخ الاحتياطي: يحتاج إلى مراجعة", "السبب: س")),
                 ("danger", "danger", ("حالة النسخ الاحتياطي: يوجد خلل", "السبب: ص")))
        win = self.window()
        for dark in (False, True):
            if win.dark != dark:
                win.toggle_theme()
            for level, key, lines in cases:
                with self.subTest(dark=dark, level=level):
                    with patch("morv.ui.shell.backup_status.snapshot", return_value=BackupStatus(level, lines)):
                        win.refresh_health()
                    led = win.backup_led
                    self.assertEqual(led.level, level)
                    self.assertEqual(led.toolTip(), "\n".join(lines))
                    self.assertEqual(led.accessibleName(), lines[0])
                    centre = led.grab().toImage().pixelColor(QPoint(led.width() // 2, led.height() // 2))
                    self.assertEqual(centre.name().upper(), win.colors[key].upper())
                    if level is None:
                        self.assertNotEqual(centre.name().upper(), win.colors["success"].upper())

    def test_failed_health_check_shows_unknown_and_real_states_come_from_the_engine(self):
        from morv.infra import backup
        win = self.window()
        win.refresh_health()
        self.assertEqual(win.backup_led.level, "danger")          # no encryption set up yet
        with patch.object(backup, "health", side_effect=RuntimeError("x")):
            win.refresh_health()
        self.assertIsNone(win.backup_led.level)
        self.assertNotIn("سليم", win.backup_led.toolTip())

    def test_led_click_opens_backup_only_with_permission_and_hides_the_action_otherwise(self):
        from morv.infra import users
        from morv.ui.session import Session
        win = self.window()
        win.refresh_health()
        self.assertIn("الإجراء المطلوب", win.backup_led.toolTip())
        with patch.object(win, "open_backup") as opened:
            win.backup_led.click()
            opened.assert_called_once()
        cashier = users.create_user(self.con, self.session.user, "cashier1", "كاشير", "Cash12345", "cashier")
        self.session = Session(self.con, cashier)
        win2 = self.window()
        win2.refresh_health()
        self.assertNotIn("الإجراء المطلوب", win2.backup_led.toolTip())
        with patch.object(win2, "open_backup") as opened:
            win2.backup_led.click()
            opened.assert_not_called()

    def test_bell_count_updates_and_the_center_opens_below_the_new_bell_inside_the_screen(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtGui import QGuiApplication
        from morv.infra.business_alerts import Alert
        from morv.ui.alert_center import AlertCenter
        win = self.window()
        win.alert_feed.alerts = (Alert("warn", "low_stock", 1, 0, "صنف", "inventory"),)
        win.alert_feed.changed.emit()
        self.assertEqual(win.alert_button.badge.text(), "1")
        win.alert_feed.error = "x"
        win.alert_feed.changed.emit()
        self.assertEqual(win.alert_button.badge.text(), "!")
        dlg = own_widget(self, AlertCenter(self.session, win))
        dlg.show()
        self.app.processEvents()
        bell = win.alert_button.mapToGlobal(win.alert_button.rect().bottomLeft())
        frame = dlg.frameGeometry()
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.assertGreaterEqual(frame.top(), bell.y())
        bell_rect = QRect(win.alert_button.mapToGlobal(QPoint(0, 0)), win.alert_button.size())
        self.assertFalse(frame.intersects(bell_rect), "the centre must not cover the bell")
        gap = dlg.rows.y() - dlg.counter.geometry().bottom()
        self.assertLessEqual(gap, dlg.body.spacing() + 4, "no vertical gap between the counter and the rows")
        self.assertLessEqual(dlg.counter.y(), 24)
        last = dlg.rows_layout.itemAt(dlg.rows_layout.count() - 1).widget()

        def spare():
            below = last.mapTo(dlg.scroll.widget(), last.rect().bottomLeft()).y() + 1
            return dlg.scroll.viewport().height() - below

        self.assertTrue(wait_until(lambda: spare() <= dlg.body.contentsMargins().bottom() + 4),
                        f"spare={spare()} dlg={dlg.height()} scroll={dlg.scroll.height()} smin={dlg.scroll.minimumHeight()} "
                        f"view={dlg.scroll.viewport().height()} rows={dlg.rows_layout.count()} max={dlg.maximumHeight()} "
                        f"lastbottom={last.mapTo(dlg.scroll.widget(), last.rect().bottomLeft()).y()} "
                        f"body={dlg.scroll.widget().height()} min={dlg.minimumSizeHint().height()}")
        self.assertTrue(screen.contains(frame.topLeft()) and screen.contains(frame.bottomRight()))
        self.assertLessEqual(abs(frame.left() - bell.x()), max(0, screen.left() - bell.x()) + max(0, frame.right() - screen.right()) + 1)
        dlg.close()


if __name__ == "__main__":
    unittest.main()
