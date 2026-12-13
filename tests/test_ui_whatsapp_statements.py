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
        from morv.ui.party_account_dialog import PartyAccountDialog, PartyStatementDialog
        from morv.ui.suppliers_page import SuppliersPage
        from tests.qt_app import wait_until
        from tools.ui_audit import _settle
        from tools.record_action_checks import check_compact_footer, invoke_record_action, record_actions, record_buttons

        def geometry(page, buttons):
            footer = page.preview_footer
            return (footer.rect().getRect(), tuple(
                (button.text(), button.isVisible(),
                 QRect(button.mapTo(footer, QPoint()), button.size()).getRect())
                for button in buttons))

        f = self.fixture
        self.addCleanup(self.app.setLayoutDirection, self.app.layoutDirection())
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        def check_statement(page, kind, identity, available):
            completed = []

            def inspect_account(dialog):
                table = dialog.view
                mode = "1310" if kind == "customer" else "2110"
                dialog.mode_filter.setCurrentIndex(dialog.mode_filter.findData(mode))
                dialog.period_filter.setCurrentIndex(dialog.period_filter.findData("custom"))
                dialog.date_from.setText("2026-11-01")
                dialog.date_to.setText("2026-11-30")
                _settle(self.app)
                self.assertIs(dialog.view, table)
                with patch.object(PartyStatementDialog, "exec") as obsolete, patch(
                        "morv.ui.printing.ReportPreview") as preview, patch(
                        "morv.ui.whatsapp_documents.open_statement_whatsapp") as opened:
                    dialog.statement_button.click()
                    obsolete.assert_not_called()
                    preview.assert_called_once()
                    entries = preview.return_value.add_document_menu.call_args.args[2]
                    actions = {label: callback for label, callback, _enabled, _icon in entries}
                    self.assertEqual("واتساب" in actions, available)
                    if available:
                        actions["واتساب"]()
                        opened.assert_called_once_with(preview.return_value, self.session, kind, identity,
                                                       period=("2026-11-01", "2026-11-30"))
                    else:
                        opened.assert_not_called()
                completed.append(True)
                return 0

            label = "حساب العميل" if kind == "customer" else "حساب المورد"
            with patch.object(PartyAccountDialog, "exec", autospec=True, side_effect=inspect_account) as opened:
                invoke_record_action(record_actions(page)[label])
                opened.assert_called_once()
            self.assertEqual(completed, [True], "Qt callback did not complete all statement assertions")

        for kind, cls, identity in (
                ("customer", CustomersPage, f.customer),
                ("supplier", SuppliersPage, f.supplier)):
            labels = ("سجل التواصل", "حساب العميل" if kind == "customer" else "حساب المورد")
            with self.subTest(kind=kind):
                page = own_widget(self, cls(self.session))
                page.resize(1366, 728)
                page.show()
                page.show_preview_id(identity)

                first, more = record_buttons(page)
                self.assertTrue(wait_until(lambda first=first, more=more: first.isVisible() and more.isVisible()))
                before = geometry(page, (first, more))
                _settle(self.app)
                after = geometry(page, (first, more))
                print(f"WA14 {kind} geometry: before={before}; settled={after}", flush=True)
                check_compact_footer(page)
                actions = record_actions(page)
                history, statement = (actions[label] for label in labels)
                for action in (history, statement):
                    self.assertTrue(action.isEnabled())
                    self.assertFalse(action.icon().isNull())
                with patch(f"morv.ui.{cls.__module__.rsplit('.', 1)[-1]}.open_history") as opened:
                    invoke_record_action(history)
                    opened.assert_called_once()
                    self.assertEqual(opened.call_args.args[:4], (page, self.session, kind, identity))
                self.assertNotIn("كشف حساب واتساب", actions)
                check_statement(page, kind, identity, True)

                grid = first.parentWidget().layout()
                page._arrange_actions(max(first.sizeHint().width(), more.sizeHint().width()))
                self.assertEqual(grid.getItemPosition(grid.indexOf(first))[0], 0)
                self.assertEqual(grid.getItemPosition(grid.indexOf(more))[0], 1)
                page._update_responsive_layout()

                base = whatsapp.load(f.con)
                disabled = replace(base, enabled_types=())
                whatsapp.save(f.con, f.admin, disabled, expected=base)
                try:
                    page.show_preview_id(identity)
                    self.assertIn(labels[0], record_actions(page))
                    self.assertIn(labels[1], record_actions(page))
                    check_statement(page, kind, identity, False)
                finally:
                    whatsapp.save(f.con, f.admin, base, expected=disabled)

                users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", False)
                try:
                    page.show_preview_id(identity)
                    self.assertNotIn(labels[0], record_actions(page))
                    self.assertIn(labels[1], record_actions(page))
                    check_statement(page, kind, identity, False)
                finally:
                    users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", True)
                page.close()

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
