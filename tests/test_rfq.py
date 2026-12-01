"""RFQ revision integrity, permission isolation, atomic replay and non-posting guarantees."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from morv.core.rfq import QuoteLine, QuoteTerms, RequestLine, RfqError
from morv.infra import items, purchasing, rfq, suppliers, users
from morv.infra.db.connection import open_db
from morv.infra.db.migrator import applied, load_migrations, migrate


class RfqTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'rfq.db'
        self.con = open_db(self.path, create=True)
        self.addCleanup(self.con.close)
        migrate(self.con)
        self.admin = users.create_user(self.con, None, 'admin', 'Admin', 'Admin12345', 'manager')
        self.cashier = users.create_user(self.con, self.admin, 'cashier', 'Cashier', 'Cash12345', 'cashier')
        for perm in ('purchases.rfq.view', 'purchases.rfq.approve'):   # this cashier models a user without RFQ rights
            users.set_permission(self.con, self.admin, self.cashier.id, perm, False)
        self.suppliers = tuple(self.con.execute('INSERT INTO suppliers(name,name_norm,mobile) VALUES(?,?,?)',
                                              (f'Supplier {i}', f'supplier {i}', f'0100000000{i}')).lastrowid for i in range(4))
        self.items = tuple(self.con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) VALUES('tire',?,?,?,100,100,100)",
                                          (f'TR-{i}', f'Tire {i}', f'tire {i}')).lastrowid for i in range(3))
        self.issued = date.today().isoformat()
        self.expires = (date.today() + timedelta(days=10)).isoformat()
        self.seq = 0

    def key(self):
        self.seq += 1
        return f'rfq-test-{self.seq:08d}'

    def request_args(self, **kw):
        args = dict(request_key=self.key(), issued=self.issued, expires=self.expires,
                    lines=(RequestLine('tire', self.items[0], 10, 2024), RequestLine('battery', self.items[1], 5)),
                    supplier_ids=self.suppliers[:3])
        args.update(kw)
        return args

    def request(self, **kw):
        return rfq.save_request(self.con, self.admin, **self.request_args(**kw))

    def quote_args(self, saved, supplier=None, **kw):
        line = rfq.get_request(self.con, self.admin, saved.request_id)['lines'][0]
        args = dict(request_key=self.key(), rfq_revision_id=saved.revision_id,
                    supplier_id=supplier or self.suppliers[0], reference='Offer 1', issued=self.issued,
                    expires=self.expires, terms=QuoteTerms(price_mode='none'),
                    lines=(QuoteLine(line['id'], 'lot1', 4, 10000, dot='2324', conformity='match'),))
        args.update(kw)
        return args

    def quote(self, saved, **kw):
        return rfq.save_quote(self.con, self.admin, **self.quote_args(saved, **kw))

    def counts(self):
        return tuple(self.con.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in
                     ('rfq_requests', 'rfq_revisions', 'rfq_lines', 'rfq_invites',
                      'supplier_quote_revisions', 'supplier_quote_lines', 'audit_log'))

    def test_workbench_lists_current_versions_filters_pages_and_protects_reads(self):
        first = self.request(notes="requested tire")
        second = self.request()
        quote = self.quote(first)
        revised = self.quote(first, expected_quote=quote.revision_id, reason="updated price")
        self.assertEqual([r[0] for r in rfq.list_requests(self.con, self.admin)],
                         [second.request_id, first.request_id])
        self.assertEqual(rfq.list_requests(self.con, self.admin, limit=1, offset=1)[0][0], first.request_id)
        self.assertEqual(len(rfq.list_requests(self.con, self.admin, query="requested tire")), 1)
        self.assertEqual([r[0] for r in rfq.list_quotes(self.con, self.admin, first.revision_id)],
                         [revised.revision_id])
        history = rfq.quote_history(self.con,self.admin,first.request_id)
        self.assertEqual([r[0] for r in history],[revised.revision_id,quote.revision_id])
        self.assertEqual(history[0][9][0][1].unit_price,10000)
        rfq.cancel_request(self.con, self.admin, request_id=first.request_id,
                           expected_revision=first.revision_id, request_key=self.key(), reason="cancelled")
        self.assertEqual(len(rfq.list_requests(self.con, self.admin)), 1)
        self.assertEqual(len(rfq.list_requests(self.con, self.admin, state="all")), 2)
        self.assertEqual(len(rfq.request_history(self.con, self.admin, first.request_id)), 2)
        for operation in (lambda: rfq.list_requests(self.con, self.cashier),
                          lambda: rfq.list_quotes(self.con, self.cashier, first.revision_id),
                          lambda: rfq.request_history(self.con, self.cashier, first.request_id),
                          lambda: rfq.quote_history(self.con,self.cashier,first.request_id)):
            with self.assertRaises(RfqError):
                operation()

    def test_request_revisions_snapshots_stale_editor_and_replay(self):
        args = self.request_args()
        first = rfq.save_request(self.con, self.admin, **args)
        counts = self.counts()
        self.assertTrue(rfq.save_request(self.con, self.admin, **args).replayed)
        self.assertEqual(self.counts(), counts)
        with self.assertRaises(RfqError):
            rfq.save_request(self.con, self.admin, **dict(args, notes='changed'))
        self.con.execute("UPDATE items SET name='Changed master' WHERE id=?", (self.items[0],))
        self.assertEqual(rfq.get_request(self.con, self.admin, first.request_id)['lines'][0]['item_snapshot']['name'],
                         'Tire 0')
        revised = self.request(request_id=first.request_id, expected_revision=first.revision_id, reason='new quantity')
        self.assertEqual(revised.revision_no, 2)
        self.assertEqual(rfq.get_request(self.con, self.admin, first.request_id)['lines'][0]['item_snapshot']['name'],
                         'Changed master')
        self.assertEqual(rfq.get_request(self.con, self.admin, first.request_id,
                                        revision_id=first.revision_id)['revision_no'], 1)
        with self.assertRaises(RfqError):
            self.request(request_id=first.request_id, expected_revision=first.revision_id, reason='stale editor')
        with self.assertRaises(RfqError):
            self.quote(first)

    def test_partial_unknown_price_multiple_lots_and_three_suppliers(self):
        saved = self.request()
        for sid in self.suppliers[:3]:
            args = self.quote_args(saved, sid)
            original = args['lines'][0]
            args['lines'] = (original, replace(original, lot_key='lot2', unit_price=None, available_qty=2, dot=None))
            quote = rfq.save_quote(self.con, self.admin, **args)
            read = rfq.get_quote(self.con, self.admin, quote.revision_id)
            self.assertEqual(len(read['lines']), 2)
            self.assertIsNone(read['lines'][1].unit_price)
            self.assertEqual(sum(ln.available_qty for ln in read['lines']), 6)
        with self.assertRaises(RfqError):
            self.quote(saved, supplier=self.suppliers[3])

    def test_quote_edit_withdraw_and_reissue_keep_all_versions(self):
        saved = self.request()
        args = self.quote_args(saved)
        first = rfq.save_quote(self.con, self.admin, **args)
        self.assertTrue(rfq.save_quote(self.con, self.admin, **args).replayed)
        with self.assertRaises(RfqError):
            rfq.save_quote(self.con, self.admin, **dict(args, reference='different'))
        with self.assertRaises(RfqError):
            self.quote(saved)
        second = self.quote(saved, expected_quote=first.revision_id, reason='supplier revised price')
        withdraw = dict(quote_id=second.revision_id, request_key=self.key(), reason='supplier withdrew')
        third = rfq.withdraw_quote(self.con, self.admin, **withdraw)
        self.assertTrue(rfq.withdraw_quote(self.con, self.admin, **withdraw).replayed)
        self.assertEqual(rfq.get_quote(self.con, self.admin, first.revision_id)['state'], 'offered')
        self.assertEqual(rfq.get_quote(self.con, self.admin, third.revision_id)['state'], 'withdrawn')
        with self.assertRaises(RfqError):
            rfq.withdraw_quote(self.con, self.admin, quote_id=first.revision_id,
                               request_key=self.key(), reason='stale withdraw')
        fourth = self.quote(saved, expected_quote=third.revision_id, reason='replacement offer')
        self.assertEqual(fourth.revision_no, 4)

    def test_cancel_copies_saved_snapshot_after_deactivation_and_replays(self):
        args = self.request_args()
        saved = rfq.save_request(self.con, self.admin, **args)
        self.con.execute('UPDATE suppliers SET active=0 WHERE id=?', (self.suppliers[0],))
        self.con.execute('UPDATE items SET active=0 WHERE id=?', (self.items[0],))
        self.assertTrue(rfq.save_request(self.con, self.admin, **args).replayed)
        cancel = dict(request_id=saved.request_id, expected_revision=saved.revision_id,
                      request_key=self.key(), reason='cancel requested')
        rfq.cancel_request(self.con, self.admin, **cancel)
        self.assertTrue(rfq.cancel_request(self.con, self.admin, **cancel).replayed)
        read = rfq.get_request(self.con, self.admin, saved.request_id)
        self.assertEqual(read['state'], 'cancelled')
        self.assertEqual(read['lines'][0]['item_snapshot']['name'], 'Tire 0')
        with self.assertRaises(RfqError):
            self.quote(saved)

    def test_cross_request_lines_and_alternative_match_refused_atomically(self):
        first, other = self.request(), self.request()
        alien = self.quote_args(other)['lines'][0]
        before = self.counts()
        with self.assertRaises(RfqError):
            self.quote(first, lines=(alien,))
        original = self.quote_args(first)['lines'][0]
        with self.assertRaises(RfqError):
            self.quote(first, lines=(replace(original, offered_item_id=self.items[2]),))
        self.assertEqual(self.counts(), before)
        self.quote(first, lines=(replace(original, offered_item_id=self.items[2], conformity='different'),))
        self.assertTrue(items.has_documents(self.con, self.items[2]))

    def test_sealed_headers_lines_and_invites_cannot_be_changed_or_appended(self):
        saved = self.request()
        quote = self.quote(saved)
        statements = [
            ('UPDATE rfq_requests SET number=? WHERE id=?', ('tamper', saved.request_id)),
            ('UPDATE rfq_revisions SET notes=? WHERE id=?', ('tamper', saved.revision_id)),
            ('DELETE FROM rfq_revisions WHERE id=?', (saved.revision_id,)),
            ('UPDATE rfq_lines SET qty=1 WHERE revision_id=?', (saved.revision_id,)),
            ('DELETE FROM rfq_lines WHERE revision_id=?', (saved.revision_id,)),
            ('DELETE FROM rfq_invites WHERE revision_id=?', (saved.revision_id,)),
            ('INSERT INTO rfq_invites VALUES(?,?)', (saved.revision_id, self.suppliers[3])),
            ('UPDATE supplier_quote_revisions SET state=? WHERE id=?', ('withdrawn', quote.revision_id)),
            ('DELETE FROM supplier_quote_lines WHERE quote_revision_id=?', (quote.revision_id,)),
            ('UPDATE supplier_quote_lines SET unit_price=1 WHERE quote_revision_id=?', (quote.revision_id,)),
            ('INSERT INTO rfq_lines(revision_id,line_no,line_key,item_id,qty,notes,item_snapshot) '
             "VALUES(?,3,'late',?,1,'','{}')", (saved.revision_id, self.items[0])),
        ]
        before = self.counts()
        for sql, params in statements:
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(sql, params)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_failed_audit_or_line_insert_rolls_back_entire_operation_and_key_is_reusable(self):
        args = self.request_args()
        before = self.counts()
        with patch('morv.infra.rfq.audit', side_effect=sqlite3.OperationalError('audit failed')):
            with self.assertRaises(sqlite3.OperationalError):
                rfq.save_request(self.con, self.admin, **args)
        self.assertEqual(self.counts(), before)
        saved = rfq.save_request(self.con, self.admin, **args)
        quote_args = self.quote_args(saved)
        before = self.counts()
        self.con.execute("CREATE TRIGGER fail_quote_line BEFORE INSERT ON supplier_quote_lines "
                         "BEGIN SELECT RAISE(ABORT,'injected failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            rfq.save_quote(self.con, self.admin, **quote_args)
        self.assertEqual(self.counts(), before)
        self.con.execute('DROP TRIGGER fail_quote_line')
        self.assertFalse(rfq.save_quote(self.con, self.admin, **quote_args).replayed)

    def test_all_revision_writes_roll_back_if_audit_fails(self):
        saved = self.request()
        quote = self.quote(saved)
        operations = [
            lambda: self.request(request_id=saved.request_id, expected_revision=saved.revision_id, reason='revision'),
            lambda: self.quote(saved, expected_quote=quote.revision_id, reason='revision'),
            lambda: rfq.withdraw_quote(self.con, self.admin, quote_id=quote.revision_id,
                                       request_key=self.key(), reason='withdraw'),
            lambda: rfq.cancel_request(self.con, self.admin, request_id=saved.request_id,
                                      expected_revision=saved.revision_id, request_key=self.key(), reason='cancel'),
        ]
        before = self.counts()
        for operation in operations:
            with patch('morv.infra.rfq.audit', side_effect=sqlite3.OperationalError('audit failed')):
                with self.assertRaises(sqlite3.OperationalError):
                    operation()
            self.assertEqual(self.counts(), before)
            self.assertEqual(rfq.get_request(self.con, self.admin, saved.request_id)['revision_id'], saved.revision_id)
        with self.assertRaises(suppliers.SupplierError):
            suppliers.delete(self.con, self.admin, self.suppliers[0])
        with self.assertRaises(items.ItemError):
            items.delete(self.con, self.admin, self.items[0])

    def test_concurrent_edit_accepts_one_revision_and_refuses_stale_editor(self):
        saved = self.request()
        common = dict(request_id=saved.request_id, expected_revision=saved.revision_id, reason='concurrent edit')
        arguments = [self.request_args(**common), self.request_args(**common)]
        barrier = threading.Barrier(2)

        def revise(args):
            con = open_db(self.path)
            try:
                barrier.wait(timeout=5)
                try:
                    return rfq.save_request(con, self.admin, **args)
                except RfqError:
                    return None
            finally:
                con.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(revise, arguments))
        self.assertEqual(sum(r is not None for r in results), 1)
        self.assertEqual(rfq.get_request(self.con, self.admin, saved.request_id)['revision_no'], 2)

    def test_permissions_are_independent_and_rechecked_after_revocation(self):
        saved = self.request()
        quote = self.quote(saved)
        actions = [lambda: rfq.save_request(self.con, self.cashier, **self.request_args()),
                   lambda: rfq.get_request(self.con, self.cashier, saved.request_id),
                   lambda: rfq.get_quote(self.con, self.cashier, quote.revision_id),
                   lambda: rfq.save_quote(self.con, self.cashier, **self.quote_args(saved)),
                   lambda: rfq.cancel_request(self.con, self.cashier, request_id=saved.request_id,
                           expected_revision=saved.revision_id, request_key=self.key(), reason='cancel'),
                   lambda: rfq.withdraw_quote(self.con, self.cashier, quote_id=quote.revision_id,
                                             request_key=self.key(), reason='withdraw')]
        for action in actions:
            with self.assertRaises(RfqError):
                action()
        users.set_permission(self.con, self.admin, self.cashier.id, 'purchases.rfq.view', True)
        self.assertEqual(rfq.get_quote(self.con, self.cashier, quote.revision_id)['reference'], 'Offer 1')
        with self.assertRaises(RfqError):
            actions[0]()
        users.set_active(self.con, self.admin, self.cashier.id, False)
        with self.assertRaises(RfqError):
            rfq.get_request(self.con, self.cashier, saved.request_id)

    def test_quotes_do_not_change_financial_inventory_or_actual_purchase_records(self):
        purchasing.post_invoice(self.con, self.admin, request_key=self.key(), supplier_id=self.suppliers[0],
                                supplier_invoice_no='Existing-PI', invoice_date=self.issued,
                                lines=[purchasing.PurchaseLine(self.items[0], 2, 10000, '2324')])
        tables = ('journal_entries', 'journal_lines', 'purchase_invoices', 'purchase_lines', 'stock_lots',
                  'cost_layers', 'stock_movements', 'stock_issues', 'cost_allocations', 'items', 'suppliers')
        before = {t: self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables}
        saved = self.request()
        quote = self.quote(saved)
        revised = self.quote(saved, expected_quote=quote.revision_id, reason='price revised')
        rfq.withdraw_quote(self.con, self.admin, quote_id=revised.revision_id,
                           request_key=self.key(), reason='withdrawn')
        rfq.cancel_request(self.con, self.admin, request_id=saved.request_id,
                           expected_revision=saved.revision_id, request_key=self.key(), reason='cancelled')
        for table in tables:
            self.assertEqual(self.con.execute(f'SELECT * FROM {table}').fetchall(), before[table], table)
        self.assertTrue(suppliers.has_documents(self.con, self.suppliers[0]))
        self.assertTrue(items.has_documents(self.con, self.items[0]))
        self.assertGreater(self.con.execute("SELECT count(*) FROM audit_log WHERE action LIKE 'rfq.%'").fetchone()[0], 0)

    def test_concurrent_same_key_creates_one_document_and_one_audit(self):
        args = self.request_args()
        barrier = threading.Barrier(2)

        def create():
            con = open_db(self.path)
            try:
                barrier.wait(timeout=5)
                return rfq.save_request(con, self.admin, **args)
            finally:
                con.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: create(), range(2)))
        self.assertEqual({r.request_id for r in results}, {1})
        self.assertEqual(sorted(r.replayed for r in results), [False, True])
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='rfq.open'").fetchone()[0], 1)

    def test_oversized_line_and_combined_quote_values_are_refused_before_writing(self):
        saved = self.request()
        original = self.quote_args(saved)['lines'][0]
        before = self.counts()
        for lines in ((replace(original, unit_price=10**12),),
                      (replace(original, available_qty=1, unit_price=10**12),
                       replace(original, lot_key='second', available_qty=1, unit_price=1))):
            with self.assertRaises(RfqError):
                self.quote(saved, lines=lines)
        self.assertEqual(self.counts(), before)

    def test_invalid_dates_duplicate_suppliers_and_non_stock_items_do_not_write(self):
        before = self.counts()
        service = self.con.execute("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) VALUES('service','SV','S','s',100,100,100)").lastrowid
        variants = [dict(issued='not a date'), dict(expires='2000-01-01'), dict(request_key='short'),
                    dict(supplier_ids=(self.suppliers[0],) * 2), dict(lines=()),
                    dict(lines=(RequestLine('service', service, 1),)),
                    dict(lines=(RequestLine('bad', self.items[0], True),))]
        for kw in variants:
            with self.subTest(kw=kw), self.assertRaises(RfqError):
                self.request(**kw)
        self.assertEqual(self.counts(), before)


class RfqUpgradeTest(unittest.TestCase):
    def test_upgrade_52_preserves_data_checksums_and_invokes_backup_before_53(self):
        with tempfile.TemporaryDirectory() as folder, closing(
                open_db(Path(folder) / 'upgrade.db', create=True)) as con:
            migrations = load_migrations()
            self.assertEqual((migrations[52].version, migrations[52].name), (53, 'rfq_foundation'))
            migrate(con, migrations[:52])
            con.execute("INSERT INTO suppliers(name,name_norm,mobile) VALUES('existing','existing','01000000009')")
            rows = con.execute('SELECT * FROM suppliers').fetchall()
            old = applied(con)
            seen = []
            self.assertEqual(migrate(con, migrations[:53], before_apply=lambda: seen.append(applied(con))), [53])
            self.assertEqual(seen, [old])
            self.assertEqual(con.execute('SELECT * FROM suppliers').fetchall(), rows)
            self.assertEqual({v: c for v, c in applied(con).items() if v <= 52}, old)
            self.assertEqual(con.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(applied(con), {m.version: m.checksum for m in migrations[:53]})
            self.assertEqual(migrate(con, migrations[:53]), [])
            # Exercise the full upgrade separately so future migrations cannot change the 52-to-53 fixture.
            self.assertEqual(migrate(con), [m.version for m in migrations[53:]])
            self.assertEqual(applied(con), {m.version: m.checksum for m in migrations})
            self.assertEqual(con.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(migrate(con), [])
