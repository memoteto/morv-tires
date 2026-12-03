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
