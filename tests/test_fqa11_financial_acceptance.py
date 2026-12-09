"""Integrated financial acceptance with independent expected balances and restored business rows."""
import os
from contextlib import closing
from datetime import date, timedelta
from unittest.mock import patch

from morv.core import security
from morv.core.sales_rules import Payment
from morv.infra import (backup, balance_sheet, cash_closing, cash_flow, customer_receipts,
                        income_statement, inventory, ledger, opening_balances, period_lock,
                        purchasing, sale_returns, sales, settings, treasury)
from morv.infra.db.bootstrap import open_main_db
from tests import test_opening_balances as opening


class FinancialAcceptanceTest(opening.OpeningBase):
    def check_integrity(self, con):
        self.assertFalse(con.in_transaction)
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(ledger.incomplete_entries(con), [])
        self.assertEqual(ledger.open_entries(con), [])
        self.assertEqual(inventory.reconcile(con), [])

    def check_balances(self, con, cash, debt, owed, qty, cost, revenue, cogs, returns):
        expected = {"1110": cash, "1310": debt, "2110": -owed, "1410": cost,
                    "4110": -revenue, "4190": returns, "5110": cogs,
                    self.p1.capital_account: -1_000_000, "3500": 0}
        for account, amount in expected.items():
            self.assertEqual(ledger.account_balance(con, account), amount, account)
        self.assertEqual(customer_receipts.customer_balance(con, self.cust), debt)
        self.assertEqual(treasury.supplier_owed(con, self.sup), owed)
        self.assertEqual(inventory.on_hand(con, self.tire), qty)
        self.assertEqual(inventory.book_value(con, self.tire), cost)
        self.check_integrity(con)

    def check_reports(self, con, day):
        self.check_balances(con, 1_220_000, 240_000, 440_000, 2, 220_000, 820_000, 420_000, 160_000)
        income = income_statement.build(con, day, day)
        self.assertEqual((income.revenue_total, income.cost_total, income.gross_profit, income.net_result),
                         (660_000, 420_000, 240_000, 240_000))
        sheet = balance_sheet.build(con, day)
        self.assertEqual((sheet.assets_total, sheet.liabilities_total, sheet.equity.total, sheet.difference),
                         (1_680_000, 440_000, 1_240_000, 0))
        flow = cash_flow.build(con, day, day)
        self.assertEqual((flow.opening, flow.adjustment, flow.closing, flow.difference),
                         (0, 1_000_000, 1_220_000, 0))
        self.assertEqual(flow.unclassified, ())
        self.assertEqual({f.key: (f.receipts, f.payments) for f in flow.flows},
                         {"sales": (480_000, 0), "sale_returns": (0, 160_000),
                          "collections": (100_000, 0), "supplier_payments": (0, 200_000)})

    def business_rows(self, con):
        tables = ("journal_entries", "journal_lines", "purchase_invoices", "purchase_lines",
                  "sales", "sale_lines", "sale_payments", "sale_returns", "sale_return_lines",
                  "stock_lots", "cost_layers", "treasury_movements", "cash_closings", "period_locks")
        return {table: con.execute(f"SELECT * FROM {table} ORDER BY id").fetchall() for table in tables}

    def test_commercial_cycle_lock_and_encrypted_restore(self):
        day = (date.today() - timedelta(days=1)).isoformat()
        settings.put(self.con, "tax.enabled", "0")
        self.tire = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','FQA11-T','FQA11 tire','fqa11 tire',160000,160000,160000) RETURNING id"
        ).fetchone()[0]
        opening_balances.post_opening(
            self.con, self.admin, request_key="fqa11-opening", opening_date=day,
            lines=[opening_balances.OpeningLine("account", 1_000_000, account="1110"),
                   opening_balances.OpeningLine("partner_capital", 1_000_000, partner_id=self.p1.id)])
        self.check_balances(self.con, 1_000_000, 0, 0, 0, 0, 0, 0, 0)

        def buy(key, qty, cost, dot):
            return purchasing.post_invoice(
                self.con, self.admin, request_key=key, supplier_id=self.sup, supplier_invoice_no=key,
                invoice_date=day, received_date=day, lines=[purchasing.PurchaseLine(self.tire, qty, cost, dot)])

        first = buy("fqa11-buy-1", 4, 100_000, "2124")
        second = buy("fqa11-buy-2", 2, 120_000, "2024")
        self.assertEqual((first.total, second.total), (400_000, 240_000))
        self.check_balances(self.con, 1_000_000, 0, 640_000, 6, 640_000, 0, 0, 0)
        before = tuple(self.con.iterdump())
        replay = buy("fqa11-buy-2", 2, 120_000, "2024")
        self.assertEqual((replay.id, replay.replayed), (second.id, True))
        self.assertEqual(tuple(self.con.iterdump()), before)

        def sell(key, qty, unit_price, payments, customer=None):
            return sales.post_sale(self.con, self.admin, request_key=key, customer_id=customer,
                                   sale_date=day, lines=[sales.SaleLineIn(self.tire, qty, unit_price)],
                                   payments=payments)

        cash = sell("fqa11-cash", 3, 160_000, [Payment("cash", 480_000, received=480_000)])
        self.assertEqual(cash.total, 480_000)
        self.check_balances(self.con, 1_480_000, 0, 640_000, 3, 340_000, 480_000, 300_000, 0)
        self.assertEqual(self.con.execute(
            "SELECT dot, qty_on_hand FROM stock_lots WHERE item_id=? ORDER BY dot", (self.tire,)
        ).fetchall(), [("2024", 0), ("2124", 3)])
        credit = sell("fqa11-credit", 2, 170_000, [Payment("credit", 340_000)], self.cust)
        self.assertEqual(credit.total, 340_000)
        self.check_balances(self.con, 1_480_000, 340_000, 640_000, 1, 120_000, 820_000, 520_000, 0)
        before = tuple(self.con.iterdump())
        replay = sell("fqa11-credit", 2, 170_000, [Payment("credit", 340_000)], self.cust)
        self.assertEqual((replay.id, replay.replayed), (credit.id, True))
        self.assertEqual(tuple(self.con.iterdump()), before)

        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (cash.id,)).fetchone()[0]

        def return_cash(by):
            return sale_returns.post_return(
                self.con, by, request_key="fqa11-return", sale_id=cash.id, return_date=day,
                lines=[sale_returns.ReturnLineIn(line, 1, "sound")], reason="Test", refund_method="cash")

        with self.assertRaisesRegex(sale_returns.ReturnError, "صلاحية"):
            return_cash(self.cashier)
        self.assertEqual(tuple(self.con.iterdump()), before)
        returned = return_cash(self.admin)
        self.assertEqual(returned.total, 160_000)
        self.check_balances(self.con, 1_320_000, 340_000, 640_000, 2, 220_000, 820_000, 420_000, 160_000)
        before = tuple(self.con.iterdump())
        replay = return_cash(self.admin)
        self.assertEqual((replay.id, replay.replayed), (returned.id, True))
        self.assertEqual(tuple(self.con.iterdump()), before)
        with self.assertRaises(sales.SaleError):
            sell("fqa11-shortage", 3, 160_000, [Payment("cash", 480_000, received=480_000)])
        self.assertEqual(tuple(self.con.iterdump()), before)

        customer_receipts.post_receipt(self.con, self.admin, request_key="fqa11-receipt",
                                       customer_id=self.cust, amount=100_000, method="cash", receipt_date=day)
        self.check_balances(self.con, 1_420_000, 240_000, 640_000, 2, 220_000, 820_000, 420_000, 160_000)
        treasury.post_movement(self.con, self.admin, request_key="fqa11-pay-supplier", kind="supplier_payment",
                               amount=200_000, memo="Test", money_account="1110", supplier_id=self.sup,
                               movement_date=day)
        self.check_reports(self.con, day)

        closed = cash_closing.close_day(self.con, self.admin, request_key="fqa11-closing", closing_date=day,
                                        counted=1_220_000, expected_book=1_220_000)
        self.assertEqual(closed.difference, 0)
        period_lock.lock_period(self.con, self.admin, request_key="fqa11-lock", through_date=day)
        self.assertEqual(ledger.locked_through(self.con), day)
        before = tuple(self.con.iterdump())
        with self.assertRaises((sales.SaleError, ledger.LedgerError)):
            sell("fqa11-locked", 1, 160_000, [Payment("cash", 160_000, received=160_000)])
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.check_reports(self.con, day)

        password = "Morv-FQA11-Test-2026"
        backup.setup_encryption(self.con, password, security.new_recovery_key())
        expected = self.business_rows(self.con)
        saved = backup.create_backup(self.con, "manual")
        self.assertTrue(saved.ok, saved)
        self.assertTrue(backup.restore_test(self.con, saved.path, saved.sha256, secret=password).ok)
        target = self.dir / "restored"
        target.mkdir()
        with patch.dict(os.environ, {"MORV_DATA_DIR": str(target)}):
            path = target / "morv_tires.db"
            open_main_db(path).close()
            self.assertIsNone(backup.restore_file(path, saved.path, secret=password))
            with closing(open_main_db(path)) as restored:
                self.assertEqual(self.business_rows(restored), expected)
                self.assertEqual(ledger.locked_through(restored), day)
                self.check_reports(restored, day)
