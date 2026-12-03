"""Workspace plan comparison, guarded approval, stale results and existing partial purchase receipts."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from tests import test_rfq_awards as fixtures
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt, wait_until


@require_qt()
class WorkspaceCompareTest(unittest.TestCase):
    def setUp(self):
        from morv.ui import theme
        from morv.ui.session import Session
        self.f = fixtures.AwardTest('test_best_complete_prices_on_server_and_has_no_accounting_side_effects')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.app = get_app()
        theme.apply(self.app)
        assert_no_widget_leaks(self)
        self.session = Session(self.f.con, self.f.admin)

    def window(self, editable=True):
        from morv.ui.rfq_workspace import RfqWorkspace
        w = own_widget(self, RfqWorkspace(self.session, self.f.saved.request_id, editable=editable))
        w.show()
        self.assertTrue(wait_until(lambda: not w._running))
        return w

    def test_best_totals_highlight_and_full_purchase_cycle(self):
        from PySide6.QtCore import Qt
        from morv.core.money import fmt
        from morv.infra import rfq_awards
        from morv.ui.rfq_receive_dialog import ReceiveDialog, ReceiveModel
        w = self.window()
        c = w.comparison
        c.run_best()
        self.assertTrue(c.plan.complete)
        self.assertEqual(c.plan.economic, 195000)
        self.assertTrue(w.approve_button.isEnabled())
        for sid, expected in zip(self.f.sup[:2], (200000, 195000), strict=True):
            col = next(i+3 for i, row in enumerate(w.matrix.responses) if row[0] == sid)
            self.assertIn(fmt(expected), w.totals.index(0, col).data())
        self.assertIn((self.f.lines[0], self.f.sup[1]), c.winners)
        col = next(i+3 for i, row in enumerate(w.matrix.responses) if row[0] == self.f.sup[1])
        self.assertIsNotNone(w.matrix.index(0, col).data(Qt.ItemDataRole.BackgroundRole))
        text = w.details.toPlainText()
        self.assertIn('Supplier 1', text)
        self.assertIn('Tire 0', text)
        self.assertIn('10', text)
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM journal_entries').fetchone()[0], 0)
        c.approve()
        self.assertIsNotNone(w.saved, w.notice.text())
        self.assertFalse(w.approve_button.isEnabled())
        award = rfq_awards.get_awards(self.f.con, self.f.admin, self.f.saved.request_id)[-1]
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM stock_lots').fetchone()[0], 0)
        for delivery in (1, 2):
            d = own_widget(self, ReceiveDialog(self.session, award['id']))
            d.invoice_no.setText(f'UX04-{delivery}')
            if delivery == 1:
                for row, qty in enumerate((4, 2)):
                    self.assertTrue(d.model.setData(d.model.index(row, ReceiveModel.QTY), qty))
            d.save()
            self.assertIsNotNone(d.saved, d.notice.text())
        self.assertEqual(self.f.con.execute('SELECT sum(qty) FROM purchase_lines').fetchone()[0], 15)
        self.assertEqual(self.f.con.execute('SELECT sum(debit)-sum(credit) FROM journal_lines').fetchone()[0], 0)
        self.assertFalse(rfq_awards.get_awards(self.f.con, self.f.admin, self.f.saved.request_id)[-1]['effective'])

    def test_suggestion_displays_supplier_item_quantity_and_proof(self):
        w = self.window()
        w.comparison.run_suggestion()
        self.assertEqual(w.comparison.plan.economic, 190000)
        text = w.details.toPlainText()
        for part in ('Supplier 0', 'Supplier 1', 'Tire 0', 'Tire 1', '10', '5', 'أمثل'):
            self.assertIn(part, text)
        self.assertFalse(w.comparison.reason_field.isVisible())

    def test_manual_shortfall_requires_explicit_reason_and_uses_existing_rules(self):
        from morv.infra import rfq_awards
        w = self.window(editable=False)
        c = w.comparison
        c.toggle_manual()
        self.assertTrue(c.manual.isVisible())
        self.assertFalse(w.table.isVisible())
        self.assertTrue(c.model.setData(c.model.index(0, c.model.QTY), 3))
        self.assertFalse(w.approve_button.isEnabled())
        self.assertIn('ناقص', w.details.toPlainText())
        c.reason.setText('accepted partial quantities')
        self.assertTrue(w.approve_button.isEnabled())
        c.approve()
        self.assertEqual(rfq_awards.get_awards(self.f.con, self.f.admin, self.f.saved.request_id)[-1]['lines'][0]['qty'], 3)

    def test_dirty_edits_invalidate_results_and_delayed_search(self):
        w = self.window()
        c = w.comparison
        c.run_best()
        with patch('morv.ui.rfq_compare_dialog.run_async') as pending:
            c.run_suggestion()
            fn, callback, *_ = pending.call_args.args
        col = next(i+3 for i, row in enumerate(w.matrix.responses) if row[0] == self.f.sup[0])
        self.assertTrue(w.editing.set_cell(w.matrix.index(0, col), (0, '99')))
        callback(fn(None), None)
        self.assertIsNone(c.plan)
        self.assertFalse(w.approve_button.isEnabled())
        self.assertFalse(c.best_button.isEnabled())
        self.assertTrue(w.editing.state.dirty)

    def test_stale_other_supplier_quote_blocks_approval_without_writes(self):
        w = self.window()
        c = w.comparison
        c.run_best()
        self.f.quote(self.f.sup[0], 8000, 19000, previous=self.f.a)
        before = self.f.con.execute('SELECT count(*) FROM rfq_awards').fetchone()[0]
        c.approve()
        self.assertFalse(c.valid)
        self.assertIn('أعد المقارنة', w.notice.text())
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM rfq_awards').fetchone()[0], before)

    def test_permission_revoked_before_approval(self):
        from morv.infra import users
        users.set_permission(self.f.con, self.f.admin, self.f.cashier.id, 'purchases.rfq.view', True)
        users.set_permission(self.f.con, self.f.admin, self.f.cashier.id, 'purchases.rfq.approve', True)
        self.session.user = self.f.cashier
        w = self.window(editable=False)
        w.comparison.run_best()
        users.set_permission(self.f.con, self.f.admin, self.f.cashier.id, 'purchases.rfq.approve', False)
        w.comparison.approve()
        self.assertFalse(w.approve_button.isEnabled())
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM rfq_awards').fetchone()[0], 0)

    def test_expired_short_and_nonconforming_cells_never_win(self):
        from morv.infra import rfq
        from morv.core.rfq import QuoteLine, QuoteTerms
        rfq.save_quote(self.f.con, self.f.admin, request_key=self.f.key(),
            rfq_revision_id=self.f.saved.revision_id, supplier_id=self.f.sup[2], reference='partial',
            issued=self.f.today, expires=self.f.later, terms=QuoteTerms(price_mode='none'),
            lines=(QuoteLine(self.f.lines[0], 'short', 1, 1, dot='2324', conformity='match'),
                   QuoteLine(self.f.lines[1], 'wrong', 5, 1, conformity='different')))
        w = self.window()
        w.comparison.run_best()
        self.assertFalse(any(sid == self.f.sup[2] for _, sid in w.comparison.winners))
        self.assertTrue(w.comparison.plan.complete)

    def test_unproven_complete_search_is_not_labeled_best(self):
        from morv.core.rfq_compare import compare_offers
        from morv.infra.rfq_pricing import price_basket
        w = self.window()
        c = w.comparison
        ranked = compare_offers(c.data['needs'], c.data['offers'], price_basket, c.today)
        ranked[0] = replace(ranked[0], proven=False)
        c._busy(True)
        c._best_done(ranked, None)
        self.assertEqual(c.method, 'manual')
        self.assertFalse(w.approve_button.isEnabled())
        self.assertIn('لم يثبت', c.note.toolTip())

    def test_saved_changes_restore_comparison_after_reloading_authoritative_versions(self):
        w = self.window()
        c = w.comparison
        col = next(i+3 for i, row in enumerate(w.matrix.responses) if row[0] == self.f.sup[0])
        self.assertTrue(w.editing.set_cell(w.matrix.index(0, col), (0, '99')))
        w.editing.show_quote(self.f.sup[0])
        w.editing.forms[self.f.sup[0]].reason.setText('updated supplier price')
        w.editing.save()
        self.assertTrue(wait_until(lambda: not w._running))
        self.assertFalse(w.editing.state.dirty)
        self.assertTrue(c.best_button.isEnabled())
        c.run_best()
        self.assertIsNotNone(c.plan)
        self.assertTrue(w.approve_button.isEnabled())

    def test_reapproval_after_cancellation_uses_a_new_idempotency_key(self):
        from morv.infra import rfq_awards
        w = self.window()
        c = w.comparison
        c.run_best()
        c.approve()
        first = w.saved
        rfq_awards.cancel_award(self.f.con, self.f.admin, award_id=first.award_id,
                               request_key=self.f.key(), reason='changed purchase plan')
        w.reload(force=True)
        self.assertTrue(wait_until(lambda: not w._running))
        self.assertIsNone(c._key)
        c.run_best()
        c.approve()
        self.assertNotEqual(w.saved.award_id, first.award_id)
        self.assertEqual(len(rfq_awards.get_awards(self.f.con, self.f.admin, self.f.saved.request_id)), 2)

    def test_supplier_and_entry_panels_release_comparison_space_without_losing_plan(self):
        w = self.window()
        c = w.comparison
        c.run_best()
        plan = c.plan
        w.suppliers_button.click()
        self.app.processEvents()
        self.assertFalse(c.panel.isVisible())
        self.assertGreaterEqual(w.table.view.viewport().height(), w.table.view.rowHeight(0))
        selection = w.parties.selection
        for row in range(w.parties.model.rowCount()):
            self.assertTrue(selection.viewport().rect().contains(selection.visualRect(w.parties.model.index(row, 0))))
        w.suppliers_button.click()
        self.assertTrue(c.panel.isVisible())
        self.assertEqual(c.plan, plan)
        w.editing.show_quote(self.f.sup[0])
        self.assertFalse(c.panel.isVisible())
        w.editing.show_quote(self.f.sup[0])
        self.assertTrue(c.panel.isVisible())
        self.assertEqual(c.plan, plan)

    def test_quote_changed_between_precheck_and_atomic_approval_is_rejected(self):
        from morv.infra import rfq_awards
        w = self.window()
        c = w.comparison
        c.run_best()
        original = rfq_awards.approve

        def change_then_approve(*args, **kwargs):
            self.f.quote(self.f.sup[0], 11000, 22000, previous=self.f.a)
            return original(*args, **kwargs)

        with patch('morv.infra.rfq_awards.approve', side_effect=change_then_approve):
            c.approve()
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM rfq_awards').fetchone()[0], 0)
        self.assertFalse(w.approve_button.isEnabled())
        self.assertIn('أعد المقارنة', w.notice.text())

    def test_cached_matrix_reads_do_not_query_database(self):
        w = self.window()
        w.comparison.run_best()
        sql = []
        self.f.con.set_trace_callback(sql.append)
        try:
            for _ in range(20):
                for row in range(w.matrix.rowCount()):
                    w.matrix.index(row, 3).data()
                    w.totals.index(0, 3).data()
        finally:
            self.f.con.set_trace_callback(None)
        self.assertEqual(sql, [])
