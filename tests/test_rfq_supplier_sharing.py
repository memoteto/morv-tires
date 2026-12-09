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
