"""Verify the real sale preview chooses a consented number and revalidates before rendering."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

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
        from morv.infra import users
        f = self.fixture
        users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", True)
        self.session = Session(f.con, f.cashier)

    def test_preview_requires_selection_and_checks_current_consent_before_invoice(self):
        from morv.core.text import ltr
        from morv.infra import whatsapp_consents
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        f = self.fixture
        before = tuple(f.con.iterdump())
        dlg = own_widget(self, SaleWhatsAppPreview(self.session, f.sale.id))
        dlg.show()
        self.assertIsNone(dlg.phone.currentData())
        self.assertEqual(dlg.phone.count(), 2)
        self.assertFalse(dlg.invoice_button.isEnabled())
        self.assertFalse(dlg.save_button.isEnabled())
        self.assertFalse(dlg.open_button.isEnabled())
        self.assertEqual(dlg.message.toPlainText(), "")
        dlg.phone.setCurrentIndex(1)
        self.assertEqual(dlg.phone.currentData(), "+201100000011")
        self.assertEqual(dlg.phone.currentText(), ltr("+201100000011"))
        for action in (dlg.invoice_button, dlg.save_button, dlg.open_button):
            self.assertTrue(action.property("spacedIcon"))
        self.assertIn(f.sale.number, dlg.message.toPlainText())
        self.assertTrue(dlg.invoice_button.isEnabled())
        self.assertTrue(dlg.save_button.isEnabled())
        self.assertTrue(dlg.open_button.isEnabled())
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
        from morv.infra import users
        from morv.ui.sales_page import SalesPage
        from tests.qt_app import wait_until
        from tools.record_action_checks import check_compact_footer, record_actions, record_buttons
        from tools.ui_audit import _settle

        f = self.fixture
        page = own_widget(self, SalesPage(self.session))
        page.show()
        print_labels = {"طباعة", "معاينة الطباعة"}

        def visible_labels():
            return set(record_actions(page))

        def assert_actions(expected):
            active = record_buttons(page)
            secondary = "المزيد" if len(expected) > 2 else "طباعة"
            self.assertEqual([b.text() for b in active], ["معاينة الطباعة", secondary])
            self.assertEqual(active[1].menu() is not None, len(expected) > 2)
            self.assertEqual(visible_labels(), expected)
            self.assertTrue(wait_until(lambda: all(b.isVisibleTo(page.preview_footer) and b.isVisible()
                                                  for b in active)))
            from PySide6.QtCore import QPoint, QRect
            def geometry():
                return page.preview_footer.rect().getRect(), [
                    QRect(b.mapTo(page.preview_footer, QPoint()), b.size()).getRect() for b in active]
            before = geometry()
            _settle(self.app)
            print(f"sale footer before={before}, settled={geometry()}", flush=True)
            check_compact_footer(page)
            self.assertTrue(all(action.isEnabled() for action in record_actions(page).values()))

        for sale, expected in ((f.sale, True), (f.other_sale, False), (f.anonymous, False)):
            page.show_preview_id(sale.id)
            assert_actions(print_labels | ({"معاينة واتساب"} if expected else set()))
            self.assertEqual("معاينة واتساب" in visible_labels(), expected)
        users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", False)
        self.assertTrue(users.has_permission(f.con, f.cashier, "sales.post"))
        page.show_preview_id(f.sale.id)
        assert_actions(print_labels)
        visible = visible_labels()
        self.assertNotIn("معاينة واتساب", visible)
        self.assertIn("طباعة", visible)
        self.assertIn("معاينة الطباعة", visible)
        page.show_preview_id(f.sale.id)
        assert_actions(print_labels)
        users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", True)
        page.show_preview_id(f.sale.id)
        assert_actions(print_labels | {"معاينة واتساب"})


    def test_local_sale_preview_exports_without_communication_and_keeps_current_recipient_gate(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QPushButton
        from morv.infra import sale_view, users
        from morv.ui.sales_page import SalesPage

        f = self.fixture
        page = own_widget(self, SalesPage(self.session))
        inv = sale_view.get_sale(f.con, f.sale.id)

        def inspect(dialog):
            menus = {b.text(): b.menu() for b in dialog.footer.findChildren(QPushButton) if b.menu()}
            self.assertIn("تحميل", menus)
            self.assertEqual({a.text() for a in menus["تحميل"].actions()}, {"حفظ PDF", "حفظ صورة"})
            self.assertTrue(dialog.print_btn.isEnabled())
            self.assertEqual("إرسال" in menus, allowed)
            if allowed:
                self.assertIn("واتساب", {a.text() for a in menus["إرسال"].actions()})
            return 0

        for allowed in (True, False):
            users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", allowed)
            with patch("morv.ui.printing.PrintPreview.exec", inspect):
                page.preview_sale(inv)

    def test_only_explicit_open_hands_off_the_reviewed_number_and_message(self):
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        f = self.fixture
        before = tuple(f.con.iterdump())
        with patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop:
            desktop.openUrl.return_value = True
            dlg = own_widget(self, SaleWhatsAppPreview(self.session, f.sale.id))
            dlg.show()
            dlg.open_whatsapp()
            desktop.openUrl.assert_not_called()
            dlg.phone.setCurrentIndex(1)
            desktop.openUrl.assert_not_called()
            dlg.open_button.click()
            desktop.openUrl.assert_called_once()
            url = urlsplit(bytes(desktop.openUrl.call_args.args[0].toEncoded()).decode("ascii"))
            self.assertEqual((url.scheme, url.netloc, url.path), ("https", "wa.me", "/201100000011"))
            self.assertEqual(parse_qs(url.query), {"text": [dlg.message.toPlainText()]})
            self.assertFalse(url.fragment)
            desktop.openUrl.return_value = False
            dlg.open_button.click()
            self.assertIn("تعذر فتح", dlg.notice.text())
        from tests.whatsapp_history_checks import assert_contact_additions

        assert_contact_additions(self, f.con, before, ("sale", "opened", "sale", "failed"))

    def test_stale_template_requires_review_and_revocation_blocks_open_and_save(self):
        from morv.infra import whatsapp, whatsapp_consents
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        f = self.fixture
        dlg = own_widget(self, SaleWhatsAppPreview(self.session, f.sale.id))
        dlg.show()
        dlg.phone.setCurrentIndex(1)
        changed = replace(f.enabled, templates=dict(f.enabled.templates, sale="فاتورة {رقم_الفاتورة}"))
        whatsapp.save(f.con, f.admin, changed, expected=f.enabled)
        with patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop:
            desktop.openUrl.return_value = True
            dlg.open_button.click()
            desktop.openUrl.assert_not_called()
            self.assertIn("تغيرت", dlg.notice.text())
            self.assertEqual(dlg.message.toPlainText(), f"فاتورة {f.sale.number}")
            dlg.open_button.click()
            desktop.openUrl.assert_called_once()
            whatsapp_consents.revoke(f.con, f.admin, "customer", f.customer, "sale",
                                     "01100000011", expected=f.consent)
            before = tuple(f.con.iterdump())
            desktop.openUrl.reset_mock()
            dlg.open_button.click()
            desktop.openUrl.assert_not_called()
            with patch("morv.ui.whatsapp_documents.QFileDialog") as picker:
                dlg.save_invoice()
                picker.getSaveFileName.assert_not_called()
        self.assertFalse(dlg.open_button.isEnabled())
        self.assertFalse(dlg.save_button.isEnabled())
        self.assertEqual(tuple(f.con.iterdump()), before)

    def test_permission_revoked_after_preview_blocks_external_handoff(self):
        from morv.infra import users
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        f = self.fixture
        dlg = own_widget(self, SaleWhatsAppPreview(self.session, f.sale.id))
        dlg.show()
        dlg.phone.setCurrentIndex(1)
        users.set_permission(f.con, f.admin, f.cashier.id, "sales.post", False)
        with patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop, \
                patch("morv.ui.whatsapp_documents.QFileDialog") as picker:
            dlg.open_button.click()
            dlg.save_invoice()
            desktop.openUrl.assert_not_called()
            picker.getSaveFileName.assert_not_called()
        self.assertFalse(dlg.open_button.isEnabled())

    def test_save_real_pdf_is_explicit_and_never_opens_whatsapp(self):
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        f = self.fixture
        dlg = own_widget(self, SaleWhatsAppPreview(self.session, f.sale.id))
        dlg.show()
        dlg.phone.setCurrentIndex(1)
        before = tuple(f.con.iterdump())
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "invoice.pdf"
            with patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop, \
                    patch("morv.ui.whatsapp_documents.QFileDialog") as picker:
                picker.getSaveFileName.return_value = ("", "")
                dlg.save_button.click()
                self.assertEqual(list(Path(folder).iterdir()), [])
                picker.getSaveFileName.return_value = (str(destination), "PDF (*.pdf)")
                dlg.save_button.click()
                pdf = destination.read_bytes()
                self.assertTrue(pdf.startswith(b"%PDF-"))
                self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
                self.assertIn("تم حفظ", dlg.notice.text())
                desktop.openUrl.assert_not_called()
            self.assertEqual(list(Path(folder).iterdir()), [destination])
        self.assertEqual(tuple(f.con.iterdump()), before)

    def test_revocation_during_file_picker_does_not_create_or_replace_pdf(self):
        from morv.infra import whatsapp_consents
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        f = self.fixture
        dlg = own_widget(self, SaleWhatsAppPreview(self.session, f.sale.id))
        dlg.show()
        dlg.phone.setCurrentIndex(1)
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "invoice.pdf"
            destination.write_bytes(b"existing file")

            def choose(*_args):
                whatsapp_consents.revoke(f.con, f.admin, "customer", f.customer, "sale",
                                         "01100000011", expected=f.consent)
                return str(destination), "PDF (*.pdf)"

            with patch("morv.ui.whatsapp_documents.QFileDialog") as picker, \
                    patch("morv.ui.whatsapp_documents.print_doc.write_pdf") as writer:
                picker.getSaveFileName.side_effect = choose
                dlg.save_button.click()
                writer.assert_not_called()
            self.assertEqual(destination.read_bytes(), b"existing file")
            self.assertFalse(dlg.save_button.isEnabled())

    def test_failed_render_preserves_existing_destination(self):
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        f = self.fixture
        dlg = own_widget(self, SaleWhatsAppPreview(self.session, f.sale.id))
        dlg.show()
        dlg.phone.setCurrentIndex(1)
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "invoice.pdf"
            destination.write_bytes(b"existing file")
            with patch("morv.ui.whatsapp_documents.QFileDialog") as picker, \
                    patch("morv.ui.whatsapp_documents.print_doc.write_pdf", side_effect=OSError("disk full")):
                picker.getSaveFileName.return_value = (str(destination), "PDF (*.pdf)")
                dlg.save_button.click()
            self.assertEqual(destination.read_bytes(), b"existing file")
            self.assertIn("تعذر", dlg.notice.text())

    def test_revocation_during_pdf_render_does_not_export_the_staged_attachment(self):
        from morv.infra import whatsapp_consents
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        f = self.fixture
        dlg = own_widget(self, SaleWhatsAppPreview(self.session, f.sale.id))
        dlg.show()
        dlg.phone.setCurrentIndex(1)
        staged = []
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "invoice.pdf"

            def render(_shop, _doc, path, _shape):
                staged.append(Path(path))
                staged[0].write_bytes(b"%PDF-1.4\nexample\n%%EOF\n")
                whatsapp_consents.revoke(f.con, f.admin, "customer", f.customer, "sale",
                                         "01100000011", expected=f.consent)

            with patch("morv.ui.whatsapp_documents.QFileDialog") as picker, \
                    patch("morv.ui.whatsapp_documents.print_doc.write_pdf", side_effect=render):
                picker.getSaveFileName.return_value = (str(destination), "PDF (*.pdf)")
                dlg.save_button.click()
            self.assertFalse(destination.exists())
            self.assertEqual(len(staged), 1)
            self.assertFalse(staged[0].parent.exists())
            self.assertFalse(dlg.open_button.isEnabled())

    def test_revoking_communication_alone_blocks_preview_save_and_open(self):
        from morv.core.whatsapp import WhatsAppError
        from morv.infra import users
        from morv.ui.whatsapp_documents import SaleWhatsAppPreview

        f = self.fixture
        dlg = own_widget(self, SaleWhatsAppPreview(self.session, f.sale.id))
        dlg.show()
        dlg.phone.setCurrentIndex(1)
        self.assertTrue(dlg.open_button.isEnabled())
        users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", False)
        self.assertTrue(users.has_permission(f.con, f.cashier, "sales.post"))
        before = tuple(f.con.iterdump())
        with patch("morv.ui.whatsapp_documents.QDesktopServices") as desktop, \
                patch("morv.ui.whatsapp_documents.QFileDialog") as picker, \
                patch("morv.ui.whatsapp_documents.printing.PrintPreview") as renderer:
            dlg.open_whatsapp()
            dlg.save_invoice()
            dlg.preview_invoice()
            desktop.openUrl.assert_not_called()
            picker.getSaveFileName.assert_not_called()
            renderer.assert_not_called()
        self.assertFalse(dlg.open_button.isEnabled())
        self.assertFalse(dlg.save_button.isEnabled())
        self.assertFalse(dlg.invoice_button.isEnabled())
        self.assertEqual(dlg.message.toPlainText(), "")
        with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
            SaleWhatsAppPreview(self.session, f.sale.id)
        self.assertEqual(tuple(f.con.iterdump()), before)
