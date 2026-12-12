"""Exercise the actual Send menus for newly supported supplier documents."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import get_app, own_widget, require_qt, wait_until
from tests.test_email_delivery import DeliveryFixture


@require_qt()
class SupplierDocumentUiTest(DeliveryFixture, unittest.TestCase):
    def test_purchase_and_payment_send_menus_use_exact_reviewed_documents(self):
        from PySide6.QtCore import QItemSelectionModel
        from morv.infra import purchasing, treasury, whatsapp, whatsapp_consents
        from morv.ui import printing, theme
        from morv.ui.party_documents import PartyDocumentsDialog
        from morv.ui.purchases_page import PurchasesPage
        from morv.ui.session import Session
        from morv.ui.whatsapp_documents import SupplierDocumentWhatsAppPreview

        app = get_app()
        self.addCleanup(theme.apply, app)
        theme.apply(app)
        con, by = self.con, self.admin
        supplier = self.suppliers[0]
        inv = purchasing.post_invoice(con, by, request_key="ui-wa-purchase", supplier_id=supplier.id,
            supplier_invoice_no="WA-1", invoice_date=self.today,
            lines=[purchasing.PurchaseLine(self.battery, 2, 20000)])
        partner = treasury.add_partner(con, by, "Supplier test funding")
        treasury.post_movement(con, by, request_key="ui-wa-funding", kind="partner_capital",
            amount=300000, memo="Funding", partner_id=partner.id, money_account="1110", movement_date=self.today)
        payment = treasury.post_movement(con, by, request_key="ui-wa-payment", kind="supplier_payment",
            amount=10000, memo="Payment", supplier_id=supplier.id, money_account="1110", movement_date=self.today)
        old = whatsapp.load(con)
        whatsapp.save(con, by, replace(old, enabled=True, enabled_types=("purchase_invoice", "supplier_payment")),
                      expected=old)
        session = Session(con, by)
        purchases = own_widget(self, PurchasesPage(session))
        party = own_widget(self, PartyDocumentsDialog(session, "supplier", supplier.id))
        party.show()
        party.tabs.setCurrentWidget(party.history_panel)
        history = party.history_panel
        self.assertTrue(wait_until(lambda: not history._loading and history.proxy.rowCount() == 1))
        history.view.selectionModel().select(history.proxy.index(0, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
        self.assertEqual(party._target().id, payment.id)

        def check(kind, identity, callback, eligible):
            verified = []

            def inspect(dialog):
                dialog.show()
                app.processEvents()
                actions = {a.text(): a for a in dialog._send_button.menu().actions()}
                self.assertIn("البريد", actions)
                self.assertEqual("واتساب" in actions, eligible)
                if eligible:
                    def share(preview):
                        self.assertEqual((preview.kind, preview.document_id), (kind, identity))
                        self.assertFalse(preview.save_button.isEnabled())
                        preview.phone.setCurrentIndex(1)
                        self.assertTrue(preview.save_button.isEnabled())
                        self.assertEqual(preview.prepared.document, dialog.table)
                        before = self.snapshot()
                        with tempfile.TemporaryDirectory() as folder:
                            destination = Path(folder) / "document.pdf"
                            with patch("morv.ui.whatsapp_documents.QFileDialog.getSaveFileName",
                                       return_value=(str(destination), "PDF (*.pdf)")), \
                                    patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop:
                                preview.save_button.click()
                                self.assertTrue(destination.read_bytes().startswith(b"%PDF-"))
                                desktop.openUrl.assert_not_called()
                        self.assertEqual(self.snapshot(), before)
                        return 0

                    with patch.object(SupplierDocumentWhatsAppPreview, "exec", autospec=True, side_effect=share) as opened:
                        actions["واتساب"].trigger()
                        opened.assert_called_once()
                verified.append(True)
                dialog.hide()
                return 0

            with patch.object(printing.ReportPreview, "exec", autospec=True, side_effect=inspect):
                callback()
            self.assertEqual(verified, [True])

        for kind, identity, callback in (
                ("purchase_invoice", inv.id, lambda: purchases.list_page.preview_invoice(inv.id)),
                ("supplier_payment", payment.id, party.preview)):
            with self.subTest(kind=kind):
                check(kind, identity, callback, False)
                grant = whatsapp_consents.grant(con, by, "supplier", supplier.id, kind, supplier.mobile,
                                                confirmed=True, expected=None)
                check(kind, identity, callback, True)
                whatsapp_consents.revoke(con, by, "supplier", supplier.id, kind, supplier.mobile, expected=grant)
                check(kind, identity, callback, False)
