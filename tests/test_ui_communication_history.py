"""Verify the existing party history dialog displays both channels without false confirmation."""
import unittest

from tests.qt_app import get_app, own_widget, require_qt, wait_until
from tests.test_communication_history import HistoryFixture
from tests.whatsapp_history_checks import click_history_row


@require_qt()
class CommunicationHistoryUiTest(HistoryFixture, unittest.TestCase):
    def test_mixed_history_filters_and_email_cannot_be_confirmed(self):
        from PySide6.QtCore import Qt
        from morv.ui.session import Session
        from morv.ui.whatsapp_history import WhatsAppHistoryDialog

        app = get_app()
        dlg = own_widget(self, WhatsAppHistoryDialog(Session(self.con, self.admin), "customer", self.c.id, self.c.name))
        dlg.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dlg.show()
        self.assertTrue(wait_until(dlg.view.isVisible))
        app.processEvents()
        dlg.view.columns.reflow()
        self.assertEqual([r.channel for r in dlg.model.rows], ["email", "whatsapp"])
        self.assertIsNone(dlg.selected())
        click_history_row(dlg, 0)
        self.assertEqual(dlg.selected().id, self.email_id)
        self.assertFalse(dlg.confirm_button.isEnabled())
        before = tuple(self.con.iterdump())
        dlg.confirm_selected()
        self.assertEqual(tuple(self.con.iterdump()), before)
        dlg.channel.setCurrentIndex(dlg.channel.findData("whatsapp"))
        self.assertEqual([r.id for r in dlg.model.rows], [self.wa_id])
        self.assertIsNone(dlg.selected())
        click_history_row(dlg, 0)
        self.assertTrue(wait_until(dlg.confirm_button.isEnabled))
        dlg.channel.setCurrentIndex(dlg.channel.findData("email"))
        self.assertEqual([r.id for r in dlg.model.rows], [self.email_id])
        self.assertFalse(dlg.confirm_button.isEnabled())
