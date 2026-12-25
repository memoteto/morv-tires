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

        with patch.object(printing.PrintPreview, "exec", inspect), \
                patch("morv.ui.email_documents.open_ref") as opened:
            page.preview_sale(invoice)
        self.assertEqual(self.snapshot(), before)

    def test_party_email_paths_preserve_receipts_payments_and_independent_permissions(self):
        from dataclasses import replace
        from datetime import date

        from PySide6.QtCore import QItemSelectionModel
        from morv.core.sales_rules import Payment
        from morv.infra import customer_receipts, customers, email_documents, purchasing, sales, treasury, users
        from morv.ui.customers_page import CustomersPage
        from morv.ui.deposit_dialogs import CustomerDocumentsDialog
        from morv.ui.purchase_return_dialogs import SupplierReturnsDialog
        from morv.ui.party_account_dialog import PartyAccountDialog
        from morv.ui.session import Session
        from morv.ui.suppliers_page import SuppliersPage
        from tests.qt_app import wait_until
        from tools.ui_audit import _settle
        from tools.record_action_checks import invoke_record_action, record_actions

        self.app = get_app()
        self.c = customers.update(self.con, self.admin, replace(self.c, credit_limit=100000))
        sales.post_sale(self.con, self.admin, request_key="email-party-credit-sale", customer_id=self.c.id,
                        sale_date=self.today, lines=[sales.SaleLineIn(self.item, 4, 10000)],
                        payments=[Payment("credit", 40000)])
        receipt = customer_receipts.post_receipt(
            self.con, self.admin, request_key="email-party-receipt", customer_id=self.c.id,
            amount=10000, method="cash", receipt_date=self.today)
        supplier = self.suppliers[0]
        purchasing.post_invoice(self.con, self.admin, request_key="email-party-purchase",
                                supplier_id=supplier.id, supplier_invoice_no="EM-PS",
                                invoice_date=self.today, lines=[purchasing.PurchaseLine(self.battery, 2, 20000)])
        payment = treasury.post_movement(self.con, self.admin, request_key="email-party-payment",
                                         kind="supplier_payment", amount=10000, memo="Test payment",
                                         money_account="1110", supplier_id=supplier.id, movement_date=self.today)
        session = Session(self.con, self.admin)
        before = self.snapshot()

        def verify(callback, preview_name, ref):
            with patch(f"morv.ui.printing.{preview_name}") as preview, patch(
                    "morv.ui.email_documents.open_ref") as opened:
                callback()
                preview.assert_called_once()
                entries = preview.return_value.add_document_menu.call_args.args[2]
                next(fn for label, fn, _enabled, _icon in entries if label == "البريد الإلكتروني")()
                opened.assert_called_once_with(preview.return_value, session, ref)

        for kind, page_type, party, movement, ref_kind, key, preview_name in (
                ("customer", CustomersPage, self.c, receipt, "customer_receipt",
                 ("receipt", receipt.id), "PrintPreview"),
                ("supplier", SuppliersPage, supplier, payment, "supplier_payment",
                 ("payment", "supplier_payment", payment.id), "ReportPreview")):
            choices = email_documents.choices(self.con, self.admin, kind, party.id)
            self.assertEqual({ref.kind for ref, _ in choices}, {f"{kind}_statement", ref_kind})
            self.assertIn(email_documents.Ref(ref_kind, movement.id), [ref for ref, _ in choices])
            page = own_widget(self, page_type(session))
            page.show_preview_id(party.id)
            actions = record_actions(page)
            self.assertIn("حساب العميل" if kind == "customer" else "حساب المورد", actions)
            self.assertNotIn("إرسال بالبريد", actions)
            self.assertNotIn("إرسال سند سداد", actions)
            if kind == "customer":
                dialog = own_widget(self, CustomerDocumentsDialog(session, party.id, party.name,
                                                                  with_statement=True))
            else:
                dialog = own_widget(self, SupplierReturnsDialog(session, party.id, party.name,
                                                               with_statement=True))
            dialog.show()
            panel = dialog.statement_panel
            panel.period_filter.setCurrentIndex(panel.period_filter.findData("month"))
            statement_ref = email_documents.Ref(f"{kind}_statement", party.id,
                start=date.today().replace(day=1).isoformat(), end=self.today)
            verify(dialog.statement_button.click, "ReportPreview", statement_ref)
            # The account menu captures the opener when its actions are built.
            with patch("morv.ui.printing.ReportPreview") as preview, patch(
                    "morv.ui.email_documents.open_ref") as opened:
                account = own_widget(self, PartyAccountDialog(session, kind, party.id, party.name))
                account.show()
                account.mode_filter.setCurrentIndex(account.mode_filter.findData(
                    "1310" if kind == "customer" else "2110"))
                account.period_filter.setCurrentIndex(account.period_filter.findData("month"))
                _settle(self.app)
                prepared = email_documents.prepare(self.con, self.admin, statement_ref)
                self.assertEqual(account.statement_report_actions().table, prepared.document)
                self.assertIn("البريد الإلكتروني", account.send_actions)
                account.send_actions["البريد الإلكتروني"].trigger()
                opened.assert_called_once_with(account, session, statement_ref)
                preview.assert_not_called()
                opened.reset_mock()
                session.trial_demo = True
                try:
                    account.send_actions["البريد الإلكتروني"].trigger()
                    opened.assert_not_called()
                finally:
                    session.trial_demo = False
                self.assertTrue(account.isVisible())
                account.close()
            dialog._statement_tabs.setCurrentIndex(1)
            self.assertTrue(wait_until(lambda dialog=dialog: not dialog._loading))
            row = next(i for i, record in enumerate(dialog.model.rows) if record.key == key)
            dialog.view.selectionModel().select(dialog.proxy.mapFromSource(dialog.model.index(row, 0)),
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
            self.assertTrue(dialog.document_button.isEnabled())
            verify(dialog.document_button.click, preview_name, email_documents.Ref(ref_kind, movement.id))
            dialog.close()

        self.assertEqual(self.snapshot(), before)
        for permission in ("treasury.manage", "email.communicate"):
            users.set_permission(self.con, self.admin, self.cashier.id, permission, True)
        users.set_permission(self.con, self.admin, self.cashier.id, "reports.view", False)
        restricted = Session(self.con, self.cashier)
        page = own_widget(self, SuppliersPage(restricted))
        page.show_preview_id(supplier.id)
        actions = record_actions(page)
        self.assertNotIn("حساب المورد", actions)
        self.assertIn("إرسال سند سداد", actions)
        with patch("morv.ui.email_documents.open_ref") as opened:
            invoke_record_action(actions["إرسال سند سداد"])
            opened.assert_called_once_with(page, restricted, email_documents.Ref("supplier_payment", payment.id))

    def test_the_party_name_is_shown_as_text_never_as_markup(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        from morv.ui.email_documents import EmailComposeDialog
        from morv.ui.session import Session

        dialog = own_widget(self, EmailComposeDialog(Session(self.con, self.admin), self.ref))
        shown = [label for label in dialog.findChildren(QLabel) if dialog.data.name in label.text()]
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0].textFormat(), Qt.TextFormat.PlainText)

    def test_a_confirmation_question_is_never_read_as_markup(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        from morv.ui.modal import Confirm

        get_app()
        question = "إرسال المستند إلى <b>شركة</b> — a@example.com؟"
        box = own_widget(self, Confirm("تأكيد", question))
        label = next(w for w in box.findChildren(QLabel) if w.text() == question)
        self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)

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
