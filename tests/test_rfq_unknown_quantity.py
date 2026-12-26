"""Unknown supplier quantities preserve prices without inventing stock or financial totals."""
from dataclasses import asdict, replace
import json
import unittest
from unittest.mock import patch

from morv.core.rfq import QuoteLine, QuoteTerms, RfqError, decode_line, encode
from morv.core.rfq_decide import cells_and_eligible
from morv.infra import rfq, rfq_comparison, rfq_documents, rfq_identity, rfq_prices, supplier_offers
from tests import test_supplier_offers as fixtures


class UnknownSupplierQuantityTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.SupplierOffersTest('test_standalone_save_replay_multiple_offers_and_no_fake_request_or_posting')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.by = self.f.con, self.f.by
        self.item = self.f.f.items[0]
        self.line = QuoteLine(None, 'unknown', 0, 270000, offered_item_id=self.item, quantity_known=False)

    def save(self, line=None, **kw):
        args = self.f.args(lines=(line or self.line,), **kw)
        return rfq.save_quote(self.con, self.by, **args)

    def details(self, offer):
        return supplier_offers.get_offer(self.con, self.by, offer.offer_id)['line_details'][0]

    def comparison(self, *offers, advisory=False):
        return rfq_comparison.load(self.con, self.by,
            tuple(sorted((o.offer_id, o.revision_id) for o in offers)),
            ((self.item, 1, None),), advisory=advisory)

    def test_zero_and_unknown_validation_and_legacy_encoding(self):
        known = replace(self.line, quantity_known=True)
        previous = asdict(known)
        previous.pop('quantity_known')
        legacy = json.dumps(previous, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        self.assertEqual(encode(known), legacy)
        self.assertEqual(decode_line(legacy), known)
        self.assertEqual(decode_line(encode(self.line)), self.line)
        self.assertNotEqual(encode(known), encode(self.line))
        for bad in (replace(self.line, available_qty=5), replace(self.line, quantity_known=0)):
            with self.assertRaises(RfqError):
                bad.validate()
        args = self.f.args(lines=(known,))
        old_digest = rfq._hash('incoming', args['supplier_id'], args['reference'], args['issued'], args['expires'],
            asdict(args['terms']), [previous], None, '', None, None)
        saved = rfq.save_quote(self.con, self.by, **args)
        self.assertEqual(self.con.execute('SELECT payload_hash FROM supplier_quote_revisions WHERE id=?',
                         (saved.revision_id,)).fetchone()[0], old_digest)
        self.assertTrue(rfq.save_quote(self.con, self.by, **args).replayed)

    def test_unknown_first_does_not_poison_known_stock_and_reverse_order(self):
        tables = ('journal_entries', 'journal_lines', 'stock_lots', 'stock_movements', 'cost_layers',
                  'purchase_invoices', 'purchase_lines', 'rfq_awards')
        before = {t: self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables}
        for index, order in enumerate((False, True)):
            supplier = self.f.f.suppliers[index]
            known = replace(self.line, available_qty=7, quantity_known=True, lot_key='known')
            if order:
                first, second = self.save(known, supplier_id=supplier), self.save(supplier_id=supplier)
                saved, unknown = first, second
            else:
                first, second = self.save(supplier_id=supplier), self.save(known, supplier_id=supplier)
                unknown, saved = first, second
            unknown_lot, known_lot = self.details(unknown)['lot_id'], self.details(saved)['lot_id']
            self.assertEqual(self.con.execute('SELECT count(*) FROM supplier_availability_changes WHERE lot_id=?',
                             (unknown_lot,)).fetchone()[0], 0)
            self.assertIsNone(rfq_identity.balance(self.con, self.by, unknown_lot)['available'])
            self.assertEqual(rfq_identity.balance(self.con, self.by, known_lot)['available'], 7)
            for advisory in (False, True):
                data = self.comparison(unknown, saved, advisory=advisory)
                raw = next(s for s in data.sources.values() if s['lot'] == unknown_lot)
                self.assertEqual(raw['line'].unit_price, 270000)
                self.assertFalse(raw['verified'])
                self.assertEqual(raw['available'], 0)
                _, eligible = cells_and_eligible(data)
                self.assertEqual(len(eligible), 1)
        self.assertEqual(before, {t: self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables})

    def test_confirm_unknown_revision_conflict_replay_and_known_to_unknown(self):
        first = self.save()
        detail = self.details(first)
        lot, token = detail['lot_id'], detail['balance']['token']
        self.assertEqual(token, (None, 0, 0))
        known = replace(self.line, quantity_known=True, available_qty=5)
        kwargs = dict(offer_id=first.offer_id, expected_quote=first.revision_id)
        with self.assertRaisesRegex(RfqError, 'أكد الكمية'):
            self.save(known, **kwargs)
        with self.assertRaisesRegex(RfqError, 'إصدار جديد'):
            rfq_identity.confirm(self.con, self.by, lot_id=lot, mode='balance', quantity=5,
                                 expected_token=token, request_key=self.f.f.key(), reason='Supplier agreed',
                                 expected_revision=first.revision_id)
        # Another known offer changes the shared group token: the old confirmation must fail.
        second = self.save(replace(known, lot_key='other', available_qty=10))
        args = self.f.args(lines=(known,), availability_updates=((lot, token, 5),), **kwargs)
        with self.assertRaises(RfqError):
            rfq.save_quote(self.con, self.by, **args)
        self.assertEqual(supplier_offers.get_offer(self.con, self.by, first.offer_id)['id'], first.revision_id)
        token = rfq_identity.balance(self.con, self.by, lot)['token']
        args['availability_updates'] = ((lot, token, 5),)
        with patch('morv.infra.rfq.audit', side_effect=ValueError('audit failed')):
            with self.assertRaises(ValueError):
                rfq.save_quote(self.con, self.by, **args)
        self.assertEqual(rfq_identity.balance(self.con, self.by, lot)['token'], token)
        saved = rfq.save_quote(self.con, self.by, **args)
        self.assertTrue(rfq.save_quote(self.con, self.by, **args).replayed)
        balance = rfq_identity.balance(self.con, self.by, lot)
        self.assertEqual(balance['available'], 5)
        second_balance = rfq_identity.balance(self.con, self.by, self.details(second)['lot_id'])
        self.assertEqual(second_balance['available'], 5)
        revised = self.save(offer_id=saved.offer_id, expected_quote=saved.revision_id)
        self.assertEqual(balance, rfq_identity.balance(self.con, self.by, lot))
        self.assertFalse(rfq.get_quote(self.con, self.by, revised.revision_id)['lines'][0].quantity_known)
        self.assertTrue(rfq.get_quote(self.con, self.by, saved.revision_id)['lines'][0].quantity_known)
        data = self.comparison(revised)
        with self.assertRaises(RfqError):
            rfq_comparison.approve(self.con, self.by, selection=data.selection, needs=((self.item, 1, None),),
                expected_token=data.token, request_key=self.f.f.key(), method='manual',
                picks=((data.offers[0].line_ids[0], 1),), reason='invalid')
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_mixed_offer_preserves_known_line_planning_and_unknown_total(self):
        known = replace(self.line, lot_key='known', quantity_known=True, available_qty=4)
        saved = rfq.save_quote(self.con, self.by, **self.f.args(lines=(self.line, known)))
        quote = supplier_offers.get_offer(self.con, self.by, saved.offer_id)
        self.assertIsNone(quote['line_details'][0]['balance']['available'])
        self.assertEqual(quote['line_details'][1]['balance']['available'], 4)
        row = supplier_offers.list_offers(self.con, self.by)[0]
        self.assertIsNone(row[10])
        self.assertIsNone(row[-1])
        data = self.comparison(saved)
        award = rfq_comparison.approve(self.con, self.by, selection=data.selection, needs=((self.item, 1, None),),
            expected_token=data.token, request_key=self.f.f.key(), method='manual',
            picks=((data.offers[0].line_ids[1], 1),), reason='known lot')
        self.assertGreater(award.award_id, 0)
        self.assertEqual(supplier_offers.commitment_totals(self.con, self.by, saved.offer_id)['approved'], 1)
        self.assertEqual(self.con.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_reports_and_duplicate_warning_distinguish_missing_from_zero(self):
        known = replace(self.line, lot_key='new', quantity_known=True)
        first = self.save()
        other = self.save(known)
        rows = {r[0]:r for r in supplier_offers.list_offers(self.con, self.by)}
        self.assertIsNone(rows[first.offer_id][10])
        self.assertEqual(rows[other.offer_id][10], 0)
        self.assertIsNone(rows[first.offer_id][-1])
        self.assertIsNone(supplier_offers.reuse_items(self.con, self.by, first.offer_id, first.revision_id)[0][2])
        points = rfq_prices.history(self.con, self.by, item_id=self.item, source='quote')
        self.assertEqual({p.qty for p in points}, {None, 0})
        self.assertEqual({p.unit_price for p in points}, {270000})
        table = rfq_documents.offer_table(self.con, self.by, first.offer_id)
        self.assertEqual(table.rows[0][1][1], 'غير محددة')
        _, _, external = rfq_documents.external_offer(self.con, self.by, first.offer_id, first.revision_id)
        self.assertIn(('إجمالي الكمية المعروضة', 'غير محددة'), external.totals)
        self.assertIn(('الإجمالي التقديري', 'غير مكتمل'), external.totals)
        self.assertEqual(external.rows[0][1][2], 'غير محددة')
        self.assertIsNone(external.rows[0][1][-1])
        terms = QuoteTerms(price_mode='none')
        duplicate = supplier_offers.duplicate_candidates(self.con, self.by, self.f.f.suppliers[0],
            terms, (replace(self.line, lot_key='random-new-key'),))
        self.assertEqual(duplicate, ((first.offer_id, first.revision_id, 'IN-100'),))
        self.assertEqual(supplier_offers.duplicate_candidates(self.con, self.by, self.f.f.suppliers[0],
            terms, (self.line,), exclude_offer_id=first.offer_id), ())

    def test_unknown_commercial_key_cannot_be_confirmed_by_changing_identity(self):
        for supplier, identity in zip(self.f.f.suppliers[:2], (
                {'dot': '2026'}, {'offered_item_id': self.f.f.items[1]}), strict=True):
            with self.subTest(identity=identity):
                first = self.save(supplier_id=supplier)
                old_lot = self.details(first)['lot_id']
                known = replace(self.line, quantity_known=True, available_qty=5, **identity)
                kwargs = dict(supplier_id=supplier, offer_id=first.offer_id, expected_quote=first.revision_id)
                tables = ('supplier_availability_groups', 'supplier_quote_lots', 'supplier_availability_changes',
                          'supplier_quote_revisions', 'supplier_quote_lines', 'audit_log')
                snapshot = {t: self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables}
                with self.assertRaisesRegex(RfqError, 'احفظ تغيير هوية السطر'):
                    self.save(known, **kwargs)
                with self.assertRaisesRegex(RfqError, 'احفظ تغيير هوية السطر'):
                    self.save(known, availability_updates=((old_lot, self.details(first)['balance']['token'], 5),),
                              **kwargs)
                self.assertEqual(snapshot, {t: self.con.execute(f'SELECT * FROM {t}').fetchall() for t in tables})
                corrected = self.save(replace(self.line, **identity), **kwargs)
                detail = self.details(corrected)
                new_lot, balance = detail['lot_id'], detail['balance']
                self.assertNotEqual(new_lot, old_lot)
                self.assertFalse(balance['verified'])
                kwargs['expected_quote'] = corrected.revision_id
                with self.assertRaisesRegex(RfqError, 'أكد الكمية'):
                    self.save(known, **kwargs)
                confirmed = self.save(known, availability_updates=((new_lot, balance['token'], 5),), **kwargs)
                self.assertEqual(self.details(confirmed)['balance']['available'], 5)
                unknown_again = self.save(replace(self.line, **identity), supplier_id=supplier,
                                          offer_id=first.offer_id, expected_quote=confirmed.revision_id)
                with self.assertRaisesRegex(RfqError, 'احفظ تغيير هوية السطر'):
                    self.save(replace(self.line, quantity_known=True, available_qty=6), supplier_id=supplier,
                              offer_id=first.offer_id, expected_quote=unknown_again.revision_id)

    def test_removed_unknown_key_cannot_be_reintroduced_as_known_with_new_identity(self):
        first = self.save()
        independent = replace(self.line, lot_key='other', quantity_known=True, available_qty=3)
        second = self.save(independent, offer_id=first.offer_id, expected_quote=first.revision_id)
        known = replace(self.line, dot='2026', quantity_known=True, available_qty=5)
        with self.assertRaisesRegex(RfqError, 'احفظ تغيير هوية السطر'):
            self.save(known, offer_id=first.offer_id, expected_quote=second.revision_id)
        self.assertEqual(supplier_offers.get_offer(self.con, self.by, first.offer_id)['id'], second.revision_id)

    def test_document_does_not_price_unmodeled_terms(self):
        known = replace(self.line, quantity_known=True, available_qty=3)
        terms = QuoteTerms(price_mode='none', unmodeled_conditions='2500 كاش 2700 اجل')
        saved = self.save(known, terms=terms)
        self.assertIsNone(supplier_offers.offer_total((known,), terms))
        table = rfq_documents.offer_table(self.con, self.by, saved.offer_id)
        self.assertIn('الإجمالي غير مكتمل', table.subtitle)
        self.assertNotIn('8,100.00', table.subtitle)
        self.assertIn(terms.unmodeled_conditions, table.subtitle)
        self.assertIn('2,700.00', table.rows[0][1])
        resolved = self.save(known, terms=replace(terms, unmodeled_conditions=''),
                             offer_id=saved.offer_id, expected_quote=saved.revision_id)
        table = rfq_documents.offer_table(self.con, self.by, resolved.offer_id)
        self.assertIn('المستحق 8,100.00', table.subtitle)
        self.assertIn('الاقتصادي 8,100.00', table.subtitle)

    def test_document_economic_cost_and_total_stay_unknown_when_inputs_do(self):
        known = replace(self.line, quantity_known=True, available_qty=3, tax_rate_bp=1400)
        terms = QuoteTerms(price_mode='exclusive')
        saved = self.save(known, terms=terms)
        table = rfq_documents.offer_table(self.con, self.by, saved.offer_id)
        self.assertIn('المستحق 9,234.00', table.subtitle)
        self.assertIn('الاقتصادي غير محدد', table.subtitle)
        missing = replace(known, unit_price=None, available_qty=0)
        saved = self.save(missing, terms=terms)
        table = rfq_documents.offer_table(self.con, self.by, saved.offer_id)
        self.assertIn('الإجمالي غير مكتمل', table.subtitle)
        self.assertNotIn('المستحق ', table.subtitle)
