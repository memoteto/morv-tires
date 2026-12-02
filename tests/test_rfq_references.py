"""Batch RFQ references retain raw purchase facts, sellable stock and cost permissions."""
from datetime import date, timedelta
import unittest

from morv.infra import purchasing, rfq_prices, settings, users
from tests import test_rfq as fixtures


class ReferenceTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.RfqTest('test_request_revisions_snapshots_stale_editor_and_replay')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.con, self.admin = self.f.con, self.f.admin

    def buy(self, lines, day=None, **kwargs):
        key = self.f.key()
        return purchasing.post_invoice(self.con, self.admin, request_key=key,
                    supplier_id=self.f.suppliers[0], supplier_invoice_no=key,
                    invoice_date=day or date.today().isoformat(), lines=lines, **kwargs)

    def test_no_purchase_is_not_zero_and_reads_write_nothing(self):
        before = '\n'.join(self.con.iterdump())
        result = rfq_prices.references(self.con, self.admin, self.f.items)
        self.assertEqual(set(result), set(self.f.items))
        self.assertEqual(result[self.f.items[0]].stock, 0)
        self.assertEqual(result[self.f.items[0]].purchases, ())
        self.assertEqual(before, '\n'.join(self.con.iterdump()))

    def test_latest_invoice_is_by_day_then_invoice_id_and_keeps_all_lots(self):
        item = self.f.items[0]
        self.buy([purchasing.PurchaseLine(item, 2, 10000, '2324')])
        expected = self.buy([purchasing.PurchaseLine(item, 3, 11000, '2424'),
                             purchasing.PurchaseLine(item, 4, 12000, '2524')])
        self.buy([purchasing.PurchaseLine(item, 1, 8000, '2224')],
                 day=(date.today()-timedelta(days=1)).isoformat())
        result = rfq_prices.references(self.con, self.admin, [item])[item]
        self.assertEqual(result.stock, 10)
        self.assertEqual([(p.qty,p.unit_price,p.dot,p.ref) for p in result.purchases],
                         [(3,11000,'2424',expected.number),(4,12000,'2524',expected.number)])

    def test_raw_price_is_not_discounted_freight_or_tax_economic_cost(self):
        item = self.f.items[0]
        settings.put(self.con,'tax.enabled','1')
        self.buy([purchasing.PurchaseLine(item, 2, 11400, '2324', input_tax_rate=1400,
                                        input_tax_deductible=True)],
                 prices_tax_inclusive=True, freight_amount=500, invoice_discount=200)
        result = rfq_prices.references(self.con, self.admin, [item])[item]
        self.assertEqual(result.purchases[0].unit_price, 11400)
        self.assertEqual(result.purchases[0].basis, 'شامل الضريبة')

    def test_cashier_gets_stock_without_purchase_details(self):
        item = self.f.items[0]
        self.buy([purchasing.PurchaseLine(item, 2, 10000, '2324')])
        users.set_permission(self.con,self.admin,self.f.cashier.id,'purchases.rfq.view',True)
        traced = []
        self.con.set_trace_callback(traced.append)
        try:
            result = rfq_prices.references(self.con,self.f.cashier,[item])[item]
        finally:
            self.con.set_trace_callback(None)
        self.assertEqual(result.stock, 2)
        self.assertFalse(result.cost_visible)
        self.assertEqual(result.purchases, ())
        self.assertFalse(any('purchase_lines' in sql.lower() for sql in traced))
        users.set_permission(self.con,self.admin,self.f.cashier.id,'purchases.rfq.view',False)
        with self.assertRaises(ValueError):
            rfq_prices.references(self.con,self.f.cashier,[item])

    def test_query_count_does_not_grow_per_item_and_duplicates_are_collapsed(self):
        def count(ids):
            traced = []
            self.con.set_trace_callback(traced.append)
            try:
                result = rfq_prices.references(self.con,self.admin,ids)
            finally:
                self.con.set_trace_callback(None)
            return len(traced), result
        small, _ = count(self.f.items[:1])
        self.con.executemany("INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                             "VALUES('tire',?,?,?,100,100,100)",
                             [(f'PERF-{i}',f'Perf {i}',f'perf {i}') for i in range(200)])
        ids = [row[0] for row in self.con.execute("SELECT id FROM items")]
        large, result = count([*ids]*2)
        self.assertEqual(small,large)
        self.assertEqual(len(result),203)

    def test_return_and_reversal_change_stock_without_erasing_historical_price(self):
        from morv.infra import purchase_returns
        item = self.f.items[0]
        self.buy([purchasing.PurchaseLine(item,2,10000,'2324')])
        line = self.con.execute('SELECT id FROM purchase_lines').fetchone()[0]
        returned = purchase_returns.post_return(self.con,self.admin,request_key=self.f.key(),
                    supplier_id=self.f.suppliers[0],lines=[purchase_returns.ReturnLine(line,2)],reason='returned goods')
        result = rfq_prices.references(self.con,self.admin,[item])[item]
        self.assertEqual(result.stock,0)
        self.assertEqual(result.purchases[0].unit_price,10000)
        self.assertEqual(result.purchases[0].status,'فيه مرتجع')
        purchase_returns.reverse_return(self.con,self.admin,request_key=self.f.key(),return_id=returned.id,
                                        reason='restored goods')
        result = rfq_prices.references(self.con,self.admin,[item])[item]
        self.assertEqual(result.stock,2)
        self.assertEqual(result.purchases[0].unit_price,10000)

    def test_defective_returns_are_not_counted_as_sellable_stock(self):
        from tests import defective_helpers
        fixture = defective_helpers.Stage1Base('runTest')
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        sale,line = fixture.sell(1,'ref-sale-0001')
        fixture.defect(sale,line,1,'ref-defect-0001')
        result = rfq_prices.references(fixture.con,fixture.admin,[fixture.tire])[fixture.tire]
        self.assertEqual(result.stock,5)
        self.assertEqual(sum(row[3] for row in fixture.segments()),1)
