"""Independent receipt review, stale totals, export authorization and history selection."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests import test_rfq_r4 as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until


@require_qt()
class ReceiptUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session
        self.f = fixtures.ReceiptTest('test_link_insert_failure_rolls_back_invoice_ledger_stock_and_retry')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.app = get_app()
        theme.load_bundled_fonts()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session = Session(self.f.con, self.f.by)

    def dialog(self):
        from morv.ui.rfq_receive_dialog import ReceiveDialog
        dialog = own_widget(self, ReceiveDialog(self.session, self.f.award))
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_receipt_requires_review_and_quantity_edit_clears_it(self):
        dialog = self.dialog()
        self.assertIsNone(dialog.preview)
        self.assertEqual(dialog.model.quantities,[0])
        self.assertFalse(dialog.financial_button.isEnabled())
        self.assertEqual(dialog.financial_rows(), ())
        self.assertFalse(dialog.post_button.isEnabled())
        dialog.save()
        self.assertIsNone(dialog.saved)
        dialog.model.setData(dialog.model.index(0, dialog.model.QTY), 1)
        dialog.reviewed.setChecked(True)
        self.assertFalse(dialog.post_button.isEnabled())
        dialog.invoice_no.setText('IN-REVIEW')
        dialog.reviewed.setChecked(True)
        self.assertTrue(dialog.post_button.isEnabled())
        dialog.model.setData(dialog.model.index(0, dialog.model.QTY), 2)
        self.assertFalse(dialog.post_button.isEnabled())
        self.assertEqual(dialog.preview['payable'], 25000)
        self.assertTrue(dialog.financial_button.isEnabled())
        rows = dialog.financial_rows()
        self.assertEqual(sum(r[3].qty for r in rows), 2)
        self.assertEqual(sum(r[3].payable for r in rows), 25000)
        dialog.invoice_no.setText('IN-REVIEW')
        dialog.reviewed.setChecked(True)
        dialog.save()
        self.assertEqual(dialog.saved.invoice.total, 25000)

    def test_graduated_receipt_distinguishes_proportional_reference_from_actual_price(self):
        self.f.graduated_demo_award()
        dialog = self.dialog()
        for row in range(2):
            self.assertTrue(dialog.model.setData(dialog.model.index(row, dialog.model.QTY), 3))
        self.assertEqual(dialog.preview['difference'], 32361)
        self.assertIn('الحصة النسبية من الاعتماد', dialog.summary.text())
        self.assertIn('الفرق عنها', dialog.summary.text())
        self.assertNotIn('فرق توزيع/تقريب', dialog.summary.text())
        self.assertIn('شرائح الأسعار الفعلية', dialog.summary.toolTip())
        self.assertIn('323.61', dialog.summary.text())
        self.assertFalse(dialog.post_button.isEnabled())
        dialog.model.setData(dialog.model.index(0, dialog.model.QTY), 0)
        dialog.model.setData(dialog.model.index(1, dialog.model.QTY), 0)
        self.assertIsNone(dialog.preview)
        self.assertEqual(dialog.summary.toolTip(), '')

    def test_stale_receipt_and_database_failure_retain_inputs_and_require_new_review(self):
        from morv.infra import rfq_purchase
        dialog = self.dialog()
        dialog.model.setData(dialog.model.index(0, dialog.model.QTY), 1)
        dialog.invoice_no.setText('KEEP-INPUT')
        dialog.reviewed.setChecked(True)
        rfq_purchase.convert(self.f.con,self.f.by,**self.f.args(qty=1))
        dialog.save()
        self.assertIsNone(dialog.saved)
        self.assertFalse(dialog.reviewed.isChecked())
        self.assertIn('تغير الاستلام', dialog.notice.text())
        self.assertEqual(dialog.invoice_no.text(),'KEEP-INPUT')
        self.assertEqual(dialog.model.lines[0]['remaining'],3)
        self.f.con.execute("CREATE TEMP TRIGGER fail_ui_link BEFORE INSERT ON purchase_rfq_links "
            "BEGIN SELECT RAISE(ABORT,'test link failure'); END")
        dialog.reviewed.setChecked(True)
        dialog.save()
        self.assertIsNone(dialog.saved)
        self.assertIn('test link failure',dialog.notice.text())
        self.assertEqual(dialog.model.quantities,[1])
        self.f.con.execute('DROP TRIGGER fail_ui_link')
        dialog.reviewed.setChecked(True)
        dialog.save()
        self.assertIsNotNone(dialog.saved)

    def test_history_requires_explicit_selection_and_receipt_refreshes_it(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui.rfq_award_history import OfferAwardsDialog
        dialog = own_widget(self, OfferAwardsDialog(self.session,self.f.f.a.offer_id))
        dialog.show()
        self.assertTrue(wait_until(lambda:not dialog._loading))
        self.assertFalse(dialog.receive_button.isEnabled())
        self.assertFalse(dialog.documents_button.isEnabled())
        QTest.mouseClick(dialog.view.viewport(),Qt.MouseButton.LeftButton,
            pos=dialog.view.visualRect(dialog.proxy.index(0,0)).center())
        self.assertTrue(dialog.receive_button.isEnabled())
        self.assertTrue(dialog.documents_button.isEnabled())

        def post(receive):
            receive.invoice_no.setText('HISTORY-RECEIPT')
            receive.model.setData(receive.model.index(0,receive.model.QTY),receive.model.lines[0]['remaining'])
            receive.reviewed.setChecked(True)
            receive.save()
            self.assertIsNotNone(receive.saved)
            return 1

        with patch('morv.ui.rfq_receive_dialog.ReceiveDialog.exec', post):
            dialog.receive_button.click()
        self.assertTrue(wait_until(lambda:not dialog._loading))
        self.assertTrue(dialog.changed)
        self.assertEqual(dialog.model.rows[0].cells[4],'0')
        self.assertFalse(dialog.receive_button.isEnabled())
        self.assertTrue(dialog.documents_button.isEnabled())

    def test_receipt_opened_from_offer_does_not_include_other_supplier_baskets(self):
        from morv.ui.rfq_receive_dialog import ReceiveDialog
        data = self.f.f.load()
        saved = self.f.f.approve(data,picks=((data.offers[0].line_ids[0],2),
                                            (data.offers[1].line_ids[0],2)))
        dialog = own_widget(self,ReceiveDialog(self.session,saved.award_id,offer_id=self.f.f.b.offer_id))
        self.assertEqual([b['offer_id'] for b in dialog.baskets],[self.f.f.b.offer_id])
        self.assertEqual(dialog.model.quantities,[0])
        self.assertEqual(dialog.model.lines[0]['remaining'],2)
        self.assertEqual(dialog.supplier.currentData(),self.f.f.b.revision_id)
        self.assertFalse(dialog.supplier.isEnabled())

    def test_documents_export_real_pdf_and_safe_excel_without_writes(self):
        from openpyxl import load_workbook
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
        dialog = own_widget(self,SavedDocumentsDialog(self.session,
            offer_id=self.f.f.a.offer_id,revision_id=self.f.quote,internal=True))
        before = self.f.snapshot()
        with tempfile.TemporaryDirectory() as folder:
            for kind in ('pdf','xlsx'):
                path = Path(folder)/f'offer.{kind}'
                with patch('morv.ui.rfq_documents_dialog.QFileDialog.getSaveFileName',return_value=(str(path),'')):
                    dialog.export(kind)
                self.assertTrue(path.exists(),dialog.notice.text())
                if kind == 'pdf':
                    self.assertTrue(path.read_bytes().startswith(b'%PDF'))
                else:
                    book = load_workbook(path)
                    self.assertTrue(book.active.sheet_view.rightToLeft)
                    self.assertFalse(any(c.data_type=='f' for row in book.active for c in row))
                    book.close()
        self.assertEqual(before,self.f.snapshot())

    def test_saved_offer_and_award_image_exports_preserve_records(self):
        from PySide6.QtGui import QImage
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
        before = self.f.snapshot()
        with tempfile.TemporaryDirectory() as folder:
            for name, kwargs in (
                    ('offer', dict(offer_id=self.f.f.a.offer_id, revision_id=self.f.quote)),
                    ('award', dict(award_id=self.f.award)),
                    ('internal-offer', dict(offer_id=self.f.f.a.offer_id, revision_id=self.f.quote, internal=True)),
                    ('internal-award', dict(award_id=self.f.award, internal=True))):
                with self.subTest(document=name):
                    dialog = own_widget(self, SavedDocumentsDialog(self.session, **kwargs))
                    if 'award' in name:
                        dialog.source.setCurrentIndex(dialog.source.findData(self.f.quote))
                        self.assertEqual(dialog.source.currentData(), self.f.quote)
                    button = dialog.image_button
                    path = Path(folder) / f'{name}.png'
                    with patch('morv.ui.rfq_documents_dialog.QFileDialog.getSaveFileName',
                               return_value=(str(path), 'PNG (*.png)')):
                        button.trigger()
                    self.assertTrue(path.is_file(), dialog.notice.text())
                    self.assertTrue(path.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'))
                    self.assertFalse(QImage(str(path)).isNull())
        self.assertEqual(before, self.f.snapshot())

    def test_long_report_image_refuses_without_truncating_existing_file(self):
        from dataclasses import replace
        from morv.infra import shop
        from morv.ui import printing, report_export
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
        dialog = own_widget(self, SavedDocumentsDialog(self.session,
            offer_id=self.f.f.a.offer_id, revision_id=self.f.quote))
        table = dialog.table()
        many = replace(table, rows=table.rows * 100)
        identity = shop.load(self.f.con)
        self.assertGreater(report_export.preview_page_count(many, shop=identity,
                           printed_at='2026-12-01 10:00'), 1)
        before = self.f.snapshot()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'long.png'
            path.write_bytes(b'original file')
            with self.assertRaises(printing.PrintError):
                printing.export_report_image(many, str(path), shop=identity)
            self.assertEqual(path.read_bytes(), b'original file')
        self.assertEqual(before, self.f.snapshot())

    def test_export_rechecks_view_permission_after_dialog_opened(self):
        from morv.infra import users
        from morv.ui.session import Session
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
        cashier = self.f.f.f.f.cashier
        users.set_permission(self.f.con,self.f.by,cashier.id,'purchases.rfq.view',True)
        dialog = own_widget(self,SavedDocumentsDialog(Session(self.f.con,cashier),
            offer_id=self.f.f.a.offer_id,revision_id=self.f.quote))
        users.set_permission(self.f.con,self.f.by,cashier.id,'purchases.rfq.view',False)
        with tempfile.TemporaryDirectory() as folder:
            for kind in ('pdf', 'png'):
                path = Path(folder) / f'refused.{kind}'
                with patch('morv.ui.rfq_documents_dialog.QFileDialog.getSaveFileName',
                           return_value=(str(path), '')):
                    dialog.export(kind)
                self.assertFalse(path.exists())
                self.assertTrue(dialog.notice.text())

    def test_long_supplier_and_reference_stay_inside_the_document_chooser(self):
        from PySide6.QtCore import QPoint, QRect
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
        sources = [(self.f.quote,'مورد الإطارات والبطاريات '*8,1,1,'R'*100)]
        with patch('morv.ui.rfq_documents_dialog.rfq_documents.award_sources',return_value=sources):
            dialog = own_widget(self,SavedDocumentsDialog(self.session,award_id=self.f.award))
        dialog.show()
        self.app.processEvents()
        bounds = QRect(dialog.source.mapTo(dialog,QPoint()),dialog.source.size())
        self.assertTrue(dialog.rect().contains(bounds),(dialog.size(),bounds))

    def test_share_is_direct_record_action_with_safe_preview_and_visible_footer(self):
        from PySide6.QtCore import QPoint, QRect, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton
        from morv.core.email_policy import EmailConfig, EmailError
        from morv.infra import email_config, email_contacts, email_documents, rfq_documents, shop
        from morv.infra.db.connection import transaction
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog
        from morv.ui.rfq_page import RfqPage
        from tools.ui_audit import _settle

        con, by = self.f.con, self.f.by
        offer_id, revision = self.f.f.a.offer_id, self.f.quote
        supplier, _, _ = rfq_documents.external_offer(con, by, offer_id, revision)
        with transaction(con):
            email_contacts.apply(con, by, "supplier", supplier, "supplier@example.com", True,
                                 expected=("", False), confirmed=True)
        email_config.save(con, by, EmailConfig(enabled=True, host="smtp.example.com",
                          username="shop@example.com", sender="shop@example.com"),
                          expected=email_config.load(con))
        ref = email_documents.Ref("supplier_offer", offer_id, revision=revision)
        self.assertFalse(shop.load(con).name.strip())
        with self.assertRaisesRegex(EmailError, "أكمل اسم المحل قبل إرسال المستند"):
            email_documents.prepare(con, by, ref)
        self.assertEqual(email_documents.choices(con, by, "supplier_offer", offer_id), ())
        shop.save_identity(con, by, shop.Shop(name="Test Shop", phone="01000000099"))
        _, _, table = rfq_documents.external_offer(con, by, offer_id, revision)
        self.assertIn(("البريد الإلكتروني", "supplier@example.com"), table.info)
        prepared = email_documents.prepare(con, by, ref)
        self.assertEqual((prepared.ref, prepared.party_id, prepared.recipient, prepared.document),
                         (ref, supplier, "supplier@example.com", table))
        self.assertEqual(tuple(candidate for candidate, _ in
                               email_documents.choices(con, by, "supplier_offer", offer_id)), (ref,))
        before = self.f.snapshot()
        page = own_widget(self, RfqPage(self.session))
        available = self.app.primaryScreen().availableGeometry()
        page.resize(available.width()-40, available.height()-60)
        page.show()
        self.assertTrue(wait_until(lambda: any(row[0] == offer_id for row in page.model.rows)))
        row = next(i for i, record in enumerate(page.model.rows) if record[0] == offer_id)
        index = page.model.index(row, 1)
        page.view.scrollTo(index)
        QTest.mouseClick(page.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=page.view.visualRect(index).center())
        self.assertTrue(wait_until(lambda: page.current_id == offer_id))
        self.assertTrue(wait_until(lambda: any(b.text() == "مشاركة العرض" and b.isVisible()
                            for b in page.preview_footer.findChildren(QPushButton))))
        button = next(b for b in page.preview_footer.findChildren(QPushButton)
                      if b.text() == "مشاركة العرض" and b.isVisible())
        self.assertTrue(button.isEnabled())
        self.assertIsNone(button.menu())
        opened = []

        def remember(dialog):
            opened.append(own_widget(self, dialog))
            return 0

        with patch.object(SavedDocumentsDialog, "exec", remember):
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertEqual(len(opened), 1)
        # Assertions outside the Qt slot must fail unittest, not only print a traceback.
        dialog = opened[0]
        dialog.show()
        self.assertTrue(wait_until(lambda: not dialog._source.isNull()
                                  and dialog.preview_area.isVisible()))

        def geometry():
            return dict(window=dialog.rect().getRect(),
                        screen=dialog.screen().availableGeometry().getRect(),
                        footer=QRect(dialog.footer.mapTo(dialog, QPoint()), dialog.footer.size()).getRect(),
                        window_pending=dialog._window_timer.isActive(), fit_pending=dialog._fit_timer.isActive(),
                        buttons={b.text(): QRect(b.mapTo(dialog, QPoint()), b.size()).getRect()
                                 for b in dialog.footer.findChildren(QPushButton) if b.isVisible()})

        print(f"RFQ preview before layout barrier: {geometry()}", flush=True)
        # The image is ready before showEvent's deferred fit and layout have completed.
        _settle(self.app)
        print(f"RFQ preview after layout barrier: {geometry()}", flush=True)
        self.assertFalse(dialog._window_timer.isActive())
        self.assertFalse(dialog._fit_timer.isActive())
        self.assertEqual(dialog.preview_table, table)
        self.assertFalse(dialog.internal)
        self.assertGreater(dialog.preview_area.viewport().height(), 0)
        buttons = {b.text(): b for b in dialog.footer.findChildren(QPushButton) if b.isVisible()}
        self.assertEqual(set(buttons), {"تحميل", "إرسال", "نسخة داخلية", "تكبير"})
        self.assertEqual({a.text() for a in buttons["تحميل"].menu().actions()}, {"حفظ صورة", "PDF"})
        self.assertEqual({a.text() for a in buttons["إرسال"].menu().actions() if a.isVisible()}, {"واتساب", "البريد"})
        for control in buttons.values():
            bounds = QRect(control.mapTo(dialog, QPoint()), control.size())
            self.assertTrue(dialog.rect().contains(bounds), (control.text(), bounds, dialog.size()))
            self.assertTrue(control.visibleRegion().contains(control.rect()), control.text())
            self.assertFalse(control.icon().isNull(), control.text())
        self.assertTrue(dialog.screen().availableGeometry().contains(dialog.frameGeometry()))
        dialog.hide()
        self.assertEqual(before, self.f.snapshot())

    def test_award_preview_prefers_selected_offer_and_switches_supplier_without_internal_cost(self):
        from morv.infra import rfq_documents
        from morv.ui.rfq_documents_dialog import SavedDocumentsDialog

        data = self.f.f.load()
        saved = self.f.f.approve(data, picks=((data.offers[0].line_ids[0], 2),
                                             (data.offers[1].line_ids[0], 2)))
        a, b = self.f.f.a, self.f.f.b
        before = self.f.snapshot()
        dialog = own_widget(self, SavedDocumentsDialog(self.session, award_id=saved.award_id,
                                                        source_offer_id=b.offer_id))
        self.assertEqual(dialog.source.currentData(), b.revision_id)
        self.assertEqual(dialog.preview_table, rfq_documents.external_award(
                         self.f.con, self.f.by, saved.award_id, b.revision_id)[2])
        previous = dialog._source.cacheKey()
        dialog.source.setCurrentIndex(dialog.source.findData(a.revision_id))
        self.assertEqual(dialog.revision_id, a.revision_id)
        self.assertEqual(dialog.preview_table, rfq_documents.external_award(
                         self.f.con, self.f.by, saved.award_id, a.revision_id)[2])
        self.assertNotEqual(dialog._source.cacheKey(), previous)
        self.assertNotIn("الاقتصادي", " ".join(dialog.preview_table.headers))
        self.assertNotIn("الاقتصادي", dialog.preview_table.subtitle)
        dialog._review()
        local = own_widget(self, SavedDocumentsDialog(self.session, award_id=saved.award_id,
                                                      revision_id=a.revision_id, internal=True))
        self.assertEqual(local.preview_table, rfq_documents.award_table(
                         self.f.con, self.f.by, award_id=saved.award_id, quote_id=a.revision_id))
        self.assertIn("الاقتصادي", " ".join(local.preview_table.headers))
        self.assertEqual(before, self.f.snapshot())
