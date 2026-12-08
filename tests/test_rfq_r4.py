"""Independent approvals receive atomically and export pinned single-supplier documents."""
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import sqlite3
import threading
import unittest

from morv.core.rfq import Discount, QuantityPrice, QuoteLine, QuoteTerms, RfqError
from morv.infra import rfq, rfq_awards, rfq_documents, rfq_prices, rfq_purchase, settings, users
from tests import test_rfq_comparison as fixtures


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ComparisonTest('test_no_fake_request_no_financial_writes_and_exact_replay')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.by = self.f.con, self.f.by
        self.award = self.f.approve(self.f.load()).award_id
        self.quote = self.f.a.revision_id
        self.line = self.con.execute('SELECT id FROM rfq_award_lines WHERE award_id=?', (self.award,)).fetchone()[0]

    def args(self, qty=2, **changes):
        today = date.today().isoformat()
        args = dict(award_id=self.award, quote_id=self.quote, request_key=self.f.f.f.key(),
            supplier_invoice_no=self.f.f.f.key(), invoice_date=today, received_date=today,
            receipts=((self.line, qty),))
        args.update(changes)
        return args

    def preview(self, qty=2):
        return rfq_purchase.preview(self.con, self.by, award_id=self.award,
            quote_id=self.quote, receipts=((self.line, qty),))

    def snapshot(self):
        tables = ('purchase_invoices','purchase_lines','purchase_rfq_links','journal_entries',
                  'journal_lines','stock_lots','cost_layers','stock_movements','audit_log')
        return {t:self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables}

    def assert_financial_lines_match_invoice(self, preview, invoice_id):
        lines = self.con.execute(
            'SELECT k.award_line_id,p.qty,p.dot,p.unit_cost,p.line_discount,p.invoice_share,p.freight_share,'
            'p.tax_amount,p.deductible_tax_amount,c.cost_total FROM purchase_lines p '
            'JOIN purchase_rfq_links k ON k.purchase_line_id=p.id '
            'JOIN cost_layers c ON c.purchase_line_id=p.id WHERE p.invoice_id=? ORDER BY p.line_no',
            (invoice_id,)).fetchall()
        details = preview['financial_lines']
        self.assertEqual([tuple(row) for row in lines],
                         [(r.owner,r.qty,r.dot,r.unit_price,r.line_discount,r.invoice_share,r.freight_share,
                           r.tax,r.deductible_tax,r.economic) for r in details])
        for key in ('economic','payable','tax','deductible_tax'):
            self.assertEqual(sum(getattr(r,key) for r in details), preview[key])
        self.assertEqual(sum(r.invoice_share for r in details), preview['discount'])
        self.assertEqual(sum(r.freight_share for r in details), preview['freight'])

    def test_preview_is_read_only_matches_invoice_and_replay_survives_new_consumption(self):
        before = self.snapshot()
        p = self.preview()
        self.assertEqual(self.snapshot(), before)
        args = self.args(expected_preview=p['token'])
        posted = rfq_purchase.convert(self.con, self.by, **args)
        self.assertEqual(posted.invoice.total, p['payable'])
        self.assert_financial_lines_match_invoice(p, posted.invoice.id)
        rfq_purchase.convert(self.con, self.by, **self.args())
        again = rfq_purchase.convert(self.con, self.by, **args)
        self.assertTrue(again.invoice.replayed)
        self.assertEqual(again.invoice.id, posted.invoice.id)
        self.assertEqual(rfq_purchase.receivable(self.con, self.by, self.award), [])
        self.assertEqual(self.con.execute('SELECT sum(debit)-sum(credit) FROM journal_lines').fetchone()[0], 0)
        points = rfq_prices.history(self.con, self.by, source='invoice')
        self.assertEqual(len(points), 2)
        self.assertTrue(all(p.status == 'من اعتماد عروض' for p in points))

    def test_changed_consumption_refuses_stale_preview_even_if_quantity_still_fits(self):
        p = self.preview(1)
        rfq_purchase.convert(self.con, self.by, **self.args(qty=1))
        before = self.snapshot()
        with self.assertRaisesRegex(RfqError, 'تغير الاستلام'):
            rfq_purchase.convert(self.con, self.by, **self.args(qty=1, expected_preview=p['token']))
        self.assertEqual(before, self.snapshot())

    def test_link_insert_failure_rolls_back_invoice_ledger_stock_and_retry(self):
        p = self.preview()
        args = self.args(expected_preview=p['token'])
        before = self.snapshot()
        self.con.execute("CREATE TEMP TRIGGER fail_receipt BEFORE INSERT ON purchase_rfq_links "
                         "BEGIN SELECT RAISE(ABORT,'test link failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            rfq_purchase.convert(self.con, self.by, **args)
        self.assertEqual(before, self.snapshot())
        self.con.execute('DROP TRIGGER fail_receipt')
        self.assertFalse(rfq_purchase.convert(self.con, self.by, **args).invoice.replayed)

    def test_cancelled_remaining_and_revoked_post_permission_do_not_allow_replay(self):
        args = self.args()
        rfq_purchase.convert(self.con, self.by, **args)
        rfq_awards.cancel_award(self.con, self.by, award_id=self.award,
            request_key=self.f.f.f.key(), reason='supplier cancelled balance')
        before = self.snapshot()
        with self.assertRaises(RfqError):
            rfq_purchase.convert(self.con, self.by, **self.args(qty=1))
        self.assertEqual(before, self.snapshot())
        cashier = self.f.f.f.cashier
        users.set_permission(self.con, self.by, cashier.id, 'purchases.rfq.view', True)
        users.set_permission(self.con, self.by, cashier.id, 'purchases.post', True)
        self.assertTrue(rfq_purchase.convert(self.con, cashier, **args).invoice.replayed)
        users.set_permission(self.con, self.by, cashier.id, 'purchases.post', False)
        with self.assertRaises(ValueError):
            rfq_purchase.convert(self.con, cashier, **args)

    def test_mixed_supplier_plan_receives_both_bases_without_settings_change(self):
        from morv.infra import rfq_comparison
        settings.put(self.con,'tax.enabled','1')
        sources = [rfq.save_quote(self.con,self.by,**self.f.f.args(
            supplier_id=self.f.f.f.suppliers[index],independence_reference=f'mixed confirmed stock {index}',
            reference=f'MIXED-{index}',terms=QuoteTerms(price_mode=mode),
            lines=(replace(rfq.get_quote(self.con,self.by,self.quote)['lines'][0],
                unit_price=10000,tax_rate_bp=1400 if index==0 else None,
                deductible=True if index==0 else None),)))
            for index,mode in enumerate(('exclusive','none'))]
        selection=tuple((q.offer_id,q.revision_id) for q in sources)
        data=rfq_comparison.load(self.con,self.by,selection,self.f.needs)
        before=self.snapshot()
        award=rfq_comparison.approve(self.con,self.by,selection=selection,needs=self.f.needs,
            expected_token=data.token,request_key=self.f.f.f.key(),method='manual',
            picks=tuple((offer.line_ids[0],2) for offer in data.offers),reason='mixed suppliers')
        for table in ('purchase_invoices','purchase_lines','stock_lots','journal_entries','journal_lines'):
            self.assertEqual(before[table],self.snapshot()[table])
        total=0
        for basket in rfq_purchase.receivable(self.con,self.by,award.award_id):
            line=basket['lines'][0]['id']
            for qty in (1,1):
                receipt=((line,qty),)
                preview=rfq_purchase.preview(self.con,self.by,award_id=award.award_id,
                    quote_id=basket['quote_id'],receipts=receipt)
                invoice=rfq_purchase.convert(self.con,self.by,**self.args(award_id=award.award_id,
                    quote_id=basket['quote_id'],receipts=receipt,expected_preview=preview['token'])).invoice
                self.assertEqual(invoice.total,preview['payable'])
                total+=invoice.total
        self.assertEqual(total,42800)
        self.assertEqual(rfq_purchase.receivable(self.con,self.by,award.award_id),[])
        self.assertEqual(self.con.execute('SELECT sum(tax_total),sum(total) FROM purchase_invoices').fetchone(),
                         (2800,42800))
        self.assertEqual(self.con.execute('SELECT sum(qty_received) FROM stock_lots').fetchone()[0],4)
        self.assertEqual(self.con.execute('SELECT sum(debit)-sum(credit) FROM journal_lines').fetchone()[0],0)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(settings.get(self.con,'tax.enabled','0'),'1')

    def test_non_taxed_receipt_with_vat_enabled_posts_zero_vat_and_keeps_setting(self):
        settings.put(self.con, 'tax.enabled', '1')
        before = self.snapshot()
        p = self.preview()
        self.assertEqual(before, self.snapshot())
        self.assertEqual((p['payable'],p['tax'],p['deductible_tax']),(25000,0,0))
        posted = rfq_purchase.convert(self.con,self.by,**self.args(expected_preview=p['token']))
        self.assertEqual(posted.invoice.total,25000)
        self.assertEqual(self.con.execute('SELECT tax_total FROM purchase_invoices WHERE id=?',
                                        (posted.invoice.id,)).fetchone()[0],0)
        self.assertEqual(settings.get(self.con,'tax.enabled','0'),'1')
        self.assertEqual(self.con.execute('SELECT sum(debit)-sum(credit) FROM journal_lines').fetchone()[0],0)
        self.assertEqual(rfq_prices.history(self.con,self.by,source='invoice')[0].basis,'بلا ضريبة')
        self.assertEqual(rfq_purchase.receivable(self.con,self.by,self.award)[0]['lines'][0]['remaining'],2)

    def test_revision_and_withdrawal_do_not_reprice_an_approved_receipt_or_document(self):
        original = rfq.get_quote(self.con, self.by, self.quote)
        pinned = rfq_documents.offer_table(self.con, self.by, self.f.a.offer_id, revision_id=self.quote)
        new = rfq.save_quote(self.con, self.by, **self.f.f.args(offer_id=self.f.a.offer_id,
            expected_quote=self.quote, reason='changed price',
            lines=(replace(original['lines'][0],unit_price=20000),)))
        rfq.withdraw_quote(self.con, self.by, quote_id=new.revision_id,
            request_key=self.f.f.f.key(), reason='withdraw revised quote')
        self.assertEqual(rfq_documents.offer_table(self.con, self.by, self.f.a.offer_id,
            revision_id=self.quote), pinned)
        self.assertEqual(rfq_purchase.convert(self.con, self.by, **self.args(qty=4)).invoice.total, 50000)

    def test_documents_are_read_only_source_scoped_and_record_partial_receipts(self):
        before = self.snapshot()
        table = rfq_documents.award_table(self.con, self.by, award_id=self.award, quote_id=self.quote)
        self.assertEqual(len(table.rows), 1)
        self.assertEqual(table.rows[0][1][2:6], (4,0,0,4))
        self.assertNotIn('Supplier 1', table.subtitle)
        self.assertEqual(before, self.snapshot())
        posted = rfq_purchase.convert(self.con, self.by, **self.args())
        after = rfq_documents.award_table(self.con, self.by, award_id=self.award, quote_id=self.quote)
        self.assertEqual(after.rows[0][1][2:6], (4,2,0,2))
        self.assertIn(posted.invoice.number, after.subtitle)
        for action in (lambda:rfq_documents.offer_table(self.con, self.f.f.f.cashier, self.f.a.offer_id),
                lambda:rfq_documents.award_sources(self.con, None, self.award),
                lambda:rfq_documents.award_table(self.con, self.by, award_id=self.award,
                    quote_id=self.f.b.revision_id)):
            with self.assertRaises(RfqError):action()

    def test_independent_terms_refuse_due_basis_change_and_split_tiers_without_duplicated_shares(self):
        terms = QuoteTerms(price_mode='none', payment_days=30, payment_from='invoice_date',
            freight_amount=101, invoice_discount=Discount('amount',99))
        quote = rfq.save_quote(self.con, self.by, **self.f.f.args(terms=terms,
            independence_reference='physically separate delivery',
            lines=(replace(rfq.get_quote(self.con,self.by,self.quote)['lines'][0],
                tier_mode='graduated',tiers=(QuantityPrice(3,12000),)),)))
        from morv.infra import rfq_comparison
        selection = ((quote.offer_id,quote.revision_id), (self.f.b.offer_id,self.f.b.revision_id))
        needs = ((self.f.f.f.items[0],4,None),)
        data = rfq_comparison.load(self.con,self.by,selection,needs)
        award = rfq_comparison.approve(self.con,self.by,selection=selection,needs=needs,
            expected_token=data.token,request_key=self.f.f.f.key(),method='manual',
            picks=((next(o for o in data.offers if o.quote_id == quote.revision_id).line_ids[0],4),),reason='independent purchase')
        self.award, self.quote = award.award_id, quote.revision_id
        self.line = self.con.execute('SELECT id FROM rfq_award_lines WHERE award_id=?',(self.award,)).fetchone()[0]
        received = date.today() - timedelta(days=2)
        before = self.snapshot()
        with self.assertRaisesRegex(RfqError, 'اختلاف التاريخين'):
            rfq_purchase.convert(self.con,self.by,**self.args(qty=1,received_date=received.isoformat()))
        self.assertEqual(self.snapshot(),before)
        totals = []
        for qty in (1,2,1):
            p = self.preview(qty)
            result = rfq_purchase.convert(self.con,self.by,**self.args(qty=qty,
                expected_preview=p['token']))
            self.assert_financial_lines_match_invoice(p, result.invoice.id)
            totals.append(result.invoice.total)
        self.assertEqual(sum(totals), rfq_purchase._basket(self.con,self.award,self.quote)['price'].payable)
        rows = self.con.execute('SELECT due_date,payment_days_snapshot FROM purchase_invoices').fetchall()
        self.assertEqual(rows, [((date.today()+timedelta(days=30)).isoformat(),30)]*3)
        self.assertEqual(self.con.execute('SELECT sum(freight_amount),sum(invoice_discount) FROM purchase_invoices').fetchone(),(101,99))
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(self.con.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def test_concurrent_deliveries_use_separate_connections_and_only_one_can_consume_the_balance(self):
        from morv.infra.db.connection import open_db
        path = self.con.execute('PRAGMA database_list').fetchone()[2]
        token = self.preview(3)['token']
        barrier = threading.Barrier(2)
        args = [self.args(qty=3,expected_preview=token) for _ in range(2)]

        def post(index):
            con = open_db(path)
            try:
                barrier.wait(timeout=10)
                try:
                    rfq_purchase.convert(con,self.by,**args[index])
                    return True
                except RfqError:
                    return False
            finally:
                con.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(post,range(2)))
        self.assertEqual(sorted(results),[False,True])
        self.assertEqual(self.con.execute('SELECT count(*) FROM purchase_invoices').fetchone()[0],1)
        self.assertEqual(rfq_purchase.receivable(self.con,self.by,self.award)[0]['lines'][0]['remaining'],1)

    def test_two_independent_offers_of_same_supplier_keep_separate_baskets_and_documents(self):
        from morv.infra import rfq_comparison
        sources = [rfq.save_quote(self.con,self.by,**self.f.f.args(
            reference=f'PRIVATE-{i}',independence_reference=f'physical stock {i}',
            terms=QuoteTerms(price_mode='none',freight_amount=101+i*100))) for i in range(2)]
        selection = tuple((q.offer_id,q.revision_id) for q in sources)
        data = rfq_comparison.load(self.con,self.by,selection,self.f.needs)
        award = rfq_comparison.approve(self.con,self.by,selection=selection,needs=self.f.needs,
            expected_token=data.token,request_key=self.f.f.f.key(),method='manual',
            picks=tuple((o.line_ids[0],2) for o in data.offers),reason='independent supplier stocks')
        baskets = rfq_purchase.receivable(self.con,self.by,award.award_id)
        self.assertEqual(len(baskets),2)
        self.assertEqual(len({b['reference'] for b in baskets}),2)
        self.assertEqual(len({b['supplier'] for b in baskets}),1)
        for index,basket in enumerate(baskets):
            table = rfq_documents.award_table(self.con,self.by,award_id=award.award_id,quote_id=basket['quote_id'])
            self.assertNotIn(f'PRIVATE-{1-index}',table.subtitle)
            rfq_purchase.convert(self.con,self.by,**self.args(award_id=award.award_id,
                quote_id=basket['quote_id'],receipts=((basket['lines'][0]['id'],2),)))
        self.assertEqual(self.con.execute('SELECT count(*) FROM purchase_invoices').fetchone()[0],2)
        self.assertEqual(self.con.execute('SELECT sum(freight_amount) FROM purchase_invoices').fetchone()[0],302)

    def graduated_demo_award(self):
        """The two-item, mixed-deductibility owner-device example, with real approval."""
        from morv.infra import rfq_comparison
        settings.put(self.con, 'tax.enabled', '1')
        item_a, item_b = self.f.f.f.items[:2]
        quote = rfq.save_quote(self.con, self.by, **self.f.f.args(
            supplier_id=self.f.f.f.suppliers[2], reference='F1-GRADUATED',
            independence_reference='F1 owner sample separate physical stock',
            terms=QuoteTerms(price_mode='exclusive', freight_amount=15000, freight_taxable=True,
                             invoice_discount=Discount('percent', 500), payment_days=30),
            lines=(QuoteLine(None, 'tier-a', 10, 320000, offered_item_id=item_a, dot='2324',
                             conformity='match', tax_rate_bp=1400, deductible=True,
                             discount=Discount('amount', 10000), tier_mode='graduated',
                             tiers=(QuantityPrice(5, 300000),)),
                   QuoteLine(None, 'tier-b', 6, 280000, offered_item_id=item_b, dot='2424',
                             conformity='match', tax_rate_bp=1400, deductible=False))))
        selection = ((quote.offer_id, quote.revision_id),)
        needs = ((item_a, 8, None), (item_b, 4, None))
        data = rfq_comparison.load(self.con, self.by, selection, needs)
        chosen = data.offers[0]
        award = rfq_comparison.approve(self.con, self.by, selection=selection, needs=needs,
            expected_token=data.token, request_key=self.f.f.f.key(), method='manual',
            picks=tuple(zip(chosen.line_ids, (8, 4), strict=True)), reason='owner sample')
        self.award, self.quote = award.award_id, quote.revision_id
        basket, = rfq_purchase.receivable(self.con, self.by, self.award)
        return tuple(line['id'] for line in basket['lines'])

    def test_graduated_partial_receipts_reconcile_owner_sample(self):
        first, second = self.graduated_demo_award()
        totals = []
        for receipts, expected in (
                (((first, 3), (second, 3)), (1953759, 1826069, 239935, 89806, 7500, 1921398, 32361)),
                (((first, 5), (second, 1)), (1951310, 1749091, 239634, 89694, 7500, 1983672, -32362))):
            before = self.snapshot()
            p = rfq_purchase.preview(self.con, self.by, award_id=self.award,
                                     quote_id=self.quote, receipts=receipts)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(p['approved_payable'], 3905070)
            self.assertEqual(tuple(p[key] for key in ('payable', 'economic', 'tax', 'discount',
                                                       'freight', 'approved_delivery', 'difference')), expected)
            posted = rfq_purchase.convert(self.con, self.by, **self.args(
                receipts=receipts, expected_preview=p['token']))
            self.assertEqual(posted.invoice.total, p['payable'])
            self.assert_financial_lines_match_invoice(p, posted.invoice.id)
            totals.append(posted.invoice.total)
        self.assertEqual(totals, [1953759, 1951310])
        self.assertEqual(sum(totals), 3905069)
        self.assertEqual(rfq_purchase.receivable(self.con, self.by, self.award), [])
        self.assertEqual(self.con.execute(
            'SELECT sum(qty),sum(line_discount),sum(invoice_share),sum(freight_share) FROM purchase_lines'
        ).fetchone(), (12, 10000, 179500, 15000))
        self.assertEqual(self.con.execute(
            'SELECT sum(debit)-sum(credit) FROM journal_lines').fetchone()[0], 0)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_vat_preview_matches_actual_partial_invoice_with_explicit_rounding_difference(self):
        from morv.infra import rfq_comparison
        settings.put(self.con,'tax.enabled','1')
        for mode in ('exclusive','inclusive'):
            with self.subTest(mode=mode):
                sources = [rfq.save_quote(self.con,self.by,**self.f.f.args(
                    independence_reference=f'tax stock {mode}-{i}',reference=f'TAX-{mode}-{i}',
                    terms=QuoteTerms(price_mode=mode,freight_amount=103,freight_taxable=True),
                    lines=(replace(rfq.get_quote(self.con,self.by,self.quote)['lines'][0],
                        unit_price=10001,tax_rate_bp=1400,deductible=True),))) for i in range(2)]
                selection=tuple((q.offer_id,q.revision_id) for q in sources)
                data=rfq_comparison.load(self.con,self.by,selection,self.f.needs)
                chosen=data.offers[0]
                award=rfq_comparison.approve(self.con,self.by,selection=selection,needs=self.f.needs,
                    expected_token=data.token,request_key=self.f.f.f.key(),method='manual',
                    picks=((chosen.line_ids[0],4),),reason='taxed partial receipt')
                self.award,self.quote=award.award_id,chosen.quote_id
                self.line=self.con.execute('SELECT id FROM rfq_award_lines WHERE award_id=?',(self.award,)).fetchone()[0]
                settings.put(self.con,'tax.enabled','0')
                before=self.snapshot()
                with self.assertRaisesRegex(RfqError,'أساس ضريبة'):
                    self.preview(1)
                with self.assertRaisesRegex(RfqError,'أساس ضريبة'):
                    rfq_purchase.convert(self.con,self.by,**self.args(qty=1))
                self.assertEqual(self.snapshot(),before)
                settings.put(self.con,'tax.enabled','1')
                p=self.preview(1)
                posted=rfq_purchase.convert(self.con,self.by,**self.args(qty=1,expected_preview=p['token']))
                self.assertEqual(posted.invoice.total,p['payable'])
                self.assert_financial_lines_match_invoice(p, posted.invoice.id)
                self.assertEqual(p['payable']-p['approved_delivery'],p['difference'])
                self.assertGreater(p['tax'],0)
                self.assertEqual(self.con.execute('SELECT sum(debit)-sum(credit) FROM journal_lines').fetchone()[0],0)
