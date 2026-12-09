"""Check supplier sharing uses safe documents, current grants and existing audit handoff."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from morv.core.whatsapp import WhatsAppError
from morv.infra import rfq, rfq_communication, rfq_documents, shop, users, whatsapp
from morv.infra import whatsapp_consents as consents, whatsapp_history
from tests import test_rfq_r4
from tests.qt_app import own_widget, get_app, require_qt


class SupplierCommunicationTest(unittest.TestCase):
    def setUp(self):
        self.f = test_rfq_r4.ReceiptTest('test_link_insert_failure_rolls_back_invoice_ledger_stock_and_retry')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.by = self.f.con, self.f.by
        self.offer = self.f.f.a.offer_id
        self.revision = self.f.quote
        self.award = self.f.award
        self.supplier = rfq.get_quote(self.con, self.by, self.revision)["supplier_id"]
        self.con.execute("UPDATE suppliers SET mobile='01000000042' WHERE id=?", (self.supplier,))
        self.phone = "01000000042"
        shop.save_identity(self.con, self.by, shop.Shop(name="Test Shop", phone="01000000099"))
        old = whatsapp.load(self.con)
        whatsapp.save(self.con, self.by, replace(old, enabled=True,
                      enabled_types=("supplier_offer", "supplier_award")), expected=old)

    def grant(self, kind):
        return consents.grant(self.con, self.by, "supplier", self.supplier, kind, self.phone,
                              confirmed=True, expected=None)

    def prepare(self, kind="supplier_offer", *, revision=None, supplier=None):
        return rfq_communication.prepare(self.con, self.by, kind,
            self.offer if kind == "supplier_offer" else self.award,
            self.revision if revision is None else revision,
            self.supplier if supplier is None else supplier, self.phone)

    def test_distinct_consent_external_projection_and_recipient_history(self):
        self.grant("supplier_rfq")
        with self.assertRaises(WhatsAppError):
            self.prepare()
        grant = self.grant("supplier_offer")
        before = self.f.snapshot()
        data = self.prepare()
        self.assertEqual(data.table, rfq_documents.external_offer(
            self.con, self.by, self.offer, self.revision)[2])
        self.assertEqual(before, self.f.snapshot())
        with self.assertRaises(WhatsAppError):
            self.prepare("supplier_award")
        with self.assertRaises(WhatsAppError):
            self.prepare(supplier=self.supplier + 1)
        self.grant("supplier_award")
        award = self.prepare("supplier_award")
        self.assertEqual(award.table, rfq_documents.external_award(
            self.con, self.by, self.award, self.revision)[2])
        self.assertNotIn("الاقتصادي", " ".join(award.table.headers))
        before = self.f.snapshot()
        attempt = whatsapp_history.begin(self.con, self.by, award)
        whatsapp_history.finish(self.con, self.by, attempt, True)
        self.assertEqual(whatsapp_history.history(self.con, self.by, "supplier", self.supplier)[0].kind,
                         "supplier_award")
        self.assertEqual({k: v for k, v in before.items() if k != "audit_log"},
                         {k: v for k, v in self.f.snapshot().items() if k != "audit_log"})
        consents.revoke(self.con, self.by, "supplier", self.supplier, "supplier_offer", self.phone, expected=grant)
        before = tuple(self.con.iterdump())
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, self.by, data)
        self.assertEqual(before, tuple(self.con.iterdump()))

    def test_live_permission_and_unrelated_award_revision_are_refused(self):
        self.grant("supplier_award")
        with self.assertRaises(WhatsAppError):
            self.prepare("supplier_award", revision=self.f.f.b.revision_id)
        cashier = self.f.f.f.f.cashier
        for permission in ("purchases.rfq.view", "whatsapp.communicate"):
            users.set_permission(self.con, self.by, cashier.id, permission, True)
        data = rfq_communication.prepare(self.con, cashier, "supplier_award",
                                         self.award, self.revision, self.supplier, self.phone)
        users.set_permission(self.con, self.by, cashier.id, "whatsapp.communicate", False)
        before = tuple(self.con.iterdump())
        with self.assertRaises(WhatsAppError):
            whatsapp_history.begin(self.con, cashier, data)
        self.assertEqual(before, tuple(self.con.iterdump()))


@require_qt()
class SupplierShareUiTest(unittest.TestCase):
    setUp = SupplierCommunicationTest.setUp
    grant = SupplierCommunicationTest.grant

    def test_real_pdf_png_and_manual_handoff_after_live_consent(self):
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QPushButton
        from morv.ui import theme
        from morv.ui.rfq_share_dialog import SupplierShareDialog
        from morv.ui.session import Session
        from tests.qt_app import assert_no_widget_leaks
        app = get_app()
        theme.load_bundled_fonts()
        theme.apply(app)
        assert_no_widget_leaks(self)
        grant = self.grant("supplier_offer")
        recipient = rfq_communication.recipient(self.con, self.by, "supplier_offer", self.offer, self.revision)
        dialog = own_widget(self, SupplierShareDialog(Session(self.con, self.by), "supplier_offer",
                                                       self.offer, self.revision, recipient))
        self.assertFalse(dialog.open_button.isEnabled())
        dialog.phone.setCurrentIndex(dialog.phone.findData("+201000000042"))
        self.assertTrue(dialog.open_button.isEnabled(), dialog.notice.text())
        image = next(b for b in dialog.findChildren(QPushButton) if b.text().strip() == "حفظ صورة")
        before = self.f.snapshot()
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "offer.pdf"
            png = Path(folder) / "offer.png"
            for path, button in ((pdf, dialog.save_button), (png, image)):
                with patch("morv.ui.whatsapp_documents.QFileDialog.getSaveFileName",
                           return_value=(str(path), "")):
                    button.click()
                self.assertTrue(path.is_file(), dialog.notice.text())
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF-"))
            self.assertFalse(QImage(str(png)).isNull())
        self.assertEqual(before, self.f.snapshot())
        with patch("morv.ui.whatsapp_documents.QDesktopServices.openUrl", return_value=True) as opening:
            dialog.open_button.click()
            opening.assert_called_once()
        consents.revoke(self.con, self.by, "supplier", self.supplier, "supplier_offer", self.phone, expected=grant)
        with patch("morv.ui.whatsapp_documents.QDesktopServices.openUrl") as opening:
            dialog.open_whatsapp()
            opening.assert_not_called()
        self.assertFalse(dialog.open_button.isEnabled())


    def test_supplier_documents_use_one_commercial_projection_in_all_channels(self):
        from morv.core.email_policy import EmailConfig
        from morv.infra import email_config, email_contacts, email_documents
        from morv.infra.db.connection import transaction
        from morv.ui import email_documents as email_ui, print_doc, printing, rfq_print_document, theme
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
        from morv.ui.rfq_share_dialog import SupplierShareDialog
        from morv.ui.session import Session
        from PySide6.QtGui import QImage

        app = get_app()
        theme.load_bundled_fonts()
        theme.apply(app)
        session = Session(self.con, self.by)
        with transaction(self.con):
            email_contacts.apply(self.con, self.by, "supplier", self.supplier, "supplier@example.com",
                                 True, expected=("", False), confirmed=True)
        email_config.save(self.con, self.by, EmailConfig(enabled=True, host="smtp.example.com",
                          username="shop@example.com", sender="shop@example.com"),
                          expected=email_config.load(self.con))
        for kind, document_id, kwargs in (
                ("supplier_offer", self.offer, dict(offer_id=self.offer)),
                ("supplier_award", self.award, dict(award_id=self.award))):
            with self.subTest(kind=kind):
                self.grant(kind)
                before = self.f.snapshot()
                dialog = own_widget(self, SavedDocumentsDialog(session, revision_id=self.revision, **kwargs))
                self.assertIsInstance(dialog.document, print_doc.Document)
                self.assertEqual(dialog.document.grid.headers, dialog.preview_table.headers)
                self.assertEqual(len(dialog.document.grid.rows), len(dialog.preview_table.rows))
                self.assertEqual(dialog.document.intro, dialog.preview_table.subtitle)
                self.assertIsNotNone(dialog.image)
                self.assertEqual(dialog.image.width(), 1440)
                shape = print_doc.SHAPES["a4"]
                self.assertLess(dialog.image.height() * shape.width_mm, dialog.image.width() * shape.height_mm)
                self.assertEqual(dialog._source.size(), dialog.image.size())
                recipient = rfq_communication.recipient(self.con, self.by, kind, document_id, self.revision)
                wa = own_widget(self, SupplierShareDialog(session, kind, document_id, self.revision, recipient))
                wa.phone.setCurrentIndex(wa.phone.findData("+201000000042"))
                self.assertIsNotNone(wa.prepared)
                wp = own_widget(self, wa._render_preview(wa.prepared))
                self.assertEqual(wp.doc, dialog.document)
                self.assertEqual(wp.shop, rfq_print_document.identity(dialog.identity))
                self.assertEqual(wa.prepared.table, dialog.preview_table)
                data = email_documents.prepare(self.con, self.by,
                                              email_documents.Ref(kind, document_id, self.revision))
                self.assertEqual(data.document, dialog.preview_table)
                self.assertEqual(email_ui._render(data), dialog.document)
                self.assertEqual(email_ui._identity(data), wp.shop)
                with tempfile.TemporaryDirectory() as folder:
                    direct_png = Path(folder) / "direct.png"
                    wa_png = Path(folder) / "wa.png"
                    direct_pdf = Path(folder) / "direct.pdf"
                    with patch("morv.ui.rfq_documents_dialog.QFileDialog.getSaveFileName",
                               return_value=(str(direct_png), "")):
                        dialog.image_button.click()
                    self.assertTrue(direct_png.is_file(), dialog.notice.text())
                    with patch("morv.ui.whatsapp_documents.QFileDialog.getSaveFileName",
                               return_value=(str(wa_png), "")):
                        wa.image_button.click()
                    self.assertTrue(wa_png.is_file(), wa.notice.text())
                    self.assertEqual(QImage(str(direct_png)), QImage(str(wa_png)))
                    with patch.object(print_doc, "write_pdf", wraps=print_doc.write_pdf) as writer:
                        with patch("morv.ui.rfq_documents_dialog.QFileDialog.getSaveFileName",
                                   return_value=(str(direct_pdf), "")):
                            dialog.export("pdf")
                        self.assertTrue(direct_pdf.read_bytes().startswith(b"%PDF-"))
                        with wa._attachment(wa.prepared) as (_, attachment):
                            self.assertTrue(attachment.read_bytes().startswith(b"%PDF-"))
                        self.assertTrue(email_ui._make_pdf(data, email_ui._render(data)).startswith(b"%PDF-"))
                        self.assertEqual(writer.call_count, 3)
                        for call in writer.call_args_list:
                            self.assertEqual(call.args[0], wp.shop)
                            self.assertEqual(call.args[1], dialog.document)
                            self.assertEqual(call.args[3], "a4")
                self.assertEqual(before, self.f.snapshot())

    def test_supplier_grid_preserves_unknown_and_zero_and_long_documents_use_pdf(self):
        from morv.ui import print_doc, printing, rfq_print_document, theme

        app = get_app()
        theme.load_bundled_fonts()
        theme.apply(app)
        _, _, table = rfq_documents.external_offer(self.con, self.by, self.offer, self.revision)
        name, dot, qty, _price, _rate = table.rows[0][1]
        projected = replace(table, rows=(("line", (name, "", qty, None, "")),
                                         ("line", (name, dot, qty, 0, "0.00%"))))
        doc = rfq_print_document.document(projected)
        self.assertEqual(doc.grid.rows[0], (name, "غير محدد", qty, "غير مقدم", "غير محدد"))
        self.assertEqual(doc.grid.rows[1], (name, dot, qty, "0.00", "0.00%"))
        self.assertEqual(doc.totals, [])
        branding = rfq_print_document.identity(shop.load(self.con))
        html = print_doc.document_html(branding, doc, print_doc.SHAPES["a4"])
        self.assertIn("غير مقدم", html)
        self.assertIn("غير محدد", html)
        self.assertIn(print_doc.BLUE, html)
        self.assertNotIn("الاقتصادي", html)
        long_doc = rfq_print_document.document(replace(table, rows=table.rows * 250))
        self.assertIsNone(printing.compact_document_image(branding, long_doc))
        self.assertGreater(print_doc.preview_page_count(branding, long_doc, print_doc.SHAPES["a4"]), 1)
