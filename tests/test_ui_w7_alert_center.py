"""W7 notification center reuses the alert source and never changes business data."""
import unittest
from unittest.mock import patch

from tests import test_ui_w6_customer_dialogs
from tests.qt_app import own_widget, require_qt


@require_qt()
class AlertCenterTest(unittest.TestCase):
    setUp = test_ui_w6_customer_dialogs.CustomerCentralDialogTest.setUp

    def test_active_alerts_refresh_and_navigation(self):
        from PySide6.QtWidgets import QLabel, QPushButton

        from morv.infra import business_alerts
        from morv.ui import theme, workers
        from morv.ui.alert_center import AlertCenter, alert_parts, alert_text

        alerts = (
            business_alerts.Alert("ok", "backup", 0, 0, "سليم", "settings"),
            business_alerts.Alert("warn", "old_dot", 2, 0, "إطار", "inventory"),
            business_alerts.Alert("bad", "late", 1, 5000, "متأخر", "installments"),
        )
        for dark in (False, True):
            with self.subTest(dark=dark), patch.object(workers, "SYNC", True):
                theme.apply(self.app, dark=dark)
                with patch.object(business_alerts, "get", return_value=alerts) as source:
                    dlg = own_widget(self, AlertCenter(self.session))
                    dlg.show()
                    actions = dlg.rows.findChildren(QPushButton, "alertRow")
                    self.assertEqual(len(actions), 2)
                    self.assertEqual(tuple(a.property("alertTone") for a in actions), ("bad", "warn"))
                    self.assertTrue(actions[0].accessibleName().endswith(alert_text(alerts[2])))
                    self.assertTrue(actions[1].accessibleName().endswith(alert_text(alerts[1])))
                    self.assertEqual(actions[0].findChild(QLabel, "alertAmount").text(), alert_parts(alerts[2])[1])
                    groups = dlg.rows.findChildren(QLabel, "alertGroup")
                    self.assertEqual([g.property("alertTone") for g in groups], ["bad", "warn"])
                    self.assertEqual(len(groups), 2)
                    self.assertTrue(dlg.refresh_button.isVisible())
                    self.assertTrue(dlg.close_btn.isVisible())
                    self.assertFalse(dlg.footer.isVisible())
                    actions[0].setFocus()
                    dlg.refresh_button.click()
                    self.assertEqual(source.call_count, 2)
                    self.app.processEvents()
                    self.assertEqual(dlg.rows.findChildren(QPushButton, "alertRow"), actions)
                    self.assertEqual(dlg.rows_layout.count(), 4)
                    actions[0].click()
                    self.assertEqual(dlg.selected_key, "installments")
                    dlg.close()

    def test_error_is_not_reported_as_empty(self):
        from morv.infra import business_alerts
        from morv.ui import workers
        from morv.ui.alert_center import AlertCenter

        with patch.object(workers, "SYNC", True), patch.object(business_alerts, "get", side_effect=RuntimeError):
            dlg = own_widget(self, AlertCenter(self.session))
            dlg.show()
            self.assertIn("تعذر", dlg.notice.text())
            self.assertTrue(dlg.refresh_button.isEnabled())
            dlg.close()

    def test_bell_badge_does_not_change_button_geometry(self):
        from morv.ui.alert_center import NotificationBell
        bell = own_widget(self, NotificationBell())
        bell.show()
        self.app.processEvents()
        original = bell.sizeHint()
        for count in (0, 1, 13, 0):
            bell.set_count(count)
            self.assertEqual(bell.badge.isVisible(), bool(count))
            self.assertEqual(bell.badge.text(), str(count))
            self.assertEqual(bell.sizeHint(), original)
            self.assertEqual(bell.badge.x() + bell.badge.width(), bell.width())
        bell.set_count(2, urgent=True)
        self.assertEqual(bell.badge.property("alertTone"), "bad")
        bell.set_count(2, urgent=False)
        self.assertEqual(bell.badge.property("alertTone"), "warn")
        bell.set_count(0, True)
        self.assertEqual(bell.badge.property("alertTone"), "bad")
        self.assertEqual(bell.badge.text(), "!")
        self.assertTrue(bell.badge.isVisible())

    def test_feed_coalesces_inflight_changes_and_delivers_one_shared_snapshot(self):
        from PySide6.QtWidgets import QWidget

        from morv.infra.business_alerts import Alert
        from morv.ui.alert_feed import AlertFeed

        owner = own_widget(self, QWidget())
        feed = AlertFeed(self.session, owner)
        feed.timer.stop()
        callbacks = []
        with patch('morv.ui.alert_feed.run_async', side_effect=lambda fn, done, *_: callbacks.append(done)):
            feed.refresh()
            for _ in range(10):
                feed.refresh()
            self.assertEqual(len(callbacks), 1)
            alerts = (Alert('warn', 'low_stock', 1, 0, 'صنف', 'inventory'),)
            callbacks[0](alerts, '')
            self.assertIs(feed.alerts, alerts)
            self.app.processEvents()
            self.assertEqual(len(callbacks), 2)
            callbacks[1](None, 'فشل التحميل')
            self.assertEqual(feed.alerts, ())
            self.assertTrue(feed.error)
            self.assertFalse(feed.busy)

    def test_real_destinations_select_requested_filters_without_posting(self):
        from morv.infra.business_alerts import Alert
        from morv.ui import workers
        from morv.ui.shell import MainWindow

        with patch.object(workers, 'SYNC', True):
            win = own_widget(self, MainWindow(self.session, self.app))
            win.alert_feed.timer.stop()
            win.health_timer.stop()
            win.show()
            self.app.processEvents()
            before = self.con.execute('SELECT count(*) FROM journal_entries').fetchone()[0]
            for kind, key, selected in (('late', 'installments', 'late'),
                                        ('due_today', 'installments', 'today')):
                win.open_business_alert(Alert('warn', kind, 1, 0, '', key))
                page = win.pages[key]
                self.assertIs(page.currentWidget(), page.list_page)
                self.assertEqual(page.list_page.filter_key, selected)
            from morv.ui.reorder_list_dialog import ReorderListDialog
            with patch.object(ReorderListDialog, 'exec', return_value=0) as suggested:
                win.open_business_alert(Alert('warn', 'low_stock', 1, 0, '', 'inventory'))
            suggested.assert_called_once()          # the new list opens; the old shortage report stays underneath
            self.assertEqual(win.pages['inventory'].tabs.currentIndex(), 2)
            self.assertEqual(win.pages['inventory'].stock_tab.filter_key, 'low')
            win.open_business_alert(Alert('warn', 'old_dot', 1, 0, '', 'inventory'))
            self.assertEqual(win.pages['inventory'].tabs.currentIndex(), 1)
            self.assertEqual(win.pages['inventory'].lots_tab.filter_key, 'old_dot')
            for kind, report in (('supplier_due', 'supplier_aging'), ('credit_due', 'credit_aging')):
                win.open_business_alert(Alert('warn', kind, 1, 100, '', 'reports'))
                self.assertEqual(win.pages['reports'].report_combo.currentData(), report)
                from datetime import date
                from morv.infra import internal_documents, reports
                page = win.pages['reports']
                today = date.today().isoformat()
                self.assertEqual(page.filter_key, 'custom')
                self.assertEqual(page.account_combo.currentData(), 'due')
                self.assertEqual(page._loaded_period, (today, today))
                expected = reports.build_for(self.con, self.session.user, report, today, today, 'due')
                self.assertEqual(page.table, expected)
                self.assertEqual(internal_documents.report_table(self.con, self.session.user, page._loaded_scope), expected)
                win.pages['reports'].search.setText('بحث قديم لا يطابق الإشعار')
                win.open_business_alert(Alert('warn', kind, 1, 100, '', 'reports'))
                self.assertEqual(win.pages['reports'].search.text(), '')
                self.assertFalse(win.pages['reports']._debounce.isActive())
            win.go_key('treasury')
            with patch.object(win.pages['treasury'], 'reconcile_banks') as review:
                win.open_business_alert(Alert('warn', 'bank_review', 1, 0, '', 'treasury',
                                              through='2026-10-31'))
                review.assert_called_once_with(review_through='2026-10-31')
            self.assertEqual(self.con.execute('SELECT count(*) FROM journal_entries').fetchone()[0], before)
            from morv.ui.alert_feed import feed_for
            self.assertIs(feed_for(self.session, win), win.alert_feed)
            self.assertIs(win.alert_feed.parent(), win)
            self.assertFalse(hasattr(win.pages['home'], 'alert_feed'))

    def test_unchanged_snapshot_finishes_without_recreating_dashboard_widgets(self):
        from unittest.mock import Mock

        from PySide6.QtWidgets import QWidget

        from morv.ui import workers
        from morv.ui.alert_feed import AlertFeed

        owner = own_widget(self, QWidget())
        feed = AlertFeed(self.session, owner)
        feed.timer.stop()
        changed, finished = Mock(), Mock()
        feed.changed.connect(changed)
        feed.finished.connect(finished)
        with patch.object(workers, 'SYNC', True):
            feed.refresh()
            feed.refresh()
        self.assertEqual(changed.call_count, 1)
        self.assertEqual(finished.call_count, 2)

    def test_permissions_revoked_during_loading_are_filtered_before_display(self):
        from PySide6.QtWidgets import QWidget

        from morv.infra import users
        from morv.infra.business_alerts import Alert
        from morv.ui.alert_feed import AlertFeed

        admin = self.session.user
        clerk = users.create_user(self.con, admin, 'clerk', 'موظف', 'Clerk12345', 'cashier')
        users.set_permission(self.con, admin, clerk.id, 'reports.view', True)
        self.session.user = clerk
        owner = own_widget(self, QWidget())
        feed = AlertFeed(self.session, owner)
        feed.timer.stop()
        callbacks = []
        with patch('morv.ui.alert_feed.run_async', side_effect=lambda fn, done, *_: callbacks.append(done)):
            feed.refresh()
            users.set_permission(self.con, admin, clerk.id, 'reports.view', False)
            callbacks[0]((Alert('warn', 'credit_due', 1, 500000, 'مديونية خاصة', 'reports'),), '')
        self.assertEqual(feed.alerts, ())
