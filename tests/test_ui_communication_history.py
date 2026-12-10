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


@require_qt()
class DocumentPaginationUiTest(unittest.TestCase):
    def test_shared_paging_preserves_selection_and_read_failure_for_each_dialog(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.core.email_policy import EmailError
        from morv.core.whatsapp import WhatsAppError
        from morv.infra import communication_history, installment_view, whatsapp_returns
        from morv.ui.document_table import PagedDocumentTableDialog
        from morv.ui.whatsapp_history import WhatsAppHistoryDialog
        from morv.ui.whatsapp_receipt_dialogs import InstallmentReceiptsDialog
        from morv.ui.whatsapp_return_dialogs import SaleReturnsWhatsAppDialog

        app = get_app()

        def click_first_row(dlg):
            # QTableView.selectRow() can probe outside the RTL header on Linux.
            # Exercise the real viewport and verify the hit before clicking.
            app.processEvents()
            dlg.view.columns.reflow()
            index = dlg.model.index(0, 0)
            dlg.view.scrollTo(index)
            point = dlg.view.visualRect(index).center()
            self.assertTrue(dlg.view.viewport().rect().contains(point))
            self.assertEqual(dlg.view.indexAt(point), index)
            QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            self.assertEqual([i.row() for i in dlg.view.selectionModel().selectedRows()], [0])

        session = SimpleNamespace(con=object(), user=SimpleNamespace(id=7), readonly=False, trial_demo=False)
        records = tuple(SimpleNamespace(
            id=i, kind="sale_return", number=f"TEST-{i}", day="2026-01-01",
            amount=100, method="cash", at="2026-01-01 10:00", username="Test",
            reference=f"TEST-{i}", destination="01000000000", channel="whatsapp",
            status="opened", user_id=7, confirmed_at=None, customer_id=1, party_id=1
        ) for i in range(101))
        cases = (
            (installment_view, "payment_receipts", InstallmentReceiptsDialog, (session, 1),
             "print_button", "لا توجد إيصالات متاحة", installment_view.ReceiptError),
            (whatsapp_returns, "sale_return_documents", SaleReturnsWhatsAppDialog, (session, 1),
             "preview_button", "لا توجد مرتجعات متاحة", WhatsAppError),
            (communication_history, "history", WhatsAppHistoryDialog, (session, "customer", 1, "Test"),
             "confirm_button", "لا توجد نتائج", EmailError),
        )
        for module, reader, dialog, args, action_name, empty_text, error in cases:
            with self.subTest(dialog=dialog.__name__), patch.object(
                    communication_history, "channels", return_value=("whatsapp",)), patch.object(
                    module, reader, side_effect=lambda *_args, offset=0, **_kw: records[offset:offset + 100]) as fetch, patch.object(
                    installment_view, "collection_view", return_value=SimpleNamespace(
                        rows=(), paid_total=0, remaining_total=0, customer_name="Test", number="IC-TEST")), patch(
                    "morv.ui.whatsapp_receipt_dialogs.whatsapp_receipts.receipt_recipient",
                    side_effect=WhatsAppError("Not configured")), patch(
                    "morv.ui.whatsapp_receipt_dialogs.prepare", side_effect=EmailError("Not configured")):
                dlg = own_widget(self, dialog(*args))
                action = getattr(dlg, action_name)
                dlg.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
                dlg.show()
                self.assertTrue(wait_until(dlg.view.isVisible))
                app.processEvents()
                dlg.view.columns.reflow()
                self.assertIs(type(dlg).selected, PagedDocumentTableDialog.selected)
                self.assertIs(type(dlg).move_page, PagedDocumentTableDialog.move_page)
                self.assertEqual(dlg.model.rowCount(), 100)
                self.assertEqual(dlg.count.text(), "النتائج 1 — 100")
                self.assertFalse(dlg.previous.isEnabled())
                self.assertTrue(dlg.next.isEnabled())
                self.assertIsNone(dlg.selected())
                self.assertFalse(action.isEnabled())
                click_first_row(dlg)
                self.assertIs(dlg.selected(), records[0])
                self.assertTrue(action.isEnabled())
                dlg.next.click()
                self.assertEqual(dlg.offset, 100)
                self.assertEqual(fetch.call_args.kwargs["offset"], 100)
                self.assertEqual(dlg.model.rows, [records[100]])
                self.assertEqual(dlg.count.text(), "النتائج 101 — 101")
                self.assertIsNone(dlg.selected())
                self.assertFalse(action.isEnabled())
                self.assertTrue(dlg.previous.isEnabled())
                self.assertFalse(dlg.next.isEnabled())
                dlg.previous.click()
                self.assertEqual(dlg.offset, 0)
                click_first_row(dlg)
                self.assertIs(dlg.selected(), records[0])
                self.assertTrue(action.isEnabled())
                fetch.side_effect = error("Read refused")
                dlg.reload()
                self.assertEqual(dlg.model.rowCount(), 0)
                self.assertEqual(dlg.count.text(), empty_text)
                self.assertIn("Read refused", dlg.notice.text())
                self.assertIsNone(dlg.selected())
                self.assertFalse(action.isEnabled())
                self.assertFalse(dlg.next.isEnabled())
                self.assertFalse(dlg.previous.isEnabled())
                dlg.hide()
