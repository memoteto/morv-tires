"""Pinned independent comparison, atomic awards, replay and cross-cycle quantity protection."""
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
import unittest

from morv.core.rfq import QuoteLine, QuoteTerms, RfqError
from morv.core.rfq_compare import compare_offers
from morv.infra import rfq, rfq_awards, rfq_comparison, rfq_identity, supplier_offers
from morv.infra.rfq_pricing import price_basket
from morv.infra.db.connection import open_db
from tests import test_supplier_offers as fixtures


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.SupplierOffersTest('test_standalone_save_replay_multiple_offers_and_no_fake_request_or_posting')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.by = self.f.con, self.f.by
        self.a = rfq.save_quote(self.con,self.by,**self.f.args())
        self.b = rfq.save_quote(self.con,self.by,**self.f.args(supplier_id=self.f.f.suppliers[1], reference='B'))
        self.selection = ((self.a.offer_id,self.a.revision_id),(self.b.offer_id,self.b.revision_id))
        self.needs = ((self.f.f.items[0],4,None),)

    def load(self):
        return rfq_comparison.load(self.con,self.by,self.selection,self.needs)

    def approve(self, data, **changes):
        args = dict(selection=self.selection,needs=self.needs,expected_token=data.token,request_key=self.f.f.key(),
                    method='manual',picks=((data.offers[0].line_ids[0],4),),reason='manual selection')
        args.update(changes)
        return rfq_comparison.approve(self.con,self.by,**args)

    def test_advisory_comparison_uses_quote_quantities_without_reserving_or_authorizing(self):
        from morv.core.rfq_compare import compare_offers
        old = self.approve(self.load())
        self.assertIsNotNone(old.award_id)
        before = self.con.total_changes
        data = rfq_comparison.load(self.con,self.by,self.selection,self.needs,advisory=True)
        self.assertEqual(self.con.total_changes, before)
        self.assertEqual(data.offers[0].lines[0].available_qty,10)
        self.assertTrue(compare_offers(data.needs,data.offers,price_basket,data.today)[0].plan.complete)
        self.assertNotEqual(data.token,self.load().token)
        with self.assertRaisesRegex(RfqError,'تغيرت مصادر المقارنة'):
            self.approve(data)
        self.assertEqual(self.con.total_changes,before)

    def test_advisory_unknown_deduction_ranks_all_offers_on_payable_without_writes(self):
        item = self.f.f.items[0]
        choices = []
        for i, (mode, price, deductible) in enumerate((
                ('exclusive', 10000, True), ('inclusive', 10500, None))):
            saved = rfq.save_quote(self.con, self.by, **self.f.args(
                supplier_id=self.f.f.suppliers[i], terms=QuoteTerms(price_mode=mode),
                lines=(QuoteLine(None, 'tax-test', 10, price, offered_item_id=item,
                                 tax_rate_bp=1400, deductible=deductible),)))
            choices.append((saved.offer_id, saved.revision_id))
        before = self.con.total_changes
        data = rfq_comparison.load(self.con, self.by, choices, self.needs, advisory=True)
        self.assertTrue(data.payable_only)
        ranking = compare_offers(data.needs, data.offers, price_basket, data.today)
        self.assertEqual([(r.plan.payable, r.plan.economic) for r in ranking],
                         [(42000, 42000), (45600, 45600)])
        self.assertEqual(data.offers[ranking[0].offer_index].quote_id, choices[1][1])
        self.assertEqual({v['line'].deductible for v in data.sources.values()}, {True, None})
        strict = rfq_comparison.load(self.con, self.by, choices, self.needs)
        self.assertFalse(strict.payable_only)
        ranking = compare_offers(strict.needs, strict.offers, price_basket, strict.today)
        self.assertEqual(ranking[0].plan.economic, 40000)
        self.assertIsNone(ranking[1].plan)
        self.assertEqual(self.con.total_changes, before)

    def test_single_offer_direct_approval_receipt_and_replay_preserve_accounting(self):
        from datetime import date
        from morv.infra import rfq_purchase
        selection = self.selection[:1]
        data = rfq_comparison.load(self.con,self.by,selection,self.needs)
        self.assertEqual(len(data.offers),1)
        self.assertEqual(data.needs[0].qty,4)
        before = self.con.execute('SELECT count(*) FROM purchase_invoices').fetchone()[0]
        key = self.f.f.key()
        saved = self.approve(data,selection=selection,request_key=key)
        self.assertTrue(self.approve(data,selection=selection,request_key=key).replayed)
        self.assertEqual(self.con.execute('SELECT count(*) FROM purchase_invoices').fetchone()[0],before)
        baskets = rfq_purchase.receivable(self.con,self.by,saved.award_id)
        self.assertEqual([(b['offer_id'],b['lines'][0]['remaining']) for b in baskets],[(self.a.offer_id,4)])
        line = baskets[0]['lines'][0]['id']
        today = date.today().isoformat()
        for qty in (1,3):
            receipt = rfq_purchase.convert(self.con,self.by,award_id=saved.award_id,quote_id=self.a.revision_id,
                request_key=self.f.f.key(),supplier_invoice_no=self.f.f.key(),invoice_date=today,received_date=today,
                receipts=((line,qty),))
            self.assertEqual(receipt.invoice.total,qty*12500)
        self.assertEqual(rfq_purchase.receivable(self.con,self.by,saved.award_id),[])
        self.assertEqual(self.con.execute('SELECT sum(debit)-sum(credit) FROM journal_lines').fetchone()[0],0)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_no_fake_request_no_financial_writes_and_exact_replay(self):
        tables = ('rfq_requests','rfq_revisions','rfq_lines','journal_entries','journal_lines',
                  'stock_lots','cost_layers','stock_movements','purchase_invoices','purchase_lines')
        before = {t:self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables}
        changes = self.con.total_changes
        data = self.load()
        self.assertEqual(self.con.total_changes, changes)
        self.assertEqual(len(data.offers),2)
        self.assertEqual(data.needs[0].qty,4)
        ranking = compare_offers(data.needs,data.offers,price_basket,data.today)
        self.assertEqual(ranking[0].plan.economic,50000)
        key = self.f.f.key()
        saved = self.approve(data,request_key=key)
        self.assertTrue(self.approve(data,request_key=key).replayed)
        with self.assertRaises(RfqError):
            self.approve(data,request_key=key,reason='changed payload')
        self.assertEqual(before,{t:self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables})
        row = self.con.execute('SELECT request_id,rfq_revision_id,cycle_id FROM rfq_awards WHERE id=?',
                               (saved.award_id,)).fetchone()
        self.assertEqual(row[:2],(None,None))
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(self.con.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def test_old_sources_and_changed_availability_are_refused_before_any_write(self):
        data = self.load()
        self.approve(data)
        before = self.con.execute('SELECT count(*) FROM comparison_cycles').fetchone()[0]
        with self.assertRaises(RfqError):
            self.approve(data)
        self.assertEqual(self.con.execute('SELECT count(*) FROM comparison_cycles').fetchone()[0],before)
        fresh = self.load()
        self.assertEqual(fresh.offers[0].lines[0].available_qty,6)
        self.approve(fresh)
        with self.assertRaises(RfqError):
            self.approve(self.load())
        original = rfq.get_quote(self.con,self.by,self.b.revision_id)
        rfq.save_quote(self.con,self.by,**self.f.args(supplier_id=self.f.f.suppliers[1],offer_id=self.b.offer_id,
            expected_quote=self.b.revision_id,reason='price revision',lines=(replace(original['lines'][0],unit_price=13000),)))
        with self.assertRaises(RfqError):
            self.load()

    def test_revision_reason_required_across_approved_offer_history(self):
        award = self.approve(self.load())
        original = rfq.get_quote(self.con, self.by, self.a.revision_id)
        source = supplier_offers.get_offer(self.con, self.by, self.a.offer_id)
        lot = source['line_details'][0]['lot_id']
        balance = rfq_identity.balance(self.con, self.by, lot)
        awards = rfq_awards.get_awards(self.con, self.by, offer_id=self.a.offer_id)
        args = self.f.args(offer_id=self.a.offer_id, expected_quote=self.a.revision_id,
                           lines=(replace(original['lines'][0], unit_price=15000, available_qty=25),))
        before = self.con.total_changes
        with self.assertRaises(rfq.QuoteRevisionReasonRequired):
            rfq.save_quote(self.con, self.by, **args)
        self.assertEqual(self.con.total_changes, before)
        revised = rfq.save_quote(self.con, self.by, **{**args, 'reason': 'supplier price revision'})
        self.assertEqual(rfq_awards.get_awards(self.con, self.by, offer_id=self.a.offer_id), awards)
        self.assertEqual(rfq_identity.balance(self.con, self.by, lot), balance)
        self.assertEqual(rfq.get_quote(self.con, self.by, self.a.revision_id), original)
        later = self.f.args(offer_id=self.a.offer_id, expected_quote=revised.revision_id,
                            lines=(replace(original['lines'][0], unit_price=16000),))
        with self.assertRaises(rfq.QuoteRevisionReasonRequired):
            rfq.save_quote(self.con, self.by, **later)
        rfq_awards.cancel_award(self.con, self.by, award_id=award.award_id,
                               request_key=self.f.f.key(), reason='cancel remaining')
        with self.assertRaises(rfq.QuoteRevisionReasonRequired):
            rfq.save_quote(self.con, self.by, **later)
        self.assertEqual(rfq.save_quote(self.con, self.by, **{**later, 'reason': 'new supplier price'}).revision_no, 3)

    def test_failure_inserting_award_lines_rolls_back_context_and_audit(self):
        data = self.load()
        tables = ('comparison_cycles','comparison_needs','comparison_offers','comparison_matches','rfq_awards','rfq_award_lines','audit_log')
        before = {t:self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables}
        self.con.execute("CREATE TEMP TRIGGER fail_award BEFORE INSERT ON rfq_award_lines BEGIN SELECT RAISE(ABORT,'test insert failure'); END")
        key = self.f.f.key()
        with self.assertRaises(sqlite3.IntegrityError):
            self.approve(data,request_key=key)
        self.assertEqual(before,{t:self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables})
        self.con.execute('DROP TRIGGER fail_award')
        self.assertFalse(self.approve(data,request_key=key).replayed)

    def test_cancellation_releases_only_the_reservation_and_invalidates_snapshot(self):
        saved = self.approve(self.load())
        data = self.load()
        line = self.con.execute('SELECT id FROM rfq_award_lines WHERE award_id=?',(saved.award_id,)).fetchone()[0]
        rfq_awards.cancel_award(self.con,self.by,award_id=saved.award_id,request_key=self.f.f.key(),
                               reason='release two units',lines=((line,2),))
        with self.assertRaises(RfqError):
            self.approve(data)
        self.assertEqual(self.load().offers[0].lines[0].available_qty,8)

    def test_same_supplier_open_alternative_is_blocked_even_for_another_item(self):
        self.approve(self.load())
        other = rfq.save_quote(self.con,self.by,**self.f.args(lines=(QuoteLine(None,'other',10,10000,
            offered_item_id=self.f.f.items[1]),)))
        selection = ((other.offer_id,other.revision_id),self.selection[1])
        data = rfq_comparison.load(self.con,self.by,selection,((self.f.f.items[1],1,None),))
        offered = next(o for o in data.offers if o.quote_id==other.revision_id)
        self.assertEqual(offered.lines[0].available_qty,0)

    def test_confirmation_changes_the_snapshot_even_when_quantity_is_still_sufficient(self):
        data = self.load()
        source = data.sources[data.offers[0].line_ids[0]]
        balance = rfq_identity.balance(self.con,self.by,source['lot'])
        rfq_identity.confirm(self.con,self.by,lot_id=source['lot'],mode='add',quantity=1,
            expected_token=balance['token'],request_key=self.f.f.key(),reason='supplier confirmed added stock')
        with self.assertRaises(RfqError):
            self.approve(data)

    def test_two_connections_cannot_approve_the_same_read_snapshot(self):
        data = self.load()
        barrier = threading.Barrier(2)
        def run(index):
            con = open_db(self.f.f.path)
            try:
                barrier.wait()
                return rfq_comparison.approve(con,self.by,selection=self.selection,needs=self.needs,
                    expected_token=data.token,request_key=f'comparison-concurrent-{index}',method='manual',
                    picks=((data.offers[0].line_ids[0],4),),reason='simultaneous approval')
            except (RfqError, sqlite3.IntegrityError) as error:
                return str(error)
            finally:
                con.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run,(0,1)))
        self.assertEqual(sum(isinstance(r,rfq_awards.AwardSaved) for r in results),1)
        self.assertEqual(self.con.execute('SELECT sum(qty) FROM rfq_award_lines').fetchone()[0],4)
        self.assertEqual(self.con.execute('SELECT count(*) FROM comparison_cycles').fetchone()[0],1)

    def test_only_five_pinned_offers_are_loaded_and_unselected_cheaper_offer_is_ignored(self):
        more = [rfq.save_quote(self.con,self.by,**self.f.args(supplier_id=self.f.f.suppliers[i%4],
                reference=f'extra-{i}',lines=(QuoteLine(None,f'lot-{i}',10,1000+i,
                offered_item_id=self.f.f.items[0]),))) for i in range(8)]
        wanted = (self.a,self.b,*more[:3])
        selected = tuple((q.offer_id,q.revision_id) for q in wanted)
        data = rfq_comparison.load(self.con,self.by,selected,self.needs)
        self.assertEqual({o.quote_id for o in data.offers},{q.revision_id for q in wanted})
        self.assertEqual(len(data.offers),5)
        self.assertNotIn(more[-1].revision_id,{o.quote_id for o in data.offers})
        self.assertEqual(self.con.execute('SELECT count(*) FROM comparison_cycles').fetchone()[0],0)

    def test_permissions_and_unknown_tax_are_not_bypassed_by_the_new_entry_point(self):
        with self.assertRaises(RfqError):
            rfq_comparison.load(self.con,self.f.f.cashier,self.selection,self.needs)
        data = self.load()
        with self.assertRaises(RfqError):
            rfq_comparison.approve(self.con,self.f.f.cashier,selection=self.selection,needs=self.needs,
                expected_token=data.token,request_key=self.f.f.key(),method='manual',
                picks=((data.offers[0].line_ids[0],1),),reason='permission denied')
        original = rfq.get_quote(self.con,self.by,self.a.revision_id)
        changed = rfq.save_quote(self.con,self.by,**self.f.args(offer_id=self.a.offer_id,
            expected_quote=self.a.revision_id,reason='unknown tax basis',terms=replace(original['terms'],price_mode='unknown')))
        selection = ((changed.offer_id,changed.revision_id),self.selection[1])
        data = rfq_comparison.load(self.con,self.by,selection,self.needs)
        with self.assertRaises(RfqError):
            self.approve(data,selection=selection)
        self.assertEqual(self.con.execute('SELECT count(*) FROM comparison_cycles').fetchone()[0],0)

    def test_changed_item_specification_is_not_silently_matched_by_identifier(self):
        self.con.execute("UPDATE items SET brand='Changed brand' WHERE id=?",(self.f.f.items[0],))
        data = self.load()
        self.assertTrue(all(not o.lines for o in data.offers))
        lid = next(iter(data.sources))
        with self.assertRaises(RfqError):
            rfq_comparison.load(self.con,self.by,self.selection,self.needs,((lid,1),))

    def test_explicit_confirmed_alternative_maps_once_and_does_not_duplicate_capacity(self):
        original = rfq.get_quote(self.con,self.by,self.a.revision_id)
        updated = rfq.save_quote(self.con,self.by,**self.f.args(offer_id=self.a.offer_id,
            expected_quote=self.a.revision_id,reason='confirmed alternative',
            lines=(replace(original['lines'][0],conformity='match'),)))
        selected = ((updated.offer_id,updated.revision_id),self.selection[1])
        data = rfq_comparison.load(self.con,self.by,selected,((self.f.f.items[1],3,None),))
        lid = next(lid for lid, source in data.sources.items() if source['revision_id']==updated.revision_id)
        mapped = rfq_comparison.load(self.con,self.by,selected,((self.f.f.items[1],3,None),),((lid,1),))
        self.assertEqual(mapped.offers[0].lines[0].request_line_id,1)
        with self.assertRaises(RfqError):
            rfq_comparison.load(self.con,self.by,selected,((self.f.f.items[1],3,None),),((lid,1),(lid,1)))

    def test_proven_independent_offer_does_not_invalidate_an_unrelated_independent_offer(self):
        first = rfq.save_quote(self.con,self.by,**self.f.args(independence_reference='independent physical stock A'))
        second = rfq.save_quote(self.con,self.by,**self.f.args(independence_reference='independent physical stock B'))
        selection_a = ((first.offer_id,first.revision_id),self.selection[1])
        selection_b = ((second.offer_id,second.revision_id),self.selection[1])
        data_a = rfq_comparison.load(self.con,self.by,selection_a,self.needs)
        data_b = rfq_comparison.load(self.con,self.by,selection_b,self.needs)
        line_a = next(o.line_ids[0] for o in data_a.offers if o.quote_id==first.revision_id)
        line_b = next(o.line_ids[0] for o in data_b.offers if o.quote_id==second.revision_id)
        self.approve(data_a,selection=selection_a,picks=((line_a,4),))
        refreshed = rfq_comparison.load(self.con,self.by,selection_b,self.needs)
        self.assertEqual(refreshed.token,data_b.token)
        self.assertIsNotNone(self.approve(data_b,selection=selection_b,picks=((line_b,4),)))

    def test_imported_request_need_is_linked_without_a_fake_request_or_silent_spec_change(self):
        from morv.core.rfq import RequestLine
        request = rfq.save_request(self.con,self.by,request_key=self.f.f.key(),issued=self.f.f.issued,
            expires=self.f.f.expires,lines=(RequestLine('need',self.f.f.items[0],8,2024,'inspect warranty'),),
            supplier_ids=(self.f.f.suppliers[0],))
        original = rfq.get_request(self.con,self.by,request.request_id)
        source_line = original['lines'][0]['id']
        specs = ((self.f.f.items[0],4,2024,'inspect warranty'),)
        origins = ((1,source_line),)
        data = rfq_comparison.load(self.con,self.by,self.selection,specs,source_needs=origins)
        self.assertEqual(data.needs[0].notes,'inspect warranty')
        self.assertEqual(data.need_items[1],original['lines'][0]['item_snapshot'])
        saved = self.approve(data,needs=specs,source_needs=origins)
        self.assertEqual(self.con.execute('SELECT legacy_line_id FROM comparison_needs').fetchall(),[(source_line,)])
        self.assertEqual(self.con.execute('SELECT count(*) FROM rfq_requests').fetchone()[0],1)
        self.assertIsNone(self.con.execute('SELECT request_id FROM rfq_awards WHERE id=?',(saved.award_id,)).fetchone()[0])
        rfq.save_request(self.con,self.by,request_key=self.f.f.key(),issued=original['issued'],expires=original['expires'],
            lines=(RequestLine('need',self.f.f.items[0],9,2024,'inspect warranty'),),supplier_ids=(self.f.f.suppliers[0],),
            request_id=request.request_id,expected_revision=request.revision_id,reason='changed need source')
        with self.assertRaises(RfqError):
            rfq_comparison.load(self.con,self.by,self.selection,specs,source_needs=origins)

    def test_unmodeled_financial_conditions_cannot_be_approved_as_known_totals(self):
        original = rfq.get_quote(self.con,self.by,self.a.revision_id)
        updated = rfq.save_quote(self.con,self.by,**self.f.args(offer_id=self.a.offer_id,expected_quote=self.a.revision_id,
            reason='unmodeled freight condition',terms=replace(original['terms'],unmodeled_conditions='freight not yet quoted')))
        selection = ((updated.offer_id,updated.revision_id),self.selection[1])
        data = rfq_comparison.load(self.con,self.by,selection,self.needs)
        lid = next(o.line_ids[0] for o in data.offers if o.quote_id==updated.revision_id)
        with self.assertRaises(RfqError):
            self.approve(data,selection=selection,picks=((lid,4),))
        self.assertEqual(self.con.execute('SELECT count(*) FROM comparison_cycles').fetchone()[0],0)

    def test_best_complete_requires_proof_even_if_candidate_total_matches(self):
        from unittest.mock import patch
        data = self.load()
        ranking = compare_offers(data.needs,data.offers,price_basket,data.today)
        unproved = tuple(replace(result,proven=False) for result in ranking)
        with patch('morv.infra.rfq_awards.compare_offers',return_value=unproved):
            with self.assertRaisesRegex(RfqError,'لم تثبت'):
                self.approve(data,method='best_complete')
        self.assertEqual(self.con.execute('SELECT count(*) FROM comparison_cycles').fetchone()[0],0)
