"""W7 notification center reuses the alert source and never changes business data."""
import unittest
from unittest.mock import patch

from tests import test_ui_w6_customer_dialogs
from tests.qt_app import own_widget, require_qt


@require_qt()
class AlertCenterTest(unittest.TestCase):
    setUp = test_ui_w6_customer_dialogs.CustomerCentralDialogTest.setUp

    def test_active_alerts_refresh_and_navigation(self):
        from PySide6.QtWidgets import QPushButton

        from morv.infra import business_alerts
        from morv.ui import theme, workers
        from morv.ui.alert_center import AlertCenter, alert_text
        from morv.ui.widgets import Notice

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
                    notices = dlg.rows.findChildren(Notice)
                    self.assertEqual([n.text() for n in notices], [alert_text(alerts[2]), alert_text(alerts[1])])
                    dlg.refresh_button.click()
                    self.assertEqual(source.call_count, 2)
                    self.app.processEvents()
                    self.assertEqual(dlg.rows_layout.count(), 2)
                    row = dlg.rows_layout.itemAt(0).widget()
                    row.findChild(QPushButton).click()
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
        bell.set_count(0, True)
        self.assertEqual(bell.badge.text(), "!")
        self.assertTrue(bell.badge.isVisible())
