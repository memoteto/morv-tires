"""Diagnostic observations of treasury, dated receipts, instalments and live authorization."""
import json
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import (customer_receipts as cr, customer_statement, installment_report,
                        installments, interest_recognition, ledger, sales, treasury, users)
from morv.infra.db.connection import db_path, open_db, transaction
from tests import test_customer_receipts, test_treasury_movements


def _emit(case, **values):
    print("GO01_MONEY " + json.dumps({"case": case, **values}, ensure_ascii=True, sort_keys=True), flush=True)


def _balance(con, code, day):
    return con.execute(
        "SELECT coalesce(sum(l.debit-l.credit),0) FROM journal_lines l "
        "JOIN journal_entries e ON e.id=l.entry_id WHERE e.status='posted' "
        "AND l.account_code=? AND e.entry_date<=?", (code, day)).fetchone()[0]


class MoneyDiagnostic(unittest.TestCase):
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

    def _customer(self):
        return self._fixture(test_customer_receipts.CustomerReceiptsTest)

    def _treasury(self):
        return self._fixture(test_treasury_movements.TreasuryMovementsTest)

    def _integrity(self, con):
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(ledger.incomplete_entries(con), [])
        self.assertEqual(ledger.open_entries(con), [])
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_historical_cash_vs_current_balance(self):
        t = self._treasury()
        day = "2026-10-31"
        self.assertEqual(_balance(t.con, "1110", day), 0)
        self.assertEqual(ledger.account_balance(t.con, "1110"), 1000000)
        doc = t.move(kind="expense", amount=50000, other_account="5210", movement_date=day)
        dated = _balance(t.con, "1110", day)
        current = ledger.account_balance(t.con, "1110")
        _emit("historical_cash", accepted_without_confirmation=True, dated_piasters=dated,
              current_piasters=current, entry=t.lines(doc.id))
        self.assertEqual((dated, current), (-50000, 950000))
        self.assertEqual(t.lines(doc.id), [("5210", 50000, 0), ("1110", 0, 50000)])
        self._integrity(t.con)

    def test_explicit_overdraw_policy_and_atomic_refusal(self):
        t = self._treasury()
        kw = dict(kind="expense", amount=1000001, other_account="5210",
                  movement_date="2026-11-02", request_key="go01-overdraw")
        before = tuple(t.con.iterdump())
        with self.assertRaises(treasury.NeedsConfirmation) as caught:
            t.move(**kw)
        self.assertEqual(tuple(t.con.iterdump()), before)
        first = t.move(**kw, confirmed=True)
        snapshot = tuple(t.con.iterdump())
        replay = t.move(**kw, confirmed=True)
        self.assertEqual(tuple(t.con.iterdump()), snapshot)
        self.assertEqual((first.id, replay.id, replay.replayed), (first.id, first.id, True))
        self.assertEqual(ledger.account_balance(t.con, "1110"), -1)
        _emit("approved_overdraw_policy", warning_count=len(caught.exception.warnings),
              refusal_unchanged=True, confirmed_balance_piasters=-1, replay_unchanged=True)
        self._integrity(t.con)

    def test_partner_withdrawal_confirmation_policy(self):
        t = self._treasury()
        p = treasury.add_partner(t.con, t.admin, "Diagnostic partner")
        t.move(kind="partner_deposit", amount=10000, partner_id=p.id, movement_date="2026-11-02")
        kw = dict(kind="partner_withdrawal", amount=15000, partner_id=p.id, movement_date="2026-11-03")
        before = tuple(t.con.iterdump())
        with self.assertRaises(treasury.NeedsConfirmation) as caught:
            t.move(**kw)
        self.assertEqual(tuple(t.con.iterdump()), before)
        t.move(**kw, confirmed=True)
        self.assertEqual(treasury.partner_balance(t.con, p.id), -5000)
        self.assertEqual(ledger.account_balance(t.con, p.account), 5000)
        _emit("approved_partner_withdrawal_policy", warnings=len(caught.exception.warnings),
              partner_balance_piasters=-5000, ledger_debit_piasters=5000, refusal_unchanged=True)
        self._integrity(t.con)

    def test_receipt_against_later_debt(self):
        t = self._customer()
        t.credit_sale(10000, day="2026-02-01")
        t.credit_sale(90000, day="2026-02-20")
        t.receipt(40000, method="transfer", day="2026-02-10")
        dated = _balance(t.con, "1310", "2026-02-10")
        statement = customer_statement.statement(t.con, t.cust, date_to="2026-02-10")
        current = cr.customer_balance(t.con, t.cust)
        _emit("receipt_against_later_debt", historical_debt_piasters=dated,
              statement_piasters=statement.closing, current_debt_piasters=current)
        self.assertEqual((dated, statement.closing, current), (-30000, -30000, 60000))
        self.assertEqual(ledger.account_balance(t.con, "1310"), current)
        self._integrity(t.con)

    def test_backdated_credit_sale_after_later_receipt(self):
        t = self._customer()
        t.credit_sale(100000, day="2026-02-01")
        t.receipt(100000, method="transfer", day="2026-02-20")
        t.credit_sale(150000, day="2026-02-10")
        limit = t.con.execute("SELECT credit_limit FROM customers WHERE id=?", (t.cust,)).fetchone()[0]
        dated = _balance(t.con, "1310", "2026-02-10")
        current = cr.customer_balance(t.con, t.cust)
        _emit("historical_credit_limit", limit_piasters=limit, historical_debt_piasters=dated,
              current_debt_piasters=current)
        self.assertEqual((limit, dated, current), (200000, 250000, 150000))
        self._integrity(t.con)

    def test_valid_receipt_replay_and_reversal_control(self):
        t = self._customer()
        t.credit_sale(100000)
        first = t.receipt(40000, method="transfer")
        snapshot = tuple(t.con.iterdump())
        again = t.receipt(40000, method="transfer")
        self.assertEqual((first.id, again.id, again.replayed), (first.id, first.id, True))
        self.assertEqual(tuple(t.con.iterdump()), snapshot)
        self.assertEqual(cr.customer_balance(t.con, t.cust), 60000)
        cr.reverse_receipt(t.con, t.admin, request_key="go01-reverse-receipt", receipt_id=first.id,
                           reason="Diagnostic reversal")
        self.assertEqual(cr.customer_balance(t.con, t.cust), 100000)
        self.assertEqual(ledger.account_balance(t.con, "1310"), 100000)
        self.assertEqual(ledger.account_balance(t.con, "1210"), 0)
        _emit("receipt_control", debt_after_payment=60000, debt_after_reversal=100000,
              bank_after_reversal=0, replay_unchanged=True)
        self._integrity(t.con)

    def _contract(self, t):
        sale = sales.post_sale(t.con, t.admin, request_key="go01-installment-sale", customer_id=t.cust,
                               lines=[sales.SaleLineIn(t.service, 1, 1200000)],
                               payments=[Payment("installment", 1200000)], sale_date="2026-08-10")
        return installments.post_contract(
            t.con, t.admin, request_key="go01-installment-contract", sale_id=sale.id, down=200000,
            rate_bp=1500, months=10, first_due="2026-09-13", national_id="29001011201234",
            down_method="transfer", contract_date="2026-08-13")

    def _pay(self, t, contract, day, key, amount=115000, by=None):
        return installments.collect_payment(t.con, by or t.admin, request_key=key, contract_id=contract.id,
                                            amount=amount, method="transfer", payment_date=day)

    def _allocation(self, t):
        return t.con.execute(
            "SELECT p.payment_date,r.no,l.amount FROM installment_payment_lines l "
            "JOIN installment_payments p ON p.id=l.payment_id "
            "JOIN installment_rows r ON r.id=l.row_id ORDER BY p.payment_date,r.no").fetchall()

    def test_installment_out_of_order_vs_date_order(self):
        observed = []
        for order in (("2026-09-10", "2026-10-01"), ("2026-10-01", "2026-09-10")):
            t = self._customer()
            contract = self._contract(t)
            for index, day in enumerate(order):
                self._pay(t, contract, day, f"go01-pay-{index}")
            rows = self._allocation(t)
            report = installment_report.expected(t.con, "2026-09-01", "2026-09-30")
            late = installment_report.late_contracts(t.con, "2026-09-30")
            receivable = ledger.account_balance(t.con, "1320")
            historical = _balance(t.con, "1320", "2026-09-30")
            _emit("installment_order", insertion_order=order, allocations=rows,
                  september_report=report, late_amounts=[r[3] for r in late],
                  current_receivable_piasters=receivable, september_receivable_piasters=historical)
            self.assertEqual((receivable, historical), (920000, 1035000))
            self.assertEqual(sum(r[4] for r in installments.remaining_rows(t.con, contract.id)), receivable)
            self._integrity(t.con)
            observed.append((rows, report[0][4:7], [r[3] for r in late]))
        self.assertEqual(observed[0], ([("2026-09-10", 1, 115000), ("2026-10-01", 2, 115000)],
                                       (115000, 115000, 0), []))
        self.assertEqual(observed[1], ([("2026-09-10", 2, 115000), ("2026-10-01", 1, 115000)],
                                       (115000, 0, 115000), [115000]))

    def test_installment_interest_register_and_replay_control(self):
        t = self._customer()
        contract = self._contract(t)
        rows = t.con.execute(
            "SELECT sum(principal),sum(markup),sum(amount) FROM installment_rows WHERE contract_id=?",
            (contract.id,)).fetchone()
        self.assertEqual(rows, (1000000, 150000, 1150000))
        self.assertEqual(ledger.account_balance(t.con, "1320"), 1150000)
        self.assertEqual(ledger.account_balance(t.con, "2410"), -150000)
        result = interest_recognition.recognise_month(t.con, t.admin, contract_id=contract.id,
                                                      period="2026-08", entry_date="2026-08-31")
        self.assertIsNotNone(result)
        self.assertGreater(result.amount, 0)
        self.assertLess(result.amount, 150000)
        snapshot = tuple(t.con.iterdump())
        again = interest_recognition.recognise_month(t.con, t.admin, contract_id=contract.id,
                                                     period="2026-08", entry_date="2026-08-31")
        self.assertEqual((again.id, again.replayed), (result.id, True))
        self.assertEqual(tuple(t.con.iterdump()), snapshot)
        register = installment_report.interest_register(t.con, "2026-08-31")
        self.assertEqual((register.ledger, register.register, register.difference),
                         (150000-result.amount, 150000-result.amount, 0))
        self.assertEqual(ledger.account_balance(t.con, "4140"), -result.amount)
        _emit("interest_control", principal=rows[0], markup=rows[1], schedule=rows[2],
              recognised_piasters=result.amount, deferred_piasters=register.ledger,
              register_difference=register.difference, replay_unchanged=True)
        self._integrity(t.con)

    @contextmanager
    def _revoke_at_transaction(self, t, actor, perm, module):
        other = open_db(db_path(t.con))
        calls = []

        @contextmanager
        def interleave(con):
            self.assertFalse(con.in_transaction)
            self.assertTrue(users.has_permission(con, actor, perm))
            users.set_permission(other, t.admin, actor.id, perm, False)
            calls.append(1)
            with transaction(con):
                self.assertFalse(users.has_permission(con, actor, perm))
                yield con

        try:
            with patch.object(module, "transaction", interleave):
                yield
            self.assertEqual(calls, [1])
        finally:
            other.close()

    def test_receipt_revocation_between_check_and_write(self):
        t = self._customer()
        t.credit_sale(100000)
        users.set_permission(t.con, t.admin, t.clerk.id, cr.PERMISSION, True)
        kw = dict(customer_id=t.cust, amount=40000, method="transfer", receipt_date="2026-02-10")
        with self._revoke_at_transaction(t, t.clerk, cr.PERMISSION, cr):
            cr.post_receipt(t.con, t.clerk, request_key="go01-revoke-receipt", **kw)
        self.assertFalse(users.has_permission(t.con, t.clerk, cr.PERMISSION))
        self.assertEqual(cr.customer_balance(t.con, t.cust), 60000)
        before = tuple(t.con.iterdump())
        with self.assertRaises(cr.ReceiptError):
            cr.post_receipt(t.con, t.clerk, request_key="go01-denied-receipt", **kw)
        self.assertEqual(tuple(t.con.iterdump()), before)
        _emit("receipt_revocation_interleaving", permission_at_transaction=False, accepted=True,
              debt_piasters=60000, next_call_refused_unchanged=True)
        self._integrity(t.con)

    def test_installment_revocation_between_check_and_write(self):
        t = self._customer()
        contract = self._contract(t)
        perm = "installments.manage"
        users.set_permission(t.con, t.admin, t.clerk.id, perm, True)
        with self._revoke_at_transaction(t, t.clerk, perm, installments):
            self._pay(t, contract, "2026-09-10", "go01-revoke-installment", by=t.clerk)
        self.assertFalse(users.has_permission(t.con, t.clerk, perm))
        self.assertEqual(ledger.account_balance(t.con, "1320"), 1035000)
        before = tuple(t.con.iterdump())
        with self.assertRaises(installments.ContractError):
            self._pay(t, contract, "2026-09-11", "go01-denied-installment", by=t.clerk)
        self.assertEqual(tuple(t.con.iterdump()), before)
        _emit("installment_revocation_interleaving", permission_at_transaction=False, accepted=True,
              receivable_piasters=1035000, next_call_refused_unchanged=True)
        self._integrity(t.con)

    def test_treasury_revocation_between_check_and_write(self):
        t = self._treasury()
        perm = "treasury.manage"
        users.set_permission(t.con, t.admin, t.cashier.id, perm, True)
        kw = dict(kind="expense", amount=50000, memo="Diagnostic expense",
                  money_account="1110", other_account="5210", movement_date="2026-11-02")
        with self._revoke_at_transaction(t, t.cashier, perm, treasury):
            treasury.post_movement(t.con, t.cashier, request_key="go01-revoke-treasury", **kw)
        self.assertFalse(users.has_permission(t.con, t.cashier, perm))
        self.assertEqual(ledger.account_balance(t.con, "1110"), 950000)
        before = tuple(t.con.iterdump())
        with self.assertRaises(treasury.TreasuryError):
            treasury.post_movement(t.con, t.cashier, request_key="go01-denied-treasury", **kw)
        self.assertEqual(tuple(t.con.iterdump()), before)
        _emit("treasury_revocation_interleaving", permission_at_transaction=False, accepted=True,
              cash_piasters=950000, next_call_refused_unchanged=True)
        self._integrity(t.con)

    def test_sale_transaction_recheck_control(self):
        t = self._customer()
        perm = "sales.post"
        before = t.con.execute("SELECT count(*) FROM sales").fetchone()[0]
        with self._revoke_at_transaction(t, t.clerk, perm, sales):
            with self.assertRaises(sales.SaleError):
                sales.post_sale(t.con, t.clerk, request_key="go01-revoke-sale", customer_id=None,
                                lines=[sales.SaleLineIn(t.service, 1, 50000)],
                                payments=[Payment("transfer", 50000)], sale_date="2026-02-10")
        self.assertFalse(users.has_permission(t.con, t.clerk, perm))
        self.assertEqual(t.con.execute("SELECT count(*) FROM sales").fetchone()[0], before)
        self.assertEqual(ledger.account_balance(t.con, "4110"), 0)
        self.assertEqual(ledger.account_balance(t.con, "4130"), 0)
        self.assertEqual(ledger.account_balance(t.con, "1210"), 0)
        _emit("sale_revocation_control", permission_at_transaction=False, accepted=False, sale_rows_delta=0)
        self._integrity(t.con)
