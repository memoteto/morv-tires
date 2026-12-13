"""Verify reminder filter, explicit choices and fresh authorization at manual handoff."""
import unittest
from dataclasses import replace
from datetime import date
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from tests import test_whatsapp_settings
from tests.qt_app import get_app, own_widget, require_qt, wait_until


@require_qt()
class ReminderWhatsAppTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import whatsapp
        from morv.ui import theme
        from morv.ui.session import Session

        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        f = self.fixture = test_whatsapp_settings.WhatsAppSettingsTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.cid, self.contract, self.row, self.grant = f.reminder_fixture()
        current = whatsapp.load(f.con)
        offset = (date.today() - date.fromisoformat(self.row.due_date)).days
        whatsapp.save(f.con, f.admin, replace(current, reminder_offsets=(offset,)), expected=current)
        self.session = Session(f.con, f.admin)

    def dialog(self):
        from morv.ui.whatsapp_reminder_dialog import ReminderWhatsAppPreview

        dlg = own_widget(self, ReminderWhatsAppPreview(self.session, self.contract))
        dlg.show()
        self.assertTrue(wait_until(dlg.isVisible))
        return dlg

    def test_only_explicit_choices_open_reviewed_message(self):
        from morv.core.money import fmt
        from morv.core.text import ltr

        dlg = self.dialog()
        before = tuple(self.fixture.con.iterdump())
        with patch("morv.ui.whatsapp_reminder_dialog.QDesktopServices") as desktop:
            desktop.openUrl.return_value = True
            from morv.ui import tokens

            self.assertEqual(dlg.message.minimumHeight(), tokens.LAYOUT["print_policy_min_height"])
            self.assertEqual(dlg.open_button.objectName(), "primary")
            self.assertNotEqual(dlg.close_button.objectName(), "primary")
            self.assertFalse(dlg.open_button.autoDefault())
            self.assertFalse(dlg.open_button.isEnabled())
            dlg.row.setCurrentIndex(1)
            self.assertFalse(dlg.open_button.isEnabled())
            dlg.phone.setCurrentIndex(1)
            self.assertTrue(dlg.open_button.isEnabled())
            self.assertTrue(dlg.open_button.property("spacedIcon"))
            self.assertEqual(dlg.phone.currentText(), ltr("+201100000011"))
            self.assertIn(fmt(self.row.remaining), dlg.message.toPlainText())
            self.assertIn(ltr(self.row.due_date), dlg.message.toPlainText())
            desktop.openUrl.assert_not_called()
            dlg.open_button.click()
            desktop.openUrl.assert_called_once()
            url = urlsplit(bytes(desktop.openUrl.call_args.args[0].toEncoded()).decode("ascii"))
            self.assertEqual((url.scheme, url.netloc, url.path), ("https", "wa.me", "/201100000011"))
            self.assertEqual(parse_qs(url.query), {"text": [dlg.message.toPlainText()]})
            desktop.openUrl.return_value = False
            dlg.open_button.click()
            self.assertIn("تعذر فتح", dlg.notice.text())
        from tests.whatsapp_history_checks import assert_contact_additions

        assert_contact_additions(self, self.fixture.con, before, ("installment_reminder", "opened", "installment_reminder", "failed"))

    def test_changed_amount_requires_review_and_revocation_blocks_open(self):
        from morv.infra import installments, whatsapp_consents

        f = self.fixture
        dlg = self.dialog()
        dlg.row.setCurrentIndex(1)
        dlg.phone.setCurrentIndex(1)
        installments.collect_payment(f.con, f.admin, request_key="wa-ui-partial", contract_id=self.contract,
                                     amount=100, method="cash", payment_date=date.today().isoformat())
        before = tuple(f.con.iterdump())
        with patch("morv.ui.whatsapp_reminder_dialog.QDesktopServices") as desktop:
            desktop.openUrl.return_value = True
            dlg.open_button.click()
            desktop.openUrl.assert_not_called()
            self.assertIn("تغيرت", dlg.notice.text())
            self.assertEqual(dlg.prepared.row.remaining, self.row.remaining - 100)
            dlg.open_button.click()
            desktop.openUrl.assert_called_once()
            from tests.whatsapp_history_checks import assert_contact_additions

            assert_contact_additions(self, f.con, before, ("installment_reminder", "opened"))
            whatsapp_consents.revoke(f.con, f.admin, "customer", self.cid, "installment_reminder",
                                     "01100000011", expected=self.grant)
            desktop.openUrl.reset_mock()
            before = tuple(f.con.iterdump())
            dlg.open_button.click()
            desktop.openUrl.assert_not_called()
            self.assertFalse(dlg.open_button.isEnabled())
            self.assertEqual(dlg.message.toPlainText(), "")
            self.assertEqual(tuple(f.con.iterdump()), before)

    def test_history_confirmation_is_explicit_and_audit_failure_blocks_open(self):
        import sqlite3

        from morv.infra import users, whatsapp_history
        from morv.ui.whatsapp_history import WhatsAppHistoryDialog

        f = self.fixture
        dlg = self.dialog()
        dlg.row.setCurrentIndex(1)
        dlg.phone.setCurrentIndex(1)
        with patch("morv.ui.whatsapp_reminder_dialog.QDesktopServices") as desktop:
            desktop.openUrl.return_value = True
            with patch.object(users, "audit", side_effect=sqlite3.OperationalError("test failure")):
                dlg.open_button.click()
                desktop.openUrl.assert_not_called()
            dlg.open_button.click()
            desktop.openUrl.assert_called_once()
        history = own_widget(self, WhatsAppHistoryDialog(self.session, "customer", self.cid, "Test"))
        self.assertFalse(history.confirm_button.isEnabled())
        self.assertEqual(history.model.rows[0].status, "opened")
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QSignalSpy
        from tests.whatsapp_history_checks import click_history_row, selection_evidence

        history.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        history.show()
        self.assertTrue(wait_until(history.view.isVisible))
        self.app.processEvents()
        history.view.columns.reflow()
        self.assertIsNone(history.selected())
        self.assertFalse(history.confirm_button.isEnabled())
        spy = QSignalSpy(history.view.selectionModel().selectionChanged)
        print(f"WA12 RTL selection before click: {selection_evidence(history)}", flush=True)
        click_history_row(history, 0)
        self.assertTrue(wait_until(history.confirm_button.isEnabled), selection_evidence(history))
        self.assertGreater(spy.count(), 0)
        self.assertEqual([i.row() for i in history.view.selectionModel().selectedRows()], [0])
        self.assertEqual(history.selected().id, history.model.rows[0].id)
        self.assertEqual(history.selected().status, "opened")
        with patch("morv.ui.whatsapp_history.ask", return_value=False) as ask:
            history.confirm_button.click()
            ask.assert_called_once()
        self.assertEqual(whatsapp_history.history(f.con, f.admin, "customer", self.cid)[0].status, "opened")
        with patch("morv.ui.whatsapp_history.ask", return_value=True) as ask:
            history.confirm_button.click()
            ask.assert_called_once()
        self.assertEqual(whatsapp_history.history(f.con, f.admin, "customer", self.cid)[0].status, "confirmed",
                         selection_evidence(history))
        self.assertFalse(history.confirm_button.isEnabled())

    def test_notification_center_opens_reminders_without_posting(self):
        from PySide6.QtWidgets import QPushButton

        from morv.ui import workers
        from morv.ui.alert_center import AlertCenter
        from morv.ui.shell import MainWindow

        f = self.fixture
        with patch.object(workers, "SYNC", True):
            win = own_widget(self, MainWindow(self.session, self.app))
            win.alert_feed.timer.stop()
            win.health_timer.stop()
            win.show()
            before = tuple(f.con.iterdump())
            dlg = own_widget(self, AlertCenter(self.session, win))
            dlg.show()
            actions = [b for b in dlg.rows.findChildren(QPushButton)
                       if b.accessibleName().startswith("تذكيرات واتساب اليوم")]
            self.assertEqual(len(actions), 1)
            self.assertIn("عقد واحد مؤهل للتذكير", actions[0].accessibleName())
            actions[0].click()
            self.assertEqual(dlg.selected_alert.kind, "whatsapp_reminders")
            self.assertEqual(dlg.selected_key, "installments")
            win.go_key("installments")
            listing = win.pages["installments"].list_page
            listing.search.setText("بحث قديم")
            win.open_business_alert(dlg.selected_alert)
            self.assertEqual(listing.filter_key, "reminders")
            self.assertEqual(listing.search.text(), "")
            self.assertFalse(listing._debounce.isActive())
            self.assertEqual([r[0] for r in listing.model.rows], [self.contract])
            self.assertEqual(listing._reminder_count, 1)
            self.assertEqual(tuple(f.con.iterdump()), before)

    def test_filter_and_selected_contract_action_follow_current_eligibility(self):
        from morv.infra import whatsapp_consents
        from morv.ui.installments_page import InstallmentsPage

        f = self.fixture
        page = own_widget(self, InstallmentsPage(self.session))
        page.resize(1100, 650)
        page.show()
        listing = page.list_page
        self.assertEqual(len(listing._kpi_buttons), 4)
        listing.filter_buttons["reminders"].click()
        self.assertTrue(wait_until(lambda: [r[0] for r in listing.model.rows] == [self.contract]))
        self.assertEqual(listing._reminder_count, 1)
        listing.show_preview_id(self.contract)
        from tools.record_action_checks import check_compact_footer, invoke_record_action, record_actions, record_buttons
        from tools.ui_audit import _settle

        collect, more = record_buttons(listing)
        self.assertEqual([collect.text(), more.text()], ["تحصيل قسط", "المزيد"])
        reminder = record_actions(listing)["تذكير عبر واتساب"]
        self.assertTrue(reminder.isEnabled())
        self.assertFalse(reminder.icon().isNull())
        self.assertTrue(more.property("spacedIcon"))
        self.assertTrue(wait_until(lambda: collect.isVisible() and more.isVisible()
                                   and collect.geometry().top() == more.geometry().top()
                                   and collect.geometry().left() > more.geometry().right()))
        from PySide6.QtCore import QPoint, QRect
        def geometry():
            return listing.preview_footer.rect().getRect(), [
                QRect(b.mapTo(listing.preview_footer, QPoint()), b.size()).getRect() for b in (collect, more)]
        before = geometry()
        _settle(self.app)
        print(f"reminder footer before={before}, settled={geometry()}", flush=True)
        check_compact_footer(listing)
        self.assertEqual(collect.height(), more.height())
        self.assertEqual(collect.objectName(), "primary")
        with patch("morv.ui.installments_page.ContractsPage.preview_whatsapp") as preview:
            invoke_record_action(reminder)
            preview.assert_called_once_with(self.contract)
        whatsapp_consents.revoke(f.con, f.admin, "customer", self.cid, "installment_reminder",
                                 "01100000011", expected=self.grant)
        listing.reload()
        self.assertTrue(wait_until(lambda: not listing.model.rows))
        self.assertEqual(listing._reminder_count, 0)
        listing.filter_buttons["all"].click()
        listing.show_preview_id(self.contract)
        self.assertEqual([b.text() for b in record_buttons(listing)], ["تحصيل قسط", "المزيد"])
        actions = record_actions(listing)
        self.assertEqual(set(actions),
                         {"تحصيل قسط", "كشف حساب العقد", "العقد فقط", "العقد مع جدول الأقساط الأصلي",
                          "جدول الأقساط الأصلي"})
        schedule = actions["جدول الأقساط الأصلي"]
        self.assertTrue(schedule.isEnabled())
        self.assertFalse(schedule.icon().isNull())
        with patch("morv.ui.installments_page.ContractsPage.preview_contract") as preview:
            listing.show_preview_id(self.contract)
            invoke_record_action(record_actions(listing)["جدول الأقساط الأصلي"])
            preview.assert_called_once_with(self.contract, original_schedule=True)
