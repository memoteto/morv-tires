"""RFQ draft preservation, explicit revision saves and safe per-supplier retry."""
import unittest
from unittest.mock import patch

from morv.infra import rfq
from morv.ui.rfq_draft_state import RfqDraftState
from tests import test_rfq as fixtures


class DraftStateTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.f = self.fixture
        self.saved = self.f.request()
        self.request = rfq.get_request(self.f.con, self.f.admin, self.saved.request_id)
        self.state = RfqDraftState(self.request)
        self.sid = self.f.suppliers[0]
        self.rid = self.request['lines'][0]['id']

    def test_opening_empty_supplier_is_not_a_change(self):
        before = self.f.counts()
        self.state.quote(self.sid)
        self.assertFalse(self.state.dirty)
        self.assertEqual(self.state.save_quotes(self.f.con, self.f.admin), ([], None))
        self.assertEqual(before, self.f.counts())

    def test_invalid_price_survives_and_blocks_save_without_zero(self):
        self.assertFalse(self.state.set_cell(self.sid, self.rid, 0, 'invalid'))
        line = self.state.lines(self.sid, self.rid)[0]
        self.assertIsNone(line.unit_price)
        self.assertEqual(self.state.raw[(self.sid, line.lot_key, 0)], 'invalid')
        with self.assertRaises(ValueError):
            self.state.save_quotes(self.f.con, self.f.admin)
        self.assertTrue(self.state.set_cell(self.sid, self.rid, 0, '123.45'))
        self.assertEqual(self.state.lines(self.sid, self.rid)[0].unit_price, 12345)
        self.assertFalse(self.state.errors)
        self.assertFalse(self.state.raw)

    def test_failed_second_supplier_keeps_draft_and_retry_skips_saved(self):
        other = self.f.suppliers[1]
        for sid in (self.sid, other):
            self.state.set_cell(sid, self.rid, 0, '100')
        original = rfq.save_quote
        attempted = []

        def fail_second(con, user, **kwargs):
            attempted.append((kwargs['supplier_id'], kwargs['request_key']))
            if kwargs['supplier_id'] == other:
                raise RuntimeError('simulated write failure')
            return original(con, user, **kwargs)

        with patch.object(rfq, 'save_quote', side_effect=fail_second):
            saved, error = self.state.save_quotes(self.f.con, self.f.admin)
        self.assertEqual(saved, [self.sid])
        self.assertEqual(error, (other, 'simulated write failure'))
        self.assertFalse(self.state.quote_dirty(self.sid))
        self.assertTrue(self.state.quote_dirty(other))
        retry = []

        def track(con, user, **kwargs):
            retry.append((kwargs['supplier_id'], kwargs['request_key']))
            return original(con, user, **kwargs)

        with patch.object(rfq, 'save_quote', side_effect=track):
            self.assertEqual(self.state.save_quotes(self.f.con, self.f.admin), ([other], None))
        self.assertEqual(retry, [attempted[-1]])
        self.assertFalse(self.state.dirty)

    def test_request_revision_refuses_pending_quote_and_invalid_quantity(self):
        self.state.request_raw[self.request['lines'][0]['key']] = 'bad quantity'
        with self.assertRaises(ValueError):
            self.state.save_request(self.f.con, self.f.admin, 'quantity correction')
        self.state.request_raw.clear()
        self.state.set_cell(self.sid, self.rid, 0, '120')
        with self.assertRaises(ValueError):
            self.state.save_request(self.f.con, self.f.admin, 'quantity correction')
        self.assertEqual(rfq.get_request(self.f.con, self.f.admin, self.saved.request_id)['revision_id'],
                         self.saved.revision_id)

    def test_committed_quote_read_failure_replays_without_duplicate_revision(self):
        self.state.set_cell(self.sid, self.rid, 0, '80')
        with patch.object(rfq, 'get_quote', side_effect=RuntimeError('read interrupted')):
            saved, error = self.state.save_quotes(self.f.con, self.f.admin)
        self.assertEqual(saved, [])
        self.assertEqual(error, (self.sid, 'read interrupted'))
        counts = self.f.counts()
        self.assertEqual(self.state.save_quotes(self.f.con, self.f.admin), ([self.sid], None))
        self.assertEqual(self.f.counts(), counts)

    def test_stale_editor_and_permission_failure_preserve_new_values(self):
        saved = self.f.quote(self.saved)
        header = rfq.get_quote(self.f.con, self.f.admin, saved.revision_id)
        state = RfqDraftState(self.request, {self.sid: header})
        state.set_cell(self.sid, self.rid, 0, '95')
        state.quote(self.sid)['reason'] = 'updated by this editor'
        self.f.quote(self.saved, expected_quote=saved.revision_id, reason='other editor')
        before = self.f.counts()
        saved_ids, error = state.save_quotes(self.f.con, self.f.admin)
        self.assertEqual(saved_ids, [])
        self.assertIsNotNone(error)
        self.assertTrue(state.dirty)
        self.assertEqual(state.lines(self.sid, self.rid)[0].unit_price, 9500)
        self.assertEqual(self.f.counts(), before)
        saved_ids, error = state.save_quotes(self.f.con, self.f.cashier)
        self.assertEqual(saved_ids, [])
        self.assertIsNotNone(error)
        self.assertEqual(self.f.counts(), before)

    def test_draft_and_saved_quotes_do_not_change_financial_or_inventory_tables(self):
        def business_rows():
            tables = [row[0] for row in self.f.con.execute("SELECT name FROM sqlite_master WHERE type='table'")
                      if not row[0].startswith(('rfq_', 'supplier_quote_', 'audit_', 'sqlite_'))
                      and row[0] not in {'supplier_quotes','supplier_availability_groups','supplier_availability_changes'}]
            return {table: self.f.con.execute('SELECT * FROM "'+table+'"').fetchall() for table in tables}
        before = business_rows()
        self.state.set_cell(self.sid, self.rid, 0, '100')
        self.assertEqual(before, business_rows())
        self.assertEqual(self.state.save_quotes(self.f.con, self.f.admin), ([self.sid], None))
        self.assertEqual(before, business_rows())
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM supplier_quotes').fetchone()[0],1)
        self.assertEqual(self.f.con.execute('SELECT count(*) FROM supplier_availability_groups').fetchone()[0],1)
        self.assertEqual(self.f.con.execute('PRAGMA foreign_key_check').fetchall(),[])
