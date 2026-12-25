"""Live alerts: due dates, resolution, permissions, read-only behaviour and review caching."""
from datetime import date
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import (business_alerts, cash_closing, customer_receipts, installments,
                        interest_recognition, interest_review, ledger, period_lock, purchasing,
                        reports, sales, treasury, users)
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn
from tests.test_reports_batch2 import _Base


class LiveAlertsTest(_Base):
    day = '2026-11-20'

    def setUp(self):
        super().setUp()
        self.service = self.item('service', 'LIVE-SERVICE')
        self.tire = self.item('tire', 'LIVE-TIRE')
        self.cust = self.con.execute(
            "INSERT INTO customers(name,name_norm,mobile,credit_limit,credit_days) "
            "VALUES ('عميل','عميل','01000000011',5000000,30) RETURNING id").fetchone()[0]
        self.sup = self.con.execute(
            "INSERT INTO suppliers(name,name_norm,mobile,payment_days) "
            "VALUES ('مورد','مورد','01000000022',30) RETURNING id").fetchone()[0]

    def sell(self, day, amount, method='credit'):
        return sales.post_sale(self.con, self.admin, request_key=self.key('sale'), customer_id=self.cust,
                               lines=[SaleLineIn(self.service, 1, amount)],
                               payments=[Payment(method, amount, amount if method == 'cash' else None)],
                               sale_date=day)

    def buy(self, day, amount):
        purchasing.post_invoice(self.con, self.admin, request_key=self.key('buy'), supplier_id=self.sup,
                                supplier_invoice_no=self.key('ref'), invoice_date=day,
                                lines=[PurchaseLine(self.tire, 1, amount, '2324')])

    def alerts(self, **kwargs):
        return {a.kind: a for a in business_alerts.active(self.con, self.admin, self.day, **kwargs)}

    def test_customer_today_is_due_future_is_not_and_oldest_receipt_resolves(self):
        self.sell('2026-10-21', 100000)  # due today
        self.sell('2026-11-10', 50000)   # future
        self.assertEqual(reports.credit_aging(self.con, self.day).rows[-1][1][-1], 150000)
        alert = self.alerts()['credit_due']
        self.assertEqual(alert.amount, 100000)
        scoped = reports.build_for(self.con, self.admin, "credit_aging", self.day, self.day, "due")
        self.assertEqual(scoped, reports.credit_aging(self.con, self.day, due_only=True))
        self.assertEqual(scoped.rows[-1][1][-1], alert.amount)
        customer_receipts.post_receipt(self.con, self.admin, request_key=self.key('receipt'),
                                       customer_id=self.cust, amount=100000, method='cash', receipt_date=self.day)
        self.assertNotIn('credit_due', self.alerts())
        self.assertEqual(reports.credit_aging(self.con, self.day).rows[-1][1][-1], 50000)

    def test_supplier_due_today_partial_payment_and_future_credit_excluded(self):
        self.buy('2026-10-21', 100000)
        self.buy('2026-11-10', 50000)
        alert = self.alerts()['supplier_due']
        self.assertEqual(alert.amount, 100000)
        scoped = reports.build_for(self.con, self.admin, "supplier_aging", self.day, self.day, "due")
        self.assertEqual(scoped, reports.supplier_aging(self.con, self.day, due_only=True))
        self.assertEqual(scoped.rows[-1][1][-1], alert.amount)
        funder = treasury.add_partner(self.con, self.admin, 'ممول الاختبار')
        treasury.post_movement(self.con, self.admin, request_key=self.key('fund'), kind='partner_deposit',
                               amount=180000, memo='تمويل اختبار', money_account='1110',
                               partner_id=funder.id, movement_date=self.day)
        treasury.post_movement(self.con, self.admin, request_key=self.key('pay'), kind='supplier_payment',
                               amount=30000, memo='سداد', money_account='1110', supplier_id=self.sup,
                               movement_date=self.day, confirmed=True)
        self.assertEqual(self.alerts()['supplier_due'].amount, 70000)
        treasury.post_movement(self.con, self.admin, request_key=self.key('pay'), kind='supplier_payment',
                               amount=150000, memo='سداد', money_account='1110', supplier_id=self.sup,
                               movement_date=self.day, confirmed=True)
        self.assertNotIn('supplier_due', self.alerts())
        self.assertLess(reports.supplier_aging(self.con, self.day).rows[-1][1][-1], 0)

    def test_cash_close_excludes_today_and_disappears_after_count(self):
        self.sell(self.day, 20000, 'cash')
        self.assertNotIn('cash_close', self.alerts())
        self.sell('2026-11-19', 10000, 'cash')
        self.assertEqual(self.alerts()['cash_close'].count, 1)
        cash_closing.close_day(self.con, self.admin, request_key=self.key('close'), closing_date='2026-11-19',
                               counted=30000, expected_book=30000)
        self.assertNotIn('cash_close', self.alerts())

    def test_pending_contract_alert_is_read_only_and_resolves(self):
        sale = self.sell('2026-10-15', 1200000, 'installment')
        before = tuple(self.con.iterdump())
        alert = self.alerts()['pending_contract']
        self.assertEqual((alert.tone, alert.count, alert.nav_key), ('bad', 1, 'installments'))
        self.assertEqual(tuple(self.con.iterdump()), before)
        installments.post_contract(self.con, self.admin, request_key=self.key('contract'),
                                   sale_id=sale.id, down=200000, rate_bp=1500, months=10,
                                   first_due='2026-11-13', national_id='29001011201234',
                                   down_method='cash', contract_date='2026-10-15')
        self.assertNotIn('pending_contract', self.alerts())
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_empty_period_and_current_month_activity_do_not_prompt_lock(self):
        self.assertNotIn('period_lock', self.alerts())
        self.sell(self.day, 10000, 'cash')
        self.assertNotIn('period_lock', self.alerts())
        self.sell('2026-10-15', 10000, 'cash')
        self.assertIn('period_lock', self.alerts())

    def test_period_alert_resolves_after_explicit_lock_without_prompting_for_empty_months(self):
        self.sell('2026-10-15', 10000)
        self.assertIn('period_lock', self.alerts())
        period_lock.lock_period(self.con, self.admin, request_key=self.key('lock'), through_date='2026-10-31')
        self.assertNotIn('period_lock', self.alerts())
        self.assertNotIn('period_lock', {a.kind for a in business_alerts.active(
            self.con, self.admin, '2026-12-20')})

    def test_old_dot_destination_uses_the_alert_cutoff_and_in_stock_condition(self):
        from datetime import date
        from morv.infra import stock_view

        for i, dot in enumerate(("0121", "0122", "0125")):
            purchasing.post_invoice(self.con, self.admin, request_key=self.key("old-dot"),
                supplier_id=self.sup, supplier_invoice_no=self.key("ref"), invoice_date=self.day,
                lines=[PurchaseLine(self.tire, i + 1, 10000, dot)])
        today = date.fromisoformat(self.day)
        before = self.con.total_changes
        alert = self.alerts()["old_dot"]
        rows = stock_view.lots(self.con, old_only=True, today=today, limit=-1)
        self.assertEqual({row[4] for row in rows}, {"0121", "0122"})
        self.assertEqual(sum(row[7] for row in rows), alert.count)
        first = stock_view.lots(self.con, old_only=True, today=today, limit=1)
        second = stock_view.lots(self.con, old_only=True, today=today, limit=1, offset=1)
        self.assertEqual(first + second, rows)
        self.assertEqual(self.con.total_changes, before)

    def test_low_stock_reads_all_rows_and_resolves_at_threshold(self):
        self.con.execute('UPDATE items SET min_qty=1 WHERE id=?', (self.tire,))
        self.assertEqual(self.alerts()['low_stock'].count, 1)
        self.buy(self.day, 10000)
        self.assertNotIn('low_stock', self.alerts())

    def test_a_stopped_item_is_not_a_low_stock_alert_like_the_reorder_report(self):
        from morv.infra import inventory_report, stock_view
        self.buy(self.day, 10000)                                   # one tire on hand
        self.con.execute('UPDATE items SET min_qty=4 WHERE id=?', (self.tire,))
        self.assertEqual(self.alerts()['low_stock'].count, len(inventory_report.reorder_rows(self.con)))
        self.assertEqual(len(stock_view.summary(self.con, filter_key='low')), 1)
        self.con.execute('UPDATE items SET active=0 WHERE id=?', (self.tire,))
        self.assertEqual(inventory_report.reorder_rows(self.con), [])
        self.assertNotIn('low_stock', self.alerts())
        self.assertEqual(stock_view.summary(self.con, filter_key='low'), [])

    def test_denied_sources_are_not_computed_and_rechecks_permissions(self):
        cashier = users.create_user(self.con, self.admin, 'cashier', 'كاشير', 'Cashier123', 'cashier')
        with patch.object(interest_review, 'review', side_effect=AssertionError('private review')):
            self.assertEqual(business_alerts.active(self.con, cashier, self.day), ())

    def test_period_permission_opens_its_action_without_granting_treasury_view(self):
        clerk = users.create_user(self.con, self.admin, 'clerk', 'موظف', 'Clerk12345', 'cashier')
        users.set_permission(self.con, self.admin, clerk.id, 'period.lock', True)
        self.assertTrue(business_alerts.can_open(self.con, clerk, 'treasury', kind='period_lock'))
        self.assertFalse(business_alerts.can_open(self.con, clerk, 'treasury'))
        users.set_permission(self.con, self.admin, clerk.id, 'period.lock', False)
        self.assertFalse(business_alerts.can_open(self.con, clerk, 'treasury', kind='period_lock'))

    def test_cache_reuses_interest_and_aging_across_cash_sale_but_invalidates_receipt_and_terms(self):
        cache = {}
        self.sell('2026-10-21', 100000)
        with (patch.object(interest_review, 'review', wraps=interest_review.review) as interest,
              patch.object(reports, 'credit_aging', wraps=reports.credit_aging) as aging):
            first = self.alerts(cache=cache)
            self.sell(self.day, 10000, 'cash')
            self.assertEqual(self.alerts(cache=cache)['credit_due'], first['credit_due'])
            self.assertEqual((interest.call_count, aging.call_count), (1, 1))
            self.con.execute('UPDATE customers SET credit_days=90 WHERE id=?', (self.cust,))
            self.assertNotIn('credit_due', self.alerts(cache=cache))
            self.assertEqual(aging.call_count, 2)
            customer_receipts.post_receipt(self.con, self.admin, request_key=self.key('receipt'),
                                           customer_id=self.cust, amount=100000, method='cash', receipt_date=self.day)
            self.alerts(cache=cache)
            self.assertEqual(aging.call_count, 3)

    def test_cache_follows_a_direct_supplier_payment_by_an_official_and_its_reversal(self):
        self.buy('2026-10-21', 100000)
        today = date.today().isoformat()        # a direct payment is always dated today
        official = treasury.add_personal_creditor(self.con, self.admin, 'مسؤول')
        cache = {}

        def due():
            alerts = business_alerts.active(self.con, self.admin, today, cache=cache)
            return {a.kind: a.amount for a in alerts}.get('supplier_due')

        self.assertEqual(due(), 100000)
        paid = treasury.pay_supplier_personal(self.con, self.admin, request_key=self.key('direct'),
                                              creditor_id=official, supplier_id=self.sup, amount=100000,
                                              memo='سداد مباشر')
        self.assertEqual(reports.supplier_aging(self.con, today, due_only=True).rows[-1][1][-1], 0)
        self.assertIsNone(due())
        treasury.reverse_personal(self.con, self.admin, request_key=self.key('undo'), document_id=paid.id,
                                  memo='عكس')
        self.assertEqual(due(), 100000)

    def test_interest_uses_existing_review_and_resolves_after_explicit_recognition(self):
        sale = self.sell('2026-07-10', 1200000, 'installment')
        contract = installments.post_contract(
            self.con, self.admin, request_key=self.key('contract'), sale_id=sale.id, down=200000,
            rate_bp=1500, months=10, first_due='2026-08-13', national_id='29001011201234',
            down_method='cash', contract_date='2026-07-13')
        cache = {}
        from morv.core import eir
        with patch.object(eir, 'calculate', wraps=eir.calculate) as calculate:
            items = interest_review.review(self.con, '2026-10-31')
            self.assertEqual(calculate.call_count, 1)
        self.assertGreater(len(items), 0)
        self.assertEqual(self.alerts(cache=cache)['interest'].count, len(items))
        for it in items:
            self.assertEqual(it.contract_id, contract.id)
            self.assertEqual(it.status, interest_review.READY)
            interest_recognition.recognise_month(self.con, self.admin, contract_id=it.contract_id,
                                                 period=it.period, entry_date=interest_review.month_end(it.period).isoformat())
        with patch.object(eir, 'calculate', wraps=eir.calculate) as calculate:
            self.assertNotIn('interest', self.alerts(cache=cache))
            self.assertEqual(calculate.call_count, 0)
        another = self.sell('2026-07-10', 1200100, 'installment')
        installments.post_contract(self.con, self.admin, request_key=self.key('contract'), sale_id=another.id,
                                   down=200000, rate_bp=1500, months=10, first_due='2026-08-13',
                                   national_id='29001011201234', down_method='cash', contract_date='2026-07-13')
        with patch.object(eir, 'calculate', wraps=eir.calculate) as calculate:
            self.assertIn('interest', self.alerts(cache=cache))
            self.assertEqual(calculate.call_count, 1)

    def test_repeat_load_is_read_only_has_unique_kinds_and_never_marks_read(self):
        self.sell('2026-10-01', 100000)
        before = self.con.total_changes
        first = business_alerts.active(self.con, self.admin, self.day)
        self.assertEqual(business_alerts.active(self.con, self.admin, self.day), first)
        self.assertEqual(len(first), len({a.kind for a in first}))
        self.assertEqual(self.con.total_changes, before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
