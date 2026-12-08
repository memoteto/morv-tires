"""RFQ reference rendering, stable history targets, batch loading and cost confidentiality."""
import unittest
from unittest.mock import patch

from tests import test_rfq as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until


@require_qt()
class ReferenceUiTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session
        self.f = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.app = get_app()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session = Session(self.f.con,self.f.admin)
        self.request = self.f.request()

    def buy(self, prices=(12345,)):
        from morv.infra import purchasing
        key = self.f.key()
        return purchasing.post_invoice(self.f.con,self.f.admin,request_key=key,
                    supplier_id=self.f.suppliers[0],supplier_invoice_no=key,invoice_date=self.f.issued,
                    lines=[purchasing.PurchaseLine(self.f.items[0],2,price,'2324') for price in prices])

    def viewer(self, cost=False):
        from morv.infra import users
        from morv.ui.session import Session
        users.set_permission(self.f.con,self.f.admin,self.f.cashier.id,'purchases.rfq.view',True)
        users.set_permission(self.f.con,self.f.admin,self.f.cashier.id,'items.cost_view',cost)
        self.session = Session(self.f.con,self.f.cashier)

    def window(self, editable=False):
        from morv.ui.rfq_workspace import RfqWorkspace
        window = own_widget(self,RfqWorkspace(self.session,self.request.request_id,editable=editable))
        if editable:
            self.addCleanup(window.editing.clear)
        window.show()
        self.assertTrue(wait_until(lambda: not window._running))
        return window

    def test_raw_price_and_sellable_stock_are_separate_from_unknown(self):
        from morv.core.text import ltr
        self.buy()
        window = self.window()
        self.assertEqual(window.matrix.index(0,2).data(),ltr('123.45')+'\n'+ltr('2'))
        self.assertEqual(window.matrix.index(1,2).data(),'—\n'+ltr('0'))

    def test_multiple_lot_prices_are_not_averaged_or_arbitrarily_selected(self):
        from PySide6.QtCore import Qt
        saved = self.buy((12345,14000))
        window = self.window()
        index = window.matrix.index(0,2)
        self.assertIn('عدة أسعار',index.data())
        tip = index.data(Qt.ItemDataRole.ToolTipRole)
        for text in ('123.45','140.00',saved.number,'2324','قبل توزيع الخصومات والشحن'):
            self.assertIn(text,tip)

    def test_cost_permission_does_not_hide_stock_or_leak_purchase_details(self):
        from PySide6.QtCore import Qt
        from morv.core.text import ltr
        saved = self.buy()
        self.viewer()
        window = self.window()
        index = window.matrix.index(0,2)
        self.assertEqual(index.data(),'—\n'+ltr('2'))
        for role in (Qt.ItemDataRole.DisplayRole,Qt.ItemDataRole.ToolTipRole,
                     Qt.ItemDataRole.AccessibleTextRole,Qt.ItemDataRole.AccessibleDescriptionRole):
            value = str(index.data(role))
            self.assertNotIn('123.45',value)
            self.assertNotIn(saved.number,value)
        self.assertFalse(window.references.values[self.f.items[0]].purchases)

    def test_revocation_after_worker_read_is_rechecked_before_display(self):
        from morv.infra import users
        from morv.ui.rfq_workspace import RfqWorkspace
        self.buy()
        self.viewer(cost=True)
        pending = []
        with patch('morv.ui.rfq_workspace.run_async',side_effect=lambda work,done,*args:pending.append((work,done))):
            window = own_widget(self,RfqWorkspace(self.session,self.request.request_id))
        result = pending[0][0](self.f.con)
        users.set_permission(self.f.con,self.f.admin,self.f.cashier.id,'items.cost_view',False)
        pending[0][1](result,'')
        self.assertFalse(window.references.values[self.f.items[0]].purchases)
        self.assertNotIn('123.45',window.matrix.index(0,2).data())
        self.assertEqual(window.references.values[self.f.items[0]].stock,2)

    def test_model_reads_and_cached_reference_updates_issue_no_cell_queries(self):
        from PySide6.QtCore import Qt
        self.buy()
        window = self.window()
        traced = []
        self.f.con.set_trace_callback(traced.append)
        try:
            for _ in range(100):
                window.matrix.index(0,2).data()
                window.matrix.index(0,2).data(Qt.ItemDataRole.ToolTipRole)
                window.references.ensure(self.f.items[:2])
        finally:
            self.f.con.set_trace_callback(None)
        self.assertEqual(traced,[])

    def test_new_draft_item_gets_its_reference_without_saving_or_losing_values(self):
        from morv.core.text import ltr
        self.buy()
        window = self.window(editable=True)
        editor = window.editing
        editor.selected_item = (self.f.items[2],'Tire 2')
        editor.quantity.setText('7')
        before = '\n'.join(self.f.con.iterdump())
        editor.add_item()
        self.assertTrue(wait_until(lambda: self.f.items[2] in window.references.values))
        self.assertEqual(window.matrix.index(2,2).data(),'—\n'+ltr('0'))
        self.assertEqual(editor.state.request['lines'][2]['qty'],7)
        self.assertTrue(editor.state.request_dirty)
        self.assertEqual(before,'\n'.join(self.f.con.iterdump()))

    def test_history_is_pinned_to_item_id_not_a_fuzzy_name(self):
        self.buy()
        window = self.window()
        index = window.proxy.index(0,2)
        with patch('morv.ui.rfq_references.PriceHistoryDialog') as history:
            window.references.open_history(index)
            history.assert_called_once_with(self.session,window,item_id=self.f.items[0],
                                             item_name='Tire 0',source='invoice')
            history.return_value.exec.assert_called_once()
        from morv.ui.rfq_price_dialog import PriceHistoryDialog
        with patch('morv.ui.rfq_price_dialog.rfq_prices.history',return_value=[]) as read:
            dialog = own_widget(self,PriceHistoryDialog(self.session,item_id=self.f.items[0],
                                                        item_name='old snapshot name',source='invoice'))
            self.assertTrue(dialog.item.isReadOnly())
            self.assertEqual(read.call_args.kwargs['item_id'],self.f.items[0])
            self.assertIsNone(read.call_args.kwargs['item_text'])

    def test_zero_stock_warning_and_smaller_font_follow_both_central_themes(self):
        from PySide6.QtGui import QColor
        from morv.ui import theme,tokens
        window = self.window()
        delegate = window.references.delegate
        for dark,colors in ((False,tokens.LIGHT),(True,tokens.DARK)):
            theme.apply(self.app,dark=dark)
            self.assertEqual(delegate.stock_color(window.matrix.index(0,2)),QColor(colors['warn']))
            self.assertLess(delegate.stock_font(window.font()).pixelSize(),window.font().pixelSize())

    def test_reference_failure_is_not_a_zero_balance_and_does_not_retry_per_keystroke(self):
        window = self.window()
        window.references.clear()
        def fail(work,done,*args):
            done(None,'simulated read failure')
        with patch('morv.ui.rfq_references.run_async',side_effect=fail) as worker:
            window.references.ensure(self.f.items[:2])
            window.references._start()
            for _ in range(10):
                window.references.ensure(self.f.items[:2])
            self.app.processEvents()
            self.assertEqual(worker.call_count,1)
        self.assertEqual(window.matrix.index(0,2).data(),'—\n—')
        self.assertIn('simulated read failure',window.references.errors[self.f.items[0]])

    def test_new_item_reference_reader_uses_a_private_connection_off_the_ui_thread(self):
        import threading
        from morv.ui import workers
        from morv.infra import rfq_prices
        window = self.window(editable=True)
        previous = workers.SYNC
        self.addCleanup(setattr,workers,'SYNC',previous)
        workers.SYNC = False
        observed = []
        original = rfq_prices.references
        def read(con,user,ids):
            observed.append((threading.get_ident(),con is self.f.con))
            return original(con,user,ids)
        with patch('morv.ui.rfq_references.rfq_prices.references',side_effect=read):
            window.references.ensure([self.f.items[2]])
            self.assertTrue(wait_until(lambda: self.f.items[2] in window.references.values))
        self.assertEqual(len(observed),1)
        self.assertNotEqual(observed[0][0],threading.get_ident())
        self.assertFalse(observed[0][1])

    def test_reference_batches_coalesce_and_discard_data_after_a_snapshot_reset(self):
        from morv.infra import rfq_prices
        window = self.window()
        refs = window.references
        original = dict(refs.values)
        refs.clear()
        pending = []
        with patch('morv.ui.rfq_references.run_async',side_effect=lambda work,done,*args:pending.append((work,done))):
            refs.ensure(self.f.items[:1])
            refs._start()
            refs.ensure(self.f.items[:2])
            refs._start()
            self.assertEqual(len(pending),1)
            pending[0][1](pending[0][0](self.f.con),'')
            self.app.processEvents()
            self.assertEqual(len(pending),2)
            refs.set_data(original)
            pending[1][1]({self.f.items[1]:rfq_prices.ItemReference(999,(),True)},'')
            self.assertEqual(refs.values,original)

    def test_history_callback_and_tooltip_recheck_revoked_cost_permission(self):
        from morv.infra import rfq_prices,users
        from morv.ui.rfq_price_dialog import PriceHistoryDialog
        from PySide6.QtCore import QEvent
        self.buy()
        self.viewer(cost=True)
        window = self.window()
        with patch('morv.ui.rfq_price_dialog.run_async'):
            dialog = own_widget(self,PriceHistoryDialog(self.session,item_id=self.f.items[0],source='invoice'))
        rows = rfq_prices.history(self.f.con,self.f.cashier,source='invoice')
        self.assertTrue(rows)
        dialog._loaded(dialog._serial,rows,'')
        self.assertTrue(dialog.model.rows)
        users.set_permission(self.f.con,self.f.admin,self.f.cashier.id,'items.cost_view',False)
        dialog.eventFilter(dialog.view.viewport(),QEvent(QEvent.Type.ToolTip))
        self.assertEqual(dialog.model.rows,[])
        dialog._loaded(dialog._serial,rows,'')
        self.assertEqual(dialog.model.rows,[])
        window.references.eventFilter(window.table.fixed.viewport(),QEvent(QEvent.Type.ToolTip))
        self.assertFalse(window.references.values[self.f.items[0]].purchases)
        self.assertEqual(window.references.values[self.f.items[0]].stock,2)

    def test_paint_keeps_price_and_stock_on_separate_unclipped_lines(self):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QImage,QPainter
        from PySide6.QtWidgets import QStyleOptionViewItem
        from morv.core.text import ltr
        self.buy()
        window = self.window()
        image = QImage(180,81,QImage.Format.Format_ARGB32)
        painter = QPainter(image)
        option = QStyleOptionViewItem()
        option.rect = QRect(0,0,180,81)
        option.widget = window.table.fixed
        try:
            with patch.object(painter,'drawText',wraps=painter.drawText) as draw:
                window.references.delegate.paint(painter,option,window.proxy.index(0,2))
                self.assertEqual([call.args[2] for call in draw.call_args_list],
                                 [ltr('123.45'),ltr('2')])
        finally:
            painter.end()

    def test_history_read_permission_revocation_hides_rows_even_with_cost_permission(self):
        from morv.infra import rfq_prices,users
        from morv.ui.rfq_price_dialog import PriceHistoryDialog
        from PySide6.QtCore import QEvent
        self.buy()
        self.viewer(cost=True)
        rows = rfq_prices.history(self.f.con,self.f.cashier,source='invoice')
        with patch('morv.ui.rfq_price_dialog.run_async'):
            dialog = own_widget(self,PriceHistoryDialog(self.session,item_id=self.f.items[0],source='invoice'))
        dialog._loaded(dialog._serial,rows,'')
        self.assertTrue(dialog.model.rows)
        users.set_permission(self.f.con,self.f.admin,self.f.cashier.id,'purchases.rfq.view',False)
        self.assertTrue(rfq_prices.can_see_purchases(self.f.con,self.f.cashier))
        dialog.eventFilter(dialog.view.viewport(),QEvent(QEvent.Type.ToolTip))
        self.assertEqual(dialog.model.rows,[])
        dialog._loaded(dialog._serial,rows,'')
        self.assertEqual(dialog.model.rows,[])
