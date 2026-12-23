"""Stable identities, shared quantity limits and lossless migration of legacy RFQ purchase documents."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import sqlite3
import threading
import unittest
from unittest.mock import patch

from morv.core.rfq import QuoteLine, QuoteTerms, RequestLine, RfqError, encode
from morv.infra import rfq, rfq_awards, rfq_identity, rfq_purchase
from morv.infra.db.connection import open_db, transaction
from morv.infra.rfq_pricing import price_basket
from morv.infra.db.migrator import MigrationError, load_migrations, migrate
from tests import test_rfq_awards as fixtures


class IdentityTest(unittest.TestCase):
    def setup_fixture(self, legacy=False):
        self.f = fixtures.AwardTest('test_best_complete_prices_on_server_and_has_no_accounting_side_effects')
        self.addCleanup(self.f.doCleanups)
        if legacy:
            with patch('tests.test_rfq_awards.migrate', side_effect=lambda con: migrate(con, load_migrations()[:58])):
                self.f.setUp()
        else:
            self.f.setUp()
        self.con, self.by = self.f.con, self.f.admin

    def setUp(self):
        self.setup_fixture()

    def lot(self, quote=None):
        return self.con.execute('SELECT lot_id FROM supplier_quote_lines WHERE quote_revision_id=? ORDER BY line_no',
                                (quote or self.f.a,)).fetchone()[0]

    def confirm(self, lot, mode, qty, **kw):
        args = dict(lot_id=lot, mode=mode, quantity=qty, expected_token=rfq_identity.balance(self.con,self.by,lot)['token'],
                    request_key=self.f.key(), reason='supplier confirmation reference')
        args.update(kw)
        return rfq_identity.confirm(self.con,self.by,**args)

    def second(self):
        saved = rfq.save_request(self.con,self.by,request_key=self.f.key(),issued=self.f.today,expires=self.f.later,
            lines=(RequestLine('a',self.f.items[0],10,2024),),supplier_ids=(self.f.sup[0],))
        line = rfq.get_request(self.con,self.by,saved.request_id)['lines'][0]['id']
        q = rfq.save_quote(self.con,self.by,request_key=self.f.key(),rfq_revision_id=saved.revision_id,
            supplier_id=self.f.sup[0],reference='another offer',issued=self.f.today,expires=self.f.later,
            terms=QuoteTerms(price_mode='none'),lines=(QuoteLine(line,'second',10,9000,dot='2324',conformity='match'),))
        lid = self.con.execute('SELECT id FROM supplier_quote_lines WHERE quote_revision_id=?',(q.revision_id,)).fetchone()[0]
        return saved, lid

    def approve_second(self, saved, line, qty, con=None):
        return rfq_awards.approve(con or self.con,self.by,request_id=saved.request_id,expected_revision=saved.revision_id,
            expected_award=None,request_key=f'r1-shared-{saved.request_id}-{qty}',method='manual',picks=[(line,qty)],reason='test shared capacity')

    def test_price_revision_preserves_identity_and_does_not_renew_capacity(self):
        award=self.f.approve([(self.f.line_ids(self.f.a)[0],8)])
        line=self.con.execute('SELECT id FROM rfq_award_lines WHERE award_id=?',(award.award_id,)).fetchone()[0]
        rfq_purchase.convert(self.con,self.by,award_id=award.award_id,quote_id=self.f.a,request_key=self.f.key(),
            supplier_invoice_no='price revision after receipt',invoice_date=self.f.today,received_date=self.f.today,receipts=[(line,8)])
        lot = self.lot()
        before = rfq_identity.balance(self.con,self.by,lot)
        revised = self.f.quote(self.f.sup[0],10500,20000,previous=self.f.a)
        self.assertEqual(self.lot(revised),lot)
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot),before)
        saved,line = self.second()
        with self.assertRaises((sqlite3.IntegrityError,RfqError)):
            self.approve_second(saved,line,3)
        self.approve_second(saved,line,2)
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot)['available'],0)

    def test_balance_and_add_have_distinct_formulas_and_stale_tokens_replay(self):
        self.f.approve([(self.f.line_ids(self.f.a)[0],8)])
        lot = self.lot()
        token = rfq_identity.balance(self.con,self.by,lot)['token']
        key = self.f.key()
        first = self.confirm(lot,'balance',5,expected_token=token,request_key=key)
        b = rfq_identity.balance(self.con,self.by,lot)
        self.assertEqual((b['used'],b['lot_ceiling'],b['group_ceiling'],b['available']),(8,13,13,5))
        self.assertEqual(self.confirm(lot,'balance',5,expected_token=token,request_key=key),first)
        with self.assertRaises(RfqError):self.confirm(lot,'balance',6,expected_token=token,request_key=key)
        with self.assertRaises(RfqError):self.confirm(lot,'balance',5,expected_token=token)
        self.confirm(lot,'add',2)
        b = rfq_identity.balance(self.con,self.by,lot)
        self.assertEqual((b['used'],b['lot_ceiling'],b['available']),(8,15,7))
        self.confirm(lot,'balance',0)
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot)['available'],0)

    def test_balance_confirmation_rejects_a_booking_after_its_read_snapshot(self):
        lot=self.lot()
        token=rfq_identity.balance(self.con,self.by,lot)['token']
        self.f.approve([(self.f.line_ids(self.f.a)[0],8)])
        before=rfq_identity.balance(self.con,self.by,lot)
        with self.assertRaises(RfqError):
            self.confirm(lot,'balance',5,expected_token=token)
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot),before)

    def test_shared_limit_is_atomic_across_two_windows_and_requests(self):
        saved,lid = self.second()
        barrier = threading.Barrier(2)
        path=self.con.execute('PRAGMA database_list').fetchone()[2]
        first_line=self.f.line_ids(self.f.a)[0]
        def run(which):
            con = open_db(path)
            try:
                barrier.wait(timeout=10)
                if which:
                    self.approve_second(saved,lid,8,con)
                else:
                    rfq_awards.approve(con,self.by,request_id=self.f.saved.request_id,expected_revision=self.f.saved.revision_id,
                        expected_award=None,request_key='r1-concurrent-first',method='manual',
                        picks=[(first_line,8)],reason='concurrent test')
                return 'ok'
            except (sqlite3.IntegrityError,RfqError):return 'refused'
            finally:con.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(run,(0,1)))
        self.assertEqual(sorted(results),['ok','refused'])
        self.assertEqual(rfq_identity.balance(self.con,self.by,self.lot())['group_used'],8)

    def incoming(self, *, independent=None, attach=False):
        revision=self.f.saved.revision_id if attach else None
        request_line=self.f.lines[0] if attach else None
        line=QuoteLine(request_line,'incoming',10,10000,offered_item_id=self.f.items[0],dot='2324',conformity='match')
        line.validate()
        with transaction(self.con):
            quote,lots=rfq_identity.prepare(self.con,self.by,None,self.f.sup[0],(line,),{},independence_reference=independent)
            rev=self.con.execute("INSERT INTO supplier_quote_revisions(quote_id,rfq_revision_id,supplier_id,revision_no,request_key,payload_hash,supplier_reference,issued_on,expires_on,terms_json,reason,state,user_id) "
                "VALUES(?,?,?,1,?,'fixture','incoming',?,?,?,'','offered',?)",
                (quote,revision,self.f.sup[0],self.f.key(),self.f.today,self.f.later,encode(QuoteTerms(price_mode='none')),self.by.id)).lastrowid
            qline=self.con.execute('INSERT INTO supplier_quote_lines(quote_revision_id,rfq_revision_id,request_line_id,line_no,lot_key,offered_item_id,available_qty,unit_price,data_json,item_snapshot,lot_id) '
                "VALUES(?,?,?,1,'incoming',?,10,10000,?,'{}',?)",(rev,revision,request_line,self.f.items[0],encode(line),lots[0])).lastrowid
            self.con.execute('UPDATE supplier_quote_revisions SET sealed=1 WHERE id=?',(rev,))
        return rev,qline,lots[0],line

    def incoming_award(self, con, source, qty, key):
        rev,qline,lot,line=source
        with transaction(con):
            cycle=con.execute('INSERT INTO comparison_cycles DEFAULT VALUES').lastrowid
            need=con.execute("INSERT INTO comparison_needs(cycle_id,item_id,qty,item_snapshot) VALUES(?,?,10,'{}')",(cycle,self.f.items[0])).lastrowid
            con.execute('INSERT INTO comparison_offers VALUES(?,?)',(cycle,rev))
            b=rfq_identity.balance(con,self.by,lot)
            lot_token=con.execute('SELECT max(id) FROM supplier_availability_changes WHERE lot_id=?',(lot,)).fetchone()[0]
            con.execute('INSERT INTO comparison_matches(cycle_id,need_id,quote_line_id,lot_token,group_token,lot_used,group_used) VALUES(?,?,?,?,?,?,?)',
                (cycle,need,qline,lot_token,b['token'][0],b['used'],b['group_used']))
            con.execute('UPDATE comparison_cycles SET sealed=1 WHERE id=?',(cycle,))
            price=price_basket((line,),QuoteTerms(price_mode='none'),(qty,))
            award=con.execute("INSERT INTO rfq_awards(request_id,rfq_revision_id,award_no,request_key,payload_hash,method,economic,payable,baskets_json,search_json,warnings_json,reason,user_id,cycle_id) "
                "VALUES(NULL,NULL,1,?,'fixture','manual',?,?,'[]','{}','[]','fixture',?,?)",(key,price.economic,price.payable,self.by.id,cycle)).lastrowid
            con.execute('INSERT INTO rfq_award_lines(award_id,quote_line_id,qty,cost,payable,invoice_share,freight_share,need_id) VALUES(?,?,?,?,?,?,?,?)',
                (award,qline,qty,*price.line_values[0],need))
            con.execute('UPDATE rfq_awards SET sealed=1 WHERE id=?',(award,))
        return award

    def test_incoming_contract_needs_no_fake_rfq_and_uses_existing_purchase_engine(self):
        before=self.con.execute('SELECT count(*) FROM rfq_requests').fetchone()[0]
        source=self.incoming()
        self.assertEqual(self.con.execute('SELECT count(*) FROM rfq_requests').fetchone()[0],before)
        award=self.incoming_award(self.con,source,8,self.f.key())
        line=self.con.execute('SELECT id FROM rfq_award_lines WHERE award_id=?',(award,)).fetchone()[0]
        posted=rfq_purchase.convert(self.con,self.by,award_id=award,quote_id=source[0],request_key=self.f.key(),
            supplier_invoice_no='standalone contract',invoice_date=self.f.today,received_date=self.f.today,receipts=[(line,8)])
        self.assertEqual(posted.pieces,1)
        self.assertEqual(rfq_identity.balance(self.con,self.by,source[2])['available'],2)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(self.con.execute('SELECT sum(debit)-sum(credit) FROM journal_lines').fetchone()[0],0)

    def test_optional_rfq_link_allows_multiple_commercial_offers_for_one_supplier(self):
        a=self.incoming(attach=True)
        b=self.incoming(attach=True)
        self.assertNotEqual(a[0],b[0])
        rows=self.con.execute('SELECT quote_id,rfq_revision_id,revision_no FROM supplier_quote_revisions WHERE id IN (?,?)',(a[0],b[0])).fetchall()
        self.assertNotEqual(rows[0][0],rows[1][0])
        self.assertTrue(all(r[1:]==(self.f.saved.revision_id,1) for r in rows))
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_standalone_price_revision_uses_the_same_identity_and_lot_without_reset(self):
        rev,qline,lot,line=self.incoming()
        self.incoming_award(self.con,(rev,qline,lot,line),8,self.f.key())
        before=rfq_identity.balance(self.con,self.by,lot)
        identity=self.con.execute('SELECT quote_id FROM supplier_quote_revisions WHERE id=?',(rev,)).fetchone()[0]
        with transaction(self.con):
            quote,lots=rfq_identity.prepare(self.con,self.by,None,self.f.sup[0],(replace(line,unit_price=11000),),{},existing_quote=identity)
        self.assertEqual((quote,lots),(identity,[lot]))
        with transaction(self.con):
            updated=replace(line,unit_price=11000)
            rev2=self.con.execute("INSERT INTO supplier_quote_revisions(quote_id,rfq_revision_id,supplier_id,revision_no,previous_id,request_key,payload_hash,supplier_reference,issued_on,expires_on,terms_json,reason,state,user_id) "
                "VALUES(?,NULL,?,2,?,?,'new-price','incoming',?,?,?,'price changed','offered',?)",
                (identity,self.f.sup[0],rev,self.f.key(),self.f.today,self.f.later,encode(QuoteTerms(price_mode='none')),self.by.id)).lastrowid
            self.con.execute('INSERT INTO supplier_quote_lines(quote_revision_id,rfq_revision_id,request_line_id,line_no,lot_key,offered_item_id,available_qty,unit_price,data_json,item_snapshot,lot_id) '
                "VALUES(?,NULL,NULL,1,'incoming',?,10,11000,?,'{}',?)",(rev2,self.f.items[0],encode(updated),lot))
            self.con.execute('UPDATE supplier_quote_revisions SET sealed=1 WHERE id=?',(rev2,))
        self.assertEqual(self.con.execute('SELECT quote_id,previous_id FROM supplier_quote_revisions WHERE id=?',(rev2,)).fetchone(),(identity,rev))
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot),before)

    def test_same_incoming_offer_two_atomic_contexts_cannot_overbook(self):
        source=self.incoming()
        path=self.con.execute('PRAGMA database_list').fetchone()[2]
        barrier=threading.Barrier(2)
        def run(index):
            con=open_db(path)
            try:
                barrier.wait(timeout=10)
                self.incoming_award(con,source,8,f'incoming-race-{index}')
                return 'ok'
            except sqlite3.IntegrityError:return 'refused'
            finally:con.close()
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,(0,1)))
        self.assertEqual(sorted(results),['ok','refused'])
        self.assertEqual(rfq_identity.balance(self.con,self.by,source[2])['used'],8)
        self.assertEqual(self.con.execute('SELECT count(*) FROM comparison_cycles').fetchone()[0],1)

    def test_supplier_offers_are_exclusive_unless_independence_is_recorded(self):
        source=self.incoming()
        self.incoming_award(self.con,source,1,self.f.key())
        other=self.incoming()
        with self.assertRaises(sqlite3.IntegrityError):self.incoming_award(self.con,other,1,self.f.key())
        independent=self.incoming(independent='supplier independently available lot reference 7')
        self.incoming_award(self.con,independent,10,self.f.key())
        self.assertNotEqual(rfq_identity.balance(self.con,self.by,independent[2])['group_id'],rfq_identity.balance(self.con,self.by,source[2])['group_id'])
        self.assertEqual(rfq_identity.balance(self.con,self.by,independent[2])['available'],0)

    def test_sql_contract_rejects_capacity_reset_and_unsealed_context_mutation(self):
        lot=self.lot()
        b=rfq_identity.balance(self.con,self.by,lot)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("INSERT INTO supplier_availability_changes(lot_id,group_id,mode,quantity,lot_ceiling,group_ceiling,verified,request_key,payload_hash,reason,user_id) VALUES(?,?,'initial',1000,1000,1000,1,'r1-illegal-reset','x','reset',?)",(lot,b['group_id'],self.by.id))
        source=self.incoming()
        award=self.incoming_award(self.con,source,1,self.f.key())
        cycle=self.con.execute('SELECT cycle_id FROM rfq_awards WHERE id=?',(award,)).fetchone()[0]
        for statement,args in (
            ('UPDATE supplier_quotes SET supplier_id=?',(self.f.sup[1],)),
            ('UPDATE supplier_quote_lots SET group_id=group_id',()),
            ('DELETE FROM comparison_matches WHERE cycle_id=?',(cycle,)),
            ('INSERT INTO comparison_offers VALUES(?,?)',(cycle,self.f.a)),
        ):
            with self.assertRaises(sqlite3.IntegrityError):self.con.execute(statement,args)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_context_rejects_revised_unselected_source(self):
        with transaction(self.con):
            data=rfq_awards.load_inputs(self.con,self.by,self.f.saved.request_id)
            cycle,_=rfq_identity.context(self.con,self.f.saved.request_id,self.f.saved.revision_id,data['offers'])
        revised=self.f.quote(self.f.sup[0],11000,22000,previous=self.f.a)
        self.assertNotEqual(revised,self.f.a)
        with self.assertRaises(sqlite3.IntegrityError),transaction(self.con):
            self.con.execute("INSERT INTO rfq_awards(request_id,rfq_revision_id,award_no,request_key,payload_hash,method,economic,payable,baskets_json,search_json,warnings_json,reason,user_id,cycle_id) "
                "VALUES(?,?,1,?,'fixture','manual',1,1,'[]','{}','[]','fixture',?,?)",
                (self.f.saved.request_id,self.f.saved.revision_id,self.f.key(),self.by.id,cycle))

    def test_context_rejects_capacity_change_after_comparison_even_with_enough_quantity(self):
        with transaction(self.con):
            data=rfq_awards.load_inputs(self.con,self.by,self.f.saved.request_id)
            cycle,_=rfq_identity.context(self.con,self.f.saved.request_id,self.f.saved.revision_id,data['offers'])
        lot=self.lot()
        b=rfq_identity.balance(self.con,self.by,lot)
        self.confirm(lot,'add',5)
        self.assertGreater(rfq_identity.balance(self.con,self.by,lot)['available'],b['available'])
        with self.assertRaises(sqlite3.IntegrityError),transaction(self.con):
            self.con.execute("INSERT INTO rfq_awards(request_id,rfq_revision_id,award_no,request_key,payload_hash,method,economic,payable,baskets_json,search_json,warnings_json,reason,user_id,cycle_id) "
                "VALUES(?,?,1,?,'fixture','manual',1,1,'[]','{}','[]','fixture',?,?)",
                (self.f.saved.request_id,self.f.saved.revision_id,self.f.key(),self.by.id,cycle))

    def test_received_and_returned_never_release_capacity_but_cancellation_does(self):
        from morv.infra import purchase_returns
        award = self.f.approve([(self.f.line_ids(self.f.a)[0],8)])
        line = rfq_awards.get_awards(self.con,self.by,self.f.saved.request_id)[0]['lines'][0]['id']
        result=rfq_purchase.convert(self.con,self.by,award_id=award.award_id,quote_id=self.f.a,request_key=self.f.key(),
            supplier_invoice_no='R1-delivery',invoice_date=self.f.today,received_date=self.f.today,receipts=[(line,3)])
        lot=self.lot()
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot)['used'],8)
        purchase_line=self.con.execute('SELECT id FROM purchase_lines WHERE invoice_id=?',(result.invoice.id,)).fetchone()[0]
        purchase_returns.post_return(self.con,self.by,request_key=self.f.key(),supplier_id=self.f.sup[0],
            lines=[purchase_returns.ReturnLine(purchase_line,1)],reason='return test',return_date=self.f.today)
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot)['used'],8)
        rfq_awards.cancel_award(self.con,self.by,award_id=award.award_id,request_key=self.f.key(),reason='cancel unreceived')
        b=rfq_identity.balance(self.con,self.by,lot)
        self.assertEqual((b['used'],b['available']),(3,7))

    def test_confirmation_is_non_posting_permission_checked_and_audit_atomic(self):
        lot=self.lot()
        tables=('journal_entries','journal_lines','purchase_invoices','purchase_lines','stock_lots','cost_layers','stock_movements')
        before={t:self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables}
        self.confirm(lot,'add',2)
        self.assertEqual(before,{t:self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables})
        with self.assertRaises(RfqError):
            rfq_identity.confirm(self.con,self.f.cashier,lot_id=lot,mode='add',quantity=2,expected_token=None,request_key=self.f.key(),reason='refuse')
        before=rfq_identity.balance(self.con,self.by,lot)
        with patch('morv.infra.rfq_identity.audit',side_effect=RuntimeError('audit write failed')):
            with self.assertRaises(RuntimeError):self.confirm(lot,'add',3)
        self.assertEqual(rfq_identity.balance(self.con,self.by,lot),before)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute('UPDATE supplier_availability_changes SET quantity=0')


class IdentityMigrationTest(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.AwardTest('test_best_complete_prices_on_server_and_has_no_accounting_side_effects')
        self.addCleanup(self.f.doCleanups)
        with patch('tests.test_rfq_awards.migrate',side_effect=lambda con:migrate(con,load_migrations()[:58])):
            self.f.setUp()
        self.con,self.by=self.f.con,self.f.admin
        self.migrations=load_migrations()[:59]
        self.assertEqual((self.migrations[-1].version,self.migrations[-1].name),(59,"supplier_offer_identity"))
        self.picks=self.f.full(self.f.b)
        self.args=dict(request_id=self.f.saved.request_id,expected_revision=self.f.saved.revision_id,expected_award=None,
            request_key='r1-legacy-approval',method='manual',picks=self.picks,reason='legacy fixture')
        self.award=rfq_awards.approve(self.con,self.by,**self.args)
        self.lines=rfq_awards.get_awards(self.con,self.by,self.f.saved.request_id)[0]['lines']
        self.convert_args=dict(award_id=self.award.award_id,quote_id=self.f.b,request_key='r1-legacy-convert',
            supplier_invoice_no='legacy receipt',invoice_date=self.f.today,received_date=self.f.today,
            receipts=[(self.lines[0]['id'],4),(self.lines[1]['id'],2)])
        self.posted=rfq_purchase.convert(self.con,self.by,**self.convert_args)

    @staticmethod
    def snapshot_order(table):
        # Financial seals use a composite primary key instead of a rowid.
        return 'kind,document_id' if table=='financial_document_shapes' else 'rowid'

    def snapshot(self):
        names=[r[0] for r in self.con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {t:(tuple(r[1] for r in self.con.execute(f'PRAGMA table_info({t})')),self.con.execute(f'SELECT * FROM {t} ORDER BY {self.snapshot_order(t)}').fetchall()) for t in names}

    def test_lossless_upgrade_preserves_receipts_hashes_ids_and_old_replay(self):
        before=self.snapshot()
        backups=[]
        def backup():
            dest=sqlite3.connect(':memory:')
            try:self.con.backup(dest);self.assertEqual(dest.execute('PRAGMA integrity_check').fetchall(),[('ok',)])
            finally:dest.close()
            backups.append(True)
        self.assertEqual(migrate(self.con,self.migrations,before_apply=backup),[59])
        self.assertEqual(backups,[True])
        for table,(cols,rows) in before.items():
            got=self.con.execute(f'SELECT {",".join(cols)} FROM {table} ORDER BY rowid').fetchall()
            self.assertEqual(got[:len(rows)] if table=='schema_migrations' else got,rows,table)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(self.con.execute('PRAGMA integrity_check').fetchall(),[('ok',)])
        self.assertTrue(rfq_awards.approve(self.con,self.by,**self.args).replayed)
        self.assertTrue(rfq_purchase.convert(self.con,self.by,**self.convert_args).invoice.replayed)
        self.assertEqual(migrate(self.con,self.migrations),[])
        lot=self.con.execute('SELECT lot_id FROM supplier_quote_lines WHERE id=?',(self.picks[0][0],)).fetchone()[0]
        self.assertFalse(rfq_identity.balance(self.con,self.by,lot)['verified'])
        with self.assertRaises(RfqError):
            rfq_identity.confirm(self.con,self.by,lot_id=lot,mode='add',quantity=2,expected_token=rfq_identity.balance(self.con,self.by,lot)['token'],request_key=self.f.key(),reason='ambiguous legacy')
        rest=[(ln['id'],ln['remaining']) for ln in rfq_awards.get_awards(self.con,self.by,self.f.saved.request_id)[0]['lines']]
        rfq_purchase.convert(self.con,self.by,**{**self.convert_args,'request_key':'r1-legacy-rest','supplier_invoice_no':'legacy remainder','receipts':rest})
        self.assertEqual(self.con.execute('SELECT sum(qty) FROM purchase_lines').fetchone()[0],15)
        # Exercise later upgrades separately, after proving the exact historical step.
        before_later=self.snapshot()
        self.assertEqual(migrate(self.con,load_migrations()[:67]),[m.version for m in load_migrations()[59:67]])
        for table,(cols,rows) in before_later.items():
            got=self.con.execute(f'SELECT {",".join(cols)} FROM {table} ORDER BY rowid').fetchall()
            self.assertEqual(got[:len(rows)] if table=='schema_migrations' else got,rows,table)
        before_personal=self.snapshot()
        self.assertEqual(migrate(self.con),[m.version for m in load_migrations()[67:]])
        for table,(cols,rows) in before_personal.items():
            got=self.con.execute(f'SELECT {",".join(cols)} FROM {table} ORDER BY {self.snapshot_order(table)}').fetchall()
            if table=='accounts':
                self.assertEqual([r for r in got if r[0] in ('1410','2360','4160','5170')],
                                 [('1410','مخزون البضاعة','14','asset','debit',1,1,1),
                                  ('2360','مستحقات المسؤولين','23','liability','credit',1,1,1),
                                  ('4160','مبيعات الإكسسوارات','41','revenue','credit',1,1,1),
                                  ('5170','تكلفة الإكسسوارات المباعة','51','expense','debit',1,1,1)])
                got=[r for r in got if r[0] not in ('2360','4160','5170')]
                got=[('1410','مخزون الإطارات والبطاريات',*r[2:]) if r[0]=='1410' else r for r in got]
            if table=='item_fields':
                # 0079 adds one field and relabels only the untouched default label of the origin field.
                self.assertEqual([r for r in got if r[1]=='brand_country'],
                                 [('common','brand_country','بلد العلامة','اليابان','text',None,1,0,0,0,0,15)])
                got=[r for r in got if r[1]!='brand_country']
                got=[(*r[:2],'بلد المنشأ','كوريا',*r[4:]) if r[1]=='origin' else r for r in got]
            self.assertEqual(got[:len(rows)] if table=='schema_migrations' else got,rows,table)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(self.con.execute('PRAGMA integrity_check').fetchall(),[('ok',)])
        self.assertEqual(migrate(self.con),[])

    def test_legacy_cancellation_survives_upgrade_replay_and_remaining_receipt(self):
        args=dict(award_id=self.award.award_id,request_key='r1-legacy-cancellation',
            reason='supplier cannot deliver two',lines=[(self.lines[0]['id'],2)])
        rfq_awards.cancel_award(self.con,self.by,**args)
        rfq.withdraw_quote(self.con,self.by,quote_id=self.f.a,request_key='r1-legacy-withdrawn',reason='withdraw unused alternative')
        before=self.snapshot()
        migrate(self.con,self.migrations)
        for table,(cols,rows) in before.items():
            if table=='schema_migrations':continue
            self.assertEqual(self.con.execute(f'SELECT {",".join(cols)} FROM {table} ORDER BY rowid').fetchall(),rows,table)
        self.assertTrue(rfq_awards.cancel_award(self.con,self.by,**args).replayed)
        current=rfq_awards.get_awards(self.con,self.by,self.f.saved.request_id)[0]['lines']
        self.assertEqual(sum(ln['remaining'] for ln in current),7)
        with self.assertRaises(RfqError):
            rfq_awards.cancel_award(self.con,self.by,**{**args,'request_key':'r1-reject-received','lines':[(current[0]['id'],7)]})
        rfq_purchase.convert(self.con,self.by,**{**self.convert_args,'request_key':'r1-after-cancel-receipt',
            'supplier_invoice_no':'after historic cancellation','receipts':[(ln['id'],ln['remaining']) for ln in current]})
        self.assertEqual(self.con.execute('SELECT sum(qty) FROM purchase_lines').fetchone()[0],13)
        self.assertEqual(self.con.execute('SELECT sum(qty) FROM rfq_award_cancellations').fetchone()[0],2)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(self.con.execute('PRAGMA integrity_check').fetchall(),[('ok',)])

    def test_historical_overcommit_and_revisions_are_retained_and_quarantined(self):
        rest=[(ln['id'],ln['remaining']) for ln in rfq_awards.get_awards(self.con,self.by,self.f.saved.request_id)[0]['lines']]
        rfq_purchase.convert(self.con,self.by,**{**self.convert_args,'request_key':'r1-before-rest','supplier_invoice_no':'before remainder','receipts':rest})
        again=rfq_awards.approve(self.con,self.by,**{**self.args,'expected_award':self.award.award_id,'request_key':'r1-overcommit-award'})
        lines=rfq_awards.get_awards(self.con,self.by,self.f.saved.request_id)[-1]['lines']
        rfq_purchase.convert(self.con,self.by,**{**self.convert_args,'award_id':again.award_id,'request_key':'r1-overcommit-receipt','supplier_invoice_no':'second full receipt','receipts':[(ln['id'],ln['qty']) for ln in lines]})
        self.f.quote(self.f.sup[1],9500,22000,previous=self.f.b)
        before=self.snapshot()
        migrate(self.con,self.migrations)
        for table,(cols,rows) in before.items():
            if table=='schema_migrations':continue
            self.assertEqual(self.con.execute(f'SELECT {",".join(cols)} FROM {table} ORDER BY rowid').fetchall(),rows,table)
        lot=self.con.execute('SELECT lot_id FROM supplier_quote_lines WHERE id=?',(self.picks[0][0],)).fetchone()[0]
        b=rfq_identity.balance(self.con,self.by,lot)
        self.assertEqual(b['used'],20)
        self.assertIsNone(b['available'])
        self.assertFalse(b['verified'])
        with self.assertRaises((RfqError,sqlite3.IntegrityError)):
            rfq_awards.approve(self.con,self.by,**{**self.args,'expected_award':again.award_id,'request_key':'r1-quarantined'})
        rfq_identity.confirm(self.con,self.by,lot_id=lot,mode='balance',quantity=2,expected_token=b['token'],request_key='r1-review-confirmed',reason='supplier confirmed free units after history review')
        b=rfq_identity.balance(self.con,self.by,lot)
        self.assertEqual((b['used'],b['lot_ceiling'],b['available']),(20,22,2))
        self.assertEqual(self.con.execute('PRAGMA integrity_check').fetchall(),[('ok',)])

    def test_foreign_key_check_failure_also_rolls_back_rebuild(self):
        before=self.snapshot()
        mig=self.migrations[-1]
        bad_sql=mig.sql+'\nINSERT INTO comparison_cycles(source_request_id) VALUES(-999);'
        bad=replace(mig,sql=bad_sql,checksum=hashlib.sha256(bad_sql.encode()).hexdigest())
        with self.assertRaisesRegex(MigrationError,'0059_supplier_offer_identity.*comparison_cycles'):
            migrate(self.con,[*self.migrations[:58],bad])
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.con.execute('PRAGMA foreign_keys').fetchone()[0],1)
        self.assertEqual(self.con.execute('PRAGMA integrity_check').fetchall(),[('ok',)])

    def test_backup_failure_does_not_start_rebuild(self):
        before=self.snapshot()
        def refuse():raise RuntimeError('verified backup unavailable')
        with self.assertRaises(RuntimeError):migrate(self.con,self.migrations,before_apply=refuse)
        self.assertEqual(self.snapshot(),before)

    def test_failure_after_rebuild_rolls_back_schema_rows_and_migration_record(self):
        before=self.snapshot()
        schema=self.con.execute('SELECT type,name,sql FROM sqlite_master ORDER BY name').fetchall()
        mig=self.migrations[-1]
        bad_sql=mig.sql+'\nSELECT * FROM r1_injected_missing_table;'
        bad=replace(mig,sql=bad_sql,checksum=hashlib.sha256(bad_sql.encode()).hexdigest())
        with self.assertRaisesRegex(MigrationError,'0059_supplier_offer_identity.*r1_injected_missing_table'):
            migrate(self.con,[*self.migrations[:58],bad])
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(self.con.execute('SELECT type,name,sql FROM sqlite_master ORDER BY name').fetchall(),schema)
        self.assertEqual(self.con.execute('PRAGMA foreign_keys').fetchone()[0],1)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(migrate(self.con,self.migrations),[59])
