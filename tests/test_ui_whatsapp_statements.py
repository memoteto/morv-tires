"""Exercise both shared statement handoff paths without sending real messages."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from tests import test_whatsapp_statements
from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class StatementWhatsAppUiTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.ui import theme
        from morv.ui.session import Session

        self.app = get_app()
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        self.fixture = test_whatsapp_statements.WhatsAppStatementTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        f = self.fixture
        for permission in ("reports.view", "whatsapp.communicate"):
            users.set_permission(f.con, f.admin, f.cashier.id, permission, True)
        self.session = Session(f.con, f.cashier)

    def dialog(self, kind):
        from PySide6.QtCore import QDate
        from morv.ui.whatsapp_documents import StatementWhatsAppPreview

        f = self.fixture
        dlg = own_widget(self, StatementWhatsAppPreview(
            self.session, kind, f.customer if kind == "customer" else f.supplier))
        dlg.show()
        dlg.date_from.setDate(QDate(2026, 11, 1))
        dlg.date_to.setDate(QDate(2026, 11, 30))
        return dlg

    def test_statement_period_uses_latin_digits_in_arabic_and_english_locales(self):
        from PySide6.QtCore import QLocale, Qt
        from PySide6.QtWidgets import QDateEdit
        from morv.ui.widgets import DateEdit

        self.addCleanup(QLocale.setDefault, QLocale())
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        for locale in ("ar_SA", "en_US"):
            QLocale.setDefault(QLocale(locale))
            for direction in (Qt.LayoutDirection.RightToLeft, Qt.LayoutDirection.LeftToRight):
                self.app.setLayoutDirection(direction)
                for kind in ("customer", "supplier"):
                    with self.subTest(locale=locale, direction=direction, kind=kind):
                        dlg = self.dialog(kind)
                        for control, expected in ((dlg.date_from, "2026-11-01"),
                                                  (dlg.date_to, "2026-11-30")):
                            self.assertIsInstance(control, DateEdit)
                            self.assertEqual(QDateEdit.text(control), expected)
                            self.assertEqual(control.date().toString("yyyy-MM-dd"), expected)
                            self.assertEqual(control.locale().zeroDigit(), "0")
                            self.assertFalse(control.keyboardTracking())
                        dlg.phone.setCurrentIndex(1)
                        self.assertEqual((dlg.prepared.date_from, dlg.prepared.date_to),
                                         ("2026-11-01", "2026-11-30"))
                        dlg.close()

    def test_manual_handoff_real_pdf_and_preview_for_both_parties(self):
        f = self.fixture
        before = tuple(f.con.iterdump())
        for kind, phone, total in (("customer", "201000000011", 10000), ("supplier", "201000000022", 200000)):
            dlg = self.dialog(kind)
            self.assertFalse(dlg.open_button.isEnabled())
            self.assertFalse(dlg.save_button.isEnabled())
            with patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop:
                desktop.openUrl.return_value = True
                dlg.phone.setCurrentIndex(1)
                self.assertTrue(dlg.open_button.isEnabled())
                self.assertEqual(dlg.prepared.table.rows[-1][1][-1], total)
                desktop.openUrl.assert_not_called()
                preview = own_widget(self, dlg._render_preview(dlg.prepared))
                self.assertGreaterEqual(preview.page_count, 1)
                self.assertFalse(preview._source.isNull())
                self.assertTrue(preview.print_btn.isHidden())
                with tempfile.TemporaryDirectory() as folder:
                    destination = Path(folder) / "statement.pdf"
                    with patch("morv.ui.whatsapp_documents.QFileDialog") as picker:
                        picker.getSaveFileName.return_value = (str(destination), "PDF (*.pdf)")
                        dlg.save_button.click()
                    content = destination.read_bytes()
                    self.assertTrue(content.startswith(b"%PDF-"))
                    self.assertTrue(content.rstrip().endswith(b"%%EOF"))
                desktop.openUrl.assert_not_called()
                dlg.open_button.click()
                desktop.openUrl.assert_called_once()
                url = urlsplit(bytes(desktop.openUrl.call_args.args[0].toEncoded()).decode("ascii"))
                self.assertEqual((url.scheme, url.netloc, url.path), ("https", "wa.me", f"/{phone}"))
                self.assertEqual(parse_qs(url.query), {"text": [dlg.message.toPlainText()]})
            dlg.close()
        from tests.whatsapp_history_checks import assert_contact_additions

        assert_contact_additions(self, f.con, before, ("customer_statement", "opened", "supplier_statement", "opened"))

    def test_party_actions_share_a_row_and_keep_independent_access(self):
        from dataclasses import replace

        from PySide6.QtCore import QPoint, QRect, Qt
        from morv.infra import users, whatsapp
        from morv.ui.customers_page import CustomersPage
        from morv.ui.suppliers_page import SuppliersPage
        from tests.qt_app import wait_until
        from tools.ui_audit import _settle

        def geometry(page, buttons):
            footer = page.preview_footer
            return (footer.rect().getRect(), tuple(
                (button.text(), button.isVisible(),
                 QRect(button.mapTo(footer, QPoint()), button.size()).getRect())
                for button in buttons))

        f = self.fixture
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        labels = ("سجل التواصل", "الحساب")
        for kind, cls, identity in (("customer", CustomersPage, f.customer),
                                    ("supplier", SuppliersPage, f.supplier)):
            with self.subTest(kind=kind):
                page = own_widget(self, cls(self.session))
                page.resize(1366, 728)
                page.show()
                page.show_preview_id(identity)

                def groups(page=page):
                    return [(grid, buttons) for grid, buttons in page._action_groups
                            if any(b.text() in labels for b in buttons)]

                self.assertEqual([tuple(b.text() for b in buttons) for _, buttons in groups()], [labels])
                grid, (history, statement) = groups()[0]
                self.assertTrue(wait_until(
                    lambda history=history, statement=statement: history.isVisible() and statement.isVisible()))
                before = geometry(page, (history, statement))
                _settle(self.app)
                after = geometry(page, (history, statement))
                print(f"WA14 {kind} geometry: before={before}; settled={after}", flush=True)
                self.assertEqual(history.geometry().top(), statement.geometry().top())
                self.assertEqual(history.height(), statement.height())
                self.assertGreater(history.geometry().left(), statement.geometry().left())
                for button in (history, statement):
                    self.assertTrue(button.isEnabled())
                    self.assertFalse(button.icon().isNull())
                    self.assertTrue(page.preview_footer.rect().contains(
                        QRect(button.mapTo(page.preview_footer, QPoint()), button.size())))
                with patch(f"morv.ui.{cls.__module__.rsplit('.', 1)[-1]}.open_history") as opened:
                    history.click()
                    opened.assert_called_once()
                    self.assertEqual(opened.call_args.args[:4], (page, self.session, kind, identity))
                with patch(f"morv.ui.{cls.__module__.rsplit('.', 1)[-1]}.open_party_documents",
                           return_value=False) as opened:
                    statement.click()
                    opened.assert_called_once_with(page, self.session, kind, identity)

                # Exercise the existing narrow-width fallback without changing its contract.
                page._arrange_actions(max(history.sizeHint().width(), statement.sizeHint().width()))
                self.assertEqual(grid.getItemPosition(grid.indexOf(history))[0], 0)
                self.assertEqual(grid.getItemPosition(grid.indexOf(statement))[0], 1)
                page._update_responsive_layout()

                base = whatsapp.load(f.con)
                disabled = replace(base, enabled_types=())
                whatsapp.save(f.con, f.admin, disabled, expected=base)
                try:
                    page.show_preview_id(identity)
                    self.assertEqual([tuple(b.text() for b in buttons) for _, buttons in groups()],
                                     [labels])
                finally:
                    whatsapp.save(f.con, f.admin, base, expected=disabled)

                users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", False)
                try:
                    page.show_preview_id(identity)
                    self.assertEqual([tuple(b.text() for b in buttons) for _, buttons in groups()],
                                     [(labels[1],)])
                finally:
                    users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", True)
                page.close()

    def test_unified_statement_retains_period_and_communication_gate(self):
        from morv.ui import party_documents, printing
        from morv.infra import users
        from PySide6.QtWidgets import QPushButton
        f = self.fixture
        verified = []

        def inspect(dialog):
            dialog.show()
            self.app.processEvents()
            buttons = {b.text(): b for b in dialog.footer.findChildren(QPushButton) if b.isVisible()}
            self.assertEqual(set(buttons), {"طباعة", "تحميل", "إرسال", "تكبير"})
            self.assertEqual([a.text() for a in buttons["إرسال"].menu().actions()], ["واتساب"])
            self.assertIn("2026-11-01", dialog.table.subtitle)
            self.assertIn("2026-11-30", dialog.table.subtitle)
            with patch("morv.ui.party_documents.open_statement_whatsapp") as opened:
                buttons["إرسال"].menu().actions()[0].trigger()
                opened.assert_called_once_with(dialog, self.session, "customer", f.customer,
                                               period=("2026-11-01", "2026-11-30"))
            users.set_permission(f.con, f.admin, f.cashier.id, "reports.view", False)
            with patch("morv.ui.printing.QFileDialog.getSaveFileName") as picker:
                buttons["تحميل"].menu().actions()[0].trigger()
                picker.assert_not_called()
            verified.append(True)
            dialog.hide()
            return 0

        with patch.object(printing.ReportPreview, "exec", autospec=True, side_effect=inspect):
            party_documents.show_statement(None, self.session, "customer", f.customer,
                                           "2026-11-01", "2026-11-30")
        self.assertEqual(verified, [True])

    def test_account_history_uses_selected_posted_document_without_consent(self):
        from PySide6.QtCore import QItemSelectionModel
        from morv.infra import customer_receipts, treasury
        from morv.ui.party_documents import PartyDocumentsDialog
        from morv.ui.session import Session
        from tests.qt_app import wait_until

        f = self.fixture
        receipt = customer_receipts.post_receipt(f.con, f.admin, request_key="account-receipt-test",
            customer_id=f.customer, amount=4000, method="cash", receipt_date="2026-11-04")
        partner = treasury.add_partner(f.con, f.admin, "Account test funding")
        treasury.post_movement(f.con, f.admin, request_key="account-capital-test", kind="partner_capital",
            amount=300000, memo="Funding", partner_id=partner.id, money_account="1110", movement_date="2026-11-01")
        payment = treasury.post_movement(f.con, f.admin, request_key="account-payment-test", kind="supplier_payment",
            amount=75000, memo="Payment", money_account="1110", supplier_id=f.supplier, movement_date="2026-11-06")
        before = tuple(f.con.iterdump())
        session = Session(f.con, f.admin)
        for kind, identity, expected, number in (
                ("customer", f.customer, receipt.id, receipt.number),
                ("supplier", f.supplier, payment.id, payment.number)):
            with self.subTest(kind=kind):
                dlg = own_widget(self, PartyDocumentsDialog(session, kind, identity))
                dlg.show()
                self.assertIs(dlg.tabs.currentWidget(), dlg.statement_panel)
                self.assertTrue(dlg.download_button.isEnabled())
                dlg.tabs.setCurrentWidget(dlg.history_panel)
                history = dlg.history_panel
                self.assertTrue(wait_until(lambda history=history: not history._loading and history.proxy.rowCount() == 1))
                self.assertFalse(dlg.download_button.isEnabled())
                history.view.selectionModel().select(history.proxy.index(0, 0),
                    QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
                self.assertEqual(dlg._target().id, expected)
                self.assertTrue(dlg.download_button.isEnabled())
                self.assertTrue(dlg.send_button.isHidden(), "no receipt consent or email")
                self.assertEqual(dlg._context()[3], number)
                with tempfile.TemporaryDirectory() as folder:
                    destination = Path(folder) / "receipt.pdf"
                    with patch("morv.ui.printing.QFileDialog.getSaveFileName",
                               return_value=(str(destination), "PDF (*.pdf)")):
                        dlg.download_button.menu().actions()[0].trigger()
                    self.assertTrue(destination.read_bytes().startswith(b"%PDF-"))
                dlg.close()
        self.assertEqual(tuple(f.con.iterdump()), before)

    def test_revocation_during_picker_preserves_existing_pdf(self):
        from morv.infra import users

        f = self.fixture
        dlg = self.dialog("supplier")
        dlg.phone.setCurrentIndex(1)
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "statement.pdf"
            destination.write_bytes(b"existing")

            def choose(*_args):
                users.set_permission(f.con, f.admin, f.cashier.id, "reports.view", False)
                return str(destination), "PDF (*.pdf)"

            with patch("morv.ui.whatsapp_documents.QFileDialog") as picker, \
                    patch("morv.ui.whatsapp_documents.report_export.export_pdf") as writer, \
                    patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop:
                picker.getSaveFileName.side_effect = choose
                dlg.save_button.click()
                writer.assert_not_called()
                dlg.open_whatsapp()
                desktop.openUrl.assert_not_called()
            self.assertEqual(destination.read_bytes(), b"existing")
            self.assertFalse(dlg.save_button.isEnabled())
            self.assertFalse(dlg.open_button.isEnabled())
