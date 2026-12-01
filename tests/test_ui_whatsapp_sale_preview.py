"""Verify the real sale preview chooses a consented number and revalidates before rendering."""
import unittest
from unittest.mock import patch

from tests import test_whatsapp_documents
from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class SaleWhatsAppPreviewTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session

        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        self.fixture = test_whatsapp_documents.SalePreviewTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.session = Session(self.fixture.con, self.fixture.cashier)

    def test_preview_requires_selection_and_checks_current_consent_before_invoice(self):
        from morv.infra import whatsapp_consents
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        f = self.fixture
        before = tuple(f.con.iterdump())
        dlg = own_widget(self, SaleWhatsAppPreview(self.session, f.sale.id))
        dlg.show()
        self.assertIsNone(dlg.phone.currentData())
        self.assertEqual(dlg.phone.count(), 2)
        self.assertFalse(dlg.invoice_button.isEnabled())
        self.assertEqual(dlg.message.toPlainText(), "")
        dlg.phone.setCurrentIndex(1)
        self.assertEqual(dlg.phone.currentData(), "+201100000011")
        self.assertIn(f.sale.number, dlg.message.toPlainText())
        self.assertTrue(dlg.invoice_button.isEnabled())
        self.assertEqual(tuple(f.con.iterdump()), before)
        with patch("morv.ui.whatsapp_documents.printing.PrintPreview") as render:
            dlg.preview_invoice()
            self.assertEqual(render.call_args.args[1].paper, "a4")
            render.return_value.print_btn.hide.assert_called_once()
            render.return_value.exec.assert_called_once()
        whatsapp_consents.revoke(f.con, f.admin, "customer", f.customer, "sale",
                                 "01100000011", expected=f.consent)
        before = tuple(f.con.iterdump())
        with patch("morv.ui.whatsapp_documents.printing.PrintPreview") as render:
            dlg.preview_invoice()
            render.assert_not_called()
        self.assertFalse(dlg.invoice_button.isEnabled())
        self.assertEqual(dlg.message.toPlainText(), "")
        self.assertEqual(tuple(f.con.iterdump()), before)

    def test_record_action_only_appears_for_eligible_sale(self):
        from PySide6.QtWidgets import QPushButton
        from morv.ui.sales_page import SalesPage

        f = self.fixture
        page = own_widget(self, SalesPage(self.session))
        page.show()
        for sale, expected in ((f.sale, True), (f.other_sale, False), (f.anonymous, False)):
            page.show_preview_id(sale.id)
            self.assertEqual(any(b.text() == "معاينة واتساب" and b.isVisibleTo(page.preview_footer)
                                 for b in page.preview_footer.findChildren(QPushButton)), expected)
