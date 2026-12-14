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
        self.assertIsNone(dlg.document_button)
        dlg.view.selectionModel().select(dlg.proxy.index(0, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
        self.assertIsNotNone(dlg.document_button)
        self.assertTrue(dlg.document_button.isEnabled())
        with patch("morv.ui.printing.PrintPreview") as preview, patch(
                "morv.ui.whatsapp_documents.open_receipt_whatsapp") as opened:
            dlg.document_button.click()
            self.assertEqual(preview.call_args.args[2].number, f.doc.number)
            entries = preview.return_value.add_document_menu.call_args.args[2]
            next(callback for label, callback, _enabled, _icon in entries if label == "واتساب")()
            opened.assert_called_once_with(preview.return_value, self.session, "customer_receipt",
                                           f.doc.id, f.f.cust)
        dlg.search.setText("no-match")
        dlg.apply_search()
        self.assertTrue(dlg.document_button.isHidden())
        self.assertFalse(dlg.document_button.isEnabled())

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

    def test_contract_history_is_independent_of_communication_and_rechecks_access(self):
        from dataclasses import replace
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDialog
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

        from tools.record_action_checks import invoke_record_action, record_actions, record_buttons

        def action_for(contract_id):
            listing.show_preview_id(contract_id)
            actions = record_actions(listing)
            self.assertEqual([b.text() for b in record_buttons(listing)], ["تحصيل قسط", "المزيد"])
            self.assertEqual(set(actions), {"تحصيل قسط", "كشف حساب العقد", "مستندات العقد"})
            self.assertTrue(actions["كشف حساب العقد"].isEnabled())
            self.assertTrue(actions["مستندات العقد"].isEnabled())
            return actions["كشف حساب العقد"]

        def inspect(expected_ids, whatsapp_allowed):
            def run(dialog):
                self.assertIs(dialog.session, session)
                dialog.show()
                self.assertTrue(wait_until(lambda: dialog._data is not None))
                self.assertEqual(dialog.tabs.currentIndex(), 0)
                self.assertTrue(dialog.statement_view.isVisible())
                self.assertTrue(dialog.print_button.isEnabled())
                self.assertTrue(dialog.download_button.isEnabled())
                from morv.ui import theme
                for i, row in enumerate(dialog.statement_model.rows):
                    key = {"ok": "success", "danger": "danger", "warn": "warn"}.get(row.tone)
                    if key:
                        index = dialog.statement_model.index(i, 5)
                        brush = dialog.statement_model.data(index, Qt.ItemDataRole.ForegroundRole)
                        self.assertEqual(brush.color().name(), theme.current_colors()[key].lower())
                schedule = dialog.statement_model.rows
                load, ref = dialog._statement_context()
                statement, _branding = load()
                self.assertEqual(ref.kind, "installment_schedule")
                self.assertEqual(len([r for kind, r in statement.rows if kind == "line"]), len(schedule))
                self.assertEqual(tuple(r[1] for kind, r in statement.rows if kind == "line"),
                                 tuple(r.due_date for r in schedule))
                with patch("morv.ui.printing.ReviewedReportActions.print_document", return_value=True) as printed:
                    dialog.print_button.click()
                    printed.assert_called_once()
                preferred = dialog._preferred_height
                dialog.tabs.setCurrentIndex(1)
                self.assertTrue(wait_until(lambda: dialog._data is not None))
                self.assertTrue(dialog.view.isVisible())
                self.assertEqual([doc.id for doc in dialog.model.rows], expected_ids)
                self.assertIsNone(dialog.selected())
                self.assertTrue(dialog.print_button.isEnabled())
                self.assertFalse(dialog.previous.isVisible())
                self.assertFalse(dialog.next.isVisible())
                self.assertIsNone(dialog.send_button)
                self.assertGreaterEqual(dialog._preferred_height, preferred)
                if expected_ids:
                    from tests.whatsapp_history_checks import click_history_row
                    click_history_row(dialog, 0)
                    self.assertEqual(dialog.model.columnCount(), 4)
                    self.assertIn(dialog.selected().at[11:], dialog.receipt_date(dialog.selected()))
                    if dialog.selected().at[:10] == dialog.selected().day:
                        self.assertNotIn("\n", dialog.receipt_date(dialog.selected()))
                    self.assertEqual(sum(r.paid for r in schedule), sum(r.amount for r in dialog.model.rows))
                    with patch("morv.ui.printing.PrintPreview") as preview:
                        dialog.view.doubleClicked.emit(dialog.model.index(0, 0))
                        self.assertEqual(preview.call_args.args[2].number, f.payment.number)
                        entries = preview.return_value.add_document_menu.call_args.args[2]
                        self.assertEqual(any(label == "واتساب" for label, *_rest in entries), whatsapp_allowed)
                return QDialog.DialogCode.Rejected
            return run

        button = action_for(f.contract)
        before = tuple(con.iterdump())
        with patch.object(InstallmentReceiptsDialog, "exec", autospec=True,
                          side_effect=inspect([f.payment.id], True)) as opened:
            invoke_record_action(button)
            opened.assert_called_once()
        self.assertEqual(tuple(con.iterdump()), before)

        other_customer = f.f.customer("22", False)
        other_contract = f.f.contract(other_customer)
        other = action_for(other_contract)
        with patch.object(InstallmentReceiptsDialog, "exec", autospec=True,
                          side_effect=inspect([], False)) as opened:
            invoke_record_action(other)
            opened.assert_called_once()

        button = action_for(f.contract)
        users.set_permission(con, by, cashier.id, "whatsapp.communicate", False)
        with patch.object(InstallmentReceiptsDialog, "exec", autospec=True,
                          side_effect=inspect([f.payment.id], False)) as opened:
            invoke_record_action(button)
            opened.assert_called_once()
        users.set_permission(con, by, cashier.id, "whatsapp.communicate", True)
        config = whatsapp.load(con)
        disabled = replace(config, enabled=False)
        whatsapp.save(con, by, disabled, expected=config)
        with patch.object(InstallmentReceiptsDialog, "exec", autospec=True,
                          side_effect=inspect([f.payment.id], False)) as opened:
            invoke_record_action(button)
            opened.assert_called_once()
        whatsapp.save(con, by, config, expected=disabled)
        grant = whatsapp_consents.status(con, by, "customer", f.cid, "installment_receipt", "01100000011")
        whatsapp_consents.revoke(con, by, "customer", f.cid, "installment_receipt",
                                 "01100000011", expected=grant)
        with patch.object(InstallmentReceiptsDialog, "exec", autospec=True,
                          side_effect=inspect([f.payment.id], False)) as opened:
            invoke_record_action(button)
            opened.assert_called_once()
        users.set_permission(con, by, cashier.id, "installments.manage", False)
        with patch("morv.ui.whatsapp_receipt_dialogs.InstallmentReceiptsDialog") as opened, \
                patch("morv.ui.widgets.info") as notice:
            invoke_record_action(button)
            opened.assert_not_called()
            notice.assert_called_once()

    def test_contract_paging_and_date_order_with_shared_nonshrinking_footer(self):
        from dataclasses import replace
        from morv.infra import installment_view
        from morv.ui.document_table import PagedDocumentTableDialog
        from morv.ui.whatsapp_receipt_dialogs import InstallmentReceiptsDialog
        from tests.whatsapp_history_checks import click_history_row

        f = self.f
        receipt = installment_view.payment_receipt(f.con, f.admin, f.payment.id)
        records = tuple(replace(receipt, id=i, number=f"TEST-{i}") for i in range(1, 102))

        def fetch(*_args, offset=0, limit=100, oldest=False, **_kwargs):
            ordered = records if oldest else records[::-1]
            return ordered[offset:offset + limit]

        dlg = own_widget(self, InstallmentReceiptsDialog(self.session, f.contract))
        dlg.show()
        self.assertTrue(wait_until(lambda: dlg._data is not None))
        initial_height = dlg._preferred_height
        with patch.object(installment_view, "payment_receipts", side_effect=fetch) as reader:
            dlg.tabs.setCurrentIndex(1)
            self.assertTrue(wait_until(lambda: dlg._data is not None))
            self.assertIs(type(dlg).selected, PagedDocumentTableDialog.selected)
            self.assertIs(type(dlg).move_page, PagedDocumentTableDialog.move_page)
            self.assertEqual([r.id for r in dlg.model.rows], list(range(101, 1, -1)))
            self.assertEqual(dlg.count.text(), "النتائج 1 — 100")
            self.assertTrue(dlg.next.isEnabled())
            self.assertFalse(dlg.previous.isEnabled())
            self.assertIsNone(dlg.selected())
            click_history_row(dlg, 0)
            self.assertEqual(dlg.selected().id, 101)
            dlg.next.click()
            self.assertEqual(dlg.offset, 100)
            self.assertEqual(reader.call_args.kwargs["offset"], 100)
            self.assertEqual([r.id for r in dlg.model.rows], [1])
            self.assertEqual(dlg.count.text(), "النتائج 101 — 101")
            self.assertIsNone(dlg.selected())
            self.assertFalse(dlg.next.isEnabled())
            self.assertTrue(dlg.previous.isEnabled())
            dlg.previous.click()
            self.assertEqual(dlg.offset, 0)
            dlg.view.horizontalHeader().sectionClicked.emit(0)
            self.assertEqual([r.id for r in dlg.model.rows], list(range(1, 101)))
            self.assertEqual(dlg.offset, 0)
            dlg.next.click()
            self.assertEqual([r.id for r in dlg.model.rows], [101])
            reader.side_effect = installment_view.ReceiptError("Read refused")
            dlg.reload()
            self.assertEqual(dlg.model.rowCount(), 0)
            self.assertIn("Read refused", dlg.notice.text())
            self.assertIsNone(dlg.selected())
            self.assertFalse(dlg.print_button.isEnabled())
            self.assertFalse(dlg.download_button.isEnabled())
            self.assertFalse(dlg.next.isEnabled())
            self.assertFalse(dlg.previous.isEnabled())
        dlg.tabs.setCurrentIndex(0)
        self.assertTrue(wait_until(lambda: dlg._data is not None))
        self.assertGreaterEqual(dlg._preferred_height, initial_height)
        previous = tuple(r.no for r in dlg.statement_model.rows)
        dlg.statement_view.horizontalHeader().sectionClicked.emit(1)
        self.assertEqual(tuple(r.no for r in dlg.statement_model.rows), previous[::-1])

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
        dlg.tabs.setCurrentIndex(1)
        self.assertTrue(wait_until(lambda: dlg.view.isVisible() and dlg._data is not None))
        dlg.view.columns.reflow()
        self.assertIsNone(dlg.selected())
        self.assertTrue(dlg.print_button.isEnabled())
        index = dlg.model.index(0, 0)
        point = dlg.view.visualRect(index).center()
        self.assertEqual(dlg.view.indexAt(point), index)
        QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertTrue(dlg.print_button.isEnabled())
        self.assertEqual(dlg.selected().id, f.payment.id)
        with patch("morv.ui.printing.PrintPreview") as local, patch(
                "morv.ui.whatsapp_documents.open_receipt_whatsapp") as opened:
            QTest.mouseDClick(dlg.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            entries = local.return_value.add_document_menu.call_args.args[2]
            next(callback for label, callback, _enabled, _icon in entries if label == "واتساب")()
            opened.assert_called_once_with(local.return_value, self.session, "installment_receipt", f.payment.id, f.cid)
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
