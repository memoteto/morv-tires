"""Diagnose historical report consistency and full rollback of linked business operations."""
import hashlib
import json
import os
import unittest
from datetime import date
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import (bank_reconciliation, customer_deposits, customer_receipts, customer_statement,
                        deposit_report, income_statement, inventory, ledger, opening_balances,
                        period_lock, profit, reports, sale_returns, sales, supplier_statement, treasury)
from morv.infra.purchase_payment import post_invoice_with_payment
from tests import test_customer_receipts, test_opening_balances, test_purchase_payment, test_sales


def _emit(case, **values):
    print("GO01_REPORTS " + json.dumps({"case": case, **values}, ensure_ascii=True, sort_keys=True), flush=True)


def _digest(con):
    return hashlib.sha256("\n".join(con.iterdump()).encode("utf-8")).hexdigest()


def _balance(con, account, day):
    return con.execute(
        "SELECT coalesce(sum(l.debit-l.credit),0) FROM journal_lines l "
        "JOIN journal_entries e ON e.id=l.entry_id WHERE e.status='posted' "
        "AND l.account_code=? AND e.entry_date<=?", (account, day)).fetchone()[0]


class InjectedFailure(RuntimeError):
    pass


class ReportsDiagnostic(unittest.TestCase):
    def _fixture(self, cls):
        previous = os.environ.get("MORV_DATA_DIR")

        def restore():
            if previous is None:
                os.environ.pop("MORV_DATA_DIR", None)
            else:
                os.environ["MORV_DATA_DIR"] = previous

        self.addCleanup(restore)
        t = cls()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.addCleanup(t.tearDown)
        return t

    def _integrity(self, con):
        self.assertFalse(con.in_transaction)
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(ledger.incomplete_entries(con), [])
        self.assertEqual(ledger.open_entries(con), [])
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(inventory.reconcile(con), [])

    def test_opening_reversal_preserves_ledger_but_changes_historical_aging(self):
        t = self._fixture(test_opening_balances.OpeningBase)
        day = "2026-11-20"
        doc = t.post()

        def values():
            before = _digest(t.con)
            result = dict(
                credit=reports.credit_aging(t.con, day).rows[-1][1][-1],
                suppliers=reports.supplier_balances(t.con, day).rows[-1][1][-1],
                supplier_aging=reports.supplier_aging(t.con, day).rows[-1][1][-1],
                customer_statement=customer_statement.statement(t.con, t.cust, date_to=day).closing,
                supplier_statement=supplier_statement.statement(t.con, t.sup, "2026-11-01", day).closing,
                ledger_1310=_balance(t.con, "1310", day),
                ledger_2110=-_balance(t.con, "2110", day))
            self.assertEqual(_digest(t.con), before)
            return result

        original = values()
        self.assertEqual(original, dict(credit=100000, suppliers=200000, supplier_aging=200000,
                                        customer_statement=100000, supplier_statement=200000,
                                        ledger_1310=100000, ledger_2110=200000))
        opening_balances.reverse_opening(t.con, t.admin, request_key="go01-opening-reverse",
                                         opening_id=doc.id, reason="Diagnostic correction")
        after = values()
        expected = {**original, "credit": 0, "suppliers": 0, "supplier_aging": 0}
        _emit("opening_asof_after_reversal", cutoff=day, reversal_date=date.today().isoformat(),
              before=original, after=after, credit_subtitle=reports.credit_aging(t.con, day).subtitle,
              supplier_subtitle=reports.supplier_balances(t.con, day).subtitle)
        self.assertEqual(after, expected)
        self.assertEqual(ledger.account_balance(t.con, "1310"), 0)
        self.assertEqual(ledger.account_balance(t.con, "2110"), 0)
        self._integrity(t.con)

    def test_item_card_recording_date_vs_accounting_date(self):
        t = self._fixture(test_sales.SalesTest)
        t.post([sales.SaleLineIn(t.tire, 1, 150000)], [Payment("card", 150000, reference="GO01")])
        before = _digest(t.con)
        card = reports.item_card(t.con, str(t.tire), "2026-11-01", "2026-11-30")
        valuation = reports.stock_valuation(t.con, "2026-11-30")
        current_card = reports.item_card(t.con, str(t.tire), date.today().isoformat(), date.today().isoformat())
        historical_movements = [r for k, r in card.rows if k == "line"]
        current_movements = [r for k, r in current_card.rows if k == "line"]
        _emit("item_card_date_basis", historical_card=card.rows, historical_subtitle=card.subtitle,
              valuation=valuation.rows, recording_day=date.today().isoformat(), recording_card=current_card.rows)
        self.assertEqual(historical_movements, [])
        self.assertEqual(card.rows[-1][1][4], "0")
        self.assertEqual(valuation.rows[-1][1][2:4], ("3", 340000))
        self.assertEqual(len(current_movements), 3)
        self.assertEqual(current_card.rows[-1][1][4], "3")
        self.assertEqual(_digest(t.con), before)
        self._integrity(t.con)

    def test_deposit_refund_before_deposit_and_report_warning(self):
        t = self._fixture(test_customer_receipts.CustomerReceiptsTest)
        kw = dict(customer_id=t.cust, method="transfer")
        customer_deposits.post_document(t.con, t.admin, request_key="go01-deposit-later", kind="deposit",
                                        amount=50000, doc_date="2026-02-20", **kw)
        customer_deposits.post_document(t.con, t.admin, request_key="go01-refund-earlier", kind="refund",
                                        amount=30000, doc_date="2026-02-10", **kw)
        before = _digest(t.con)
        historical = deposit_report.build(t.con, "2026-02-10")
        current = deposit_report.build(t.con, "2026-02-20")
        table = reports.deposit_balances(t.con, "2026-02-10")
        _emit("deposit_refund_before_receipt", historical_liability=historical.ledger,
              historical_report=historical.total, historical_difference=historical.difference,
              current_liability=current.ledger, current_report=current.total, report_rows=table.rows)
        self.assertEqual((historical.ledger, historical.total, historical.difference), (-30000, -30000, 0))
        self.assertEqual((current.ledger, current.total, current.difference), (20000, 20000, 0))
        self.assertTrue(any(k == "head" for k, _ in table.rows))
        self.assertEqual(customer_receipts.deposit_balance(t.con, t.cust), 20000)
        self.assertEqual(_digest(t.con), before)
        self._integrity(t.con)

    def test_historical_inventory_report_warns_but_profit_can_be_distributed(self):
        t = self._fixture(test_sales.SalesTest)
        day = "2026-10-31"
        sales.post_sale(t.con, t.admin, request_key="go01-profit-early-sale", customer_id=None,
                        sale_date=day, lines=[sales.SaleLineIn(t.tire, 1, 150000)],
                        payments=[Payment("card", 150000, reference="GO01")])
        bank_reconciliation.reconcile(t.con, t.admin, request_key="go01-profit-bank", account="1220",
                                      statement_date=day, statement_balance=150000, expected_program=150000)
        p = treasury.add_partner(t.con, t.admin, "Diagnostic owner")
        profit.set_shares(t.con, t.admin, request_key="go01-profit-shares", effective_from=day,
                          shares=[(p.id, 10000)], memo="Diagnostic shares")
        self.assertEqual(profit.reserve_bp(t.con), 0)
        before = _digest(t.con)
        valuation = reports.stock_valuation(t.con, day)
        statement = income_statement.build(t.con, day, day)
        self.assertEqual(_digest(t.con), before)
        self.assertEqual(valuation.rows[-1][1][3], 0)
        self.assertIn("تحذير", valuation.subtitle)
        self.assertEqual(_balance(t.con, "1410", day), -100000)
        self.assertEqual(statement.net_result, 50000)
        self.assertEqual(bank_reconciliation.gaps(t.con, day), [])
        period_lock.lock_period(t.con, t.admin, request_key="go01-profit-lock", through_date=day)
        preview = profit.preview(t.con, day)
        self.assertEqual(preview.max_amount, 50000)
        doc = profit.distribute(t.con, t.admin, request_key="go01-profit-distribution", through_date=day,
                                 amount=50000, memo="Diagnostic distribution")
        self.assertEqual(treasury.partner_balance(t.con, p.id), 50000)
        _emit("profit_on_inconsistent_history", inventory_ledger=-100000, inventory_report=0,
              report_warning=valuation.subtitle, net_profit=statement.net_result, bank_gaps=[],
              permitted_distribution=preview.max_amount, posted_distribution=doc.amount,
              partner_balance=treasury.partner_balance(t.con, p.id))
        self._integrity(t.con)

    def test_purchase_and_payment_late_failure_full_database_rollback(self):
        t = self._fixture(test_purchase_payment.PurchasePaymentTest)
        t.fund()
        req = t.request()
        kw = dict(paid=12000, money_account="1130")
        before = _digest(t.con)
        original_audit = treasury.audit
        evidence = []

        def fail_after_audit(con, by, action, *args, **kwargs):
            original_audit(con, by, action, *args, **kwargs)
            if action == "treasury.movement":
                self.assertTrue(con.in_transaction)
                self.assertEqual(con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0], 1)
                self.assertEqual(con.execute("SELECT count(*) FROM treasury_movements WHERE supplier_id=?",
                                             (t.sup,)).fetchone()[0], 1)
                self.assertEqual(treasury.supplier_owed(con, t.sup), 18000)
                evidence.append(_digest(con))
                raise InjectedFailure("after real payment audit")

        with patch.object(treasury, "audit", fail_after_audit), self.assertRaises(InjectedFailure):
            post_invoice_with_payment(t.con, t.admin, req, **kw)
        self.assertEqual(len(evidence), 1)
        self.assertNotEqual(evidence[0], before)
        self.assertEqual(_digest(t.con), before)
        self._integrity(t.con)
        doc = post_invoice_with_payment(t.con, t.admin, req, **kw)
        self.assertEqual((doc.invoice.total, doc.payment.amount), (30000, 12000))
        self.assertEqual(treasury.supplier_owed(t.con, t.sup), 18000)
        self.assertEqual(ledger.account_balance(t.con, "2110"), -18000)
        after = _digest(t.con)
        again = post_invoice_with_payment(t.con, t.admin, req, **kw)
        self.assertTrue(again.invoice.replayed and again.payment.replayed)
        self.assertEqual(_digest(t.con), after)
        _emit("purchase_payment_atomicity", late_writes_observed=True, full_dump_restored=True,
              retry_invoice=doc.invoice.total, retry_payment=doc.payment.amount, remaining=18000,
              replay_unchanged=True)
        self._integrity(t.con)

    def test_return_late_failure_full_database_rollback(self):
        t = self._fixture(test_sales.SalesTest)
        sale = t.post([sales.SaleLineIn(t.tire, 2, 150000)], [Payment("card", 300000, reference="GO01")])
        line = t.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        kw = dict(request_key="go01-return-fault", sale_id=sale.id, lines=[sale_returns.ReturnLineIn(line, 1)],
                  reason="Diagnostic return", return_date="2026-11-12")
        before = _digest(t.con)
        original_audit = sale_returns.audit
        evidence = []

        def fail_after_audit(con, by, action, *args, **kwargs):
            original_audit(con, by, action, *args, **kwargs)
            if action == "sale.return":
                self.assertTrue(con.in_transaction)
                self.assertEqual(inventory.on_hand(con, t.tire), 3)
                self.assertEqual(ledger.account_balance(con, "1220"), 150000)
                self.assertEqual(con.execute("SELECT count(*) FROM sale_returns").fetchone()[0], 1)
                evidence.append(_digest(con))
                raise InjectedFailure("after real return audit")

        with patch.object(sale_returns, "audit", fail_after_audit), self.assertRaises(InjectedFailure):
            sale_returns.post_return(t.con, t.admin, **kw)
        self.assertEqual(len(evidence), 1)
        self.assertNotEqual(evidence[0], before)
        self.assertEqual(_digest(t.con), before)
        self.assertEqual(inventory.on_hand(t.con, t.tire), 2)
        self._integrity(t.con)
        doc = sale_returns.post_return(t.con, t.admin, **kw)
        self.assertEqual(doc.total, 150000)
        self.assertEqual(inventory.on_hand(t.con, t.tire), 3)
        self.assertEqual(ledger.account_balance(t.con, "1410"), 340000)
        self.assertEqual(ledger.account_balance(t.con, "1220"), 150000)
        after = _digest(t.con)
        again = sale_returns.post_return(t.con, t.admin, **kw)
        self.assertTrue(again.replayed)
        self.assertEqual(_digest(t.con), after)
        _emit("sale_return_atomicity", late_writes_observed=True, full_dump_restored=True,
              retry_refund=150000, retry_qty=3, retry_inventory_value=340000, replay_unchanged=True)
        self._integrity(t.con)
