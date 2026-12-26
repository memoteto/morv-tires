"""Standalone offer revisions, paging, permission checks and non-posting guarantees."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from morv.core.rfq import QuoteLine, QuoteTerms, RfqError
from morv.infra import rfq, rfq_identity, supplier_offers, users
from tests import test_rfq as fixtures


class SupplierOffersTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con,self.by = self.f.con,self.f.admin

    def args(self, **kw):
        args=dict(request_key=self.f.key(),rfq_revision_id=None,supplier_id=self.f.suppliers[0],
            reference='IN-100',issued=self.f.issued,expires=self.f.expires,terms=QuoteTerms(price_mode='none'),
            lines=(QuoteLine(None,'stable',10,12500,offered_item_id=self.f.items[0],dot='2324'),))
        args.update(kw)
        return args

    def test_standalone_save_replay_multiple_offers_and_no_fake_request_or_posting(self):
        tables=('rfq_requests','rfq_revisions','rfq_lines','rfq_invites','journal_entries','journal_lines',
                'stock_lots','cost_layers','stock_movements','purchase_invoices','purchase_lines')
        before={t:self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables}
        args=self.args();first=rfq.save_quote(self.con,self.by,**args)
        self.assertIsNone(first.request_id)
        self.assertTrue(rfq.save_quote(self.con,self.by,**args).replayed)
        with self.assertRaises(RfqError):rfq.save_quote(self.con,self.by,**{**args,'reference':'changed'})
        second=rfq.save_quote(self.con,self.by,**self.args())
        self.assertNotEqual(first.offer_id,second.offer_id)
        self.assertEqual(before,{t:self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables})
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_edit_preserves_identity_lot_balance_old_revision_and_stale_refusal(self):
        first=rfq.save_quote(self.con,self.by,**self.args())
        original=supplier_offers.get_offer(self.con,self.by,first.offer_id)
        lot=original['line_details'][0]['lot_id']
        before=rfq_identity.balance(self.con,self.by,lot)
        args=self.args(offer_id=first.offer_id,expected_quote=first.revision_id,reason='price change',
                       lines=(replace(original['lines'][0],unit_price=15000,available_qty=25),))
        revised=rfq.save_quote(self.con,self.by,**args)
        new=supplier_offers.get_offer(self.con,self.by,first.offer_id)
        self.assertEqual(new['line_details'][0]['lot_id'],lot)
        self.assertEqual(before,rfq_identity.balance(self.con,self.by,lot))
        self.assertEqual((new['revision_no'],new['lines'][0].unit_price),(2,15000))
        self.assertEqual(rfq.get_quote(self.con,self.by,first.revision_id)['lines'][0].unit_price,12500)
        self.assertTrue(rfq.save_quote(self.con,self.by,**args).replayed)
        with self.assertRaises(RfqError):rfq.save_quote(self.con,self.by,**{**args,'request_key':self.f.key()})
        self.assertEqual(supplier_offers.history(self.con,self.by,first.offer_id)[0][0],revised.revision_id)

    def test_dot_alias_duplicate_warning_and_distinct_lot(self):
        ln = QuoteLine(None, 'stable-dot', 4, 1400000, offered_item_id=self.f.items[0], dot='٢٤٢٥')
        saved = rfq.save_quote(self.con, self.by, **self.args(lines=(ln,)))
        for variant in ('2425', '24 25'):
            with self.subTest(variant=variant):
                matches = supplier_offers.duplicate_candidates(self.con, self.by, self.f.suppliers[0],
                    QuoteTerms(price_mode='none'), (replace(ln, dot=variant, lot_key='different'),))
                self.assertEqual([r[0] for r in matches], [saved.offer_id])
        self.assertEqual(supplier_offers.duplicate_candidates(self.con, self.by, self.f.suppliers[0],
            QuoteTerms(price_mode='none'), (replace(ln, dot='2525'),)), ())
        self.assertEqual(rfq.get_quote(self.con, self.by, saved.revision_id)['lines'][0].dot, '٢٤٢٥')

    def test_legacy_dot_alias_edits_reuse_existing_lot_and_keep_history(self):
        ln = QuoteLine(None, 'stable-dot', 4, 1400000, offered_item_id=self.f.items[0], dot='٢٤٢٥')
        with patch.object(QuoteLine, 'dot_key', lambda line: line.dot or '', create=True):
            first = rfq.save_quote(self.con, self.by, **self.args(lines=(ln,)))
        old = supplier_offers.get_offer(self.con, self.by, first.offer_id)
        lot = old['line_details'][0]['lot_id']
        before = rfq_identity.balance(self.con, self.by, lot)
        old_source = self.con.execute('SELECT source_key FROM supplier_quote_lots WHERE id=?', (lot,)).fetchone()
        revised = rfq.save_quote(self.con, self.by, **self.args(offer_id=first.offer_id, expected_quote=first.revision_id,
            lines=(replace(ln, dot='24 25'),)))
        new = supplier_offers.get_offer(self.con, self.by, first.offer_id)
        self.assertEqual(new['line_details'][0]['lot_id'], lot)
        self.assertEqual(rfq_identity.balance(self.con, self.by, lot), before)
        self.assertEqual(self.con.execute('SELECT source_key FROM supplier_quote_lots WHERE id=?', (lot,)).fetchone(), old_source)
        self.assertEqual(rfq.get_quote(self.con, self.by, first.revision_id)['lines'][0].dot, '٢٤٢٥')
        distinct = rfq.save_quote(self.con, self.by, **self.args(offer_id=first.offer_id,
            expected_quote=revised.revision_id, lines=(replace(ln, dot='2525'),)))
        self.assertNotEqual(supplier_offers.get_offer(self.con, self.by, distinct.offer_id)['line_details'][0]['lot_id'], lot)

    def test_conflicting_legacy_dot_aliases_require_exact_identity(self):
        from morv.infra import rfq_comparison
        ln = QuoteLine(None, 'legacy-dot', 4, 1400000, offered_item_id=self.f.items[0], dot='٢٤٢٥')

        def commit(saved):
            selected = ((saved.offer_id, saved.revision_id),)
            needs = ((self.f.items[0], 1, None),)
            data = rfq_comparison.load(self.con, self.by, selected, needs)
            rfq_comparison.approve(self.con, self.by, selection=selected, needs=needs,
                expected_token=data.token, request_key=self.f.key(), method='manual',
                picks=((data.offers[0].line_ids[0], 1),), reason='supplier commitment')

        with patch.object(QuoteLine, 'dot_key', lambda line: line.dot or '', create=True):
            first = rfq.save_quote(self.con, self.by, **self.args(lines=(ln,)))
            lot1 = supplier_offers.get_offer(self.con, self.by, first.offer_id)['line_details'][0]['lot_id']
            commit(first)
            second = rfq.save_quote(self.con, self.by, **self.args(offer_id=first.offer_id,
                expected_quote=first.revision_id, reason='legacy spelling edit', lines=(replace(ln, dot='24 25'),)))
            lot2 = supplier_offers.get_offer(self.con, self.by, first.offer_id)['line_details'][0]['lot_id']
            commit(second)
        self.assertNotEqual(lot1, lot2)
        snapshots = tuple(rfq_identity.balance(self.con, self.by, lot) for lot in (lot1, lot2))
        self.assertEqual(tuple(b['used'] for b in snapshots), (1, 1))
        with self.assertRaisesRegex(RfqError, 'دفعات سابقة متطابقة'):
            rfq.save_quote(self.con, self.by, **self.args(offer_id=first.offer_id,
                expected_quote=second.revision_id, reason='ambiguous spelling', lines=(replace(ln, dot='2425'),)))
        self.assertEqual(tuple(rfq_identity.balance(self.con, self.by, lot) for lot in (lot1, lot2)), snapshots)
        self.assertEqual(supplier_offers.get_offer(self.con, self.by, first.offer_id)['id'], second.revision_id)
        third = rfq.save_quote(self.con, self.by, **self.args(offer_id=first.offer_id,
            expected_quote=second.revision_id, reason='keep legacy spelling', lines=(replace(ln, dot='24 25'),)))
        self.assertEqual(supplier_offers.get_offer(self.con, self.by, third.offer_id)['line_details'][0]['lot_id'], lot2)

    def test_offer_list_uses_full_basket_total_and_distinct_item_count(self):
        first = rfq.save_quote(self.con,self.by,**self.args(
            lines=(QuoteLine(None,'a',2,10000,offered_item_id=self.f.items[0]),
                   QuoteLine(None,'b',3,10000,offered_item_id=self.f.items[0])),
            terms=QuoteTerms(price_mode='none',freight_amount=2500)))
        second = rfq.save_quote(self.con,self.by,**self.args(
            lines=(QuoteLine(None,'unknown',5,None,offered_item_id=self.f.items[1]),)))
        before = self.con.total_changes
        rows = {r[0]:r for r in supplier_offers.list_offers(self.con,self.by)}
        self.assertEqual(rows[first.offer_id][11:],(1,52500))
        self.assertEqual(rows[second.offer_id][11:],(1,None))
        self.assertEqual(self.con.total_changes,before)
        self.assertEqual(supplier_offers.commitment_totals(self.con,self.by,first.offer_id),
                         dict(approved=0,cancelled=0,received=0,remaining=0))

    def test_confirmed_quantity_revision_is_atomic_with_commitments_and_replay(self):
        from morv.infra import rfq_comparison
        saved=rfq.save_quote(self.con,self.by,**self.args())
        source=supplier_offers.get_offer(self.con,self.by,saved.offer_id)
        lot=source['line_details'][0]['lot_id']
        selection=((saved.offer_id,saved.revision_id),)
        needs=((self.f.items[0],4,None),)
        data=rfq_comparison.load(self.con,self.by,selection,needs)
        award=rfq_comparison.approve(self.con,self.by,selection=selection,needs=needs,
            expected_token=data.token,request_key=self.f.key(),method='manual',
            picks=((data.offers[0].line_ids[0],4),),reason='supplier commitment')
        before=rfq_identity.balance(self.con,self.by,lot)
        args=self.args(offer_id=saved.offer_id,expected_quote=saved.revision_id,reason='supplier confirmed free quantity',
            lines=(replace(source['lines'][0],available_qty=12,unit_price=15000),),
            availability_updates=((lot,before['token'],12),))
        with patch('morv.infra.rfq.audit',side_effect=ValueError('audit failure')):
            with self.assertRaises(ValueError):
                rfq.save_quote(self.con,self.by,**args)
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot),before)
        self.assertEqual(supplier_offers.get_offer(self.con,self.by,saved.offer_id)['id'],saved.revision_id)
        revised=rfq.save_quote(self.con,self.by,**args)
        self.assertTrue(rfq.save_quote(self.con,self.by,**args).replayed)
        now=rfq_identity.balance(self.con,self.by,lot)
        self.assertEqual((now['used'],now['available'],now['lot_ceiling']),(4,12,16))
        self.assertEqual(rfq.get_quote(self.con,self.by,saved.revision_id)['lines'][0],source['lines'][0])
        self.assertEqual(supplier_offers.commitment_totals(self.con,self.by,saved.offer_id)['remaining'],4)
        self.assertGreater(award.award_id,0)
        self.assertEqual(supplier_offers.get_offer(self.con,self.by,saved.offer_id)['id'],revised.revision_id)
        stale=self.args(offer_id=saved.offer_id,expected_quote=revised.revision_id,reason='stale confirmation',
            lines=(replace(source['lines'][0],available_qty=15),),availability_updates=((lot,before['token'],15),))
        with self.assertRaises(RfqError):
            rfq.save_quote(self.con,self.by,**stale)
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot),now)
        self.assertEqual(supplier_offers.get_offer(self.con,self.by,saved.offer_id)['id'],revised.revision_id)

    def test_availability_pin_refuses_old_revision_and_preserves_current_balance(self):
        first = rfq.save_quote(self.con,self.by,**self.args())
        source = supplier_offers.get_offer(self.con,self.by,first.offer_id)
        lot = source['line_details'][0]['lot_id']
        before = rfq_identity.balance(self.con,self.by,lot)
        revised = rfq.save_quote(self.con,self.by,**self.args(offer_id=first.offer_id,
            expected_quote=first.revision_id,lines=(replace(source['lines'][0],unit_price=15000),)))
        args = dict(lot_id=lot,mode='balance',quantity=5,expected_token=before['token'],
                    request_key=self.f.key(),reason='supplier confirmed',expected_revision=first.revision_id)
        with self.assertRaises(RfqError):
            rfq_identity.confirm(self.con,self.by,**args)
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot),before)
        args['expected_revision'] = revised.revision_id
        saved = rfq_identity.confirm(self.con,self.by,**args)
        self.assertEqual(rfq_identity.confirm(self.con,self.by,**args),saved)
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot)['available'],5)

    def test_reuse_items_groups_lots_and_exposes_only_catalog_and_past_quantity(self):
        lines = (QuoteLine(None, 'a', 2, 15000, offered_item_id=self.f.items[0], dot='2324'),
                 QuoteLine(None, 'b', 3, 20000, offered_item_id=self.f.items[0], dot='2424'),
                 QuoteLine(None, 'c', 4, 12000, offered_item_id=self.f.items[1]))
        saved = rfq.save_quote(self.con, self.by, **self.args(lines=lines))
        self.con.execute('UPDATE items SET active=0 WHERE id=?', (self.f.items[1],))
        before = self.con.total_changes
        rows = supplier_offers.reuse_items(self.con, self.by, saved.offer_id, saved.revision_id)
        self.assertEqual(rows, ((self.f.items[0], 'Tire 0', 5, True), (self.f.items[1], 'Tire 1', 4, False)))
        self.assertEqual(self.con.total_changes, before)
        with self.assertRaises(RfqError):
            supplier_offers.reuse_items(self.con, self.f.cashier, saved.offer_id, saved.revision_id)
        revised = rfq.save_quote(self.con, self.by, **self.args(offer_id=saved.offer_id,
            expected_quote=saved.revision_id, lines=lines[:2]))
        with self.assertRaises(RfqError):
            supplier_offers.reuse_items(self.con, self.by, saved.offer_id, saved.revision_id)
        self.assertEqual(len(supplier_offers.reuse_items(self.con, self.by, saved.offer_id, revised.revision_id)), 1)

    def test_ordinary_revision_allows_empty_reason_without_resetting_availability(self):
        first = rfq.save_quote(self.con, self.by, **self.args())
        original = supplier_offers.get_offer(self.con, self.by, first.offer_id)
        lot = original['line_details'][0]['lot_id']
        before = rfq_identity.balance(self.con, self.by, lot)
        tables = ('journal_entries', 'journal_lines', 'stock_movements', 'purchase_invoices', 'purchase_lines')
        snapshots = {t: self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables}
        args = self.args(offer_id=first.offer_id, expected_quote=first.revision_id,
                         lines=(replace(original['lines'][0], unit_price=15000, available_qty=25),))
        saved = rfq.save_quote(self.con, self.by, **args)
        self.assertEqual(saved.offer_id, first.offer_id)
        self.assertEqual(rfq.get_quote(self.con, self.by, saved.revision_id)['reason'], '')
        self.assertEqual(rfq.get_quote(self.con, self.by, first.revision_id)['lines'], original['lines'])
        self.assertEqual(rfq_identity.balance(self.con, self.by, lot), before)
        self.assertTrue(rfq.save_quote(self.con, self.by, **args).replayed)
        self.assertEqual(snapshots, {t: self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables})
        with self.assertRaises(RfqError):
            rfq.save_quote(self.con, self.by, **{**args, 'request_key': self.f.key()})
        self.assertEqual(len(supplier_offers.history(self.con, self.by, first.offer_id)), 2)

    def test_reissue_withdrawn_offer_still_requires_reason(self):
        first = rfq.save_quote(self.con, self.by, **self.args())
        withdrawn = rfq.withdraw_quote(self.con, self.by, quote_id=first.revision_id,
                                       request_key=self.f.key(), reason='supplier withdrew')
        args = self.args(offer_id=first.offer_id, expected_quote=withdrawn.revision_id)
        with self.assertRaises(rfq.QuoteRevisionReasonRequired):
            rfq.save_quote(self.con, self.by, **args)
        self.assertEqual(supplier_offers.get_offer(self.con, self.by, first.offer_id)['id'], withdrawn.revision_id)
        saved = rfq.save_quote(self.con, self.by, **{**args, 'reason': 'supplier reissued'})
        self.assertEqual(rfq.get_quote(self.con, self.by, saved.revision_id)['reason'], 'supplier reissued')

    def test_withdrawal_is_identity_scoped_and_replay_does_not_change_other_offers(self):
        first=rfq.save_quote(self.con,self.by,**self.args());second=rfq.save_quote(self.con,self.by,**self.args())
        args=dict(quote_id=first.revision_id,request_key=self.f.key(),reason='supplier withdrew')
        withdrawn=rfq.withdraw_quote(self.con,self.by,**args)
        self.assertEqual(withdrawn.offer_id,first.offer_id)
        self.assertTrue(rfq.withdraw_quote(self.con,self.by,**args).replayed)
        self.assertEqual([r[0] for r in supplier_offers.list_offers(self.con,self.by)],[second.offer_id])
        self.assertEqual([r[0] for r in supplier_offers.list_offers(self.con,self.by,state='withdrawn')],[first.offer_id])

    def test_listing_paging_search_versions_and_expiry(self):
        ids=[]
        for i in range(10):ids.append(rfq.save_quote(self.con,self.by,**self.args(reference=f'offer-{i}')).offer_id)
        rows=supplier_offers.list_offers(self.con,self.by,limit=4)
        more=supplier_offers.list_offers(self.con,self.by,limit=4,offset=4)
        self.assertEqual([r[0] for r in rows+more],list(reversed(ids))[:8])
        self.assertEqual(len(supplier_offers.list_offers(self.con,self.by,query='TR-0')),10)
        self.assertEqual(len(supplier_offers.list_offers(self.con,self.by,query='offer-7')),1)
        expired=rfq.save_quote(self.con,self.by,**self.args(issued='2024-01-01',expires='2024-01-02'))
        self.assertEqual([r[0] for r in supplier_offers.list_offers(self.con,self.by,state='expired')],[expired.offer_id])

    def test_permission_stopped_supplier_and_atomic_audit_failure(self):
        before=self.con.iterdump();before=list(before)
        with patch('morv.infra.rfq.audit',side_effect=RuntimeError('audit refused')):
            with self.assertRaises(RuntimeError):rfq.save_quote(self.con,self.by,**self.args())
        self.assertEqual(list(self.con.iterdump()),before)
        with self.assertRaises(RfqError):supplier_offers.list_offers(self.con,self.f.cashier)
        with self.assertRaises(RfqError):rfq.save_quote(self.con,self.f.cashier,**self.args())
        self.con.execute('UPDATE suppliers SET active=0 WHERE id=?',(self.f.suppliers[0],))
        with self.assertRaises(RfqError):rfq.save_quote(self.con,self.by,**self.args())
        self.con.execute('UPDATE suppliers SET active=1 WHERE id=?',(self.f.suppliers[0],))
        for perm in ('purchases.rfq.view','purchases.rfq.quotes'):
            users.set_permission(self.con,self.by,self.f.cashier.id,perm,True)
        saved=rfq.save_quote(self.con,self.f.cashier,**self.args())
        users.set_permission(self.con,self.by,self.f.cashier.id,'purchases.rfq.quotes',False)
        with self.assertRaisesRegex(RfqError,'صلاحية'):rfq.save_quote(self.con,self.f.cashier,**self.args())
        users.set_permission(self.con,self.by,self.f.cashier.id,'purchases.rfq.view',False)
        for read in (lambda:supplier_offers.get_offer(self.con,self.f.cashier,saved.offer_id),
                     lambda:supplier_offers.history(self.con,self.f.cashier,saved.offer_id)):
            with self.assertRaisesRegex(RfqError,'صلاحية'):read()

    def test_unknown_prices_and_all_commercial_details_survive_revisions(self):
        from morv.core.rfq import Discount, QuantityPrice
        lines=(QuoteLine(None,'a',2,None,offered_item_id=self.f.items[0],dot='2324',
                        discount=Discount('percent',500),tax_rate_bp=1400,deductible=False,
                        tiers=(QuantityPrice(2,10000),),conformity='different',notes='alternative'),
               QuoteLine(None,'b',3,22000,offered_item_id=self.f.items[1],freight_share=500))
        terms=QuoteTerms(price_mode='inclusive',freight_amount=500,freight_basis='manual',
                         payment_days=30,warranty='supplier warranty')
        first=rfq.save_quote(self.con,self.by,**self.args(lines=lines,terms=terms))
        loaded=supplier_offers.get_offer(self.con,self.by,first.offer_id)
        self.assertEqual(loaded['lines'],lines)
        self.assertEqual(loaded['terms'],terms)
        self.assertIsNone(loaded['lines'][0].unit_price)
        historic=supplier_offers.history(self.con,self.by,first.offer_id)[0]
        self.assertEqual(historic[5],terms)
        self.assertEqual(tuple(line for _,line in historic[6]),lines)
