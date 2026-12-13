"""Exercise real return entry points, PDF export and current authorization."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import test_whatsapp_returns
from tests.qt_app import get_app, own_widget, require_qt, wait_until
from tests.whatsapp_history_checks import assert_contact_additions


def click_row(test, dialog, index):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    dialog.view.scrollTo(index)
    point = dialog.view.visualRect(index).center()
    test.assertTrue(dialog.view.viewport().rect().contains(point))
    test.assertEqual(dialog.view.indexAt(point), index)
    QTest.mouseClick(dialog.view.viewport(), Qt.MouseButton.LeftButton, pos=point)


@require_qt()
class SaleReturnUiTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import whatsapp_consents as consents
        from morv.ui import theme
        from morv.ui.session import Session

        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        self.f = test_whatsapp_returns.SaleReturnPreviewTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.sale, self.posted = self.f.post_return()
        self.grant = consents.grant(self.f.con, self.f.admin, "customer", self.f.customer, "sale_return",
                                   "01000000002", confirmed=True, expected=None)
        self.session = Session(self.f.con, self.f.admin)

    def test_sale_action_does_not_depend_on_invoice_message_permission(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDialog
        from morv.ui.sales_page import SalesPage
        from morv.ui.whatsapp_return_dialogs import SaleReturnsWhatsAppDialog

        page = own_widget(self, SalesPage(self.session))
        page.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        page.resize(1366, 700)
        page.show()
        page.show_preview_id(self.sale.id)
        from tools.record_action_checks import action_host, invoke_record_action, record_actions
        actions = record_actions(page)
        self.assertNotIn("معاينة واتساب", actions)
        action = actions["مرتجعات الفاتورة"]
        self.assertTrue(wait_until(lambda: action_host(page, action).isVisible() and action.isEnabled()))

        def inspect(dialog):
            self.assertEqual(dialog.sale_id, self.sale.id)
            self.assertEqual([doc.id for doc in dialog.model.rows], [self.posted.id])
            self.assertIsNone(dialog.selected())
            self.assertFalse(dialog.preview_button.isEnabled())
            return QDialog.DialogCode.Rejected

        before = tuple(self.f.con.iterdump())
        with patch.object(SaleReturnsWhatsAppDialog, "exec", autospec=True, side_effect=inspect) as opened:
            invoke_record_action(action)
            opened.assert_called_once()
        self.assertEqual(tuple(self.f.con.iterdump()), before)

    def test_selection_pdf_and_handoff_uses_exact_return(self):
        from PySide6.QtCore import Qt
        from morv.ui.whatsapp_documents import ReturnWhatsAppPreview, return_table
        from morv.ui.whatsapp_return_dialogs import SaleReturnsWhatsAppDialog

        dlg = own_widget(self, SaleReturnsWhatsAppDialog(self.session, self.sale.id))
        dlg.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dlg.show()
        self.assertTrue(wait_until(dlg.view.isVisible))
        dlg.view.columns.reflow()
        self.assertFalse(dlg.preview_button.isEnabled())
        click_row(self, dlg, dlg.model.index(0, 0))
        self.assertEqual(dlg.selected().id, self.posted.id)
        with patch("morv.ui.printing.ReportPreview") as local, patch(
                "morv.ui.whatsapp_documents.open_return_whatsapp") as opened:
            dlg.preview_button.click()
            entries = local.return_value.add_document_menu.call_args.args[2]
            next(callback for label, callback, _enabled, _icon in entries if label == "واتساب")()
            opened.assert_called_once_with(local.return_value, self.session, "sale_return",
                                           self.posted.id, self.f.customer)
        preview = own_widget(self, ReturnWhatsAppPreview(
            self.session, "sale_return", self.posted.id, self.f.customer))
        self.assertFalse(preview.open_button.isEnabled())
        preview.phone.setCurrentIndex(1)
        table = return_table(preview.prepared.document)
        amounts = {cells[0]: cells[-1] for kind, cells in table.rows if kind != "line"}
        self.assertEqual(amounts["إجمالي مرتجع البيع"], 114000)
        self.assertEqual(amounts["ضريبة المرتجع"], 14000)
        self.assertEqual(amounts["تخفيض مديونية العميل"], 100000)
        before = tuple(self.f.con.iterdump())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "return.pdf"
            with patch("morv.ui.whatsapp_documents.QFileDialog") as picker, \
                    patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop:
                picker.getSaveFileName.return_value = (str(path), "PDF (*.pdf)")
                preview.save_button.click()
                pdf = path.read_bytes()
                self.assertTrue(pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF"))
                desktop.openUrl.assert_not_called()
                self.assertEqual(tuple(self.f.con.iterdump()), before)
                desktop.openUrl.return_value = True
                preview.open_button.click()
                desktop.openUrl.assert_called_once()
        assert_contact_additions(self, self.f.con, before, ("sale_return", "opened"))


@require_qt()
class PurchaseReturnUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session

        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        self.f = test_whatsapp_returns.PurchaseReturnPreviewTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        line = self.f.f.buy_line(2, 100000, freight_amount=20000, freight_taxable=True)
        self.posted = self.f.f.send(line, tax=14000, settlement_amount=114000,
                                    credit_note_ref="CN-1", settlement_reason="الشحن غير مسترد")
        self.session = Session(self.f.con, self.f.admin)

    def test_selected_supplier_return_and_reversal_refusal(self):
        from PySide6.QtCore import Qt
        from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
        from morv.ui.whatsapp_documents import ReturnWhatsAppPreview, return_table

        dlg = own_widget(self, SupplierReturnsDialog(self.session, self.f.f.sup, "Test supplier"))
        dlg.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dlg.show()
        self.assertTrue(wait_until(lambda: dlg.proxy.rowCount() == 1 and dlg.view.isVisible()))
        self.assertIsNone(dlg.document_button)
        dlg.view.columns.reflow()
        click_row(self, dlg, dlg.proxy.index(0, 0))
        self.assertEqual(dlg.selected_record().key, self.posted.id)
        self.assertTrue(wait_until(lambda: dlg.document_button is not None and dlg.document_button.isVisible()))
        self.assertTrue(dlg.document_button.isEnabled())
        with patch("morv.ui.printing.ReportPreview") as local, patch(
                "morv.ui.whatsapp_documents.open_return_whatsapp") as opened:
            dlg.document_button.click()
            entries = local.return_value.add_document_menu.call_args.args[2]
            next(callback for label, callback, _enabled, _icon in entries if label == "واتساب")()
            opened.assert_called_once_with(local.return_value, self.session, "purchase_return",
                                           self.posted.id, self.f.f.sup)
        preview = own_widget(self, ReturnWhatsAppPreview(
            self.session, "purchase_return", self.posted.id, self.f.f.sup))
        preview.phone.setCurrentIndex(1)
        self.assertIsNotNone(preview.prepared)
        table = return_table(preview.prepared.document)
        self.assertIsNone(table.rows[0][1][-1])
        self.assertEqual(table.rows[-1][1][-1], 114000)
        self.assertNotIn(110000, [cells[-1] for _, cells in table.rows])
        self.f.f.reverse(self.posted)
        before = tuple(self.f.con.iterdump())
        with patch("morv.ui.whatsapp_documents.QFileDialog") as picker, \
                patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop:
            preview.save_invoice()
            preview.open_whatsapp()
            picker.getSaveFileName.assert_not_called()
            desktop.openUrl.assert_not_called()
        self.assertEqual(tuple(self.f.con.iterdump()), before)
        with patch("morv.ui.printing.ReportPreview") as local, patch(
                "morv.ui.whatsapp_documents.open_return_whatsapp") as opened:
            dlg.preview_document()
            self.assertIn("معكوس", local.call_args.args[1].subtitle)
            self.assertEqual(local.return_value.add_document_menu.call_args.args[2], [])
            opened.assert_not_called()
        self.assertTrue(dlg.document_button.isEnabled())
