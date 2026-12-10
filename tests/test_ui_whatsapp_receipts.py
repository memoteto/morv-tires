"""Exercise posted receipt preview, PDF, current consent and explicit document selection."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from tests import test_whatsapp_receipts
from tests.qt_app import get_app, own_widget, require_qt, wait_until
from tests.whatsapp_history_checks import assert_contact_additions


@require_qt()
class ReceiptUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session

        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        self.f = test_whatsapp_receipts.ReceiptPreviewTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.grant = self.f.grant()
        self.session = Session(self.f.con, self.f.admin)

    def test_customer_history_selects_only_the_exact_receipt(self):
        from PySide6.QtCore import QItemSelectionModel
        from morv.ui.deposit_dialogs import CustomerDocumentsDialog

        f = self.f
        dlg = own_widget(self, CustomerDocumentsDialog(self.session, f.f.cust, "Test"))
        dlg.show()
        self.assertTrue(wait_until(lambda: dlg.model.rowCount() == 1))
        self.assertIsNone(dlg.selected_record())
        self.assertIsNone(dlg.wa_btn)
        dlg.view.selectionModel().select(dlg.proxy.index(0, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
        self.assertIsNotNone(dlg.wa_btn)
        self.assertTrue(dlg.wa_btn.isEnabled())
        with patch("morv.ui.whatsapp_documents.open_receipt_whatsapp") as opened:
            dlg.wa_btn.click()
            opened.assert_called_once_with(dlg, self.session, "customer_receipt", f.doc.id, f.f.cust)
        dlg.search.setText("no-match")
        dlg.apply_search()
        self.assertTrue(dlg.wa_btn.isHidden())
        self.assertFalse(dlg.wa_btn.isEnabled())

    def test_preview_and_pdf_read_only_then_explicit_audit_only_handoff(self):
        from morv.ui.whatsapp_documents import ReceiptWhatsAppPreview

        f = self.f
        dlg = own_widget(self, ReceiptWhatsAppPreview(self.session, "customer_receipt", f.doc.id, f.f.cust))
        dlg.show()
        self.assertFalse(dlg.open_button.isEnabled())
        self.assertFalse(dlg.save_button.isEnabled())
        dlg.phone.setCurrentIndex(1)
        self.assertTrue(dlg.invoice_button.isEnabled())
        before = tuple(f.con.iterdump())
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "receipt.pdf"
            with patch("morv.ui.whatsapp_documents.QFileDialog") as picker, \
                    patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop:
                picker.getSaveFileName.return_value = (str(destination), "PDF (*.pdf)")
                dlg.save_button.click()
                pdf = destination.read_bytes()
                self.assertTrue(pdf.startswith(b"%PDF-"))
                self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
                desktop.openUrl.assert_not_called()
                self.assertEqual(tuple(f.con.iterdump()), before)
                desktop.openUrl.return_value = True
                dlg.open_button.click()
                desktop.openUrl.assert_called_once()
                url = urlsplit(bytes(desktop.openUrl.call_args.args[0].toEncoded()).decode("ascii"))
                self.assertEqual((url.scheme, url.netloc, url.path), ("https", "wa.me", "/201000000011"))
                self.assertEqual(parse_qs(url.query), {"text": [dlg.message.toPlainText()]})
        assert_contact_additions(self, f.con, before, ("customer_receipt", "opened"))

    def test_revoked_consent_refuses_save_and_handoff_after_review(self):
        from morv.infra import whatsapp_consents
        from morv.ui.whatsapp_documents import ReceiptWhatsAppPreview

        f = self.f
        dlg = own_widget(self, ReceiptWhatsAppPreview(self.session, "customer_receipt", f.doc.id, f.f.cust))
        dlg.phone.setCurrentIndex(1)
        whatsapp_consents.revoke(f.con, f.admin, "customer", f.f.cust, "customer_receipt",
                                 "01000000011", expected=self.grant)
        before = tuple(f.con.iterdump())
        with patch("morv.ui.whatsapp_documents.QFileDialog") as picker, \
                patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop:
            dlg.save_invoice()
            dlg.open_whatsapp()
            picker.getSaveFileName.assert_not_called()
            desktop.openUrl.assert_not_called()
        self.assertEqual(tuple(f.con.iterdump()), before)


@require_qt()
class InstallmentReceiptUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session

        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        self.f = test_whatsapp_receipts.InstallmentReceiptTest()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.session = Session(self.f.con, self.f.admin)

    def test_audit_receipt_fixture_keeps_reminder_eligible_across_themes(self):
        from dataclasses import replace
        from datetime import date

        from morv.infra import installment_view, installments, whatsapp, whatsapp_consents, whatsapp_reminders
        from tools.whatsapp_samples import _audit_contract, _audit_receipt_payment, _party

        con, by = self.f.con, self.f.admin
        con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('service','AUDIT-WA','Test','test',10000,10000,10000)")
        party = _party(self.session, "customer", "Reminder fixture", "01099997777", "01199997777")
        contract = _audit_contract(con, by, party, "audit-wa-reminder")
        before = installment_view.collection_view(con, contract)
        offset = (date.today() - date.fromisoformat(before.rows[0].due_date)).days
        config = whatsapp.load(con)
        enabled = replace(config, enabled_types=("installment_reminder", "installment_receipt"),
                          reminder_offsets=(offset,))
        whatsapp.save(con, by, enabled, expected=config)
        self.assertEqual(whatsapp_reminders.reminder_count(con, by), 1)
        self.assertTrue(whatsapp_consents.status(
            con, by, "customer", party.id, "installment_reminder", party.mobile).active)
        receipt_contract, _, payment = _audit_receipt_payment(self.session)
        self.assertNotEqual(receipt_contract, contract)
        self.assertEqual(installment_view.collection_view(con, contract), before)
        self.assertEqual(whatsapp_reminders.reminder_count(con, by), 1)
        snapshot = tuple(con.iterdump())
        self.assertEqual(_audit_receipt_payment(self.session)[::2], (receipt_contract, payment))
        self.assertEqual(tuple(con.iterdump()), snapshot)
        self.assertEqual(whatsapp_reminders.reminder_count(con, by), 1)
        # Reproduce the previous fixture's failure with its actual amount and oldest-first allocation.
        installments.collect_payment(con, by, request_key="audit-old-shared-contract",
                                     contract_id=contract, amount=10000, method="cash")
        after = installment_view.collection_view(con, contract)
        self.assertEqual((before.rows[0].remaining, after.rows[0].remaining), (8625, 0))
        self.assertEqual(whatsapp_reminders.reminder_count(con, by), 0)

    def test_contract_action_opens_actual_receipts_and_rechecks_current_access(self):
        from dataclasses import replace

        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDialog, QPushButton
        from morv.infra import users, whatsapp, whatsapp_consents
        from morv.ui.installments_page import InstallmentsPage
        from morv.ui.session import Session
        from morv.ui.whatsapp_receipt_dialogs import InstallmentReceiptsDialog

        f = self.f
        con, by, cashier = f.con, f.admin, f.f.cashier
        users.set_permission(con, by, cashier.id, "installments.manage", True)
        users.set_permission(con, by, cashier.id, "whatsapp.communicate", True)
        session = Session(con, cashier)
        page = own_widget(self, InstallmentsPage(session))
        page.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        page.resize(1366, 700)
        page.show()
        listing = page.list_page

        def actions():
            return {b.text(): b for _, buttons in listing._action_groups for b in buttons}

        def visible_labels():
            return {b.text() for b in listing.preview_footer.findChildren(QPushButton)
                    if b.isVisibleTo(listing.preview_footer) and b.isVisible()}

        def receipt_action(contract_id, expected):
            listing.show_preview_id(contract_id)
            labels = {"تحصيل قسط", "كشف حساب العقد", "طباعة العقد", "طباعة جدول السداد", "طباعة العقد والجدول"}
            if expected:
                labels.add("إيصالات التحصيل")
            self.assertEqual(set(actions()), labels)
            statement = actions()["كشف حساب العقد"]
            self.assertTrue(statement.isHidden())
            self.assertFalse(statement.isEnabled())
            expected_visible = labels - {"كشف حساب العقد"}
            self.assertTrue(wait_until(lambda: visible_labels() == expected_visible),
                            f"Expected visible actions {expected_visible}; got {visible_labels()}")
            self.assertEqual(visible_labels(), expected_visible)
            self.assertTrue(actions()["تحصيل قسط"].isEnabled())
            self.assertTrue(actions()["طباعة العقد"].isEnabled())
            self.assertTrue(actions()["طباعة جدول السداد"].isEnabled())
            print(f"WA13 contract actions: expected_receipt={expected}; registered={sorted(labels)}; "
                  f"visible={sorted(visible_labels())}; statement_hidden={statement.isHidden()}; "
                  f"statement_enabled={statement.isEnabled()}", flush=True)
            if expected:
                button = actions()["إيصالات التحصيل"]
                self.assertTrue(button.isEnabled())
                self.assertTrue(button.property("spacedIcon"))
                self.assertIs(button.parentWidget(), actions()["كشف حساب العقد"].parentWidget())
                return button

        button = receipt_action(f.contract, True)
        before = tuple(con.iterdump())

        def inspect_dialog(dialog):
            self.assertIs(dialog.session, session)
            self.assertEqual(dialog.contract_id, f.contract)
            self.assertEqual([doc.id for doc in dialog.model.rows], [f.payment.id])
            self.assertIsNone(dialog.selected())
            self.assertFalse(dialog.preview_button.isEnabled())
            return QDialog.DialogCode.Rejected

        with patch.object(InstallmentReceiptsDialog, "exec", autospec=True, side_effect=inspect_dialog) as opened:
            button.click()
            opened.assert_called_once()
        self.assertEqual(tuple(con.iterdump()), before)

        other_customer = f.f.customer("22", False)
        other_contract = f.f.contract(other_customer)
        whatsapp_consents.grant(con, by, "customer", other_customer, "installment_receipt",
                                "01100000022", confirmed=True, expected=None)
        receipt_action(other_contract, False)
        button = receipt_action(f.contract, True)
        users.set_permission(con, by, cashier.id, "whatsapp.communicate", False)
        with patch("morv.ui.whatsapp_receipt_dialogs.InstallmentReceiptsDialog") as opened, \
                patch("morv.ui.widgets.info") as notice:
            button.click()
            opened.assert_not_called()
            notice.assert_called_once()
        receipt_action(f.contract, False)
        users.set_permission(con, by, cashier.id, "whatsapp.communicate", True)
        button = receipt_action(f.contract, True)
        config = whatsapp.load(con)
        disabled = replace(config, enabled=False)
        whatsapp.save(con, by, disabled, expected=config)
        with patch("morv.ui.whatsapp_receipt_dialogs.InstallmentReceiptsDialog") as opened, \
                patch("morv.ui.widgets.info") as notice:
            button.click()
            opened.assert_not_called()
            notice.assert_called_once()
        receipt_action(f.contract, False)
        whatsapp.save(con, by, config, expected=disabled)
        button = receipt_action(f.contract, True)
        grant = whatsapp_consents.status(con, by, "customer", f.cid, "installment_receipt", "01100000011")
        whatsapp_consents.revoke(con, by, "customer", f.cid, "installment_receipt",
                                 "01100000011", expected=grant)
        with patch("morv.ui.whatsapp_receipt_dialogs.InstallmentReceiptsDialog") as opened, \
                patch("morv.ui.widgets.info") as notice:
            button.click()
            opened.assert_not_called()
            notice.assert_called_once()
        receipt_action(f.contract, False)

    def test_real_rtl_click_selects_payment_and_pdf_has_exact_allocations(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.core.money import fmt
        from morv.ui import printing
        from morv.ui.whatsapp_documents import ReceiptWhatsAppPreview
        from morv.ui.whatsapp_receipt_dialogs import InstallmentReceiptsDialog

        f = self.f
        dlg = own_widget(self, InstallmentReceiptsDialog(self.session, f.contract))
        dlg.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dlg.show()
        self.assertTrue(wait_until(dlg.view.isVisible))
        dlg.view.columns.reflow()
        self.assertIsNone(dlg.selected())
        self.assertFalse(dlg.preview_button.isEnabled())
        index = dlg.model.index(0, 0)
        point = dlg.view.visualRect(index).center()
        self.assertEqual(dlg.view.indexAt(point), index)
        QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertTrue(dlg.preview_button.isEnabled())
        self.assertEqual(dlg.selected().id, f.payment.id)
        with patch("morv.ui.whatsapp_receipt_dialogs.open_receipt_whatsapp") as opened:
            dlg.preview_button.click()
            opened.assert_called_once_with(dlg, self.session, "installment_receipt", f.payment.id, f.cid)
        preview = own_widget(self, ReceiptWhatsAppPreview(
            self.session, "installment_receipt", f.payment.id, f.cid))
        preview.phone.setCurrentIndex(1)
        data = preview.prepared
        doc = printing.receipt_document(data.document)
        self.assertEqual(doc.number, f.payment.number)
        self.assertIn(("رقم العقد", data.document.contract_number), doc.info)
        self.assertEqual(doc.totals, [("المبلغ المحصّل", f"{fmt(f.payment.amount)} ج.م")])
        self.assertEqual(doc.payment_details, [(f"القسط {no} · {due}", fmt(amount))
                                               for no, due, amount in data.document.allocations])
