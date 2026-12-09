"""Abrupt child-process exit before and after financial commit with safe replay on reopening."""
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

from morv.core.sales_rules import Payment
from morv.infra import (balance_sheet, customer_receipts, document_seals, income_statement,
                        inventory, ledger, opening_balances, purchase_payment, purchasing,
                        sales, settings, treasury, users)
from morv.infra.db.connection import open_db
from tests import test_opening_balances as opening

EXIT_CODE = 73


def post(con, by, action, day, supplier, customer, item):
    if action == "purchase":
        request = purchasing.PurchaseRequest(
            request_key="fqa11-crash-buy", supplier_id=supplier, supplier_invoice_no="FQA-CRASH",
            invoice_date=day, received_date=day, lines=[purchasing.PurchaseLine(item, 4, 100_000, "2024")])
        return purchase_payment.post_invoice_with_payment(con, by, request, paid=150_000, money_account="1110")
    if action == "sale":
        return sales.post_sale(con, by, request_key="fqa11-crash-sell", customer_id=customer, sale_date=day,
                               lines=[sales.SaleLineIn(item, 2, 160_000)],
                               payments=[Payment("cash", 200_000, received=200_000), Payment("credit", 120_000)])
    raise ValueError("Unknown test operation")


def crash_worker(path, action, phase, day, admin, supplier, customer, item):
    path = Path(path).resolve()
    if path.name != "o.db" or path.parent != Path(os.environ["MORV_DATA_DIR"]).resolve():
        raise RuntimeError("Refusing to open a non-fixture database")
    con = open_db(path)
    by = users.get_user(con, int(admin))

    def quit_now(expected_transaction):
        if con.in_transaction != expected_transaction:
            raise RuntimeError("Wrong transaction boundary")
        print(f"FQA11_CRASH {action} {phase} transaction={int(con.in_transaction)}", flush=True)
        os._exit(EXIT_CODE)

    def execute():
        return post(con, by, action, day, int(supplier), int(customer), int(item))

    if phase == "before":
        owner, name = ((treasury, "post_supplier_payment_in_transaction") if action == "purchase"
                       else (document_seals, "seal"))
        original = getattr(owner, name)

        def exit_after_write(*args, **kwargs):
            original(*args, **kwargs)
            quit_now(True)

        with patch.object(owner, name, side_effect=exit_after_write):
            execute()
        raise RuntimeError("Crash hook was not reached")
    if phase == "after":
        execute()
        quit_now(False)
    raise ValueError("Unknown crash phase")


class ProcessRecoveryTest(opening.OpeningBase):
    def crash(self, action, phase, day):
        path = self.dir / "o.db"
        self.con.close()
        try:
            result = subprocess.run(
                [sys.executable, "-B", "-c",
                 "from tests.test_fqa11_process_recovery import crash_worker; import sys; crash_worker(*sys.argv[1:])",
                 str(path), action, phase, day, str(self.admin.id), str(self.sup), str(self.cust), str(self.tire)],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=60, check=False)
            self.assertEqual(result.returncode, EXIT_CODE, result.stdout + result.stderr)
            transaction_state = 1 if phase == "before" else 0
            self.assertIn(f"FQA11_CRASH {action} {phase} transaction={transaction_state}", result.stdout)
            print(result.stdout.strip(), flush=True)
        finally:
            self.con = open_db(path)

    def check(self, day, cash, owed, debt, qty, cost, revenue, cogs, purchases, movements, sold):
        con = self.con
        expected = {"1110": cash, "2110": -owed, "1310": debt, "1410": cost, "4110": -revenue,
                    "5110": cogs, self.p1.capital_account: -1_000_000}
        actual = dict(con.execute("SELECT account_code,sum(debit-credit) FROM journal_lines "
                                  "GROUP BY account_code HAVING sum(debit-credit)<>0"))
        self.assertEqual(actual, {code: amount for code, amount in expected.items() if amount})
        self.assertEqual(customer_receipts.customer_balance(con, self.cust), debt)
        self.assertEqual(treasury.supplier_owed(con, self.sup), owed)
        self.assertEqual((inventory.on_hand(con, self.tire), inventory.book_value(con, self.tire)), (qty, cost))
        self.assertEqual(tuple(con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                               for table in ("purchase_invoices", "treasury_movements", "sales", "stock_issues")),
                         (purchases, movements, sold, sold))
        self.assertEqual(con.execute("SELECT count(*) FROM financial_document_shapes WHERE sealed<>1").fetchone()[0], 0)
        self.assertEqual(document_seals.historical_anomalies(con), [])
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(ledger.incomplete_entries(con), [])
        self.assertEqual(ledger.open_entries(con), [])
        self.assertEqual(inventory.reconcile(con), [])
        self.assertFalse(con.in_transaction)
        report_day = max(day, date.today().isoformat())
        result = income_statement.build(con, "0001-01-01", report_day)
        self.assertEqual((result.revenue_total, result.cost_total, result.net_result), (revenue, cogs, revenue - cogs))
        sheet = balance_sheet.build(con, report_day)
        self.assertEqual((sheet.assets_total, sheet.liabilities_total, sheet.equity.total, sheet.difference),
                         (cash + debt + cost, owed, 1_000_000 + revenue - cogs, 0))

    def test_process_exit_before_and_after_purchase_and_sale_commit(self):
        day = date.today().isoformat()
        settings.put(self.con, "tax.enabled", "0")
        self.tire = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('tire','FQA11-CR','Audit tire','audit tire',160000,160000,160000) RETURNING id"
        ).fetchone()[0]
        opening_balances.post_opening(
            self.con, self.admin, request_key="fqa11-crash-open", opening_date=day,
            lines=[opening_balances.OpeningLine("account", 1_000_000, account="1110"),
                   opening_balances.OpeningLine("partner_capital", 1_000_000, partner_id=self.p1.id)])
        self.check(day, 1_000_000, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        before = tuple(self.con.iterdump())
        self.crash("purchase", "before", day)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.check(day, 1_000_000, 0, 0, 0, 0, 0, 0, 0, 0, 0)

        self.crash("purchase", "after", day)
        self.check(day, 850_000, 250_000, 0, 4, 400_000, 0, 0, 1, 1, 0)
        before = tuple(self.con.iterdump())
        replay = post(self.con, self.admin, "purchase", day, self.sup, self.cust, self.tire)
        self.assertTrue(replay.invoice.replayed and replay.payment.replayed)
        self.assertEqual(tuple(self.con.iterdump()), before)

        self.crash("sale", "before", day)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.check(day, 850_000, 250_000, 0, 4, 400_000, 0, 0, 1, 1, 0)
        self.crash("sale", "after", day)
        self.check(day, 1_050_000, 250_000, 120_000, 2, 200_000, 320_000, 200_000, 1, 1, 1)
        before = tuple(self.con.iterdump())
        replay = post(self.con, self.admin, "sale", day, self.sup, self.cust, self.tire)
        self.assertTrue(replay.replayed)
        self.assertEqual(tuple(self.con.iterdump()), before)
