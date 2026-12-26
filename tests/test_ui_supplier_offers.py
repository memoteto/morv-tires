"""Standalone supplier offer entry, retained drafts and stable paginated checkbox selection."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from tests import test_supplier_offers as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until


@require_qt()
class IncomingUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session
        self.f=fixtures.SupplierOffersTest('test_standalone_save_replay_multiple_offers_and_no_fake_request_or_posting')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.app=get_app()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session=Session(self.f.con,self.f.by)

    def dialog(self, quote_id=None):
        from morv.ui.rfq_dialogs import QuoteDialog
        window=own_widget(self,QuoteDialog(self.session,None,quote_id))
        window.show()
        self.app.processEvents()
        return window

    def review_click(self, dialog, col, row=None):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        if row is None:
            row = dialog.table.currentIndex().row()
        index = dialog.model.index(row, col)
        dialog.table.scrollTo(index)
        self.app.processEvents()
        QTest.mouseClick(dialog.table.viewport(), Qt.MouseButton.LeftButton,
                         pos=dialog.table.visualRect(index).center())
        self.app.processEvents()

    def review_edit(self, dialog, col, value, row=None):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.review_click(dialog, col, row)
        editor = dialog.editor.active_editor
        self.assertIsNotNone(editor)
        editor.setText(value)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.app.processEvents()

    def review_pick(self, dialog, item_id, kind, name, row=None):
        from morv.ui.item_search import ItemSearch
        self.review_click(dialog, dialog.model.ITEM, row)
        editor = dialog.editor.active_editor
        self.assertIsInstance(editor, ItemSearch)
        editor.pick(item_id, kind, name)
        self.app.processEvents()

    def assert_review_readonly(self, dialog):
        from PySide6.QtCore import Qt
        row = dialog.table.currentIndex().row()
        for col in (dialog.model.CONFIRM, dialog.model.EXCLUDE):
            self.assertIsNone(dialog.model.index(row, col).data(Qt.ItemDataRole.DecorationRole))
        for col in (dialog.model.ITEM, dialog.model.PRICE, dialog.model.QTY, dialog.model.DOT):
            self.assertFalse(dialog.model.flags(dialog.model.index(row, col)) & Qt.ItemFlag.ItemIsEditable)

    def test_pasted_supplier_text_reviews_unknown_and_real_modal_cancel(self):
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtTest import QTest
        from morv.infra import rfq, supplier_offers
        from morv.ui.offer_text_dialog import OfferTextDialog
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog

        iid, ambiguous, duplicate = self.f.f.items
        for item, brand, size in ((iid, 'ميشلان', '205/55R16'), (ambiguous, 'بريدجستون', '215/55R17'),
                                  (duplicate, 'بريدجستون', '215/55R17')):
            self.f.con.execute('UPDATE items SET brand=? WHERE id=?', (brand, item))
            self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', ?)", (item, size))
        before = {table: self.f.con.execute(f'SELECT * FROM {table}').fetchall() for table in
                  ('journal_entries', 'stock_movements', 'purchase_invoices', 'supplier_quote_revisions')}
        window = own_widget(self, SupplierQuoteDialog(self.session))
        window.show()
        self.app.processEvents()
        window.paste_offer()
        self.assertEqual(window._rows, [])
        window._pick_supplier((self.f.f.suppliers[0], 'Supplier 0'))
        source = '205/55R16 ميشلان 2500\n215/55R17\nبريدجستون 3000\nشروط غير واضحة'
        errors = []

        def receive(cancel=False, repeat=False):
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, OfferTextDialog)
                dialog.source.setPlainText(source)
                dialog.source.setFocus()
                QTest.keyClick(dialog.source, Qt.Key.Key_Return)
                self.assertTrue(dialog.isVisible())
                self.assertFalse(dialog.apply_button.isEnabled())
                dialog.analyze_button.click()
                self.assertEqual(len(dialog.model.rows), 4)
                self.assertEqual(dialog.model.rows[0].confirmed, not repeat)
                if repeat:
                    self.assertIn('مكرر', dialog.model.rows[0].status())
                    dialog.table.setCurrentIndex(dialog.model.index(0, 0))
                    self.review_click(dialog, dialog.model.EXCLUDE)
                self.assertTrue(dialog.model.rows[1].excluded)
                self.assertEqual(dialog.model.rows[2].candidate_count, 2)
                dialog.table.setCurrentIndex(dialog.model.index(2, 0))
                self.review_pick(dialog, ambiguous, 'tire', 'Tire 1')
                self.assertFalse(dialog.apply_button.isEnabled())
                if repeat:
                    self.assertIn('مكرر', dialog.model.rows[2].status())
                    self.review_click(dialog, dialog.model.EXCLUDE)
                else:
                    self.review_click(dialog, dialog.model.CONFIRM)
                dialog.table.setCurrentIndex(dialog.model.index(3, 0))
                self.review_click(dialog, dialog.model.EXCLUDE)
                self.assertEqual(dialog.apply_button.isEnabled(), not repeat)
                if cancel or repeat:
                    QTest.keyClick(dialog, Qt.Key.Key_Escape)
                else:
                    dialog.apply_button.click()
            except BaseException as error:
                errors.append(error)
                if dialog:
                    dialog.reject()

        QTimer.singleShot(0, lambda: receive(cancel=True))
        window.paste_offer()
        self.assertFalse(errors, errors)
        self.assertEqual(window._rows, [])
        QTimer.singleShot(0, receive)
        window.paste_offer()
        self.assertFalse(errors, errors)
        self.assertEqual([(ln.offered_item_id, ln.available_qty, ln.quantity_known, ln.unit_price)
                          for ln in window.lines()], [(iid, 0, False, 250000), (ambiguous, 0, False, 300000)])
        window.refresh()
        self.assertEqual(window.total.value.text(), '—')
        self.assertEqual(before, {table: self.f.con.execute(f'SELECT * FROM {table}').fetchall() for table in before})
        QTimer.singleShot(0, lambda: receive(repeat=True))
        window.paste_offer()
        self.assertFalse(errors, errors)
        self.assertEqual(len(window._rows), 2)
        window.save()
        self.assertIsNotNone(window.saved)
        original = supplier_offers.get_offer(self.f.con, self.f.by, window.saved.offer_id)
        self.assertEqual([ln.quantity_known for ln in original['lines']], [False, False])
        self.assertEqual(original['terms'].price_mode, 'unknown')
        found = supplier_offers.offers_for_item(self.f.con, self.f.by, iid)
        self.assertEqual(len(found), 1)
        from morv.ui.rfq_decision import DecisionDialog
        comparison = own_widget(self, DecisionDialog(self.session, found, advisory=True,
                                                     item=dict(id=iid, name='Tire 0')))
        comparison.show()
        self.assertTrue(wait_until(lambda: comparison.data is not None))
        visible = comparison.matrix.index(0, 3).data()
        self.assertIn('2,500.00', visible)
        self.assertIn('أساس الضريبة غير محدد', visible)
        self.assertIn('كمية العرض غير محددة', visible)
        self.assertEqual(rfq.get_quote(self.f.con, self.f.by, window.saved.revision_id)['lines'], original['lines'])
        self.assertEqual({t: before[t] for t in before if t != 'supplier_quote_revisions'},
                         {t: self.f.con.execute(f'SELECT * FROM {t}').fetchall() for t in before
                          if t != 'supplier_quote_revisions'})
        self.app.processEvents()

    def test_real_supplier_text_split_clipboard_and_size_headings(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QTextCursor
        from PySide6.QtTest import QTest
        from morv.infra.items import Item, create
        from morv.ui.offer_text_dialog import OfferTextDialog
        from tests.test_offer_text import EXAMPLE

        first, second = EXAMPLE.split("\n16/235/65")
        second = "16/235/65" + second
        dlg = own_widget(self, OfferTextDialog(self.session))
        dlg.show()
        self.app.processEvents()
        clipboard = self.app.clipboard()
        previous = clipboard.text()
        self.addCleanup(clipboard.setText, previous)
        self.assertEqual(dlg.source.document().defaultTextOption().textDirection(), Qt.LayoutDirection.RightToLeft)
        clipboard.setText(first)
        dlg.clipboard_button.click()
        cursor = dlg.source.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        cursor.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, 4)
        dlg.source.setTextCursor(cursor)
        clipboard.setText(second)
        dlg.clipboard_button.click()
        self.assertEqual(dlg.source.toPlainText(), EXAMPLE)
        dlg.source.undo()
        self.assertEqual(dlg.source.toPlainText(), first)
        dlg.source.redo()
        self.assertEqual(dlg.source.toPlainText(), EXAMPLE)
        dlg.source.setPlainText(first + "\n")
        dlg.clipboard_button.click()
        self.assertEqual(dlg.source.toPlainText(), EXAMPLE)
        dlg.source.setPlainText(first)
        clipboard.setText("\n" + second)
        dlg.clipboard_button.click()
        self.assertEqual(dlg.source.toPlainText(), EXAMPLE)
        dlg.source.setPlainText(first)
        cursor = dlg.source.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        dlg.source.setTextCursor(cursor)
        clipboard.setText("X")
        QTest.keyClick(dlg.source, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(dlg.source.toPlainText(), "X" + first)
        dlg.source.setPlainText(EXAMPLE)
        dlg.analyze_button.click()
        self.assertIn("بحاجة إلى مراجعة: 9", dlg.summary.text())
        self.assertIn("مستبعد: 0", dlg.summary.text())
        self.assertEqual(dlg.model.rows[0].status(), "عنوان المقاس")
        self.assertIn("205/70R15", dlg.model.index(1, 1).data())
        self.assertIn("235/65R16", dlg.model.index(7, 1).data())
        self.assertEqual(dlg.model.rows[1].status(), "لا يوجد صنف مطابق")
        dlg.table.setCurrentIndex(dlg.model.index(0, 0))
        self.assert_review_readonly(dlg)
        dlg.confirm_row()
        self.assertTrue(dlg.model.rows[0].excluded)
        self.assertFalse(dlg.model.rows[0].confirmed)
        brands = ["دينامو", "أطلس", "ديستون", "لاسا", "ماكسيس", "فيتور", "ماكسيس", "لاسا", "ميشلان"]
        origins = ["الصين", "تايلاند", "تايلاند", "تركيا", "تايلاند", "الصين", "تايلاند", "تركيا", "تايلاند"]
        sizes = ["205/70R15"] * 5 + ["235/65R16"] * 4
        ids = []
        for i, (brand, size, origin) in enumerate(zip(brands, sizes, origins, strict=True), 1):
            it = create(self.f.con, self.f.by, Item(None, "tire", f"PASTE-{i}", f"{brand} {size}", brand=brand,
                price_retail=100000, attrs={"size": size, "origin": origin, "cat": "ملاكي",
                                         "cons": "Radial", "li": "95", "si": "H"}))
            ids.append(it.id)
        dlg.analyze()
        rows = [(i, row) for i, row in enumerate(dlg.model.rows) if row.parsed.status == "item"]
        self.assertEqual([row.item.id for i, row in rows], ids)
        self.assertTrue(all(not row.confirmed and row.candidate_count == 1 for i, row in rows))
        self.assertFalse(dlg.apply_button.isEnabled())
        for i, _row in rows:
            dlg.table.setCurrentIndex(dlg.model.index(i, 0))
            self.review_click(dlg, dlg.model.CONFIRM)
        self.assertTrue(dlg.apply_button.isEnabled())
        self.assertIn("أصناف جاهزة: 9", dlg.summary.text())
        self.assertIn("بحاجة إلى مراجعة: 0", dlg.summary.text())
        dlg.apply()
        self.assertEqual([x[0] for x in dlg.result_items], ids)
        self.assertEqual([x[3].unit_price for x in dlg.result_items],
                         [270000, 350000, 350000, 460000, 450000, 440000, 545000, 570000, 740000])
        self.assertTrue(all(not x[3].quantity_known for x in dlg.result_items))
        self.assertFalse(self.f.con.execute("PRAGMA foreign_key_check").fetchall())

    def test_offer_review_country_is_source_and_row_colors_follow_review_state(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QStyleOptionViewItem
        from morv.infra import items
        from morv.ui import theme
        from morv.ui.offer_text_dialog import OfferTextDialog

        iid, other, _ = self.f.f.items
        for item, brand, origin in ((iid, 'Atlas', 'تايلاند'), (other, 'Dynamo', 'الصين')):
            self.f.con.execute('UPDATE items SET brand=? WHERE id=?', (brand, item))
            self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', '205/70R15')", (item,))
            self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'origin', ?)", (item, origin))
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, OfferTextDialog(self.session))
                dlg.show()
                dlg.source.setPlainText('15/205/70\nأطلس تايلندي ٣٥٠٠\nدينامو 2700')
                dlg.analyze()
                model = dlg.model
                origin = model.index(1, model.ORIGIN)
                self.assertEqual(model.index(0, model.ORIGIN).data(), '—')
                self.assertEqual(origin.data(), 'تايلاند')
                self.assertEqual(model.index(2, model.ORIGIN).data(), 'غير محدد')
                self.assertFalse(model.flags(origin) & Qt.ItemFlag.ItemIsEditable)
                self.assertEqual(model.rows[1].item.id, iid)
                self.assertEqual(model.rows[1].origin_warning(), '')
                def background(row, col, *, dialog=dlg, review_model=model):
                    option = QStyleOptionViewItem()
                    dialog.editor.initStyleOption(option, review_model.index(row, col))
                    return option.backgroundBrush.color().name()
                colors = theme.current_colors()
                self.assertEqual(background(0, model.ITEM), colors['border'].lower())
                self.assertEqual(background(1, model.PRICE), colors['primary_soft'].lower())
                self.review_click(dlg, model.CONFIRM, 1)
                self.assertTrue(model.rows[1].confirmed)
                for col in range(model.columnCount()):
                    self.assertEqual(background(1, col), colors['success_soft'].lower())
                self.review_edit(dlg, model.PRICE, '3600', 1)
                self.assertFalse(model.rows[1].confirmed)
                self.assertEqual(background(1, model.PRICE), colors['primary_soft'].lower())
                self.review_pick(dlg, other, 'tire', 'Tire 1', 1)
                self.assertEqual(origin.data(), 'تايلاند')
                self.assertIn('الصين', origin.data(Qt.ItemDataRole.ToolTipRole))
                self.assertIn('الصين', dlg.details.text())
                self.assertFalse(model.rows[1].confirmed)
                self.assertEqual(items.get(self.f.con, other).attrs['origin'], 'الصين')
                dlg.reject()
        theme.apply(self.app)

    def test_inline_review_edits_and_actions_target_clicked_row(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui.item_search import ItemSearch
        from morv.ui.offer_text_dialog import OfferTextDialog
        iid, other, third = self.f.f.items
        for item, brand, size in ((iid, 'Atlas', '205/70R15'), (other, 'Dynamo', '235/65R16'),
                                  (third, 'Michelin', '195/65R15')):
            self.f.con.execute('UPDATE items SET brand=? WHERE id=?', (brand, item))
            self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', ?)", (item, size))
        dlg = own_widget(self, OfferTextDialog(self.session))
        dlg.show()
        dlg.source.setPlainText('205/70R15 Atlas 3500\n235/65R16 Dynamo 4500\n195/65R15 Michelin 3100')
        dlg.analyze()
        self.assertTrue(all(r.confirmed for r in dlg.model.rows))
        self.review_click(dlg, dlg.model.PRICE, 1)
        dlg.editor.active_editor.setText('4600')
        self.review_click(dlg, dlg.model.CONFIRM, 0)
        self.assertEqual(dlg.model.rows[1].price, '4600')
        self.assertFalse(dlg.model.rows[1].confirmed)
        self.assertTrue(dlg.model.rows[0].confirmed)
        self.review_edit(dlg, dlg.model.DOT, '2425', 1)
        self.review_edit(dlg, dlg.model.QTY, '3', 1)
        self.review_edit(dlg, dlg.model.PRICE, 'invalid', 1)
        self.review_click(dlg, dlg.model.CONFIRM, 1)
        self.assertFalse(dlg.model.rows[1].confirmed)
        self.assertEqual(dlg.model.rows[1].price, 'invalid')
        self.assertFalse(dlg.apply_button.isEnabled())
        self.review_edit(dlg, dlg.model.PRICE, '4600', 1)
        self.review_click(dlg, dlg.model.PRICE, 0)
        dlg.editor.active_editor.setText('-1')
        dlg.apply()
        self.assertEqual(dlg.result_items, ())
        self.assertEqual(dlg.model.rows[0].price, '-1')
        self.assertFalse(dlg.model.rows[0].confirmed)
        self.review_edit(dlg, dlg.model.PRICE, '3500', 0)
        self.review_click(dlg, dlg.model.CONFIRM, 0)

        self.review_click(dlg, dlg.model.ITEM, 1)
        search = dlg.editor.active_editor
        self.assertIsInstance(search, ItemSearch)
        search.setText('Tire 2')
        search.search()
        self.assertTrue(search.popup.isVisible())
        result = search.popup._layout.itemAt(0).widget()
        QTest.mouseClick(result, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(dlg.model.rows[1].item.id, third)
        self.assertEqual(dlg.model.rows[0].item.id, iid)
        self.assertFalse(dlg.model.rows[1].confirmed)
        self.review_click(dlg, dlg.model.ITEM, 1)
        search = dlg.editor.active_editor
        search.setText('Tire 1')
        search.search()
        QTest.keyClick(search, Qt.Key.Key_Down)
        QTest.keyClick(search, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(dlg.model.rows[1].item.id, other)
        self.review_click(dlg, dlg.model.ITEM, 1)
        search = dlg.editor.active_editor
        search.setText('not a catalogue item')
        QTest.keyClick(search, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertEqual(dlg.model.rows[1].item.id, other)
        self.review_click(dlg, dlg.model.ITEM, 1)
        search = dlg.editor.active_editor
        search.setText('Tire 2')
        search.search()
        stale_pick = search.on_pick
        self.review_click(dlg, dlg.model.STATUS, 0)
        stale_pick(third, 'tire', 'Tire 2')
        self.assertEqual(dlg.model.rows[1].item.id, other)

        self.review_click(dlg, dlg.model.CONFIRM, 1)
        self.assertTrue(dlg.model.rows[1].confirmed)
        self.review_click(dlg, dlg.model.EXCLUDE, 2)
        self.assertTrue(dlg.model.rows[2].excluded)
        self.assertTrue(dlg.apply_button.isEnabled())
        dlg.apply()
        self.assertEqual([(x[0], x[3].unit_price, x[3].available_qty, x[3].dot)
                          for x in dlg.result_items], [(iid, 350000, 0, None), (other, 460000, 3, '2425')])
        self.assertFalse(dlg.result_items[0][3].quantity_known)

    def test_unknown_supplier_quantity_requires_revision_confirmation(self):
        from morv.core.rfq import QuoteLine
        from morv.infra import rfq, supplier_offers, rfq_identity
        from morv.ui.supplier_availability import AvailabilityDialog
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        iid = self.f.f.items[0]
        saved = rfq.save_quote(self.f.con, self.f.by, **self.f.args(
            lines=(QuoteLine(None, 'unknown', 0, 250000, offered_item_id=iid, quantity_known=False),)))
        original = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        balance = original['line_details'][0]['balance']
        confirm = own_widget(self, AvailabilityDialog(self.session, saved.offer_id))
        self.assertFalse(confirm.save_button.isEnabled())
        self.assertIn('الكمية غير محددة', confirm.status.text())
        window = own_widget(self, SupplierQuoteDialog(self.session, original))
        window.show()
        self.assertEqual(window._rows[0]['qty'].text(), '')
        self.assertFalse(window.lines()[0].quantity_known)
        window._rows[0]['qty'].setText('3')
        with patch('morv.ui.supplier_quote_dialog.ask', return_value=False):
            window.save()
        self.assertIsNone(window.saved)
        self.assertEqual(rfq_identity.balance(self.f.con, self.f.by, balance['lot_id']), balance)
        with patch('morv.ui.supplier_quote_dialog.ask', return_value=True):
            window.save()
        self.assertIsNotNone(window.saved)
        current = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        self.assertTrue(current['lines'][0].quantity_known)
        self.assertEqual(current['lines'][0].available_qty, 3)
        self.assertEqual(current['line_details'][0]['balance']['available'], 3)


    def test_pasted_message_after_edit_warns_and_overlap_can_be_excluded(self):
        from PySide6.QtCore import QTimer
        from morv.infra import supplier_offers
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        iid, other, _ = self.f.f.items
        for item, brand, size in ((iid, 'ميشلان', '205/55R16'), (other, 'بريدجستون', '215/55R17')):
            self.f.con.execute('UPDATE items SET brand=? WHERE id=?', (brand, item))
            self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', ?)", (item, size))
        window = own_widget(self, SupplierQuoteDialog(self.session))
        window.show()
        window._pick_supplier((self.f.f.suppliers[0], 'Supplier 0'))
        source = '205/55R16 عدد 4 ميشلان 2500'
        errors = []

        def receive(text, mode):
            dlg = self.app.activeModalWidget()
            try:
                dlg.source.setPlainText(text)
                dlg.analyze()
                if mode != 'first':
                    self.assertFalse(dlg.model.rows[0].confirmed)
                    self.assertIn('مكرر', dlg.model.rows[0].status())
                    self.assertFalse(dlg.apply_button.isEnabled())
                    dlg.table.setCurrentIndex(dlg.model.index(0, 0))
                    if mode == 'repeat':
                        self.review_click(dlg, dlg.model.CONFIRM)
                    else:
                        self.assertTrue(dlg.model.rows[1].confirmed)
                        self.review_click(dlg, dlg.model.EXCLUDE)
                self.assertTrue(dlg.apply_button.isEnabled())
                dlg.apply()
            except BaseException as error:
                errors.append(error)
                if dlg:
                    dlg.reject()

        QTimer.singleShot(0, lambda: receive(source, 'first'))
        window.paste_offer()
        self.assertFalse(errors, errors)
        self.assertEqual(len(window.lines()), 1)
        window._rows[0]['price'].setText('2600')
        window._rows[0]['qty'].setText('5')
        QTimer.singleShot(0, lambda: receive(source, 'repeat'))
        with patch('morv.ui.supplier_quote_dialog.ask', return_value=False) as ask:
            window.paste_offer()
            ask.assert_called_once()
        self.assertFalse(errors, errors)
        self.assertEqual([(line.available_qty, line.unit_price) for line in window.lines()], [(5, 260000)])
        QTimer.singleShot(0, lambda: receive(source + '\n215/55R17 عدد 2 بريدجستون 3000', 'overlap'))
        window.paste_offer()
        self.assertFalse(errors, errors)
        self.assertEqual([(line.available_qty, line.unit_price) for line in window.lines()], [(5, 260000), (2, 300000)])
        window.save()
        self.assertIsNotNone(window.saved)
        offer = supplier_offers.get_offer(self.f.con, self.f.by, window.saved.offer_id)
        self.assertEqual([(line.available_qty, detail['balance']['available'])
                          for line, detail in zip(offer['lines'], offer['line_details'], strict=True)], [(5, 5), (2, 2)])

    def test_global_conditions_survive_import_and_contact_data_is_removed(self):
        from PySide6.QtCore import QTimer
        from morv.infra import supplier_offers
        from morv.ui.offer_text_dialog import commercial_text
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        iid = self.f.f.items[0]
        self.f.con.execute('UPDATE items SET brand=? WHERE id=?', ('ميشلان', iid))
        self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', '205/55R16')", (iid,))
        notes = commercial_text('ضمان سنة للتواصل 010-1234-5678 sales@example.test الشحن مجاني 3500')
        self.assertNotIn('1234-5678', notes)
        self.assertNotIn('@', notes)
        self.assertIn('ضمان سنة', notes)
        self.assertIn('الشحن مجاني 3500', notes)
        self.assertEqual(commercial_text('+20 10 1234 5678'), '')
        self.assertEqual(commercial_text('٠١٠.١٢٣٤.٥٦٧٨'), '')
        self.assertEqual(commercial_text('010\u00a01234\u00a05678'), '')
        self.assertEqual(commercial_text('(010) 1234-5678'), '')
        self.assertEqual(commercial_text('الشحن 200 جنيه (010) 1234-5678 السعر 3500'),
                         'الشحن 200 جنيه السعر 3500')
        self.assertEqual(commercial_text('الشحن 200 جنيه السعر 3500'), 'الشحن 200 جنيه السعر 3500')
        window = own_widget(self, SupplierQuoteDialog(self.session))
        window.show()
        window._pick_supplier((self.f.f.suppliers[0], 'Supplier 0'))
        errors = []

        def receive():
            dlg = self.app.activeModalWidget()
            try:
                dlg.source.setPlainText('عرض بالدولار\n205/55R16 عدد 4 ميشلان 2500')
                dlg.analyze()
                self.assertEqual(dlg.model.rows[0].parsed.status, 'condition')
                self.assertTrue(dlg.model.rows[0].excluded)
                dlg.table.setCurrentIndex(dlg.model.index(0, 0))
                self.assert_review_readonly(dlg)
                dlg.table.setCurrentIndex(dlg.model.index(1, 0))
                self.assertFalse(dlg.model.rows[1].confirmed)
                self.review_pick(dlg, iid, 'tire', 'Tire 0')
                self.review_edit(dlg, dlg.model.PRICE, '120000')
                self.review_click(dlg, dlg.model.CONFIRM)
                self.assertTrue(dlg.apply_button.isEnabled())
                dlg.apply()
            except BaseException as error:
                errors.append(error)
                if dlg:
                    dlg.reject()

        QTimer.singleShot(0, receive)
        window.paste_offer()
        self.assertFalse(errors, errors)
        self.assertIn('بالدولار', window.read_terms().unmodeled_conditions)
        self.assertEqual(window.lines()[0].unit_price, 12000000)
        self.assertIsNone(supplier_offers.offer_total(window.lines(), window.read_terms()))
        self.assertTrue(window._rows)

    def test_unknown_quantity_dot_alias_still_needs_confirmation(self):
        from morv.core.rfq import QuoteLine
        from morv.infra import rfq, supplier_offers, rfq_identity
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        iid = self.f.f.items[0]
        saved = rfq.save_quote(self.f.con, self.f.by, **self.f.args(
            lines=(QuoteLine(None, 'unknown-dot', 0, 250000, offered_item_id=iid,
                             dot='٢٤٢٥', quantity_known=False),)))
        original = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        balance = original['line_details'][0]['balance']
        window = own_widget(self, SupplierQuoteDialog(self.session, original))
        window.show()
        window._rows[0]['dot'].setText('24 25')
        window._rows[0]['qty'].setText('3')
        with patch('morv.ui.supplier_quote_dialog.ask', return_value=False) as confirm:
            window.save()
            confirm.assert_called_once()
        self.assertIsNone(window.saved)
        self.assertEqual(rfq_identity.balance(self.f.con, self.f.by, balance['lot_id']), balance)
        with patch('morv.ui.supplier_quote_dialog.ask', return_value=True):
            window.save()
        self.assertIsNotNone(window.saved)
        current = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        self.assertEqual(current['line_details'][0]['lot_id'], balance['lot_id'])
        self.assertEqual(current['line_details'][0]['balance']['available'], 3)

    def test_paste_currency_scope_and_commercial_terms_in_real_dialog(self):
        from morv.ui.offer_text_dialog import OfferTextDialog
        iid = self.f.f.items[0]
        self.f.con.execute('UPDATE items SET brand=? WHERE id=?', ('Atlas', iid))
        self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', '205/55R16')", (iid,))
        product = '205/55R16 Atlas qty: 4 سعر 7200.20'
        for text in ('الأسعار بالأورو\n' + product,
                     'الأسعار بالدولار الأمريكي\nالشحن 200 جنيه\n' + product,
                     product + '\nكل الأسعار بالدولار الأمريكي'):
            with self.subTest(text=text):
                dialog = own_widget(self, OfferTextDialog(self.session))
                dialog.show()
                dialog.source.setPlainText(text)
                dialog.analyze()
                condition_index = next(i for i, row in enumerate(dialog.model.rows) if row.parsed.status == 'condition')
                dialog.table.setCurrentIndex(dialog.model.index(condition_index, 0))
                self.assert_review_readonly(dialog)
                self.assertFalse(dialog.apply_button.isEnabled())
                dialog.reject()
        dialog = own_widget(self, OfferTextDialog(self.session))
        dialog.show()
        dialog.source.setPlainText('السعر شامل المصاريف\n' + product)
        dialog.analyze()
        self.assertTrue(dialog.apply_button.isEnabled())
        dialog.apply()
        self.assertEqual(dialog.result_conditions, ('السعر شامل المصاريف',))
        self.assertEqual(dialog.result_items[0][3].unit_price, 720020)

    def test_paste_deterministic_formats_and_explicit_review_of_crossed_price(self):
        from morv.ui.offer_text_dialog import OfferTextDialog
        catalog = zip(self.f.f.items[:3], ('Yokohama', 'Dunlop', 'Hankook'),
                      ('225/55R17', '195/60R15', '31X10.50R15LT'), strict=True)
        for iid, brand, size in catalog:
            self.f.con.execute('UPDATE items SET brand=? WHERE id=?', (brand, iid))
            self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', ?)", (iid, size))
        tables = ('journal_entries', 'stock_movements', 'purchase_invoices', 'supplier_quote_revisions')
        before = {table: self.f.con.execute(f'SELECT * FROM {table}').fetchall() for table in tables}
        for text, price, qty, code in (
                ('225/55R17 Yokohama عدد 1 63048,01 جنيه', 6304801, 1, None),
                ('225/55R17 Yokohama عدد 2 سعر الوحدة 63048 الإجمالي 126096', 6304800, 2, None),
                ('31×10.50R15LT Hankook 13500 EGP عدد 3', 1350000, 3, None),
                ('225/55R17 Yokohama DOT 14 25 سعر 13500 EGP عدد 3', 1350000, 3, '1425'),
                ('225/55R17\nYokohama DOT 14 25 سعر 13500 EGP عدد 3', 1350000, 3, '1425')):
            with self.subTest(text=text):
                dialog = own_widget(self, OfferTextDialog(self.session))
                dialog.show()
                dialog.source.setPlainText(text)
                dialog.analyze()
                self.assertTrue(dialog.model.rows[-1].confirmed)
                self.assertTrue(dialog.apply_button.isEnabled())
                dialog.apply()
                line = dialog.result_items[0][3]
                self.assertEqual((line.unit_price, line.available_qty, line.dot), (price, qty, code))
        bad_total = '225/55R17 Yokohama qty 2 unit price 3500 EGP total 7001 EGP'
        dialog = own_widget(self, OfferTextDialog(self.session))
        dialog.show()
        dialog.source.setPlainText(bad_total)
        dialog.analyze()
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.model.rows[0].conditions(), (bad_total,))
        dialog.reject()
        malformed = '225/55R17\nYokohama DOT 14 qty 3 25 سعر 13500 EGP'
        dialog = own_widget(self, OfferTextDialog(self.session))
        dialog.show()
        dialog.source.setPlainText(malformed)
        dialog.analyze()
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertIsNone(dialog.model.rows[-1].parsed.dot)
        dialog.reject()
        old = ''.join(c + '\u0336' for c in '8807')
        text = f'195/60R15 Dunlop qty 7 {old} 8707 EGP'
        dialog = own_widget(self, OfferTextDialog(self.session))
        dialog.show()
        dialog.source.setPlainText(text)
        dialog.analyze()
        row = dialog.model.rows[0]
        self.assertEqual(row.parsed.price, 870700)
        self.assertFalse(row.confirmed)
        self.assertFalse(dialog.apply_button.isEnabled())
        dialog.table.setCurrentIndex(dialog.model.index(0, 0))
        self.review_click(dialog, dialog.model.CONFIRM)
        self.assertTrue(dialog.apply_button.isEnabled())
        dialog.apply()
        self.assertEqual(dialog.result_items[0][3].unit_price, 870700)
        self.assertEqual(before, {table: self.f.con.execute(f'SELECT * FROM {table}').fetchall() for table in tables})
        self.assertEqual(self.f.con.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_english_currency_prefix_with_inherited_item_cannot_be_silently_excluded(self):
        from morv.ui.offer_text_dialog import OfferTextDialog
        for item, brand, size in zip(self.f.f.items[:2], ('Atlas', 'Yokohama'), ('205/55R16', '225/55R17'), strict=True):
            self.f.con.execute('UPDATE items SET brand=? WHERE id=?', (brand, item))
            self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', ?)", (item, size))
        for prefix in ('Price EGP', 'Offer USD'):
            with self.subTest(prefix=prefix):
                dialog = own_widget(self, OfferTextDialog(self.session))
                dialog.show()
                dialog.source.setPlainText(f'205/55R16\n{prefix} Atlas 3500\n225/55R17 Yokohama 4500 EGP')
                dialog.analyze()
                self.assertFalse(dialog.model.rows[1].excluded)
                self.assertFalse(dialog.model.rows[1].confirmed)
                self.assertTrue(dialog.model.rows[2].confirmed)
                self.assertFalse(dialog.apply_button.isEnabled())
                dialog.reject()

    def test_unknown_quantity_and_identity_revision_must_be_separate(self):
        from morv.core.rfq import QuoteLine
        from morv.infra import rfq, supplier_offers
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        iid = self.f.f.items[0]
        saved = rfq.save_quote(self.f.con, self.f.by, **self.f.args(
            lines=(QuoteLine(None, 'unknown-identity', 0, 250000, offered_item_id=iid, quantity_known=False),)))
        original = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        window = own_widget(self, SupplierQuoteDialog(self.session, original))
        window.show()
        window._rows[0]['dot'].setText('2026')
        window._rows[0]['qty'].setText('5')
        window.save()
        self.assertIsNone(window.saved)
        self.assertIn('الكمية غير محددة', window.notice.text())
        self.assertEqual(supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)['id'], saved.revision_id)
        window._rows[0]['qty'].clear()
        window.save()
        self.assertIsNotNone(window.saved)
        current = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        self.assertFalse(current['lines'][0].quantity_known)
        self.assertEqual(current['lines'][0].dot, '2026')
        editor = own_widget(self, SupplierQuoteDialog(self.session, current))
        editor.show()
        editor._rows[0]['qty'].setText('5')
        with patch('morv.ui.supplier_quote_dialog.ask', return_value=False):
            editor.save()
        self.assertIsNone(editor.saved)
        with patch('morv.ui.supplier_quote_dialog.ask', return_value=True):
            editor.save()
        self.assertIsNotNone(editor.saved)
        final = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        self.assertEqual(final['line_details'][0]['balance']['available'], 5)

    def test_pasted_duplicate_saved_offer_and_permission_revocation(self):
        from morv.core.rfq import QuoteLine, QuoteTerms
        from morv.infra import rfq, supplier_offers, users
        from morv.ui.offer_text_dialog import OfferTextDialog
        from morv.ui.session import Session
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        iid = self.f.f.items[0]
        line = QuoteLine(None, 'old-offer-lot', 0, 220000, offered_item_id=iid, quantity_known=False)
        saved = rfq.save_quote(self.f.con, self.f.by, **self.f.args(terms=QuoteTerms(), lines=(line,)))
        window = own_widget(self, SupplierQuoteDialog(self.session))
        window.show()
        window._pick_supplier((self.f.f.suppliers[0], 'Supplier 0'))
        window._pasted_text.add((window.supplier_id,'sample'))
        window._add_row(iid, 'tire', 'Tire 0', saved=replace(line, lot_key='new-offer-lot'), imported=True)
        with patch('morv.ui.supplier_quote_dialog.ask', return_value=False) as ask:
            window.save()
            ask.assert_called_once()
        self.assertIsNone(window.saved)
        self.assertEqual(len(supplier_offers.list_offers(self.f.con, self.f.by)), 1)
        with patch('morv.ui.supplier_quote_dialog.ask', return_value=True):
            window.save()
        self.assertIsNotNone(window.saved)
        self.assertNotEqual(saved.offer_id, window.saved.offer_id)
        self.assertEqual(len(supplier_offers.list_offers(self.f.con, self.f.by)), 2)
        for perm in ('purchases.rfq.view', 'purchases.rfq.quotes'):
            users.set_permission(self.f.con, self.f.by, self.f.f.cashier.id, perm, True)
        dialog = own_widget(self, OfferTextDialog(Session(self.f.con, self.f.f.cashier)))
        dialog.show()
        dialog.source.setPlainText('غير واضح')
        dialog.analyze()
        self.review_pick(dialog, iid, 'tire', 'Tire 0')
        self.review_edit(dialog, dialog.model.PRICE, '100')
        self.review_click(dialog, dialog.model.CONFIRM)
        self.assertTrue(dialog.apply_button.isEnabled())
        users.set_permission(self.f.con, self.f.by, self.f.f.cashier.id, 'purchases.rfq.quotes', False)
        dialog.apply()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.result_items, ())

    def test_reuse_unknown_quantity_remains_unknown_in_both_editors(self):
        from morv.core.rfq import QuoteLine
        from morv.infra import rfq, supplier_offers
        from morv.ui.rfq_dialogs import QuoteDialog
        from morv.ui.rfq_reuse_dialog import ReuseOfferItemsDialog
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        iid = self.f.f.items[0]
        rfq.save_quote(self.f.con, self.f.by, **self.f.args(
            lines=(QuoteLine(None, 'unknown', 0, 250000, offered_item_id=iid, quantity_known=False),)))
        source = supplier_offers.list_offers(self.f.con, self.f.by)[0]
        self.assertEqual(supplier_offers.reuse_items(self.f.con, self.f.by, source[0], source[6])[0][2], None)
        def choose(dialog):
            dialog.result_items = ((iid, 'Tire 0', None),)
            dialog.deleteLater()
            return True
        window = own_widget(self, SupplierQuoteDialog(self.session))
        legacy = own_widget(self, QuoteDialog(self.session))
        with patch.object(ReuseOfferItemsDialog, 'exec', choose):
            window.reuse_items()
            legacy.reuse_offer_items()
        self.assertFalse(window.lines()[0].quantity_known)
        self.assertFalse(legacy.lines[0].quantity_known)
        self.assertEqual(window._rows[0]['qty'].text(), '')

    def test_pasted_conditional_price_keeps_raw_price_but_blocks_final_total(self):
        from PySide6.QtCore import QTimer
        from morv.infra import supplier_offers, rfq_pricing
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        from morv.core.rfq_compare import Need, Offer, compare_offers
        iid = self.f.f.items[0]
        self.f.con.execute('UPDATE items SET brand=? WHERE id=?', ('ميشلان', iid))
        self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', '205/55R16')", (iid,))
        window = own_widget(self, SupplierQuoteDialog(self.session))
        window.show()
        window._pick_supplier((self.f.f.suppliers[0], 'Supplier 0'))
        errors = []
        def receive():
            dlg = self.app.activeModalWidget()
            try:
                dlg.source.setPlainText('205/55R16 ميشلان 2500 كاش 2700 اجل عدد 3')
                dlg.analyze()
                self.assertFalse(dlg.model.rows[0].confirmed)
                self.review_pick(dlg, iid, 'tire', 'Tire 0')
                self.review_edit(dlg, dlg.model.PRICE, '2500')
                self.assertEqual(dlg.model.rows[0].qty, '3')
                self.review_click(dlg, dlg.model.CONFIRM)
                dlg.apply()
            except BaseException as error:
                errors.append(error)
                if dlg:
                    dlg.reject()
        QTimer.singleShot(0, receive)
        window.paste_offer()
        self.assertFalse(errors, errors)
        self.assertEqual(window.lines()[0].unit_price, 250000)
        self.assertTrue(window.lines()[0].quantity_known)
        self.assertIn('2500 كاش 2700 اجل', window.read_terms().unmodeled_conditions)
        window.mode.setCurrentIndex(window.mode.findData('none'))
        window.refresh()
        self.assertEqual(window.total.value.text(), '—')
        self.assertIsNone(supplier_offers.offer_total(window.lines(), window.read_terms()))
        amounts = rfq_pricing.quote_amounts(window.lines(), window.read_terms(), (3,))
        self.assertTrue(any('لا ترشيح تلقائي' in warning for warning in amounts.warnings))
        offer = Offer(1, self.f.f.suppliers[0], 'Supplier 0', window.read_terms(),
                      (replace(window.lines()[0], request_line_id=1),), (1,))
        ranked = compare_offers((Need(1, iid, 3),), (offer,), rfq_pricing.price_basket, self.f.f.issued)
        self.assertIsNone(ranked[0].plan)
        self.assertIn('شروط غير ممثلة حسابيًا', ranked[0].reasons)
        window.term_editors['unmodeled_conditions'][0].clear()
        window.refresh()
        self.assertNotEqual(window.total.value.text(), '—')

    def test_pasted_duplicate_rows_require_explicit_decision_before_addition(self):
        from morv.ui.offer_text_dialog import OfferTextDialog
        iid = self.f.f.items[0]
        self.f.con.execute('UPDATE items SET brand=? WHERE id=?', ('ميشلان', iid))
        self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', '205/55R16')", (iid,))
        repeated = '205/55R16 ميشلان 3 قطع 2500'
        dialog = own_widget(self, OfferTextDialog(self.session))
        dialog.show()
        dialog.source.setPlainText(f'{repeated}\n{repeated}')
        dialog.analyze()
        self.assertTrue(dialog.model.rows[0].confirmed)
        self.assertFalse(dialog.model.rows[1].confirmed)
        self.assertIn('مكرر', dialog.model.rows[1].status())
        self.assertFalse(dialog.apply_button.isEnabled())
        dialog.table.setCurrentIndex(dialog.model.index(1, 0))
        self.review_click(dialog, dialog.model.CONFIRM)
        self.assertTrue(dialog.apply_button.isEnabled())
        self.assertIn('معتمد', dialog.model.rows[1].status())
        self.review_click(dialog, dialog.model.EXCLUDE)
        self.assertTrue(dialog.apply_button.isEnabled())
        dialog.apply()
        self.assertEqual(sum(line.available_qty for _, _, _, line in dialog.result_items), 3)


    def test_pasted_dot_aliases_warn_even_when_price_and_quantity_change(self):
        from morv.core.rfq import QuoteLine
        from morv.ui.offer_text_dialog import OfferTextDialog
        iid = self.f.f.items[0]
        self.f.con.execute('UPDATE items SET brand=? WHERE id=?', ('ميشلان', iid))
        self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', '235/65R17')", (iid,))
        for dot in ('2425', '٢٤٢٥', '24 25', '2525'):
            with self.subTest(dot=dot):
                existing = QuoteLine(None, 'old', 4, 1400000, offered_item_id=iid, dot=dot)
                dlg = own_widget(self, OfferTextDialog(self.session, existing=(existing,)))
                dlg.show()
                dlg.source.setPlainText('235/65R17 ميشلان qty: 5 DOT 2425 14001 EGP')
                dlg.analyze()
                self.assertEqual(dlg.model.rows[0].duplicate, dot != '2525')
                self.assertEqual(dlg.apply_button.isEnabled(), dot == '2525')
                dlg.reject()

    def test_pasted_conflicting_values_for_same_item_and_dot_require_review(self):
        from morv.ui.offer_text_dialog import OfferTextDialog
        iid = self.f.f.items[0]
        self.f.con.execute('UPDATE items SET brand=? WHERE id=?', ('ميشلان', iid))
        self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', '205/55R16')", (iid,))
        dialog = own_widget(self, OfferTextDialog(self.session))
        dialog.show()
        dialog.source.setPlainText('205/55R16 عدد 4 ميشلان DOT 2026 4300\n'
                                   '205/55R16 عدد 5 ميشلان DOT 2026 4400\n'
                                   '205/55R16 عدد 3 ميشلان DOT 2025 4500')
        dialog.analyze()
        self.assertTrue(dialog.model.rows[0].confirmed)
        self.assertFalse(dialog.model.rows[1].confirmed)
        self.assertIn('مكرر', dialog.model.rows[1].status())
        self.assertTrue(dialog.model.rows[2].confirmed)
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.model.index(1, dialog.model.EXCLUDE).data(), '')
        dialog.table.setCurrentIndex(dialog.model.index(1, 0))
        self.review_click(dialog, dialog.model.EXCLUDE)
        self.assertTrue(dialog.apply_button.isEnabled())
        dialog.apply()
        self.assertEqual([(line.available_qty, line.dot) for _, _, _, line in dialog.result_items],
                         [(4, '2026'), (3, '2025')])

    def test_pasted_partial_overlap_warns_and_appends_only_reviewed_rows(self):
        from PySide6.QtCore import QTimer
        from morv.core.rfq import QuoteLine
        from morv.infra import supplier_offers
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        iid, other, _ = self.f.f.items
        for item, brand, size in ((iid, 'ميشلان', '205/55R16'), (other, 'بريدجستون', '215/55R17')):
            self.f.con.execute('UPDATE items SET brand=? WHERE id=?', (brand, item))
            self.f.con.execute("INSERT INTO item_attrs(item_id,field_key,value) VALUES(?, 'size', ?)", (item, size))
        window = own_widget(self, SupplierQuoteDialog(self.session))
        window.show()
        window._pick_supplier((self.f.f.suppliers[0], 'Supplier 0'))
        window._add_row(iid, 'tire', 'Tire 0',
                        saved=QuoteLine(None, 'original-lot', 3, 250000, offered_item_id=iid))
        errors = []
        def receive():
            dlg = self.app.activeModalWidget()
            try:
                dlg.source.setPlainText('205/55R16 ميشلان 3 قطع 2500\n215/55R17 بريدجستون 4 قطع 3100')
                dlg.analyze()
                self.assertFalse(dlg.model.rows[0].confirmed)
                self.assertIn('مكرر', dlg.model.rows[0].status())
                self.assertTrue(dlg.model.rows[1].confirmed)
                self.assertFalse(dlg.apply_button.isEnabled())
                dlg.table.setCurrentIndex(dlg.model.index(0, 0))
                self.review_click(dlg, dlg.model.EXCLUDE)
                self.assertTrue(dlg.apply_button.isEnabled())
                dlg.apply()
            except BaseException as error:
                errors.append(error)
                if dlg:
                    dlg.reject()
        QTimer.singleShot(0, receive)
        window.paste_offer()
        self.assertFalse(errors, errors)
        self.assertEqual([(ln.offered_item_id, ln.available_qty) for ln in window.lines()], [(iid, 3), (other, 4)])
        window.save()
        data = supplier_offers.get_offer(self.f.con, self.f.by, window.saved.offer_id)
        self.assertEqual([(ln.offered_item_id, ln.available_qty) for ln in data['lines']], [(iid, 3), (other, 4)])
        self.assertEqual([d['balance']['group_ceiling'] for d in data['line_details']], [3, 4])

    def test_central_supplier_editor_revision_preserves_terms_and_no_posting(self):
        from morv.core.rfq import Discount, OrderDiscount, QuantityPrice
        from morv.infra import rfq, supplier_offers
        from morv.ui.adaptive_layout import InvoiceWorkspace
        from morv.ui.invoice_lines import InvoiceLineTable
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        args = self.f.args()
        args['terms'] = replace(args['terms'], order_tiers=(OrderDiscount(10000,1,Discount('percent',500)),))
        args['lines'] = (replace(args['lines'][0],discount=Discount('percent',500),
                                 tiers=(QuantityPrice(5,11000),),notes='existing commercial terms'),)
        saved = rfq.save_quote(self.f.con,self.f.by,**args)
        original = supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)
        before = {table:self.f.con.execute(f'SELECT * FROM {table}').fetchall() for table in
                  ('rfq_awards','purchase_invoices','journal_entries','stock_movements','supplier_availability_changes')}
        window = own_widget(self,SupplierQuoteDialog(self.session,original))
        window.show()
        self.assertIsInstance(window.workspace,InvoiceWorkspace)
        self.assertIsInstance(window.line_table,InvoiceLineTable)
        self.assertIsNone(window.supplier)
        self.assertEqual(window.supplier_name.text(),original['supplier_name'])
        self.assertEqual(window.supplier_id,original['supplier_id'])
        self.assertEqual(window.lines(),original['lines'])
        self.assertEqual(window.read_terms(),original['terms'])
        self.assertFalse(hasattr(window, 'edit_order_tiers'))
        self.assertFalse(hasattr(window, 'order_tiers_button'))
        window._rows[0]['qty'].setText('12')
        window._rows[0]['price'].setText('150.00')
        window.refresh()
        self.assertNotEqual(window.total.value.text(),'—')
        window.save()
        self.assertIsNotNone(window.saved)
        current = supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)
        self.assertEqual(current['lines'][0],replace(original['lines'][0],available_qty=12,unit_price=15000))
        self.assertEqual(current['terms'],original['terms'])
        self.assertEqual(before,{table:self.f.con.execute(f'SELECT * FROM {table}').fetchall() for table in before})

    def test_shared_discount_controls_preserve_tax_and_switch_exact_amounts(self):
        from morv.core.rfq import Discount, QuoteTerms, QuantityPrice
        from morv.infra import rfq, supplier_offers
        from morv.ui.discount_input import AmountOrPercentRow
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        args = self.f.args(terms=QuoteTerms(price_mode='exclusive', invoice_discount=Discount('percent', 500)))
        args['lines'] = (replace(args['lines'][0], discount=Discount('percent', 1000),
                                 tax_rate_bp=1400, deductible=True, conformity='match',
                                 notes='historical conditions', tiers=(QuantityPrice(5, 11000),)),)
        saved = rfq.save_quote(self.f.con, self.f.by, **args)
        original = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        window = own_widget(self, SupplierQuoteDialog(self.session, original))
        window.show()
        row = window._rows[0]
        unit = row['discount_unit']
        total_unit = window.term_editors['invoice_discount_kind'][0]
        self.assertIsInstance(unit.parentWidget(), AmountOrPercentRow)
        self.assertIsInstance(total_unit.parentWidget(), AmountOrPercentRow)
        self.assertEqual((unit.text(), total_unit.text()), ('%', '%'))
        self.assertEqual(window.lines(), original['lines'])
        self.assertEqual(window.read_terms(), original['terms'])

        self.assertNotIn('options', row)
        self.assertFalse(hasattr(window, 'edit_line'))
        self.assertEqual(window.term_editors['freight_basis'][0].findData('manual'), -1)
        self.assertEqual(window.lines(), original['lines'])
        before = self.f.con.total_changes
        unit.click()
        total_unit.click()
        row['discount'].setText('10.00')
        window.term_editors['invoice_discount'][0].setText('5.00')
        self.assertEqual((unit.text(), total_unit.text()), ('ج.م', 'ج.م'))
        self.assertEqual(window.lines()[0].discount, Discount('amount', 1000))
        self.assertEqual(window.read_terms().invoice_discount, Discount('amount', 500))
        self.assertTrue(window.lines()[0].deductible)
        self.assertEqual(window.lines()[0], replace(original['lines'][0], discount=Discount('amount', 1000)))
        window.refresh()
        self.assertEqual(self.f.con.total_changes, before)

    def test_removed_line_details_keep_historical_manual_freight_without_reinterpreting(self):
        from morv.core.rfq import QuoteTerms
        from morv.infra import rfq, supplier_offers
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        args = self.f.args(terms=QuoteTerms(price_mode='none', freight_amount=500,
                                           freight_basis='manual'))
        args['lines'] = (replace(args['lines'][0], freight_share=500),)
        saved = rfq.save_quote(self.f.con, self.f.by, **args)
        original = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        window = own_widget(self, SupplierQuoteDialog(self.session, original))
        window.show()
        self.assertEqual(window.term_editors['freight_basis'][0].currentData(), 'manual')
        self.assertEqual(window.read_terms(), original['terms'])
        self.assertEqual(window.lines(), original['lines'])
        from morv.core.money import fmt
        from morv.core.text import ltr
        self.assertEqual(window.total.value.text(), ltr(fmt(125500)))
        self.assertNotIn('options', window._rows[0])

    def test_compact_supplier_offer_keeps_optional_terms_and_discount_rollback(self):
        from PySide6.QtCore import QTimer
        from morv.core.rfq import Discount, QuoteLine, QuoteTerms
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        from tools.ui_audit import _settle

        window = own_widget(self, SupplierQuoteDialog(self.session))
        window.show()
        window._pick_supplier((self.f.f.suppliers[0], 'Supplier 0'))
        self.assertEqual(window.read_terms(), QuoteTerms())
        self.assertEqual(window.mode.currentData(), 'unknown')
        self.assertTrue(window.mode.isVisibleTo(window))
        self.assertFalse(window.reference.isVisibleTo(window))
        self.assertTrue(window.workspace.full_width)
        iid = self.f.f.items[0]
        window._add_row(iid, 'tire', 'Tire 0', saved=QuoteLine(None, 'fake', 0, 250000,
                        offered_item_id=iid, quantity_known=False), imported=True)
        row = window._rows[0]
        window.refresh()
        _settle(self.app)
        self.assertEqual(window.workspace.columns, 1)
        self.assertFalse(row['discount'].isVisibleTo(window))
        self.assertEqual(window.total.value.text(), '—')
        window.discount_toggle.click()
        _settle(self.app)
        self.assertTrue(row['discount'].isVisibleTo(window))
        row['discount'].setText('10')
        window.refresh()
        window.discount_toggle.click()
        self.assertTrue(window.discount_toggle.isChecked())
        self.assertEqual(window.lines()[0].discount, Discount('amount', 1000))
        row['discount'].setText('0')
        window.refresh()
        window.discount_toggle.click()
        self.assertFalse(row['discount'].isVisibleTo(window))
        window.reference.setText('ORIGINAL')
        window.term_editors['freight_amount'][0].setText('50')
        window.term_editors['invoice_discount'][0].setText('10')
        baseline = window.read_terms()

        def edit_terms(accepted):
            window.reference.setText('SECOND')
            window.term_editors['freight_amount'][0].setText('25')
            window.term_editors['invoice_discount'][0].setText('5')
            window.term_editors['invoice_discount_kind'][0].setChecked(True)
            if accepted:
                window.terms_dialog.accept()
            else:
                window.terms_dialog.reject()

        QTimer.singleShot(0, lambda: edit_terms(False))
        window.edit_terms()
        self.assertEqual(window.read_terms(), baseline)
        self.assertEqual(window.reference.text(), 'ORIGINAL')
        self.assertEqual(window.term_editors['invoice_discount_kind'][0].text(), 'ج.م')
        QTimer.singleShot(0, lambda: edit_terms(True))
        window.edit_terms()
        self.assertEqual(window.reference.text(), 'SECOND')
        self.assertEqual(window.read_terms().freight_amount, 2500)
        self.assertEqual(window.read_terms().invoice_discount, Discount('percent', 500))
        self.assertEqual(window.term_editors['invoice_discount_kind'][0].text(), '%')
        window.refresh()
        self.assertIn('شروط إضافية', window.terms_button.text())
        self.assertIn('الشحن', window.extra_hint.text())
        self.assertEqual(window.total.value.text(), '—')
        self.assertFalse(window.lines()[0].quantity_known)
        self.assertTrue(window.save_btn.isVisibleTo(window))
        self.assertTrue(window.cancel_btn.isVisibleTo(window))

    def test_daily_terms_show_only_relevant_controls_and_preserve_values(self):
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog
        window = own_widget(self, SupplierQuoteDialog(self.session))
        window.show()
        field = lambda key: window.term_editors[key][0].parentWidget()
        keys = ('freight_basis', 'freight_scope', 'freight_taxable', 'free_freight_at',
                'freight_threshold_basis', 'discount_basis', 'payment_from', 'minimum_order_basis')
        self.assertTrue(all(field(key).isHidden() for key in keys))
        window.mode.setCurrentIndex(window.mode.findData('exclusive'))
        for key, value in (('freight_amount', '10'), ('free_freight_at', '100'),
                           ('invoice_discount', '5'), ('payment_days', '30'), ('minimum_order', '20')):
            window.term_editors[key][0].setText(value)
        self.assertTrue(all(not field(key).isHidden() for key in keys))
        terms = window.read_terms()
        self.assertEqual((terms.freight_amount, terms.free_freight_at, terms.payment_days), (1000, 10000, 30))
        window.term_editors['freight_amount'][0].setText('0')
        self.assertTrue(field('freight_basis').isHidden())
        self.assertTrue(field('freight_taxable').isHidden())
        self.assertFalse(field('free_freight_at').isHidden())
        self.assertEqual(window.read_terms().free_freight_at, 10000)

    def test_new_supplier_registration_preserves_offer_editor(self):
        from morv.ui.party_search import _NewSupplierDialog

        window = self.dialog()
        self.assertEqual(window.supplier.text(), "")
        window.reference.setText("REF-TEST")
        window.supplier.setText("01099998888")
        window.supplier.search()

        def register(form):
            self.assertEqual(form.mobile_edit.text(), "01099998888")
            form.name_edit.setText("مورد عرض جديد")
            form.save()
            self.assertIsNotNone(form.created)
            return form.result()

        with patch.object(_NewSupplierDialog, "exec", register):
            next(b for b in window.supplier.popup.buttons if "إضافة" in b.text()).click()
        self.assertIsNotNone(window.supplier_id)
        self.assertEqual(window.supplier.text(), "مورد عرض جديد")
        self.assertFalse(window.supplier.pending)
        self.assertEqual(window.reference.text(), "REF-TEST")
        self.assertIsNone(window.saved)

    def test_compact_header_and_fixed_actions_are_not_clipped(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QAbstractButton
        from morv.ui import theme
        from tools.ui_audit import _settle
        window = self.dialog()
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for width, height in ((1053, 554), (1120, 700)):
                window.setFixedSize(width, height)
                _settle(self.app)
                self.assertEqual(window.form_scroll.verticalScrollBar().maximum(), 0)
                self.assertTrue(window.details_button.isHidden())
                for button in (window.terms_button, window.add_button,
                               *window.footer.findChildren(QAbstractButton)):
                    self.assertTrue(button.isVisibleTo(window), button.text())
                    bounds = QRect(button.mapTo(window, QPoint()), button.size())
                    self.assertTrue(window.rect().contains(bounds), button.text())
                    self.assertTrue(button.visibleRegion().contains(button.rect()), button.text())
                self.assertGreaterEqual(window.line_table.viewport().height(),
                                        window.line_table.verticalHeader().defaultSectionSize())

    def test_cancel_details_does_not_restart_hidden_item_search(self):
        from PySide6.QtCore import QTimer
        window = self.dialog()

        def apply_query():
            window.offered_item.setText('Tire')
            window.details_dialog.accept()

        QTimer.singleShot(0, apply_query)
        window.edit_details()
        self.assertFalse(window.offered_item.timer.isActive())

        def cancel_query():
            window.offered_item.setText('discarded')
            window.details_dialog.reject()

        QTimer.singleShot(0, cancel_query)
        window.edit_details()
        self.assertEqual(window.offered_item.text(), 'Tire')
        self.assertFalse(window.offered_item.timer.isActive())
        self.assertFalse(window.offered_item.popup.isVisible())

    def test_terms_cancel_preserves_engine_results_for_both_tax_bases(self):
        from PySide6.QtCore import QTimer
        from morv.core.money import fmt
        from morv.core.rfq import QuoteLine
        from morv.infra.rfq_pricing import price_basket
        window = self.dialog()
        window.item_names[self.f.f.items[0]] = 'Tire'
        for mode, price in (('inclusive', 11400), ('exclusive', 10000)):
            window.price_mode.setCurrentIndex(window.price_mode.findData(mode))
            window.lines = [QuoteLine(None, 'lot', 2, price,
                offered_item_id=self.f.f.items[0], tax_rate_bp=1400, deductible=True)]
            before = price_basket(tuple(window.lines), window.read_terms(), (2,))

            def cancel():
                window.term_editors['freight_amount'][0].setText('25')
                window.term_editors['invoice_discount'][0].setText('7')
                window.term_editors['freight_taxable'][0].setCurrentIndex(1)
                window.terms_dialog.reject()

            QTimer.singleShot(0, cancel)
            window.edit_terms()
            after = price_basket(tuple(window.lines), window.read_terms(), (2,))
            self.assertEqual(after, before)
            window.review()
            self.assertIn(fmt(before.payable), window.summary_labels[5].text())
            self.assertEqual(before.payable, 22800)
            self.assertEqual(before.economic, 20000)
            window.lines = [replace(window.lines[0], unit_price=None)]
            window.review()
            self.assertTrue(window.totals.isHidden())
            self.assertIn('غير مكتمل', window.summary.text())
        window.lines = [replace(window.lines[0], unit_price=10000)]
        window.term_editors['unmodeled_conditions'][0].setText('review required')
        window.review()
        self.assertTrue(window.totals.isHidden())
        self.assertIn('مراجعة', window.summary.text())

    def test_tax_defaults_from_settings_and_payable_is_known_before_deduction(self):
        from morv.core.money import fmt
        from morv.infra import settings
        settings.put(self.f.con,'tax.rate','1400')
        window = self.dialog()
        window.price_mode.setCurrentIndex(window.price_mode.findData('inclusive'))
        self.assertTrue(window.details_dialog.isAncestorOf(window.tax_rate))
        self.assertFalse(window.tax_rate.isVisibleTo(window))
        self.assertTrue(window.tax_rate.isReadOnly())
        self.assertTrue(window.details_dialog.isAncestorOf(window.deductible))
        self.assertTrue(window.preview_button.isHidden())
        self.fill(window,price='114.00')
        window.add_line()
        self.assertTrue(wait_until(lambda:not window.totals.isHidden() and fmt(22800) in window.summary_labels[5].text()))
        self.assertNotIn('قابلية الخصم',window.summary.text())
        self.assertIn('خصم الضريبة',window.summary.toolTip())
        self.assertEqual(window.summary_labels[-1].objectName(),'totalValue')
        self.assertEqual(window.lines[0].tax_rate_bp,1400)
        self.assertIsNone(window.lines[0].deductible)
        window.edit_line(window.line_model.index(0,0))
        window.deductible.setCurrentIndex(window.deductible.findData(True))
        window.add_line()
        self.assertTrue(wait_until(lambda:'التكلفة الاقتصادية' in window.summary.text()))
        self.fill(window,item=1,price='57.00')
        self.assertEqual(window.tax_rate.text(),'')
        self.assertIsNone(window.deductible.currentData())
        window.deductible.setCurrentIndex(window.deductible.findData(False))
        window.add_line()
        self.assertTrue(wait_until(lambda:fmt(34200) in window.summary_labels[5].text()))
        self.assertEqual([line.deductible for line in window.lines],[True,False])
        window.term_editors['freight_amount'][0].setText('10')
        self.assertTrue(wait_until(lambda:fmt(35200) in window.summary_labels[5].text()))
        window.price_mode.setCurrentIndex(window.price_mode.findData('exclusive'))
        self.assertTrue(wait_until(lambda:fmt(39988) in window.summary_labels[5].text()))
        window.price_mode.setCurrentIndex(window.price_mode.findData('none'))
        self.assertTrue(wait_until(lambda:fmt(35200) in window.summary_labels[5].text()))
        self.assertEqual([line.tax_rate_bp for line in window.lines],[1400,1400])
        window.price_mode.setCurrentIndex(window.price_mode.findData('inclusive'))
        self.assertTrue(wait_until(lambda:fmt(35200) in window.summary_labels[5].text()))
        window.term_editors['freight_scope'][0].setCurrentIndex(
            window.term_editors['freight_scope'][0].findData('per_delivery'))
        warning = 'التقدير لتسليم واحد؛ تكلفة الاستلامات المتعددة غير مثبتة'
        self.assertTrue(wait_until(lambda:window.summary.text().endswith(warning)))

    def test_tax_editor_registry_keeps_exception_fields_in_details_only(self):
        window = self.dialog()
        dialog = window.details_dialog
        window.tax_rate.setText('5')
        window.deductible.setCurrentIndex(window.deductible.findData(True))
        for mode in ('unknown','inclusive','exclusive','none','inclusive','unknown'):
            with self.subTest(mode=mode):
                window.price_mode.setCurrentIndex(window.price_mode.findData(mode))
                for editor in (window.tax_rate,window.deductible):
                    self.assertEqual(dialog.editors.count(editor),1)
                    self.assertTrue(dialog.isAncestorOf(editor))
                    self.assertFalse(editor.isVisibleTo(window))
                for editor in dialog.editors:
                    self.assertTrue(dialog.scroll.widget().isAncestorOf(editor))
                self.assertEqual(window.tax_rate.text(),'5')
                self.assertIs(window.deductible.currentData(),True)

    def test_tax_fields_and_daily_actions_fit_compact_header(self):
        from PySide6.QtCore import QPoint, QRect
        from morv.ui import theme
        from tools.ui_audit import _settle
        window = self.dialog()
        window.price_mode.setCurrentIndex(window.price_mode.findData('inclusive'))
        self.fill(window)
        for dark in (False,True):
            theme.apply(self.app,dark=dark)
            for width,height in ((1053,554),(1120,700)):
                window.setFixedSize(width,height)
                _settle(self.app)
                self.assertEqual(window.form_scroll.verticalScrollBar().maximum(),0)
                self.assertFalse(window.tax_rate.isVisibleTo(window))
                self.assertFalse(window.deductible.isVisibleTo(window))
                for editor in (window.terms_button,window.details_button,window.add_button):
                    self.assertTrue(editor.isVisibleTo(window))
                    self.assertTrue(window.rect().contains(QRect(editor.mapTo(window,QPoint()),editor.size())))
                    self.assertTrue(editor.visibleRegion().contains(editor.rect()))
                self.assertGreaterEqual(window.line_table.viewport().height(),
                                        window.line_table.verticalHeader().defaultSectionSize())

    def test_bulk_deduction_preserves_explicit_confirmation_and_new_default_rate(self):
        from PySide6.QtCore import QTimer
        from morv.infra import rfq, settings, supplier_offers
        settings.put(self.f.con,'tax.rate','500')
        window=self.dialog()
        window.pick_supplier((self.f.f.suppliers[0],'Supplier 0'))
        window.price_mode.setCurrentIndex(window.price_mode.findData('exclusive'))
        self.fill(window);window.add_line()
        self.fill(window,1);window.add_line()
        self.assertEqual([ln.tax_rate_bp for ln in window.lines],[500,500])
        self.assertEqual([ln.deductible for ln in window.lines],[None,None])
        def confirm():
            window.bulk_deduction.setCurrentIndex(window.bulk_deduction.findData(True))
            window.terms_dialog.accept()
        QTimer.singleShot(0,confirm)
        window.edit_terms()
        self.assertEqual([ln.deductible for ln in window.lines],[True,True])
        window.save()
        self.assertIsNotNone(window.saved)
        settings.put(self.f.con,'tax.rate','1400')
        saved=rfq.get_quote(self.f.con,self.f.by,window.saved.revision_id)
        self.assertEqual([ln.tax_rate_bp for ln in saved['lines']],[500,500])
        self.assertIsNotNone(supplier_offers.offer_total(saved['lines'],saved['terms']))
        reopened=self.dialog(window.saved.revision_id)
        self.assertEqual([ln.tax_rate_bp for ln in reopened.lines],[500,500])


    def test_option_dialogs_apply_cancel_and_keep_details_per_item(self):
        from PySide6.QtCore import QTimer
        from morv.core.rfq import QuantityPrice
        window = self.dialog()
        key = window.key
        before = self.f.con.total_changes

        def cancel_terms():
            window.reference.setText('discarded')
            window.term_editors['freight_amount'][0].setText('99')
            window.terms = replace(window.terms, warranty='discarded')
            window.terms_dialog.reject()

        QTimer.singleShot(0, cancel_terms)
        window.edit_terms()
        self.assertEqual(window.reference.text(), '')
        self.assertEqual(window.term_editors['freight_amount'][0].text(), '0.00')
        self.assertNotEqual(window.terms.warranty, 'discarded')

        def apply_terms():
            window.reference.setText('QUOTE-A')
            window.term_editors['freight_amount'][0].setText('15')
            window.term_editors['warranty'][0].setText('12 months')
            window.terms_dialog.accept()

        QTimer.singleShot(0, apply_terms)
        window.edit_terms()
        self.assertEqual(window.read_terms().freight_amount, 1500)
        self.assertIn('12 months', window.terms_summary.text())
        self.fill(window)

        def apply_details():
            window.line_discount.setText('5')
            window.line_notes.setText('first only')
            window.tax_rate.setText('14')
            window.deductible.setCurrentIndex(window.deductible.findData(True))
            window.details_dialog.accept()

        QTimer.singleShot(0, apply_details)
        window.edit_details()
        window.add_line()
        first = window.lines[0]
        self.assertEqual((first.discount.value, first.notes, first.tax_rate_bp),
                         (500, 'first only', 1400))
        self.assertEqual(window.line_notes.text(), '')
        self.fill(window, item=1)

        def cancel_details():
            window.line_discount.setText('50')
            window.line_notes.setText('discarded')
            window.pick_alternative(self.f.f.items[0], 'tire', 'alternative')
            window.line_tiers = (QuantityPrice(5, 9000),)
            window.details_dialog.reject()

        selected = window.selected_item
        QTimer.singleShot(0, cancel_details)
        window.edit_details()
        self.assertEqual(window.selected_item, selected)
        self.assertIsNone(window.offered_item_id)
        self.assertEqual(window.line_tiers, ())
        window.add_line()
        self.assertEqual(window.lines[0], first)
        self.assertEqual((window.lines[1].discount.value, window.lines[1].notes), (0, ''))
        window.edit_line(window.line_model.index(0, 0))
        self.assertEqual(window.line_notes.text(), 'first only')
        QTimer.singleShot(0, cancel_details)
        window.edit_details()
        self.assertEqual(window.line_notes.text(), 'first only')
        window.price.setText('130')
        window.add_line()
        self.assertEqual(window.lines[0].discount, first.discount)
        self.assertEqual(window.lines[0].notes, first.notes)
        self.assertEqual((window.key, window.saved, self.f.con.total_changes), (key, None, before))

    def fill(self, window, item=0, price='125.00'):
        window.item_search.setFocus()
        window.item_search.pick(self.f.f.items[item],'tire',f'Tire {item}')
        self.assertFalse(window.item_search.popup.isVisible())
        window.qty.setText('2')
        window.price.setText(price)
        window.dot.setText('2324')

    def test_blank_price_dot_hint_and_edit_action_follow_draft(self):
        from PySide6.QtCore import Qt, QPoint, QRect
        from PySide6.QtTest import QTest
        from morv.ui import theme
        from tools.ui_audit import _settle
        window = self.dialog()
        self.assertEqual(window.price.text(), '')
        self.assertEqual(window.price.placeholderText(), '')
        self.assertEqual(window.dot.placeholderText(), 'WWYY')
        self.assertEqual(window.add_button.text(), 'إضافة')
        self.fill(window, price='')
        QTest.keyClick(window.price, Qt.Key.Key_Return)
        self.assertIsNone(window.lines[0].unit_price)
        self.assertEqual(window.price.text(), '')
        window.edit_line(window.line_model.index(0, 0))
        self.assertEqual(window.price.text(), '')
        self.assertEqual(window.add_button.text(), 'تطبيق التعديل')
        window.qty.setText('')
        window.add_line()
        self.assertEqual(window.editing, 0)
        self.assertEqual(window.add_button.text(), 'تطبيق التعديل')
        self.assertIsNone(window.lines[0].unit_price)
        window.qty.setText('3')
        window.price.setText('150')
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for width, height in ((1053, 554), (1120, 700)):
                window.setFixedSize(width, height)
                _settle(self.app)
                for editor in (window.price, window.dot, window.add_button):
                    self.assertTrue(editor.isVisibleTo(window))
                    self.assertTrue(window.rect().contains(QRect(editor.mapTo(window, QPoint()), editor.size())))
                    self.assertTrue(editor.visibleRegion().contains(editor.rect()))
        QTest.keyClick(window.price, Qt.Key.Key_Return)
        self.assertEqual(len(window.lines), 1)
        self.assertEqual((window.lines[0].available_qty, window.lines[0].unit_price), (3, 15000))
        self.assertIsNone(window.editing)
        self.assertEqual(window.add_button.text(), 'إضافة')
        self.assertEqual(window.price.text(), '')
        window.edit_line(window.line_model.index(0, 0))
        window.line_table.setCurrentIndex(window.line_model.index(0, 0))
        window.remove_line()
        self.assertEqual(window.lines, [])
        self.assertEqual(window.add_button.text(), 'إضافة')

    def test_search_enter_repeat_unknown_price_and_save_closes_without_request(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.infra import supplier_offers
        window=self.dialog()
        window.pick_supplier((self.f.f.suppliers[0],'Supplier 0'))
        window.price_mode.setCurrentIndex(window.price_mode.findData('none'))
        for i in range(3):
            self.fill(window,i,price='125.00' if i<2 else '')
            QTest.keyClick(window.price,Qt.Key.Key_Return)
            self.assertEqual(len(window.lines),i+1)
            self.assertFalse(window.item_search.popup.isVisible())
        self.assertTrue(wait_until(lambda:'غير مكتمل' in window.summary.text()))
        self.assertTrue(window.totals.isHidden())
        window.save()
        self.assertIsNotNone(window.saved)
        self.assertFalse(window.isVisible())
        q=supplier_offers.get_offer(self.f.con,self.f.by,window.saved.offer_id)
        self.assertEqual(len(q['lines']),3)
        self.assertIsNone(q['lines'][-1].unit_price)
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM rfq_requests').fetchone()[0],0)

    def test_failed_save_retains_lines_terms_and_same_retry_key(self):
        window=self.dialog();window.pick_supplier((self.f.f.suppliers[0],'Supplier 0'))
        self.fill(window);window.add_line()
        window.term_editors['warranty'][0].setText('retain warranty')
        key=window.key
        with patch('morv.infra.rfq.audit',side_effect=ValueError('audit failure')):window.save()
        self.assertIsNone(window.saved)
        self.assertEqual((len(window.lines),window.key,window.term_editors['warranty'][0].text()),(1,key,'retain warranty'))
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM supplier_quotes').fetchone()[0],0)
        window.save();self.assertIsNotNone(window.saved)

    def test_edit_delete_revisions_totals_and_pending_supplier_are_guarded(self):
        from morv.infra import rfq,supplier_offers
        saved=rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        window=self.dialog(saved.revision_id)
        window.edit_line(window.line_model.index(0,0))
        window.price.setText('150')
        window.add_line()
        window.reason.setText('new price')
        window.save()
        self.assertEqual(rfq.get_quote(self.f.con,self.f.by,saved.revision_id)['lines'][0].unit_price,12500)
        current=supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)
        self.assertEqual(current['lines'][0].unit_price,15000)
        other=self.dialog();other.pick_supplier((self.f.f.suppliers[0],'Supplier 0'))
        self.fill(other);other.add_line()
        other.supplier.setText('another unresolved supplier')
        other.save();self.assertIsNone(other.saved)
        other.line_table.setCurrentIndex(other.line_model.index(0,0));other.remove_line()
        self.assertEqual(other.lines,[])

    def test_reuse_selected_items_without_copying_supplier_data(self):
        from PySide6.QtCore import QTimer, Qt
        from morv.core.rfq import Discount, QuoteLine, QuoteTerms
        from morv.infra import rfq, rfq_identity, supplier_offers
        from morv.ui.rfq_reuse_dialog import ReuseOfferItemsDialog
        source_lines = (QuoteLine(None, 'a', 4, 15000, offered_item_id=self.f.f.items[0], dot='2324',
                                  discount=Discount('percent', 500), tax_rate_bp=1400, deductible=True),
                        QuoteLine(None, 'b', 3, 20000, offered_item_id=self.f.f.items[1]))
        source = rfq.save_quote(self.f.con, self.f.by, **self.f.args(lines=source_lines,
            terms=QuoteTerms(price_mode='inclusive', freight_amount=2500, payment_days=30)))
        old = supplier_offers.get_offer(self.f.con, self.f.by, source.offer_id)
        window = self.dialog()
        window.pick_supplier((self.f.f.suppliers[1], 'Supplier 1'))
        self.assertTrue(window.reuse_button.isVisibleTo(window))
        outcomes = []

        def choose(select_all, accept=True):
            modal = self.app.activeModalWidget()
            try:
                if isinstance(modal, ReuseOfferItemsDialog):
                    expected = (source.offer_id, source.revision_id)
                    matches = [i for i,row in enumerate(modal.source_model.rows)
                               if (row[0],row[6]) == expected]
                    if len(matches) != 1:
                        outcomes.append(('source identity not unique', matches))
                        return
                    modal.source_table.setCurrentIndex(modal.source_model.index(matches[0],0))
                    outcomes.append((modal.selected_source(), len(modal.model.rows)))
                    self.assertFalse(hasattr(modal, 'copy_quantities'))
                    if not accept:
                        return
                    if not select_all:
                        modal.model.setData(modal.model.index(1, 0), Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
                    modal.apply_selection()
            finally:
                if modal is not None and modal.isVisible():
                    modal.reject()

        identity = (source.offer_id, source.revision_id)
        QTimer.singleShot(0, lambda: choose(False, False))
        window.reuse_offer_items()
        self.assertEqual(outcomes, [(identity, 2)])
        self.assertEqual(window.lines, [])
        QTimer.singleShot(0, lambda: choose(False))
        window.reuse_offer_items()
        self.assertEqual(outcomes, [(identity, 2), (identity, 2)])
        self.assertEqual(len(window.lines), 1)
        self.assertEqual(window.lines[0], QuoteLine(None, window.lines[0].lot_key, 4,
                                                   offered_item_id=self.f.f.items[0]))
        QTimer.singleShot(0, lambda: choose(True))
        window.reuse_offer_items()
        self.assertEqual(outcomes, [(identity, 2), (identity, 2), (identity, 1)])
        self.assertEqual(len(window.lines), 2)
        self.assertEqual(window.lines[1], QuoteLine(None, window.lines[1].lot_key, 3,
                                                   offered_item_id=self.f.f.items[1]))
        self.assertEqual(window.read_terms(), QuoteTerms())
        self.assertEqual(window.reference.text(), '')
        self.assertNotIn(window.lines[0].lot_key, {line.lot_key for line in source_lines})
        window.save()
        self.assertIsNotNone(window.saved)
        self.assertNotEqual(window.saved.offer_id, source.offer_id)
        self.assertEqual(supplier_offers.get_offer(self.f.con, self.f.by, source.offer_id), old)
        saved = supplier_offers.get_offer(self.f.con, self.f.by, window.saved.offer_id)
        self.assertEqual(saved['supplier_id'], self.f.f.suppliers[1])
        self.assertEqual(rfq_identity.balance(self.f.con, self.f.by, saved['line_details'][0]['lot_id'])['available'], 4)

    def test_reuse_does_not_overwrite_pending_line_or_saved_offer(self):
        from morv.infra import rfq
        window = self.dialog()
        self.fill(window)
        window.reuse_offer_items()
        self.assertEqual(window.price.text(), '125.00')
        self.assertEqual(window.lines, [])
        self.assertIn('السطر الجاري', window.notice.text())
        saved = rfq.save_quote(self.f.con, self.f.by, **self.f.args())
        other = self.dialog(saved.revision_id)
        self.assertTrue(other.reuse_button.isHidden())
        before = list(other.lines)
        other.reuse_offer_items()
        self.assertEqual(other.lines, before)

    def test_advisory_edit_preserves_old_free_balance_without_confirmation(self):
        from morv.infra import rfq,supplier_offers
        from morv.ui.rfq_dialogs import QuoteDialog
        saved = rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        window = own_widget(self,QuoteDialog(self.session,None,saved.revision_id,advisory=True))
        window.show()
        before = supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)['line_details'][0]['balance']
        self.assertTrue(window.independence.isHidden())
        self.assertTrue(window.reference.isVisibleTo(window))
        self.assertTrue(window.line_model.setData(window.line_model.index(0,1),'12'))
        self.assertEqual(window.availability_updates(), ())
        with patch('morv.ui.rfq_dialogs.ask',return_value=False) as confirm:
            window.save()
            confirm.assert_not_called()
        self.assertIsNotNone(window.saved)
        current = supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)
        self.assertEqual(current['lines'][0].available_qty,12)
        self.assertEqual(current['line_details'][0]['balance'],before)
        self.assertEqual(rfq.get_quote(self.f.con,self.f.by,saved.revision_id)['lines'][0].available_qty,10)

    def test_inline_unknown_quantity_uses_central_whole_number_validation(self):
        from morv.core.rfq import QuoteLine
        from morv.infra import rfq, supplier_offers
        iid = self.f.f.items[0]
        saved = rfq.save_quote(self.f.con, self.f.by, **self.f.args(
            lines=(QuoteLine(None, 'unknown-edit', 0, 250000, offered_item_id=iid, quantity_known=False),)))
        window = self.dialog(saved.revision_id)
        model = window.line_model
        qty = model.index(0, 1)
        self.assertTrue(model.setData(qty, ''))
        self.assertFalse(window.lines[0].quantity_known)
        for invalid in ('1_0', '+2', '1.5', '-2'):
            with self.subTest(invalid=invalid):
                self.assertFalse(model.setData(qty, invalid))
                self.assertFalse(window.lines[0].quantity_known)
                self.assertEqual(window.lines[0].available_qty, 0)
                self.assertTrue(model.has_invalid())
        self.assertTrue(model.setData(qty, ''))
        self.assertFalse(model.has_invalid())
        self.assertFalse(window.lines[0].quantity_known)
        self.assertTrue(model.setData(qty, '٣'))
        self.assertEqual(window.lines[0].available_qty, 3)
        self.assertTrue(window.lines[0].quantity_known)
        self.assertFalse(model.has_invalid())
        current = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        self.assertFalse(current['lines'][0].quantity_known)
        self.assertEqual(current['lines'][0].available_qty, 0)

    def test_inline_saved_offer_price_quantity_and_cancelled_confirmation(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.infra import rfq,supplier_offers
        saved=rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        window=self.dialog(saved.revision_id)
        model=window.line_model
        qty=model.index(0,1)
        price=model.index(0,2)
        self.assertTrue(model.flags(qty) & Qt.ItemFlag.ItemIsEditable)
        self.assertTrue(model.flags(price) & Qt.ItemFlag.ItemIsEditable)
        window.line_table.setCurrentIndex(qty)
        window.line_table.edit(qty)
        self.assertTrue(wait_until(lambda:window.line_editor.active_editor is not None))
        editor=window.line_editor.active_editor
        editor.setText('12')
        QTest.keyClick(editor,Qt.Key.Key_Return)
        self.assertEqual(window.lines[0].available_qty,12)
        self.assertFalse(model.setData(price,'-1'))
        window.save()
        self.assertIsNone(window.saved)
        self.assertTrue(model.setData(price,'150.00'))
        self.assertTrue(wait_until(lambda:'1,800.00' in window.summary_labels[5].text()))
        with patch('morv.ui.rfq_dialogs.ask',return_value=False):
            window.save()
        self.assertIsNone(window.saved)
        self.assertEqual(supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)['id'],saved.revision_id)
        with patch('morv.ui.rfq_dialogs.ask',return_value=True):
            window.save()
        self.assertIsNotNone(window.saved)
        current=supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)
        self.assertEqual((current['lines'][0].available_qty,current['lines'][0].unit_price),(12,15000))
        self.assertEqual(current['line_details'][0]['balance']['available'],12)
        self.assertEqual(rfq.get_quote(self.f.con,self.f.by,saved.revision_id)['lines'][0].available_qty,10)

    def test_saved_offer_edit_without_reason_keeps_previous_revision(self):
        from morv.infra import rfq, supplier_offers
        first = rfq.save_quote(self.f.con, self.f.by, **self.f.args())
        window = self.dialog(first.revision_id)
        window.edit_line(window.line_model.index(0, 0))
        window.qty.setText('8')
        window.price.setText('150')
        window.save()
        self.assertIsNone(window.saved)
        self.assertIn('تطبيق التعديل', window.notice.text())
        window.add_button.click()
        self.assertEqual(window.reason.text(), '')
        with patch('morv.ui.rfq_dialogs.ask',return_value=True):
            window.save()
        self.assertIsNotNone(window.saved)
        old = rfq.get_quote(self.f.con, self.f.by, first.revision_id)
        new = supplier_offers.get_offer(self.f.con, self.f.by, first.offer_id)
        self.assertEqual((old['lines'][0].available_qty, old['lines'][0].unit_price), (10, 12500))
        self.assertEqual((new['lines'][0].available_qty, new['lines'][0].unit_price, new['reason']), (8, 15000, ''))

    def test_approved_offer_reason_prompt_cancel_then_save(self):
        from PySide6.QtCore import QTimer
        from morv.infra import rfq, rfq_comparison, supplier_offers
        from morv.ui.rfq_dialogs import QuoteRevisionReasonDialog
        first = rfq.save_quote(self.f.con, self.f.by, **self.f.args())
        second = rfq.save_quote(self.f.con, self.f.by, **self.f.args(supplier_id=self.f.f.suppliers[1]))
        selection = ((first.offer_id, first.revision_id), (second.offer_id, second.revision_id))
        needs = ((self.f.f.items[0], 4, None),)
        data = rfq_comparison.load(self.f.con, self.f.by, selection, needs)
        line = next(o.line_ids[0] for o in data.offers if o.quote_id == first.revision_id)
        rfq_comparison.approve(self.f.con, self.f.by, selection=selection, needs=needs,
            expected_token=data.token, request_key=self.f.f.key(), method='manual',
            picks=((line, 4),), reason='manual selection')
        window = self.dialog(first.revision_id)
        window.edit_line(window.line_model.index(0, 0))
        window.price.setText('150')
        window.add_button.click()
        outcomes = []

        def respond(accept):
            modal = self.app.activeModalWidget()
            try:
                if isinstance(modal, QuoteRevisionReasonDialog):
                    outcomes.append((modal.reason.isVisibleTo(modal), modal.reason.text()))
                    if accept:
                        modal.reason.setText('supplier confirmed new price')
                        modal.apply_reason()
                        return
            finally:
                if modal is not None and modal.isVisible():
                    modal.reject()

        QTimer.singleShot(0, lambda: respond(False))
        window.save()
        self.assertIsNone(window.saved)
        self.assertEqual(window.lines[0].unit_price, 15000)
        self.assertEqual(window.reason.text(), '')
        self.assertEqual(supplier_offers.get_offer(self.f.con, self.f.by, first.offer_id)['id'], first.revision_id)
        QTimer.singleShot(0, lambda: respond(True))
        window.save()
        self.assertEqual(outcomes, [(True, ''), (True, '')])
        self.assertIsNotNone(window.saved)
        new = supplier_offers.get_offer(self.f.con, self.f.by, first.offer_id)
        self.assertEqual(new['reason'], 'supplier confirmed new price')
        self.assertEqual(new['lines'][0].unit_price, 15000)

    def test_page_keeps_five_selected_across_paging_filters_and_embedded_price_history(self):
        from PySide6.QtCore import Qt
        from morv.infra import rfq,supplier_offers
        from morv.ui.rfq_page import RfqPage
        for i in range(10):rfq.save_quote(self.f.con,self.f.by,**self.f.args(reference=f'offer-{i}'))
        for target in ('morv.ui.rfq_page.PAGE','morv.ui.listpage.PAGE'):
            paging=patch(target,3);paging.start();self.addCleanup(paging.stop)
        page=own_widget(self,RfqPage(self.session))
        page.resize(1200, 600)
        page.show()

        def widths_settled():
            return (not page._column_fit_timer.isActive()
                    and page._column_fit_key == (page.view.horizontalHeader().resizeContentsPrecision(),
                                                 tuple(page.model.rows)))

        self.assertTrue(wait_until(lambda:page.model.rowCount()==3))
        self.assertTrue(wait_until(widths_settled))
        rows=supplier_offers.list_offers(self.f.con,self.f.by)
        self.assertEqual(page.model.rows,rows[:3])
        for i in (0,1,2):page.model.setData(page.model.index(i,0),Qt.CheckState.Checked,Qt.ItemDataRole.CheckStateRole)
        page.load_more()
        self.assertEqual(page.model.rows,rows[:6])
        self.assertTrue(wait_until(widths_settled))
        for i in (3,4):page.model.setData(page.model.index(i,0),Qt.CheckState.Checked,Qt.ItemDataRole.CheckStateRole)
        expected=dict(page.selected_quotes)
        self.assertEqual(len(expected),5)
        page.search.setText('offer-0');page.reload()
        self.assertTrue(wait_until(lambda:page.model.rowCount()==1))
        self.assertEqual(page.selected_quotes,expected)
        self.assertFalse(hasattr(page, 'mode'))
        self.assertEqual(page.price_button.text(), 'العروض السابقة')
        page.price_button.click()
        self.assertIs(page.price_stack.currentWidget(), page.price_panel)
        self.assertEqual(page.count_label.text(), 'العروض السابقة')
        self.assertEqual(page.price_button.text(), 'العروض المحفوظة')
        self.assertTrue(page.price_button.isChecked())
        self.assertFalse(page.price_panel.isWindow())
        self.assertTrue(page.compare_button.isHidden())
        self.assertTrue(page.add_btn.isHidden())
        self.assertEqual(page.selected_quotes, expected)
        self.assertTrue(wait_until(lambda: bool(page.price_panel.model.rows)))
        page.price_button.click()
        self.assertIs(page.price_stack.currentWidget(), page.offers_panel)
        self.assertFalse(page.price_button.isChecked())
        self.assertFalse(page.compare_button.isHidden())
        self.assertEqual(page.model.rowCount(), 1)
        page.search.clear()
        page.reload()
        self.assertTrue(wait_until(lambda:page.model.rowCount()==3))
        self.assertEqual(page.selected_quotes,expected)
        self.assertEqual(page.model.index(0,0).data(Qt.ItemDataRole.CheckStateRole),Qt.CheckState.Checked)
        self.assertTrue(wait_until(widths_settled))
        page.clear_checked();self.assertEqual(page.selected_quotes,{})

    def test_one_selected_offer_calculates_without_purchase_action(self):
        from PySide6.QtCore import Qt
        from morv.infra import rfq
        from morv.ui.rfq_page import RfqPage
        saved = rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        page = own_widget(self,RfqPage(self.session))
        self.assertTrue(wait_until(lambda:page.model.rowCount()==1))
        self.assertFalse(page.compare_button.isEnabled())
        page.model.setData(page.model.index(0,0),Qt.CheckState.Checked,Qt.ItemDataRole.CheckStateRole)
        self.assertTrue(page.compare_button.isEnabled())
        self.assertIn('حساب',page.compare_button.text())
        self.assertEqual(page.selected_quotes,{saved.offer_id:saved.revision_id})
        with patch('morv.ui.rfq_decision.DecisionDialog') as dialog,patch.object(page,'after_approval') as after:
            dialog.return_value.selection=tuple(page.selected_quotes.items())
            page.compare_selected()
            self.assertTrue(dialog.call_args.kwargs['advisory'])
            after.assert_not_called()

    def test_legacy_receipt_is_optional(self):
        from morv.ui.rfq_page import RfqPage
        page = own_widget(self,RfqPage(self.session,requests=True))
        with patch('morv.ui.rfq_page.Confirm.exec',return_value=0),patch.object(page,'receive_award') as receive:
            page.after_approval(1)
            receive.assert_not_called()
        with patch('morv.ui.rfq_page.Confirm.exec',return_value=1),patch.object(page,'receive_award') as receive:
            page.after_approval(1)
            receive.assert_called_once_with(1)

    def test_stale_selected_revision_is_removed_with_explanation(self):
        from PySide6.QtCore import Qt
        from morv.infra import rfq
        from morv.ui.rfq_page import RfqPage
        saved=rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        page=own_widget(self,RfqPage(self.session))
        self.assertTrue(wait_until(lambda:page.model.rowCount()==1))
        page.model.setData(page.model.index(0,0),Qt.CheckState.Checked,Qt.ItemDataRole.CheckStateRole)
        rfq.save_quote(self.f.con,self.f.by,**self.f.args(offer_id=saved.offer_id,expected_quote=saved.revision_id,
            reason='source updated',lines=(replace(self.f.args()['lines'][0],unit_price=20000),)))
        with patch('morv.ui.rfq_page.notify') as notify:
            page.reload();self.assertTrue(wait_until(lambda:not page.selected_quotes))
            notify.assert_called_once()

    def test_hidden_stale_revision_is_rejected_before_opening_comparison(self):
        from PySide6.QtCore import Qt
        from morv.core.rfq import RfqError
        from morv.infra import rfq, rfq_comparison
        from morv.ui.rfq_page import RfqPage
        a=rfq.save_quote(self.f.con,self.f.by,**self.f.args(reference='visible one'))
        b=rfq.save_quote(self.f.con,self.f.by,**self.f.args(supplier_id=self.f.f.suppliers[1],reference='visible two'))
        hidden=rfq.save_quote(self.f.con,self.f.by,**self.f.args(reference='hidden offer'))
        page=own_widget(self,RfqPage(self.session))
        self.assertTrue(wait_until(lambda:page.model.rowCount()==3))
        for row in range(3):
            page.model.setData(page.model.index(row,0),Qt.CheckState.Checked,Qt.ItemDataRole.CheckStateRole)
        page.search.setText('visible')
        page.reload()
        self.assertTrue(wait_until(lambda:page.model.rowCount()==2))
        self.assertEqual(page.hidden_selected(),{hidden.offer_id})
        rfq.save_quote(self.f.con,self.f.by,**self.f.args(offer_id=hidden.offer_id,
            expected_quote=hidden.revision_id,reference='hidden offer',reason='new price',
            lines=(replace(self.f.args()['lines'][0],unit_price=16000),)))
        self.assertIn(hidden.offer_id,page.selected_quotes)
        with self.assertRaisesRegex(RfqError,'تغير إصدار عرض محدد'):
            rfq_comparison.load(self.f.con,self.f.by,tuple(page.selected_quotes.items()))
        with patch('morv.ui.rfq_decision.DecisionDialog') as dialog,patch('morv.ui.rfq_page.info') as notice:
            dialog.return_value.exec.return_value=0
            dialog.return_value.selection=tuple(page.selected_quotes.items())
            page.compare_selected()
            dialog.assert_not_called()
            notice.assert_called_once()
            self.assertEqual(page.selected_quotes,{a.offer_id:a.revision_id,b.offer_id:b.revision_id})
            self.assertTrue(wait_until(lambda:page.model.rowCount()==2))
            dialog.return_value.selection=tuple(page.selected_quotes.items())
            page.compare_selected()
            self.assertEqual(dict(dialog.call_args.args[1]),page.selected_quotes)

    def test_cancel_offer_is_a_visible_action_and_keeps_history(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtWidgets import QLineEdit,QPushButton
        from morv.infra import rfq,supplier_offers
        from morv.ui.rfq_page import RfqPage
        saved=rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        page=own_widget(self,RfqPage(self.session))
        page.show()
        self.assertTrue(wait_until(lambda:page.model.rowCount()==1))
        page.model.setData(page.model.index(0,0),Qt.CheckState.Checked,Qt.ItemDataRole.CheckStateRole)
        page.show_preview_id(saved.offer_id)
        from tools.record_action_checks import action_host, invoke_record_action, record_actions
        actions = record_actions(page)
        self.assertIn("الإصدارات السابقة", actions)
        for entry in actions.values():
            self.assertFalse(entry.icon().isNull(), entry.text())
        action = actions['إلغاء العرض']
        self.assertTrue(action_host(page, action).isVisibleTo(page))
        self.assertTrue(action.isEnabled())
        errors=[]
        def accept():
            dlg=self.app.activeModalWidget()
            try:
                dlg.findChild(QLineEdit).setText('انتهى العرض لدى المورد')
                next(b for b in dlg.footer.findChildren(QPushButton) if b.text()=='إلغاء العرض').click()
            except BaseException as error:
                errors.append(error)
            finally:
                if dlg is not None and dlg.isVisible():
                    dlg.reject()
        QTimer.singleShot(0,accept)
        invoke_record_action(action)
        if errors:
            raise errors[0]
        self.assertTrue(wait_until(lambda:page.model.rowCount()==0))
        self.assertEqual(page.selected_quotes,{})
        self.assertEqual(supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)['state'],'withdrawn')
        self.assertEqual(rfq.get_quote(self.f.con,self.f.by,saved.revision_id)['state'],'offered')
        self.assertEqual(len(supplier_offers.history(self.f.con,self.f.by,saved.offer_id)),2)
        page.set_filter('withdrawn')
        self.assertTrue(wait_until(lambda:page.model.rowCount()==1))
        self.assertEqual(page.model.index(0,page.model.columnCount()-1).data(),'ملغى')

    def test_reuse_search_copies_quantity_without_supplier_selection(self):
        from morv.infra import rfq
        from morv.ui.rfq_reuse_dialog import ReuseOfferItemsDialog
        saved=rfq.save_quote(self.f.con,self.f.by,**self.f.args(reference='special source'))
        rfq.save_quote(self.f.con,self.f.by,**self.f.args(reference='another source'))
        dialog=own_widget(self,ReuseOfferItemsDialog(self.session,set()))
        dialog.show()
        dialog.search.setText('special source')
        self.assertTrue(wait_until(lambda:dialog.source_model.rowCount()==1))
        dialog.source_table.setCurrentIndex(dialog.source_model.index(0,0))
        self.assertEqual(dialog.selected_source(),(saved.offer_id,saved.revision_id))
        self.assertTrue(dialog.apply_button.isEnabled())
        self.assertFalse(hasattr(dialog, 'copy_quantities'))
        self.assertFalse(hasattr(dialog, 'quantity_hint'))
        dialog.apply_selection()
        self.assertEqual(dialog.result_items[0][2],10)

    def test_hidden_selection_clear_keeps_visible_selection_and_hides_redundant_action(self):
        from PySide6.QtCore import Qt
        from morv.infra import rfq
        from morv.ui.rfq_page import RfqPage
        first = rfq.save_quote(self.f.con,self.f.by,**self.f.args(reference='visible offer'))
        second = rfq.save_quote(self.f.con,self.f.by,**self.f.args(reference='hidden offer'))
        page = own_widget(self,RfqPage(self.session))
        self.assertTrue(wait_until(lambda:page.model.rowCount()==2))
        self.assertTrue(page.clear_hidden_button.isHidden())
        for i in range(2):
            page.model.setData(page.model.index(i,0),Qt.CheckState.Checked,Qt.ItemDataRole.CheckStateRole)
        page.search.setText('visible offer')
        page.reload()
        self.assertTrue(wait_until(lambda:page.model.rowCount()==1))
        self.assertEqual(page.hidden_selected(),{second.offer_id})
        self.assertFalse(page.clear_hidden_button.isHidden())
        with patch('morv.ui.rfq_page.Confirm.exec',return_value=0),patch('morv.ui.rfq_decision.DecisionDialog') as dialog:
            page.compare_selected()
            dialog.assert_not_called()
            self.assertEqual(len(page.selected_quotes),2)
        page.clear_hidden_button.click()
        self.assertEqual(page.selected_quotes,{first.offer_id:first.revision_id})
        self.assertTrue(page.clear_hidden_button.isHidden())

    def test_availability_optional_note_requires_confirmation(self):
        from morv.infra import rfq,rfq_identity,supplier_offers
        from morv.ui.supplier_availability import AvailabilityDialog
        saved=rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        source=supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)
        lot=source['line_details'][0]['lot_id']
        window=own_widget(self,AvailabilityDialog(self.session,saved.offer_id,lot_id=lot))
        before=rfq_identity.balance(self.f.con,self.f.by,lot)
        window.quantity.setText('5')
        window.save()
        self.assertEqual(rfq_identity.balance(self.f.con,self.f.by,lot),before)
        window.confirmed.setChecked(True)
        window.save()
        self.assertEqual(rfq_identity.balance(self.f.con,self.f.by,lot)['available'],5)
        self.assertEqual(supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)['lines'],source['lines'])

    def test_availability_requires_explicit_confirmation_and_rejects_a_stale_snapshot(self):
        from morv.infra import rfq,rfq_identity,supplier_offers
        from morv.ui.supplier_availability import AvailabilityDialog
        saved=rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        window=own_widget(self,AvailabilityDialog(self.session,saved.offer_id))
        detail=supplier_offers.get_offer(self.f.con,self.f.by,saved.offer_id)['line_details'][0]
        before=rfq_identity.balance(self.f.con,self.f.by,detail['lot_id'])
        rfq_identity.confirm(self.f.con,self.f.by,lot_id=detail['lot_id'],mode='add',quantity=1,
            expected_token=before['token'],request_key=self.f.f.key(),reason='supplier added one')
        window.quantity.setText('5');window.reason.setText('outdated free balance');window.save()
        self.assertEqual(rfq_identity.balance(self.f.con,self.f.by,detail['lot_id'])['available'],11)
        window.show_balance();window.save()
        self.assertEqual(rfq_identity.balance(self.f.con,self.f.by,detail['lot_id'])['available'],5)

    def test_barcode_tab_enter_and_inline_delete_use_central_controls_once(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest,QSignalSpy
        self.f.con.execute('UPDATE items SET barcode=? WHERE id=?',('12345678',self.f.f.items[0]))
        window=self.dialog();window.item_search.setFocus()
        self.assertTrue(wait_until(lambda:window.item_search.hasFocus()))
        window.item_search.setText('12345678')
        QTest.keyClick(window.item_search,Qt.Key.Key_Return)
        self.assertTrue(window.qty.hasFocus())
        self.assertEqual(window.selected_item,self.f.f.items[0])
        QTest.keyClick(window.qty,Qt.Key.Key_Tab)
        self.assertTrue(window.price.hasFocus())
        window.price.setText('15.25')
        spy=QSignalSpy(window.details_button.clicked)
        QTest.keyClick(window.price,Qt.Key.Key_Return)
        self.assertEqual(len(window.lines),1)
        self.assertEqual(spy.count(),0)
        self.assertEqual(window.line_model.columnCount(),5)
        index=window.line_model.index(0,4)
        self.assertFalse(index.data(Qt.ItemDataRole.DecorationRole).isNull())
        self.assertTrue(wait_until(lambda:window.line_table.visualRect(index).height()>0))
        QTest.mouseClick(window.line_table.viewport(),Qt.MouseButton.LeftButton,pos=window.line_table.visualRect(index).center())
        self.assertEqual(window.lines,[])

    def test_inline_search_action_and_footer_remain_visible_on_small_screens(self):
        from PySide6.QtCore import QPoint,QRect
        from tools.ui_audit import _settle
        window=self.dialog()
        for width,height in ((1053,554),(1120,700)):
            window.resize(width,height);_settle(self.app)
            for button in (window.item_search,window.add_button):
                bounds=QRect(button.mapTo(window,QPoint()),button.size())
                self.assertTrue(button.isVisibleTo(window))
                self.assertTrue(window.rect().contains(bounds))
                self.assertFalse(button.visibleRegion().isEmpty())
            window.item_search.setFocus();_settle(self.app)
            bounds=QRect(window.item_search.mapTo(window,QPoint()),window.item_search.size())
            self.assertTrue(window.rect().contains(bounds))
            window.item_search.clearFocus()

    def test_delete_currently_edited_line_does_not_leave_a_ghost_draft(self):
        from morv.infra import supplier_offers
        window=self.dialog();window.pick_supplier((self.f.f.suppliers[0],'Supplier 0'))
        self.fill(window,0);window.add_line()
        self.fill(window,1);window.add_line()
        window.line_table.setCurrentIndex(window.line_model.index(0,0))
        window.edit_line(window.line_model.index(0,0))
        window.price.setText('99')
        window.remove_line()
        window.save()
        self.assertIsNotNone(window.saved)
        saved=supplier_offers.get_offer(self.f.con,self.f.by,window.saved.offer_id)
        self.assertEqual([ln.offered_item_id for ln in saved['lines']],[self.f.f.items[1]])

    def test_list_check_indicator_reuses_central_visible_theme_states(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QStyle,QStyleOptionViewItem
        from morv.ui import theme
        from morv.infra import rfq
        from morv.ui.rfq_page import RfqPage
        from tests.test_theme import contrast
        self.addCleanup(theme.apply,self.app)
        rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        for dark in (False,True):
            colors=theme.apply(self.app,dark=dark)
            page=own_widget(self,RfqPage(self.session));page.resize(1000,600);page.show()
            self.assertTrue(wait_until(lambda page=page:page.model.rowCount()==1))
            self.app.processEvents()
            index=page.model.index(0,0)
            option=QStyleOptionViewItem();option.initFrom(page.view)
            page.view.itemDelegate().initStyleOption(option,index)
            option.rect=page.view.visualRect(index)
            rect=page.view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator,option,page.view)
            images=[]
            for state in (Qt.CheckState.Unchecked,Qt.CheckState.Checked):
                page.model.setData(index,state,Qt.ItemDataRole.CheckStateRole)
                self.app.processEvents()
                images.append(page.view.viewport().grab().toImage().copy(rect))
            self.assertNotEqual(images[0],images[1])
            border=images[0].pixelColor(0,images[0].height()//2).name()
            self.assertGreaterEqual(contrast(border,colors['surface']),3)

    def test_permission_revoked_after_entry_prevents_save_without_losing_draft(self):
        from morv.infra import users
        from morv.ui.rfq_page import RfqPage
        from morv.ui.session import Session
        for perm in ('purchases.rfq.view','purchases.rfq.quotes'):
            users.set_permission(self.f.con,self.f.by,self.f.f.cashier.id,perm,True)
        self.session=Session(self.f.con,self.f.f.cashier)
        window=self.dialog();window.pick_supplier((self.f.f.suppliers[0],'Supplier 0'))
        self.fill(window);window.add_line()
        users.set_permission(self.f.con,self.f.by,self.f.f.cashier.id,'purchases.rfq.quotes',False)
        window.save()
        self.assertIsNone(window.saved)
        self.assertEqual(len(window.lines),1)
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM supplier_quote_revisions').fetchone()[0],0)
        page=own_widget(self,RfqPage(self.session))
        self.assertFalse(page.add_btn.isEnabled())

    def test_checking_small_screen_rows_does_not_open_preview_or_hide_the_list(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QStyle,QStyleOptionViewItem
        from morv.infra import rfq
        from morv.ui.rfq_page import RfqPage
        for _ in range(6):rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        page=own_widget(self,RfqPage(self.session));page.resize(1053,554);page.show()
        self.assertTrue(wait_until(lambda:page.model.rowCount()==6))
        for row in range(5):
            index=page.model.index(row,0)
            option=QStyleOptionViewItem();option.initFrom(page.view)
            page.view.itemDelegate().initStyleOption(option,index)
            option.rect=page.view.visualRect(index)
            rect=page.view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator,option,page.view)
            QTest.mouseClick(page.view.viewport(),Qt.MouseButton.LeftButton,pos=rect.center())
            self.assertEqual(len(page.selected_quotes),row+1)
            self.assertTrue(page.view.isVisibleTo(page))
            self.assertTrue(page.preview.isHidden())
        index=page.model.index(5,1)
        QTest.mouseClick(page.view.viewport(),Qt.MouseButton.LeftButton,pos=page.view.visualRect(index).center())
        self.assertFalse(page.preview.isHidden())
        self.assertEqual(len(page.selected_quotes),5)

    def test_two_real_checkbox_clicks_open_actual_comparison_with_prices(self):
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QStyle, QStyleOptionViewItem
        from morv.infra import rfq
        from morv.ui.rfq_page import RfqPage
        from morv.ui.rfq_decision import DecisionDialog
        from morv.ui import theme
        self.addCleanup(theme.apply,self.app)
        rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        rfq.save_quote(self.f.con,self.f.by,**self.f.args(supplier_id=self.f.f.suppliers[1],reference='B'))
        original_exec = DecisionDialog.exec
        for dark in (False,True):
            theme.apply(self.app,dark=dark)
            page=own_widget(self,RfqPage(self.session))
            page.resize(1053,554)
            page.show()
            self.assertTrue(wait_until(lambda page=page:page.model.rowCount()==2))
            for row in range(2):
                index=page.model.index(row,0)
                option=QStyleOptionViewItem()
                option.initFrom(page.view)
                page.view.itemDelegate().initStyleOption(option,index)
                option.rect=page.view.visualRect(index)
                rect=page.view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator,option,page.view)
                QTest.mouseClick(page.view.viewport(),Qt.MouseButton.LeftButton,pos=rect.center())
                self.assertEqual(len(page.selected_quotes),row+1)
                self.assertTrue(page.preview.isHidden())
            self.assertTrue(page.compare_button.isEnabled())
            self.assertTrue(page.compare_button.isVisibleTo(page))
            observed=[]
            errors=[]

            def observe(dialog, observed=observed, errors=errors):
                def inspect():
                    try:
                        self.assertTrue(wait_until(lambda:dialog.ready_serial==dialog.serial and dialog.data is not None))
                        observed.append((dialog.selection,dialog.matrix.index(0,3).data(),
                                         dialog.matrix.index(0,4).data(),dialog.entries[0]['qty']))
                    except BaseException as error:
                        errors.append(error)
                    finally:
                        dialog.reject()
                QTimer.singleShot(0,dialog,inspect)
                return original_exec(dialog)

            with patch.object(DecisionDialog,'exec',observe):
                QTest.mouseClick(page.compare_button,Qt.MouseButton.LeftButton)
            if errors:
                raise errors[0]
            self.assertEqual(len(observed),1)
            selection, first, second, need = observed[0]
            self.assertEqual(selection,tuple(sorted(page.selected_quotes.items())))
            self.assertIn('125.00',first)
            self.assertIn('125.00',second)
            self.assertEqual(need,0)

    def test_transient_availability_exec_releases_widgets_while_page_stays_alive(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QWidget
        from shiboken6 import isValid
        from morv.infra import rfq
        from morv.ui.supplier_availability import AvailabilityDialog
        saved=rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        parent=own_widget(self,QWidget())
        dialog=own_widget(self,AvailabilityDialog(self.session,saved.offer_id,parent))
        close=QTimer(parent,singleShot=True,interval=0)
        close.timeout.connect(dialog.reject)
        close.start();dialog.exec()
        self.assertTrue(isValid(parent))
        self.assertTrue(wait_until(lambda:not isValid(dialog)))

    def test_transient_quote_state_modal_releases_after_reject(self):
        from PySide6.QtCore import QTimer
        from shiboken6 import isValid
        from morv.infra import rfq
        from morv.ui.modal import Modal
        from morv.ui.rfq_page import RfqPage
        saved=rfq.save_quote(self.f.con,self.f.by,**self.f.args())
        page=own_widget(self,RfqPage(self.session))
        created=[]
        def make(*args,**kwargs):
            dialog=own_widget(self,Modal(*args,**kwargs));created.append(dialog)
            timer=QTimer(dialog,singleShot=True,interval=0)
            timer.timeout.connect(dialog.reject);timer.start()
            return dialog
        with patch('morv.ui.rfq_page.Modal',side_effect=make):
            page.withdraw_offer(saved.offer_id,saved.revision_id)
        self.assertTrue(wait_until(lambda:all(not isValid(dialog) for dialog in created)))
        self.assertTrue(isValid(page))
        self.assertEqual(rfq.get_quote(self.f.con,self.f.by,saved.revision_id)['state'],'offered')


    def test_supplier_editor_exec_releases_each_dialog_with_real_readers(self):
        from threading import get_ident
        from PySide6.QtCore import QTimer, Qt
        from shiboken6 import isValid
        from morv.infra import rfq, supplier_offers
        from morv.ui import workers
        from morv.ui.rfq_page import RfqPage
        from morv.ui.supplier_quote_dialog import SupplierQuoteDialog

        saved = rfq.save_quote(self.f.con, self.f.by, **self.f.args())
        self.enterContext(patch.object(workers, 'SYNC', False))
        page = own_widget(self, RfqPage(self.session))
        page.show()
        self.assertTrue(wait_until(lambda: not workers._LIVE and page.model.rowCount() == 1, 10000))
        before = self.f.con.total_changes
        original_exec = SupplierQuoteDialog.exec
        destroyed, opened, errors = [], [], []
        gui_thread = get_ident()

        def observe(dialog):
            opened.append(dialog)
            dialog.destroyed.connect(lambda: destroyed.append(get_ident()),
                                      Qt.ConnectionType.DirectConnection)
            QTimer.singleShot(0, dialog, dialog.reject)
            return original_exec(dialog)

        with patch.object(SupplierQuoteDialog, 'exec', observe):
            for row_id in (None, saved.offer_id) * 5:
                page.open_dialog(row_id)
                page.reload()
                self.assertTrue(wait_until(lambda: not workers._LIVE and not isValid(opened[-1]), 10000))
                self.assertEqual(page.findChildren(SupplierQuoteDialog), [])
                self.assertTrue(isValid(page))

        self.assertEqual(len(opened), 10)
        self.assertEqual(destroyed, [gui_thread] * 10)
        self.assertEqual(self.f.con.total_changes, before)

        def save_and_observe(dialog):
            opened.append(dialog)
            dialog.destroyed.connect(lambda: destroyed.append(get_ident()),
                                      Qt.ConnectionType.DirectConnection)

            def save():
                try:
                    dialog._rows[0]['price'].setText('150.00')
                    dialog.save()
                    self.assertIsNotNone(dialog.saved)
                except BaseException as error:
                    errors.append(error)
                finally:
                    if dialog.saved is None:
                        dialog.reject()

            QTimer.singleShot(0, dialog, save)
            return original_exec(dialog)

        with patch.object(SupplierQuoteDialog, 'exec', save_and_observe):
            page.open_dialog(saved.offer_id)
        if errors:
            raise errors[0]
        self.assertTrue(wait_until(lambda: not workers._LIVE and not isValid(opened[-1]), 10000))
        self.assertEqual(destroyed, [gui_thread] * 11)
        self.assertEqual(page.findChildren(SupplierQuoteDialog), [])
        self.assertTrue(isValid(page))
        current = supplier_offers.get_offer(self.f.con, self.f.by, saved.offer_id)
        self.assertEqual(current['lines'][0].unit_price, 15000)
        self.assertEqual(current['revision_no'], 2)
