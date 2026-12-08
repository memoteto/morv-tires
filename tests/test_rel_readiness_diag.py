"""Recheck selected GO01 observations and the core dependency boundary on the current base."""
import ast
import hashlib
import json
import os
import unittest
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import (customer_deposits, customer_receipts, customer_statement, deposit_report,
                        installments, inventory, ledger, opening_balances, reports, sales,
                        supplier_statement, treasury, users)
from morv.infra import customer_receipts as cr
from morv.infra.db.connection import db_path, open_db, transaction
from tests import test_customer_receipts, test_opening_balances, test_treasury_movements


def _emit(case, **values):
    print("REL_EVIDENCE " + json.dumps({"case": case, **values}, ensure_ascii=True, sort_keys=True), flush=True)


def _digest(con):
    return hashlib.sha256("\n".join(con.iterdump()).encode("utf-8")).hexdigest()

def _balance(con, account, day):
    return con.execute(
        "SELECT coalesce(sum(l.debit-l.credit),0) FROM journal_lines l "
        "JOIN journal_entries e ON e.id=l.entry_id WHERE e.status='posted' "
        "AND l.account_code=? AND e.entry_date<=?", (account, day)).fetchone()[0]


class ReadinessDiagnostic(unittest.TestCase):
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

    def test_core_internal_boundary(self):
        core = Path(__file__).resolve().parents[1] / "morv" / "core"
        paths = sorted(core.rglob("*.py"))
        violations = []
        self.assertTrue(paths)
        for path in paths:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.level == 0:
                        module = node.module or ""
                    else:
                        package = ("morv", "core", *path.relative_to(core).parts[:-1])
                        prefix = ".".join(package[:len(package) - node.level + 1])
                        module = ".".join(filter(None, (prefix, node.module)))
                    names = [module] + [f"{module}.{alias.name}" for alias in node.names]
                else:
                    continue
                for name in names:
                    if name.split(".")[:2] in [["morv", layer] for layer in ("infra", "ui", "app")]:
                        violations.append((str(path.relative_to(core)), node.lineno, name))
        _emit("core_internal_boundary", files=len(paths), violations=violations)
        self.assertEqual(violations, [])
