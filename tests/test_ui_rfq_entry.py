"""Editable RFQ workspace supplier selection and retained invalid cell input."""
import unittest

from tests import test_rfq as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until


@require_qt()
class EntryTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session
        self.fixture = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.app = get_app()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session = Session(self.fixture.con, self.fixture.admin)
        self.request = self.fixture.request()

    def window(self):
        from morv.ui.rfq_workspace import RfqWorkspace
        window = own_widget(self, RfqWorkspace(self.session, self.request.request_id, editable=True))
        self.addCleanup(window.editing.clear)
        window.show()
        self.assertTrue(wait_until(lambda: not window._running))
        return window

    def test_supplier_button_uses_real_supplier_not_clicked_boolean(self):
        window = self.window()
        window.editing.quote_button.click()
        self.assertIn(window.editing.current_sid, self.fixture.suppliers[:3])
        self.assertNotIn(0, window.editing.forms)
        self.assertFalse(window.editing.state.dirty)

    def test_invalid_quantity_stays_visible_and_save_is_blocked(self):
        from PySide6.QtCore import Qt
        window = self.window()
        index = window.matrix.index(0, 1)
        self.assertTrue(window.matrix.setData(index, (1, 'bad'), Qt.ItemDataRole.EditRole))
        self.assertEqual(index.data(), 'bad')
        self.assertTrue(window.editing.state.request_dirty)
        before = self.fixture.counts()
        window.editing.save()
        self.assertEqual(before, self.fixture.counts())
        self.assertEqual(index.data(), 'bad')

    def test_clean_detail_panel_does_not_overwrite_later_direct_price(self):
        window = self.window()
        editor = window.editing
        index = window.matrix.index(0, 3)
        editor.show_line(index)
        editor.commit_line()
        editor.set_cell(index, (0, '99.25'))
        editor.commit_line()
        sid = editor.sid(index)
        rid = editor.state.request['lines'][0]['id']
        self.assertEqual(editor.state.lines(sid, rid)[0].unit_price, 9925)

    def test_direct_price_save_reopen_and_revision_preserve_lots(self):
        from morv.infra import rfq
        window = self.window()
        editor = window.editing
        index = window.matrix.index(0, 3)
        sid = editor.sid(index)
        self.assertTrue(editor.set_cell(index, (0, '99.25')))
        editor.show_quote(sid)
        editor.forms[sid].mode.setCurrentIndex(editor.forms[sid].mode.findData('none'))
        editor.save()
        self.assertFalse(editor.state.dirty)
        quote_id = editor.state.quotes[sid]['id']
        self.assertEqual(rfq.get_quote(self.fixture.con, self.fixture.admin, quote_id)['lines'][0].unit_price, 9925)
        window.reload(force=True)
        self.assertTrue(wait_until(lambda: not window._running))
        editor.show_line(window.matrix.index(0, 3))
        editor.new_lot()
        editor.line_price.setText('110')
        editor.line_dot.setText('2425')
        editor.line_qty.setText('2')
        editor.line_notes.setText('second DOT lot')
        self.assertTrue(editor.commit_line())
        editor.show_quote(sid)
        editor.forms[sid].reason.setText('added second DOT lot')
        editor.save()
        self.assertFalse(editor.state.dirty)
        current = editor.state.quotes[sid]
        self.assertEqual(len(current['lines']), 2)
        self.assertEqual(current['lines'][1].dot, '2425')
        self.assertEqual(current['lines'][1].notes, 'second DOT lot')
        self.assertEqual(len(rfq.get_quote(self.fixture.con, self.fixture.admin, quote_id)['lines']), 1)

    def test_repeated_enter_commits_prices_and_moves_to_next_item(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit
        window = self.window()
        view = window.table.view
        first = window.proxy.index(0, 3)
        view.setCurrentIndex(first)
        view.edit(first)
        self.app.processEvents()
        widget = next(w for w in view.findChildren(QLineEdit) if w.isVisible())
        widget.setText('120.50')
        QTest.keyClick(widget, Qt.Key.Key_Return)
        self.assertTrue(wait_until(lambda: view.currentIndex().row() == 1 and
                                  any(w.isVisible() for w in view.findChildren(QLineEdit))))
        widget = next(w for w in view.findChildren(QLineEdit) if w.isVisible())
        widget.setText('75')
        QTest.keyClick(widget, Qt.Key.Key_Return)
        editor = window.editing
        sid = editor.sid(window.matrix.index(0, 3))
        lines = editor.state.quotes[sid]['lines']
        self.assertEqual([line.unit_price for line in lines], [12050, 7500])
        self.assertEqual(len(lines), 2)
        self.assertEqual(view.rowHeight(0), view.verticalHeader().defaultSectionSize())

    def test_tab_visits_quantity_and_dot_without_mouse(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit
        window = self.window()
        view = window.table.view
        index = window.proxy.index(0, 3)
        view.setCurrentIndex(index)
        view.edit(index)
        def active():
            return next((w for w in view.findChildren(QLineEdit) if w.isVisible()), None)
        self.assertTrue(wait_until(lambda: active() is not None))
        active().setText('125')
        QTest.keyClick(active(), Qt.Key.Key_Tab)
        self.assertTrue(wait_until(lambda: active() is not None and active().rfq_part == 1))
        active().setText('4')
        QTest.keyClick(active(), Qt.Key.Key_Tab)
        self.assertTrue(wait_until(lambda: active() is not None and active().rfq_part == 2))
        active().setText('2425')
        QTest.keyClick(active(), Qt.Key.Key_Return)
        window.editing.finish()
        line = window.editing.lines(window.matrix.index(0,3))[0]
        self.assertEqual((line.unit_price, line.available_qty, line.dot), (12500, 4, '2425'))

    def test_new_request_adds_item_and_supplier_then_saves_without_extra_dialog(self):
        from morv.ui.rfq_workspace import RfqWorkspace
        from morv.infra import rfq
        window = own_widget(self, RfqWorkspace(self.session, editable=True))
        self.addCleanup(window.editing.clear)
        window.show()
        editor = window.editing
        self.assertEqual(window.matrix.rowCount(), 0)
        editor.toggle_add()
        editor.select_item(self.fixture.items[0], 'Tire 0')
        editor.quantity.setText('6')
        editor.year.setText('2024')
        editor.item_notes.setText('requested condition')
        editor.add_button.click()
        self.assertFalse(editor.panel.isVisible())
        window.parties.add_party((self.fixture.suppliers[0], 'Supplier 0', ''))
        self.assertTrue(editor.state.request_dirty)
        editor.save_button.click()
        self.assertTrue(wait_until(lambda: not window._running))
        self.assertIsNotNone(window.saved)
        current = rfq.get_request(self.fixture.con, self.fixture.admin, window.request_id)
        self.assertEqual(current['supplier_ids'], [self.fixture.suppliers[0]])
        self.assertEqual((current['lines'][0]['qty'],current['lines'][0]['minimum_year'],current['lines'][0]['notes']),
                         (6,2024,'requested condition'))
        self.assertFalse(editor.state.dirty)
        self.assertTrue(editor.can_edit(window.matrix.index(0,3)))

    def test_folded_item_search_does_not_inherit_hidden_commercial_form_height(self):
        from PySide6.QtCore import QPoint, QRect
        window = self.window()
        window.editing.show_quote(self.fixture.suppliers[0])
        window.editing.toggle_add()
        self.app.processEvents()
        editor = window.editing
        self.assertLessEqual(editor.add_fields.height(), 180)
        position = editor.add_button.mapTo(editor.panel.viewport(), QPoint())
        self.assertTrue(editor.panel.viewport().rect().contains(QRect(position, editor.add_button.size())))

    def test_request_write_failure_keeps_draft_for_retry(self):
        from unittest.mock import patch
        window = self.window()
        editor = window.editing
        editor.state.request['notes'] = 'unsaved request note'
        before = self.fixture.counts()
        with patch.object(editor.state, 'save_request', side_effect=RuntimeError('simulated write failure')):
            editor.save()
        self.assertTrue(editor.state.dirty)
        self.assertEqual(editor.state.request['notes'], 'unsaved request note')
        self.assertEqual(before, self.fixture.counts())
        self.assertFalse(editor.busy)

    def test_unmodeled_commercial_conditions_do_not_present_complete_totals(self):
        from dataclasses import replace
        window = self.window()
        editor = window.editing
        index = window.matrix.index(0,3)
        editor.set_cell(index,(0,'125'))
        sid = editor.sid(index)
        q = editor.state.quote(sid)
        q['terms'] = replace(q['terms'], price_mode='none', unmodeled_conditions='conditional rebate needs review')
        editor.changed()
        self.assertTrue(wait_until(lambda: not editor.preview_running and not editor.preview_timer.isActive()))
        self.assertIsNone(editor.preview_values.get(sid))
        self.assertIn('غير مكتمل', window.totals.index(0,3).data())

    def test_controller_does_not_cover_the_central_close_button(self):
        window = self.window()
        close = window.close_btn
        center = close.mapTo(window, close.rect().center())
        self.assertIs(window.childAt(center), close)

    def test_quote_only_supplier_filter_survives_edits_without_changing_invitations(self):
        from morv.infra import users
        from morv.ui.session import Session
        from PySide6.QtCore import Qt
        for permission in ('purchases.rfq.view','purchases.rfq.quotes'):
            users.set_permission(self.fixture.con, self.fixture.admin, self.fixture.cashier.id, permission, True)
        self.session = Session(self.fixture.con, self.fixture.cashier)
        window = self.window()
        before = list(window.editing.state.request['supplier_ids'])
        window.parties.model.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.assertEqual(window.matrix.columnCount(), 5)
        window.editing.set_cell(window.matrix.index(0,3),(0,'80'))
        self.assertEqual(window.matrix.columnCount(), 5)
        self.assertEqual(len(window.matrix.responses),2)
        self.assertEqual(window.editing.state.request['supplier_ids'],before)
        self.assertFalse(window.editing.state.request_dirty)

    def test_queued_keyboard_and_search_focus_cancel_when_window_is_disposed(self):
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit
        window = self.window()
        view = window.table.view
        index = window.proxy.index(0,3)
        view.setCurrentIndex(index)
        view.edit(index)
        self.app.processEvents()
        cell = next(w for w in view.findChildren(QLineEdit) if w.isVisible())
        cell.setText('120')
        caught = []
        with patch('sys.excepthook', side_effect=lambda *args: caught.append(args)):
            QTest.keyClick(cell, Qt.Key.Key_Return)
            window.editing.select_item(self.fixture.items[0], 'Tire 0')
            self.doCleanups()
            self.app.processEvents()
        self.assertEqual(caught, [], 'queued editor/focus callbacks survived their owning window')

    def test_queued_next_cell_does_not_reopen_after_model_reset(self):
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit
        window = self.window()
        view = window.table.view
        index = window.proxy.index(0,3)
        view.setCurrentIndex(index)
        view.edit(index)
        self.app.processEvents()
        cell = next(w for w in view.findChildren(QLineEdit) if w.isVisible())
        with patch.object(view, 'edit') as edit:
            QTest.keyClick(cell, Qt.Key.Key_Return)
            window.editing.sync()
            edit.reset_mock()
            self.app.processEvents()
            edit.assert_not_called()
