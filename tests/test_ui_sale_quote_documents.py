"""Render and export saved quote images, and verify the state and sharing UI gates."""
from dataclasses import replace
from unittest.mock import patch
import unittest

from tests.qt_app import require_qt
from tests.test_ui_sales import _Fixture


@require_qt()
class QuoteDocumentsTest(_Fixture, unittest.TestCase):
    def saved_quote(self, registered=False, *, line_count=1):
        from datetime import date, timedelta
        from morv.infra import sale_quotes, shop, whatsapp

        shop.save_identity(self.con, self.admin, shop.Shop(name="مورف للإطارات", phone="01000000099"))
        item = self.con.execute("SELECT id FROM items WHERE code='SV-1'").fetchone()[0]
        cid = None
        if registered:
            cid = self.con.execute("INSERT INTO customers(name,name_norm,mobile) "
                                   "VALUES('عميل','عميل','01000000011')").lastrowid
            current = whatsapp.load(self.con)
            whatsapp.save(self.con, self.admin, replace(current, enabled=True, enabled_types=("sale_quote",)),
                          expected=current)
        lines = (sale_quotes.QuoteLine(item, 2, 100, specifications="مواصفات 205/60R16"),) * line_count
        saved = sale_quotes.save_quote(self.con, self.admin, request_key="document-quote-01",
                                       issued=date.today().isoformat(),
                                       expires=(date.today() + timedelta(days=7)).isoformat(),
                                       customer_id=cid, customer_name="" if cid else "عرض سعر عام", lines=lines,
                                       expected_totals=sale_quotes.preview(self.con, self.admin, lines))
        return sale_quotes.get_quote(self.con, self.admin, saved.quote_id)

    def test_image_contains_saved_amounts_and_historical_warning_and_long_pdf(self):
        from pathlib import Path
        from morv.infra import shop
        from morv.ui import print_doc, printing
        from morv.ui.sale_quote_documents import QuoteDocumentPreview, quote_document

        quote = self.saved_quote()
        doc = quote_document(quote)
        identity = shop.load(self.con)
        self.assertEqual(dict(doc.totals)["الإجمالي النهائي"], "2.00 ج.م")
        self.assertEqual(doc.lines[0].total, 200)
        self.assertNotIn("الخصم", dict(doc.totals), "a quote without a discount prints no discount row")
        self.assertNotIn("فاتورة بيع", doc.title)
        self.assertIn(("نسخة", "إصدار سابق"), quote_document(quote, historical=True).info)
        self.assertIn(("الحالة", "ملغى"), quote_document(dict(quote, state="cancelled")).info)
        before = tuple(self.con.iterdump())
        dlg = self.destroy_on_cleanup(QuoteDocumentPreview(self.session, quote))
        self.assertIsNotNone(dlg.image)
        self.assertFalse(dlg.image.isNull())
        self.assertEqual(dlg.image.width(), 1440)
        self.assertGreater(dlg.image.height(), 0)
        self.assertLessEqual(dlg.image.height(), 4320)
        self.assertTrue(any(dlg.image.pixelColor(x, y).value() < 240
                            for x in range(0, dlg.image.width(), 8) for y in range(0, dlg.image.height(), 8)))
        path = Path(self.tmp) / "quote.png"
        with patch("morv.ui.sale_quote_documents.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            dlg.save_document()
        self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        long_doc = replace(doc, lines=doc.lines * 300)
        self.assertIsNone(printing.compact_document_image(identity, long_doc))
        self.assertGreater(print_doc.preview_page_count(identity, long_doc, print_doc.SHAPES["a4"]), 1)
        pdf = Path(self.tmp) / "quote.pdf"
        with patch("morv.ui.sale_quote_documents.QFileDialog.getSaveFileName", return_value=(str(pdf), "")):
            dlg.save_document(pdf=True)
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF-"))
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_state_dialog_and_menu_respect_permissions_and_saved_state(self):
        from morv.infra import sale_quotes, users
        from morv.ui.sale_quote_actions import QuoteHistoryDialog, QuoteStateDialog
        from morv.ui.sale_quotes_page import SaleQuotesPage
        from morv.ui.session import Session

        quote = self.saved_quote()
        page = self.destroy_on_cleanup(SaleQuotesPage(self.session))
        page.show_preview_id(quote["quote_id"])
        buttons = [button for _, group in page._action_groups for button in group]
        self.assertEqual([b.text() for b in buttons], ["معاينة العرض", "المزيد"])
        self.assertEqual(buttons[0].objectName(), "primary")
        self.assertFalse(buttons[0].icon().isNull())
        self.assertFalse(buttons[1].icon().isNull())
        self.assertEqual([action.text() for action in buttons[1].menu().actions()], [
            "تعديل عرض السعر", "سجل الإصدارات والحالات", "تأكيد إرسال العرض",
            "تسجيل موافقة العميل", "تسجيل رفض العميل", "إلغاء عرض السعر", "حذف المسودة",
        ])
        for action in buttons[1].menu().actions():
            self.assertFalse(action.icon().isNull(), action.text())
        dlg = self.destroy_on_cleanup(QuoteStateDialog(self.session, quote, "sent"))
        dlg.save()
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, quote["quote_id"])["state"], "sent")
        stale = self.destroy_on_cleanup(QuoteStateDialog(self.session, quote, "accepted"))
        stale.save()
        self.assertIn("تغيرت حالة العرض", stale.notice.text())
        history = self.destroy_on_cleanup(QuoteHistoryDialog(self.session, quote["quote_id"]))
        self.assertEqual(history.model.rowCount(), 1)
        self.assertIsNotNone(history.selected(), "Latest revision must be selected")
        self.assertEqual(history.selected()[0], quote["revision_id"])
        self.assertTrue(history.preview_btn.isEnabled(), history.notice.text())
        self.assertEqual([r[0] for r in history.events.rows], ["sent"])
        history.view.clearSelection()
        self.assertFalse(history.preview_btn.isEnabled())
        self.assertEqual(history.events.rows, [])
        from PySide6.QtCore import QItemSelectionModel
        history.view.selectionModel().select(
            history.model.index(0, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect |
            QItemSelectionModel.SelectionFlag.Rows)
        self.assertEqual([r[0] for r in history.events.rows], ["sent"])
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        restricted = self.destroy_on_cleanup(SaleQuotesPage(Session(self.con, cashier)))
        restricted.show_preview_id(quote["quote_id"])
        menu = [b for _, group in restricted._action_groups for b in group if b.menu()][0].menu()
        self.assertNotIn("إلغاء عرض السعر", [action.text() for action in menu.actions()])

    def test_storage_menu_filter_and_restore_use_central_controls(self):
        from morv.infra import sale_quotes, users
        from morv.ui.sale_quote_actions import QuoteStateDialog, QuoteStorageDialog
        from morv.ui.sale_quotes_page import SaleQuotesPage
        from morv.ui.session import Session

        quote = self.saved_quote()
        qid = quote["quote_id"]
        page = self.destroy_on_cleanup(SaleQuotesPage(self.session))
        self.assertGreaterEqual(page.filter_combo.findData("trash"), 0)
        self.assertGreaterEqual(page.filter_combo.findData("archive"), 0)

        def menu(widget):
            widget.show_preview_id(qid)
            actions = {a.text(): a for _, group in widget._action_groups
                       for button in group if button.menu() for a in button.menu().actions()}
            for action in actions.values():
                self.assertFalse(action.icon().isNull(), action.text())
            return actions

        self.assertIn("حذف المسودة", menu(page))
        self.assertNotIn("نقل إلى الأرشيف", menu(page))
        before = {t: self.con.execute(f"SELECT * FROM {t}").fetchall() for t in
                  ("sales", "journal_entries", "journal_lines", "stock_lots", "stock_issues")}
        dlg = self.destroy_on_cleanup(QuoteStorageDialog(self.session, quote, "trash"))
        dlg.save()
        self.assertIn("السبب", dlg.notice.text())
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, qid)["location"], "active")

        def confirm(dialog):
            dialog.reason.setText("اختبار النقل")
            dialog.save()
            return dialog.result()

        with patch.object(QuoteStorageDialog, "exec", confirm):
            menu(page)["حذف المسودة"].trigger()
        self.assertEqual(page.filter_combo.currentData(), "trash")
        self.assertEqual([r[0] for r in page.model.rows], [qid])
        self.assertEqual(page.fetch(self.con, "", "all", 0), [])
        hidden_actions = menu(page)
        self.assertIn("استعادة إلى القائمة", hidden_actions)
        self.assertNotIn("تعديل عرض السعر", hidden_actions)
        self.assertNotIn("إلغاء عرض السعر", hidden_actions)
        with patch("morv.ui.sale_quote_dialog.SaleQuoteDialog") as editor:
            page.open_dialog(qid)
            editor.assert_not_called()

        cashier = users.create_user(self.con, self.admin, "storage_staff", "Staff", "Cash12345", "cashier")
        restricted = self.destroy_on_cleanup(SaleQuotesPage(Session(self.con, cashier)))
        self.assertNotIn("استعادة إلى القائمة", menu(restricted))
        with patch.object(QuoteStorageDialog, "exec", confirm):
            menu(page)["استعادة إلى القائمة"].trigger()
        self.assertEqual(page.filter_combo.currentData(), "all")
        self.assertEqual([r[0] for r in page.model.rows], [qid])
        self.assertEqual(page.fetch(self.con, "", "trash", 0), [])
        restored = sale_quotes.get_quote(self.con, self.admin, qid)
        stale = self.destroy_on_cleanup(QuoteStorageDialog(self.session, quote, "trash"))
        stale.reason.setText("محاولة قديمة")
        stale.save()
        self.assertIn("تغير العرض", stale.notice.text())
        cancel = self.destroy_on_cleanup(QuoteStateDialog(self.session, restored, "cancelled"))
        cancel.reason.setText("إلغاء تجريبي")
        cancel.save()
        self.assertIn("نقل إلى الأرشيف", menu(page))
        with patch.object(QuoteStorageDialog, "exec", confirm):
            menu(page)["نقل إلى الأرشيف"].trigger()
            self.assertEqual(page.filter_combo.currentData(), "archive")
            self.assertEqual([r[0] for r in page.model.rows], [qid])
            menu(page)["استعادة إلى القائمة"].trigger()
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, qid)["state"], "cancelled")
        self.assertNotIn("تعديل عرض السعر", menu(page))
        self.assertEqual({t: self.con.execute(f"SELECT * FROM {t}").fetchall() for t in before}, before)

    def test_hidden_document_is_read_only_and_stale_export_is_refused(self):
        from morv.infra import sale_quotes
        from morv.ui.sale_quote_documents import QuoteDocumentPreview

        quote = self.saved_quote(registered=True)
        preview = self.destroy_on_cleanup(QuoteDocumentPreview(self.session, quote))
        def move(current, location, key):
            sale_quotes.move_quote(
                self.con, self.admin, quote_id=current["quote_id"],
                expected_revision=current["revision_id"], expected_state=current["state"],
                expected_storage_event=current["storage_event_id"], location=location,
                request_key=key, reason="اختبار")
            return sale_quotes.get_quote(self.con, self.admin, current["quote_id"])

        hidden = move(quote, "trash", "hide-doc-01")
        for historical in (False, True):
            dlg = self.destroy_on_cleanup(QuoteDocumentPreview(self.session, hidden, historical=historical))
            self.assertFalse(dlg.save_btn.isEnabled())
            self.assertIn(("موضع العرض", "في المحذوفات"), dlg.doc.info)
            with patch("morv.ui.sale_quote_documents.QFileDialog.getSaveFileName") as picker, patch(
                    "morv.ui.sale_quote_documents.QuoteShareDialog") as share, patch(
                    "morv.ui.email_documents.open_ref") as email:
                dlg.save_document()
                dlg.save_document(pdf=True)
                dlg.share()
                dlg.share_email()
                picker.assert_not_called()
                share.assert_not_called()
                email.assert_not_called()
        with patch("morv.ui.sale_quote_documents.QFileDialog.getSaveFileName") as picker:
            preview.save_document()
            picker.assert_not_called()
            move(hidden, "active", "restore-doc-01")
            preview.save_document()
            picker.assert_not_called()

    def test_share_refuses_revocation_during_picker_and_never_marks_sent(self):
        from pathlib import Path
        from morv.infra import sale_quotes, whatsapp_consents, whatsapp_history
        from morv.ui.sale_quote_documents import QuoteShareDialog
        from morv.ui.whatsapp_documents import _AttachmentWhatsAppPreview

        quote = self.saved_quote(registered=True)
        cid = quote["customer_id"]
        grant = whatsapp_consents.grant(self.con, self.admin, "customer", cid, "sale_quote", "01000000011",
                                         confirmed=True, expected=None)
        dlg = self.destroy_on_cleanup(QuoteShareDialog(self.session, quote))
        self.assertIsInstance(dlg, _AttachmentWhatsAppPreview)
        self.assertTrue(dlg.message.isReadOnly())
        self.assertFalse(dlg.open_button.isEnabled())
        dlg.phone.setCurrentIndex(1)
        self.assertTrue(dlg.save_button.isEnabled())
        self.assertTrue(dlg.open_button.isEnabled())
        self.assertTrue(dlg.image_button.isEnabled())
        path = Path(self.tmp) / "shared.png"

        def revoke(*_args, **_kw):
            whatsapp_consents.revoke(self.con, self.admin, "customer", cid, "sale_quote",
                                     "01000000011", expected=grant)
            return str(path), ""

        with patch("morv.ui.whatsapp_documents.QFileDialog.getSaveFileName", side_effect=revoke), patch(
                "morv.ui.whatsapp_documents.QDesktopServices.openUrl") as open_url:
            dlg.save_image()
            dlg.open_whatsapp()
            open_url.assert_not_called()
        self.assertFalse(path.exists())
        renewed = whatsapp_consents.status(self.con, self.admin, "customer", cid, "sale_quote", "01000000011")
        whatsapp_consents.grant(self.con, self.admin, "customer", cid, "sale_quote", "01000000011",
                                confirmed=True, expected=renewed)
        dlg.refresh_preview()
        pdf = Path(self.tmp) / "shared.pdf"
        with patch("morv.ui.whatsapp_documents.QFileDialog.getSaveFileName", side_effect=[
                (str(path), ""), (str(pdf), "")]), patch(
                "morv.ui.whatsapp_documents.QDesktopServices.openUrl", return_value=True) as open_url:
            dlg.save_image()
            dlg.save_invoice()
            open_url.assert_not_called()
            self.assertFalse(whatsapp_history.history(self.con, self.admin, "customer", cid))
            self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF-"))
            dlg.open_whatsapp()
            open_url.assert_called_once()
        self.assertEqual(whatsapp_history.history(self.con, self.admin, "customer", cid)[0].status, "opened")
        self.assertEqual(sale_quotes.get_quote(self.con, self.admin, quote["quote_id"])["state"], "draft")

    def test_long_saved_quote_disables_png_before_picker_and_keeps_pdf(self):
        from pathlib import Path
        from morv.infra import whatsapp_consents
        from morv.ui.sale_quote_documents import QuoteDocumentPreview, QuoteShareDialog

        quote = self.saved_quote(registered=True, line_count=300)
        whatsapp_consents.grant(self.con, self.admin, "customer", quote["customer_id"], "sale_quote",
                                "01000000011", confirmed=True, expected=None)
        before = tuple(self.con.iterdump())
        preview = self.destroy_on_cleanup(QuoteDocumentPreview(self.session, quote))
        self.assertIsNone(preview.image)
        self.assertGreater(preview.page_count, 1)
        self.assertEqual(preview.save_btn.text(), "حفظ PDF")
        dlg = self.destroy_on_cleanup(QuoteShareDialog(self.session, quote))
        self.assertFalse(dlg.image_button.isEnabled())
        dlg.phone.setCurrentIndex(1)
        self.assertFalse(dlg.image_button.isEnabled())
        self.assertIn("PDF", dlg.image_button.toolTip())
        self.assertIn("PDF", dlg.notice.text())
        self.assertTrue(dlg.save_button.isEnabled())
        self.assertTrue(dlg.open_button.isEnabled())
        with patch("morv.ui.whatsapp_documents.QFileDialog.getSaveFileName") as picker:
            dlg.save_image()
            picker.assert_not_called()
        dlg.phone.setCurrentIndex(0)
        self.assertFalse(dlg.save_button.isEnabled())
        dlg.phone.setCurrentIndex(1)
        self.assertFalse(dlg.image_button.isEnabled())
        pdf = Path(self.tmp) / "long.pdf"
        with patch("morv.ui.whatsapp_documents.QFileDialog.getSaveFileName", return_value=(str(pdf), "")), patch(
                "morv.ui.whatsapp_documents.QDesktopServices.openUrl") as open_url:
            dlg.save_invoice()
            open_url.assert_not_called()
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF-"))
        self.assertEqual(tuple(self.con.iterdump()), before)
