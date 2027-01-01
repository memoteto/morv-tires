"""RFQ input round trips, stable actions, sequential prices and existing purchase navigation."""
import unittest

from tests.qt_app import get_app, own_widget, assert_no_widget_leaks, require_qt, wait_until
from tests import test_rfq as fixtures


@require_qt()
class RfqUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui.session import Session
        self.fixture = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.app = get_app()
        assert_no_widget_leaks(self)
        self.session = Session(self.fixture.con, self.fixture.admin)

    def own(self, widget):
        return own_widget(self, widget)

    def test_request_registers_supplier_and_preserves_selection(self):
        from unittest.mock import patch
        from morv.ui.party_search import _NewSupplierDialog
        from morv.ui.rfq_dialogs import RequestDialog
        from morv.infra import suppliers

        dlg = self.own(RequestDialog(self.session))
        old = suppliers.get(self.session.con, self.fixture.suppliers[0])
        dlg.parties.add_party((old.id, old.name, old.mobile))
        dlg.parties.search.setText("01099998888")

        def register(form):
            self.assertEqual(form.mobile_edit.text(), "01099998888")
            form.name_edit.setText("مورد طلب جديد")
            form.save()
            self.assertIsNotNone(form.created)
            return form.result()

        with patch.object(_NewSupplierDialog, "exec", register):
            dlg.parties.search._new()
        rows = suppliers.search(self.session.con, "01099998888", limit=8)
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(dlg.parties.selected_ids()), {old.id, rows[0][0]})
        self.assertFalse(dlg.parties.search.pending)

    def test_request_multiselect_add_edit_and_save(self):
        from morv.ui.rfq_dialogs import RequestDialog
        from morv.infra import rfq, suppliers
        dlg = self.own(RequestDialog(self.session))
        for sid in self.fixture.suppliers[:3]:
            sup = suppliers.get(self.session.con,sid)
            dlg.parties.add_party((sid,sup.name,sup.mobile))
        self.assertEqual(len(dlg.parties.selected_ids()),3)
        dlg._add_row(self.fixture.items[0],'tire','Tire')
        dlg.qty.setText('7')
        dlg.add_line()
        dlg.save()
        self.assertIsNotNone(dlg.saved,dlg.notice.text())
        saved = rfq.get_request(self.session.con,self.session.user,dlg.saved.request_id)
        self.assertEqual(saved['lines'][0]['qty'],7)
        edit = self.own(RequestDialog(self.session,dlg.saved.request_id))
        edit.reason.setText('quantity revision')
        edit.edit_line(edit.line_model.index(0,0))
        edit.qty.setText('8')
        edit.add_line()
        edit.save()
        self.assertEqual(edit.saved.revision_no,2)

    def test_quote_sequential_prices_unknown_price_and_header_roundtrip(self):
        from morv.ui.rfq_dialogs import QuoteDialog
        from morv.infra import rfq
        saved = self.fixture.request()
        dlg = self.own(QuoteDialog(self.session,saved.request_id))
        dlg.price_mode.setCurrentIndex(dlg.price_mode.findData('none'))
        dlg.price.setText('100.00')
        dlg.add_line()
        self.assertEqual(dlg.request_line.currentIndex(),1)
        dlg.price.clear()
        dlg.add_line()
        dlg.term_editors['freight_amount'][0].setText('15.00')
        dlg.save()
        self.assertIsNotNone(dlg.saved,dlg.notice.text())
        quote = rfq.get_quote(self.session.con,self.session.user,dlg.saved.revision_id)
        self.assertEqual(quote['lines'][0].unit_price,10000)
        self.assertIsNone(quote['lines'][1].unit_price)
        self.assertEqual(quote['terms'].freight_amount,1500)
        edit = self.own(QuoteDialog(self.session,saved.request_id,dlg.saved.revision_id))
        edit.reason.setText('supplier revised quote')
        edit.save()
        self.assertEqual(edit.saved.revision_no,2)

    def test_enter_applies_the_terms_and_item_options_windows_once_without_saving_the_quote(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog, QLineEdit, QPushButton
        from morv.ui.rfq_dialogs import QuoteDialog
        saved = self.fixture.request()
        dlg = self.own(QuoteDialog(self.session,saved.request_id))
        dlg.show()
        dlg.activateWindow()
        before = self.fixture.con.execute('SELECT count(*) FROM supplier_quote_revisions').fetchone()[0]
        for name in ('terms_dialog', 'details_dialog'):
            child = getattr(dlg, name)
            editor = next(e for e in child.editors if isinstance(e, QLineEdit))
            apply_button = next(b for b in child.footer.findChildren(QPushButton) if b.text() == 'تطبيق')
            for label, target in (('field', editor), ('button', apply_button)):
                with self.subTest(dialog=name, focus=label):
                    accepted = []
                    child.accepted.connect(lambda log=accepted: log.append(1))
                    child.setResult(0)
                    child.show()
                    child.activateWindow()
                    self.app.processEvents()
                    target.setFocus()
                    QTest.keyClick(target, Qt.Key.Key_Return)
                    self.app.processEvents()
                    self.assertEqual(accepted, [1])
                    self.assertEqual(child.result(), QDialog.DialogCode.Accepted)
                    child.accepted.disconnect()
        self.assertIsNone(dlg.saved)
        self.assertTrue(dlg.isVisible())
        self.assertEqual(self.fixture.con.execute('SELECT count(*) FROM supplier_quote_revisions').fetchone()[0], before)

    def test_live_summary_updates_and_clears_unknown_totals(self):
        from morv.ui.rfq_dialogs import QuoteDialog
        from morv.core.money import fmt
        saved = self.fixture.request()
        dlg = self.own(QuoteDialog(self.session,saved.request_id))
        dlg.price_mode.setCurrentIndex(dlg.price_mode.findData('none'))
        dlg.price.setText('100')
        dlg.add_line()
        self.assertTrue(wait_until(lambda:dlg.summary_labels[5].text()==fmt(100000)))
        dlg.term_editors['freight_amount'][0].setText('10')
        self.assertTrue(wait_until(lambda:dlg.summary_labels[5].text()==fmt(101000)))
        dlg.term_editors['invoice_discount'][0].setText('5')
        self.assertTrue(wait_until(lambda:dlg.summary_labels[5].text()==fmt(100500)))
        dlg.price.clear()
        dlg.add_line()
        self.assertTrue(wait_until(lambda:dlg.totals.isHidden()))
        self.assertIn('غير مكتمل',dlg.summary.text())
        self.assertIsNone(dlg.saved)

    def test_summary_inclusive_exclusive_and_unknown_tax(self):
        from morv.core.rfq import QuoteLine
        from morv.ui.rfq_dialogs import QuoteDialog
        from morv.core.money import fmt
        saved = self.fixture.request()
        dlg = self.own(QuoteDialog(self.session,saved.request_id))
        source = dlg.request['lines'][0]['id']
        dlg.lines = [QuoteLine(source,'lot',1,11400,tax_rate_bp=1400,deductible=True)]
        dlg.price_mode.setCurrentIndex(dlg.price_mode.findData('inclusive'))
        dlg.refresh_lines()
        self.assertTrue(wait_until(lambda:dlg.summary_labels[3].text()==fmt(10000)))
        self.assertEqual(dlg.summary_labels[5].text(),fmt(11400))
        self.assertIn('عرض جزئي',dlg.summary.text())
        from dataclasses import replace
        dlg.lines=[replace(dlg.lines[0],unit_price=10000)]
        dlg.price_mode.setCurrentIndex(dlg.price_mode.findData('exclusive'))
        dlg.refresh_lines()
        self.assertTrue(wait_until(lambda:dlg.summary_labels[0].text()==fmt(10000)))
        self.assertEqual(dlg.summary_labels[5].text(),fmt(11400))
        dlg.lines=[replace(dlg.lines[0],tax_rate_bp=None)]
        dlg.refresh_lines()
        self.assertTrue(wait_until(dlg.totals.isHidden))
        self.assertIn('غير مكتمل',dlg.summary.text())

    def test_request_weights_and_supplier_count(self):
        from morv.ui.rfq_dialogs import RequestDialog
        from tools.ui_audit import _settle
        dlg=self.own(RequestDialog(self.session))
        dlg.show()
        _settle(self.app)
        self.assertGreater(dlg.item.width(),dlg.qty.width()*2)
        dlg.parties.add_party((self.fixture.suppliers[0],'Supplier','01000000000'))
        self.assertIn('1',dlg.parties.count_label.text())
        from PySide6.QtCore import Qt
        dlg.parties.model.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.assertEqual(dlg.parties.selected_ids(),())
        self.assertIn('0',dlg.parties.count_label.text())
        dlg.parties.selection.setCurrentIndex(dlg.parties.model.index(0,0))
        from PySide6.QtTest import QTest
        from PySide6.QtGui import QShortcut
        self.assertEqual(dlg.parties.selection.findChild(QShortcut).context(),Qt.ShortcutContext.WidgetShortcut)
        dlg.qty.setFocus()
        self.assertTrue(wait_until(dlg.qty.hasFocus))
        QTest.keyClick(dlg.qty,Qt.Key.Key_Delete)
        self.assertEqual(dlg.parties.model.rowCount(),1,'Delete in quantity must not remove a supplier')
        dlg.parties.remove_selected()
        self.assertEqual(dlg.parties.model.rowCount(),0)

    def test_icon_spacing_is_opt_in_idempotent_and_keeps_glyph_size(self):
        from morv.ui.widgets import icon_button,space_button_icon
        from PySide6.QtWidgets import QWidget
        host=self.own(QWidget())
        regular=icon_button('إضافة','fa6-plus')
        regular.setParent(host)
        spaced=icon_button('إضافة','fa6-plus')
        spaced.setParent(host)
        size=regular.iconSize()
        def ink_width(button):
            im=button.icon().pixmap(button.iconSize()).toImage()
            xs=[x for x in range(im.width()) for y in range(im.height()) if im.pixelColor(x,y).alpha()>0]
            return max(xs)-min(xs)+1
        before=ink_width(spaced)
        space_button_icon(spaced)
        self.assertEqual(regular.iconSize(),size)
        self.assertEqual(spaced.iconSize().width(),size.width()+8)
        self.assertEqual(ink_width(spaced),before)
        space_button_icon(spaced)
        self.assertEqual(spaced.iconSize().width(),size.width()+8)

    def test_supplier_response_rows_include_missing_and_withdrawn_and_require_permission(self):
        from morv.infra import rfq
        from morv.core.rfq import RfqError
        saved=self.fixture.request()
        before=rfq.invited_responses(self.fixture.con,self.fixture.admin,saved.revision_id)
        self.assertEqual(len(before),3)
        self.assertTrue(all(row[2] is None for row in before))
        quote=self.fixture.quote(saved)
        offered=rfq.invited_responses(self.fixture.con,self.fixture.admin,saved.revision_id)
        self.assertEqual(sum(row[3]=='offered' for row in offered),1)
        rfq.withdraw_quote(self.fixture.con,self.fixture.admin,quote_id=quote.revision_id,
                           request_key=self.fixture.key(),reason='supplier withdrew')
        withdrawn=rfq.invited_responses(self.fixture.con,self.fixture.admin,saved.revision_id)
        self.assertEqual(sum(row[3]=='withdrawn' for row in withdrawn),1)
        self.assertEqual(sum(row[2] is None for row in withdrawn),2)
        with self.assertRaises(RfqError):
            rfq.invited_responses(self.fixture.con,self.fixture.cashier,saved.revision_id)

    def test_expanded_terms_do_not_paint_into_pinned_entry(self):
        from PySide6.QtCore import QPoint,QRect
        from PySide6.QtWidgets import QLabel
        from morv.ui import theme
        from morv.ui.rfq_dialogs import QuoteDialog
        from tools.ui_audit import _settle
        saved=self.fixture.request()
        quote=self.fixture.quote(saved)
        for dark in (False,True):
            theme.apply(self.app,dark=dark)
            dlg=self.own(QuoteDialog(self.session,saved.request_id,quote.revision_id))
            dlg.show()
            dlg.setFixedSize(1120,700)
            dlg.terms_dialog.show()
            _settle(self.app)
            editor=dlg.term_editors['freight_amount'][0]
            view=dlg.form_scroll.viewport()
            self.assertIs(editor.window(), dlg.terms_dialog)
            dlg.terms_dialog.scroll.ensureWidgetVisible(editor)
            _settle(self.app)
            entry=QRect(dlg.pinned_entry.mapTo(dlg,QPoint()),dlg.pinned_entry.size())
            viewport=QRect(view.mapTo(dlg,QPoint()),view.size())
            self.assertFalse(viewport.intersects(entry),'scroll viewport overlaps fixed entry')
            for label in dlg.form_scroll.findChildren(QLabel):
                visible=label.visibleRegion().translated(label.mapTo(dlg,QPoint()))
                self.assertTrue(visible.intersected(entry).isEmpty(),label.text())

    def test_enter_adds_exactly_one_price_and_keeps_dialog_open(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui.rfq_dialogs import QuoteDialog
        saved = self.fixture.request()
        dlg = self.own(QuoteDialog(self.session,saved.request_id))
        dlg.show()
        dlg.price.setFocus()
        self.assertTrue(wait_until(dlg.price.hasFocus))
        QTest.keyClicks(dlg.price,'123.45')
        QTest.keyClick(dlg.price,Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(len(dlg.lines),1)
        self.assertEqual(dlg.lines[0].unit_price,12345)
        self.assertEqual(dlg.request_line.currentIndex(),1)
        self.assertIsNone(dlg.saved)
        self.assertTrue(dlg.isVisible())

    def test_advanced_rules_and_revised_lines_keep_values(self):
        from morv.core.rfq import QuantityPrice,OrderDiscount,Discount
        from morv.infra import rfq
        from morv.ui.rfq_dialogs import QuoteDialog,TierDialog
        saved = self.fixture.request()
        dlg = self.own(QuoteDialog(self.session,saved.request_id))
        dlg.price_mode.setCurrentIndex(dlg.price_mode.findData('none'))
        dlg.line_tiers = (QuantityPrice(5,9000),)
        dlg.price.setText('100')
        dlg.add_line()
        dlg.terms = __import__('dataclasses').replace(dlg.terms,
            order_tiers=(OrderDiscount(10000,1,Discount('percent',500)),))
        dlg.terms_dialog.show()
        dlg.term_editors['payment_days'][0].setText('30')
        dlg.terms_dialog.accept()
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        edit = self.own(QuoteDialog(self.session,saved.request_id,dlg.saved.revision_id))
        edit.edit_line(edit.line_model.index(0,0))
        self.assertEqual(edit.line_tiers,(QuantityPrice(5,9000),))
        edit.price.setText('105')
        edit.add_line()
        edit.reason.setText('supplier updated')
        edit.save()
        result = rfq.get_quote(self.session.con,self.session.user,edit.saved.revision_id)
        self.assertEqual(result['terms'].payment_days,30)
        self.assertEqual(result['terms'].order_tiers,dlg.terms.order_tiers)
        self.assertEqual(result['lines'][0].tiers,(QuantityPrice(5,9000),))
        tiers = self.own(TierDialog((),quantity=True,mode='all_units',parent=None))
        tiers.minimum_qty.setText('5')
        tiers.amount.setText('90')
        tiers.add_line()
        self.assertEqual(tiers.tiers,[QuantityPrice(5,9000)])
        tiers.save()

    def test_request_and_quote_actions_are_visible_on_small_screen(self):
        from PySide6.QtCore import QRect
        from morv.ui.rfq_dialogs import RequestDialog,QuoteDialog
        saved = self.fixture.request()
        for factory in (lambda:RequestDialog(self.session), lambda:QuoteDialog(self.session,saved.request_id)):
            dlg = self.own(factory())
            dlg._apply_screen_limits(type("Screen", (), {"availableGeometry": lambda self: QRect(0,0,1093,614)})())
            dlg.show()
            self.assertTrue(wait_until(lambda dlg=dlg:dlg.add_button.isVisible()))
            self.app.processEvents()
            origin = dlg.add_button.mapTo(dlg,dlg.add_button.rect().topLeft())
            self.assertTrue(dlg.rect().contains(QRect(origin,dlg.add_button.size())))

    def test_purchase_tab_is_lazy_and_existing_invoice_navigation_is_preserved(self):
        from morv.ui.purchases_page import PurchasesPage
        page = self.own(PurchasesPage(self.session))
        self.assertIsNone(page.rfq_page)
        changed = []
        page.currentChanged.connect(changed.append)
        page.tabs.setCurrentIndex(1)
        self.assertIsNotNone(page.requests_page)
        self.assertIsNone(page.rfq_page)
        page.tabs.setCurrentIndex(2)
        self.assertTrue(changed, 'Shell must refresh its header when the purchase tab changes')
        self.assertIsNotNone(page.rfq_page)
        self.assertTrue(wait_until(lambda:page.rfq_page.model.rowCount()==0))
        page.open_form()
        self.assertIs(page.currentWidget(),page.form_page)
        page.back_to_list()
        self.assertIs(page.currentWidget(),page.list_page)


@require_qt()
class RfqCompareUiTest(unittest.TestCase):
    def setUp(self):
        from morv.core.rfq import QuoteLine
        from morv.infra import rfq
        from morv.ui.session import Session
        self.fixture = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.app = get_app()
        assert_no_widget_leaks(self)
        self.session = Session(self.fixture.con, self.fixture.admin)
        f = self.fixture
        self.saved = f.request()
        ids = [x['id'] for x in rfq.get_request(f.con, f.admin, self.saved.request_id)['lines']]
        for supplier, price in ((f.suppliers[0], 10000), (f.suppliers[1], 9000)):
            f.quote(self.saved, supplier=supplier, lines=(
                QuoteLine(ids[0], 'a', 10, price, dot='2324', conformity='match'),
                QuoteLine(ids[1], 'b', 5, 20000, dot='2324', conformity='match')))

    def test_best_offer_manual_edit_and_approval(self):
        from morv.core.money import fmt
        from morv.core.text import ltr
        from morv.infra import rfq_awards
        from morv.ui.rfq_compare_dialog import CompareDialog
        dlg = own_widget(self, CompareDialog(self.session, self.saved.request_id))
        self.assertFalse(dlg.approve_button.isEnabled())
        dlg.run_best()
        self.assertEqual(dlg.method, 'best_complete')
        self.assertEqual(dlg.metrics['التكلفة الاقتصادية'].text(), ltr(fmt(190000)))
        self.assertEqual(dlg.metrics['التغطية'].text(), 'كاملة')
        self.assertTrue(dlg.approve_button.isEnabled())
        chosen = next(i for i, q in enumerate(dlg.model.quantities) if q)
        dlg.model.setData(dlg.model.index(chosen, dlg.model.QTY), 0)
        self.assertEqual(dlg.method, 'manual')
        self.assertIn('ناقص', dlg.metrics['التغطية'].text())
        dlg.reason.setText('partial order approved')
        dlg.approve()
        self.assertIsNotNone(dlg.saved, dlg.notice.text())
        awards = rfq_awards.get_awards(self.session.con, self.session.user, self.saved.request_id)
        self.assertEqual((awards[0]['method'], awards[0]['effective']), ('manual', True))

    def test_effective_award_opens_read_only_and_cancels(self):
        from morv.infra import rfq_awards
        from morv.ui.rfq_compare_dialog import CompareDialog
        first = own_widget(self, CompareDialog(self.session, self.saved.request_id))
        first.run_suggestion()
        self.assertIn('أمثل', first.metrics['حالة البحث'].text())
        first.approve()
        self.assertIsNotNone(first.saved, first.notice.text())
        shown = own_widget(self, CompareDialog(self.session, self.saved.request_id))
        self.assertEqual(shown.metrics['التغطية'].text(), 'اعتماد ساري')
        shown.reason.setText('plan changed')
        shown.cancel_award()
        self.assertFalse(rfq_awards.get_awards(self.session.con, self.session.user,
                                               self.saved.request_id)[0]['effective'])

    def _approved(self):
        from morv.infra import rfq_awards
        from morv.ui.rfq_compare_dialog import CompareDialog
        first = own_widget(self, CompareDialog(self.session, self.saved.request_id))
        first.run_suggestion()
        first.approve()
        self.assertIsNotNone(first.saved, first.notice.text())
        return rfq_awards.get_awards(self.session.con, self.session.user, self.saved.request_id)[0]['id']

    def test_receive_dialog_posts_one_delivery_and_links_it(self):
        from PySide6.QtCore import Qt
        from morv.ui.rfq_receive_dialog import ReceiveDialog
        award = self._approved()
        dlg = own_widget(self, ReceiveDialog(self.session, award))
        con = self.session.con
        self.assertEqual([line['remaining'] for line in dlg.model.lines], [10, 5])
        self.assertEqual(dlg.model.quantities, [0, 0])
        self.assertIsNone(dlg.preview)
        self.assertFalse(dlg.model.flags(dlg.model.index(0, dlg.model.DOT)) & Qt.ItemFlag.ItemIsEditable)
        dlg.invoice_no.setText('S-100')
        dlg.reviewed.setChecked(True)
        self.assertFalse(dlg.post_button.isEnabled())
        dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertEqual(con.execute("SELECT count(*) FROM purchase_rfq_links").fetchone()[0], 0)
        dlg.invoice_no.clear()
        for row, qty in enumerate((4, 5)):
            self.assertTrue(dlg.model.setData(dlg.model.index(row, dlg.model.QTY), qty))
        self.assertIsNotNone(dlg.preview, dlg.notice.text())
        self.assertFalse(dlg.post_button.isEnabled())
        dlg.reviewed.setChecked(True)
        self.assertFalse(dlg.post_button.isEnabled())
        dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertEqual(con.execute("SELECT count(*) FROM purchase_rfq_links").fetchone()[0], 0)
        dlg.invoice_no.setText('S-100')
        self.assertFalse(dlg.reviewed.isChecked())
        self.assertFalse(dlg.post_button.isEnabled())
        dlg.reviewed.setChecked(True)
        self.assertTrue(dlg.post_button.isEnabled())
        dlg.save()
        self.assertIsNotNone(dlg.saved, dlg.notice.text())
        self.assertEqual(con.execute("SELECT count(*) FROM purchase_rfq_links").fetchone()[0], 2)
        self.assertEqual(con.execute(
            "SELECT sum(p.qty) FROM purchase_lines p JOIN purchase_rfq_links l ON l.purchase_line_id=p.id"
        ).fetchone()[0], 9)
        again = own_widget(self, ReceiveDialog(self.session, award))
        self.assertEqual([line['remaining'] for line in again.model.lines], [6, 0])
        self.assertEqual(again.model.quantities, [0, 0])
        self.assertIsNone(again.preview)

    def test_receive_action_needs_an_effective_award_and_purchase_permission(self):
        from tools.record_action_checks import action_host, record_actions
        from morv.ui.rfq_page import RfqPage
        page = own_widget(self, RfqPage(self.session,requests=True))

        def receive_button():
            page.show_preview_id(self.saved.request_id)
            action = record_actions(page)['استلام وتحويل لفاتورة']
            self.assertTrue(action_host(page, action).isVisibleTo(page.preview_footer))
            return action
        self.assertFalse(receive_button().isEnabled())
        self._approved()
        self.assertTrue(receive_button().isEnabled())

    def test_price_history_dialog_filters_pages_and_is_a_registered_page_action(self):
        from PySide6.QtWidgets import QPushButton
        from morv.ui.rfq_page import RfqPage
        from morv.ui.rfq_price_dialog import PriceHistoryDialog
        dlg = own_widget(self, PriceHistoryDialog(self.session))
        self.assertEqual(len(dlg.model.rows), 4)
        self.assertFalse(dlg.next.isEnabled())
        dlg.source.setCurrentIndex(dlg.source.findData('invoice'))
        self.assertEqual(dlg.model.rows, [])
        self.assertTrue(dlg.note.text())
        dlg.source.setCurrentIndex(dlg.source.findData('quote'))
        dlg.item.setText('Tire 0')
        self.assertTrue(wait_until(lambda:bool(dlg.model.rows) and all(p.item == 'Tire 0' for p in dlg.model.rows)))
        page = own_widget(self, RfqPage(self.session,requests=True))
        self.assertTrue(any(b.text().strip() == 'العروض السابقة' for b in page.findChildren(QPushButton)))

    def test_request_pdf_is_written_through_the_central_exporter(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from morv.ui.rfq_page import RfqPage
        page = own_widget(self, RfqPage(self.session,requests=True))
        with tempfile.TemporaryDirectory() as folder:
            target = str(Path(folder) / 'request.pdf')
            with mock.patch('morv.ui.rfq_page.QFileDialog.getSaveFileName', return_value=(target, 'PDF (*.pdf)')):
                page.export_pdf(self.saved.request_id)
            data = Path(target).read_bytes()
        self.assertTrue(data.startswith(b'%PDF'))

    def test_whatsapp_text_needs_consent_and_is_copy_only(self):
        from dataclasses import replace
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QPushButton
        from morv.core.whatsapp import WhatsAppError
        from morv.infra import shop, whatsapp, whatsapp_consents
        from morv.ui.rfq_page import RfqPage
        from morv.ui.rfq_documents_dialog import SupplierDocumentsDialog
        from morv.ui.whatsapp_documents import RfqWhatsAppPreview
        f = self.fixture
        shop.save_identity(f.con, f.admin, shop.Shop(name='Test Shop', phone='01000000099'))
        base = whatsapp.load(f.con)
        whatsapp.save(f.con, f.admin, replace(base, enabled=True, enabled_types=('supplier_rfq',)), expected=base)
        page = own_widget(self, RfqPage(self.session,requests=True))

        def button():
            page.show_preview_id(self.saved.request_id)
            from tools.record_action_checks import action_host, record_actions
            action = record_actions(page)['مستندات المورد']
            self.assertTrue(action_host(page, action).isVisibleTo(page.preview_footer))
            return action
        self.assertTrue(button().isEnabled())    # PDF is always available with the view permission

        def text_button(chooser):
            return next(b for b in chooser.findChildren(QPushButton) if b.text().strip() == 'نص واتساب للمورد')
        self.assertFalse(text_button(own_widget(self, SupplierDocumentsDialog(page.can_whatsapp(
            self.saved.request_id, {'state': 'open'})))).isEnabled())
        with self.assertRaises(WhatsAppError):
            RfqWhatsAppPreview(self.session, self.saved.request_id)
        number = f.con.execute('SELECT mobile FROM suppliers WHERE id=?', (f.suppliers[0],)).fetchone()[0]
        whatsapp_consents.grant(f.con, f.admin, 'supplier', f.suppliers[0], 'supplier_rfq', number,
                                confirmed=True, expected=None)
        chooser = own_widget(self, SupplierDocumentsDialog(page.can_whatsapp(self.saved.request_id, {'state': 'open'})))
        self.assertTrue(text_button(chooser).isEnabled())
        dlg = own_widget(self, RfqWhatsAppPreview(self.session, self.saved.request_id))
        self.assertFalse(dlg.copy_button.isEnabled())
        dlg.supplier.setCurrentIndex(1)
        dlg.phone.setCurrentIndex(1)
        self.assertTrue(dlg.copy_button.isEnabled())
        self.assertIn('Tire 0', dlg.message.toPlainText())
        dlg.copy_button.click()
        self.assertEqual(QGuiApplication.clipboard().text(), dlg.message.toPlainText())

        from unittest.mock import patch
        from morv.infra import users
        from morv.ui.session import Session
        users.set_permission(f.con, f.admin, f.cashier.id, "purchases.rfq.view", True)
        cashier_session = Session(f.con, f.cashier)
        cashier_page = own_widget(self, RfqPage(cashier_session,requests=True))
        self.assertTrue(users.has_permission(f.con, f.cashier, "purchases.rfq.view"))
        self.assertFalse(cashier_page.can_whatsapp(self.saved.request_id, {"state": "open"}))
        with self.assertRaisesRegex(WhatsAppError, "صلاحية"):
            RfqWhatsAppPreview(cashier_session, self.saved.request_id)
        users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", True)
        self.assertTrue(cashier_page.can_whatsapp(self.saved.request_id, {"state": "open"}))
        cashier_dlg = own_widget(self, RfqWhatsAppPreview(cashier_session, self.saved.request_id))
        cashier_dlg.supplier.setCurrentIndex(1)
        cashier_dlg.phone.setCurrentIndex(1)
        self.assertTrue(cashier_dlg.copy_button.isEnabled())
        users.set_permission(f.con, f.admin, f.cashier.id, "whatsapp.communicate", False)
        with patch("morv.ui.whatsapp_documents.QGuiApplication") as gui:
            cashier_dlg.copy_text()
            gui.clipboard.assert_not_called()
        self.assertFalse(cashier_dlg.copy_button.isEnabled())
        self.assertEqual(cashier_dlg.message.toPlainText(), "")
        self.assertTrue(users.has_permission(f.con, f.cashier, "purchases.rfq.view"))

    def test_excel_template_is_exported_and_import_fills_the_dialog_without_saving(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from openpyxl import load_workbook
        from morv.ui.rfq_dialogs import QuoteDialog
        from morv.ui.rfq_page import RfqPage
        f = self.fixture
        page = own_widget(self, RfqPage(self.session,requests=True))
        before = f.con.execute('SELECT count(*) FROM supplier_quote_revisions').fetchone()[0]
        with tempfile.TemporaryDirectory() as folder:
            target = str(Path(folder) / 'template.xlsx')
            with mock.patch('morv.ui.rfq_page.QFileDialog.getSaveFileName', return_value=(target, 'Excel (*.xlsx)')):
                page.export_template(self.saved.request_id, 'RFQ')
            book = load_workbook(target)
            sheet = book['عرض السعر']
            sheet['B5'], sheet['E14'], sheet['F14'] = 'Q-XLS', 4, 3250.5
            book.save(target)
            dlg = own_widget(self, QuoteDialog(self.session, self.saved.request_id))
            with mock.patch('morv.ui.rfq_dialogs.QFileDialog.getOpenFileName', return_value=(target, 'Excel (*.xlsx)')):
                dlg.import_excel()
            self.assertEqual(dlg.reference.text(), 'Q-XLS')
            self.assertEqual([(ln.available_qty, ln.unit_price) for ln in dlg.lines], [(4, 325050)])
            with mock.patch('morv.ui.rfq_dialogs.QFileDialog.getOpenFileName', return_value=(str(Path(folder) / 'x.txt'), '')):
                Path(folder, 'x.txt').write_bytes(b'x')
                dlg.import_excel()
            self.assertEqual(len(dlg.lines), 1)    # a refused file keeps the reviewed lines
        self.assertEqual(f.con.execute('SELECT count(*) FROM supplier_quote_revisions').fetchone()[0], before)
