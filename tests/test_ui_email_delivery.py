"""Exercise the real composer with a rendered PDF and no live email."""
from unittest.mock import patch

from tests.qt_app import get_app, own_widget, require_qt
from tests.test_email_delivery import DeliveryFixture
import unittest


@require_qt()
class EmailDeliveryUiTest(DeliveryFixture, unittest.TestCase):
    def test_invoice_email_is_bound_to_the_reviewed_sale(self):
        from PySide6.QtWidgets import QPushButton
        from morv.infra import sale_view
        from morv.ui import printing
        from morv.ui.sales_page import SalesPage
        from morv.ui.session import Session

        self.app = get_app()
        session = Session(self.con, self.admin)
        page = own_widget(self, SalesPage(session))
        invoice = sale_view.get_sale(self.con, self.sale.id)
        before = self.snapshot()

        def inspect(dialog):
            menu = next(b.menu() for b in dialog.footer.findChildren(QPushButton) if b.text() == "إرسال")
            action = next(a for a in menu.actions() if a.text() == "البريد الإلكتروني")
            with patch("morv.ui.email_documents.open_ref") as opened:
                action.trigger()
                opened.assert_called_once_with(dialog, session, self.ref)
                opened.reset_mock()
                session.trial_demo = True
                try:
                    action.trigger()
                    opened.assert_not_called()
                finally:
                    session.trial_demo = False
            return 0

        with patch.object(printing.PrintPreview, "exec", inspect):
            page.preview_sale(invoice)
        self.assertEqual(self.snapshot(), before)

    def test_preview_before_send_and_no_duplicate_click(self):
        from morv.infra import email_delivery
        from morv.ui import printing, workers
        from morv.ui.email_documents import EmailComposeDialog
        from morv.ui.session import Session

        self.app = get_app()
        dialog = own_widget(self, EmailComposeDialog(Session(self.con, self.admin), self.ref))
        self.assertTrue(dialog.recipient.isReadOnly())
        self.assertEqual(dialog.recipient.text(), "buyer@example.com")
        self.assertFalse(dialog.send_btn.isEnabled())
        before = self.snapshot()
        with patch.object(printing.PrintPreview, "exec", return_value=0):
            dialog.review_attachment()
        self.assertTrue(dialog.send_btn.isEnabled())
        self.assertTrue(dialog.pdf.startswith(b"%PDF-"))
        pdf = dialog.pdf
        dialog.password.setText("fake-password")
        with patch.object(workers, "SYNC", True), patch("morv.ui.email_documents.ask", return_value=True), \
                patch("smtplib.SMTP") as smtp:
            smtp.return_value.send_message.return_value = {}
            dialog.send()
            dialog.send()
            smtp.return_value.send_message.assert_called_once()
            self.assertEqual(next(smtp.return_value.send_message.call_args.args[0].iter_attachments())
                             .get_payload(decode=True), pdf)
        self.assertFalse(dialog.send_btn.isEnabled())
        self.assertEqual(dialog.password.text(), "")
        self.assertEqual(email_delivery.previous(self.con, dialog.data).status, "accepted")
        self.assertEqual(before, self.snapshot())
