"""Check the actual installment Send menu and PDF preparation without external communication."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import test_whatsapp_installment_documents
from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class InstallmentDocumentUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session

        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        self.f = test_whatsapp_installment_documents.InstallmentDocumentTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.session = Session(self.f.con, self.f.admin)

    def test_email_targets_displayed_contract_and_history_statement(self):
        from morv.core.email_policy import EmailConfig
        from dataclasses import replace
        from morv.infra import email_config, email_contacts, installments, whatsapp, whatsapp_consents
        from morv.infra.db.connection import transaction
        from morv.infra.email_documents import Ref
        from morv.ui import printing
        from morv.ui.installments_page import InstallmentsPage
        from morv.ui.whatsapp_receipt_dialogs import InstallmentReceiptsDialog

        con, admin = self.f.con, self.f.admin
        with transaction(con):
            email_contacts.apply(con, admin, "customer", self.f.cid, "customer@example.com",
                                 True, expected=("", False), confirmed=True)
        email_config.save(con, admin, EmailConfig(enabled=True, host="smtp.example.com",
                          username="shop@example.com", sender="shop@example.com"),
                          expected=email_config.load(con))
        page = own_widget(self, InstallmentsPage(self.session)).list_page
        history = own_widget(self, InstallmentReceiptsDialog(self.session, self.f.contract))
        self.f.grant("installment_schedule")

        def check(kind, callback, has_whatsapp, identity=None):
            verified = []

            def inspect(dialog):
                dialog.show()
                self.app.processEvents()
                actions = {a.text(): a for a in dialog._send_button.menu().actions()}
                self.assertEqual("واتساب" in actions, has_whatsapp)
                self.assertIn("البريد", actions)
                with patch("morv.ui.email_documents.open_ref") as opened:
                    actions["البريد"].trigger()
                    opened.assert_called_once_with(dialog, self.session, Ref(kind, self.f.contract if identity is None else identity))
                verified.append(True)
                dialog.hide()
                return 0

            with patch.object(printing.PrintPreview, "exec", autospec=True, side_effect=inspect):
                callback()
            self.assertEqual(verified, [True])

        check("installment_contract", lambda: page.preview_contract(self.f.contract), False)
        self.f.grant("installment_contract")
        check("installment_contract", lambda: page.preview_contract(self.f.contract), True)
        check("installment_schedule", history.print_statement, True)
        self.f.grant("installment_original_schedule")
        check("installment_original_schedule", lambda: page.preview_original_schedule(self.f.contract), True)

        payment = installments.collect_payment(con, admin, request_key="ui-send-receipt",
            contract_id=self.f.contract, amount=50000, method="cash")
        history.reload()
        receipt = history.model.rows[0]
        self.assertEqual(receipt.id, payment.id)
        with patch.object(history, "selected", return_value=receipt):
            check("installment_receipt", history.print_selected, False, payment.id)
            config = whatsapp.load(con)
            whatsapp.save(con, admin, replace(config, enabled_types=(*config.enabled_types, "installment_receipt")),
                          expected=config)
            whatsapp_consents.grant(con, admin, "customer", self.f.cid, "installment_receipt",
                                    "01100000011", confirmed=True, expected=None)
            check("installment_receipt", history.print_selected, True, payment.id)

    def test_real_document_menu_and_each_pdf(self):
        from morv.core.whatsapp_policy import INSTALLMENT_DOCUMENT_LABELS
        from morv.ui import printing
        from morv.ui.installments_page import InstallmentsPage
        from morv.ui.whatsapp_documents import InstallmentWhatsAppPreview

        page = own_widget(self, InstallmentsPage(self.session)).list_page
        self.f.grant("installment_reminder")

        def open_document(kind):
            if kind == "installment_schedule":
                page.preview_statement(self.f.contract)
            elif kind == "installment_original_schedule":
                page.preview_original_schedule(self.f.contract)
            else:
                page.preview_contract(self.f.contract, combined=kind == "installment_bundle")

        for kind in INSTALLMENT_DOCUMENT_LABELS:
            with self.subTest(kind=kind):
                verified = []

                def absent(dialog, verified=verified):
                    self.assertTrue(dialog._send_button is None or not any(
                        action.text() == "واتساب" for action in dialog._send_button.menu().actions()))
                    verified.append(True)
                    return 0

                with patch.object(printing.PrintPreview, "exec", autospec=True, side_effect=absent):
                    open_document(kind)
                self.assertEqual(verified, [True])
                self.f.grant(kind)

                def inspect(dialog, kind=kind, verified=verified):
                    actions = dialog._send_button.menu().actions()
                    action, = (a for a in actions if a.text() == "واتساب")
                    self.assertTrue(action.isEnabled())

                    def inspect_share(share):
                        self.assertEqual(share.kind, kind)
                        self.assertEqual(share.contract_id, self.f.contract)
                        self.assertFalse(share.save_button.isEnabled())
                        share.phone.setCurrentIndex(1)
                        self.assertTrue(share.save_button.isEnabled())
                        self.assertEqual(share._document(share.prepared), dialog.doc)
                        before = tuple(self.f.con.iterdump())
                        with tempfile.TemporaryDirectory() as folder:
                            destination = Path(folder) / "document.pdf"
                            with patch("morv.ui.whatsapp_documents.QFileDialog.getSaveFileName",
                                       return_value=(str(destination), "PDF (*.pdf)")), \
                                    patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop:
                                share.save_button.click()
                                self.assertTrue(destination.read_bytes().startswith(b"%PDF-"))
                                desktop.openUrl.assert_not_called()
                        self.assertEqual(tuple(self.f.con.iterdump()), before)
                        verified.append(True)
                        return 0

                    with patch.object(InstallmentWhatsAppPreview, "exec", autospec=True, side_effect=inspect_share):
                        action.trigger()
                    return 0

                with patch.object(printing.PrintPreview, "exec", autospec=True, side_effect=inspect):
                    open_document(kind)
                self.assertEqual(verified, [True, True])
