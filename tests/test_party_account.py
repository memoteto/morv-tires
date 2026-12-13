"""Verify unified party document identities, current balances and independent read permissions."""
import os
import tempfile
import unittest
from datetime import date
from statistics import median
from time import perf_counter
from pathlib import Path
from unittest.mock import patch

from morv.infra import customer_deposits, customer_receipts, customer_statement, installments, party_account
from morv.core.sales_rules import Payment
from morv.infra import purchase_returns, purchasing, sales, supplier_statement, treasury, users
from morv.infra.db.bootstrap import open_main_db
from tools import try_ux


class PartyAccountTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        path = Path(tmp.name)
        try_ux.prepare(path, activity=True)
        self.con = open_main_db(path / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.admin = users.list_users(self.con)[0]
        self.customer = self.con.execute("SELECT id FROM customers").fetchone()[0]
        self.supplier = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.day = date.today().isoformat()

    def test_document_values_are_not_balances_and_filters_do_not_change_metrics(self):
        con = self.con
        contract = con.execute("SELECT id FROM installment_contracts").fetchone()[0]
        installments.collect_payment(con, self.admin, request_key="account-test-collect", contract_id=contract,
                                     amount=40000, method="cash", payment_date=self.day)
        treasury.post_movement(con, self.admin, request_key="account-test-payment", kind="supplier_payment",
                               amount=50000, memo="Test", money_account="1110", supplier_id=self.supplier,
                               movement_date=self.day)
        before = tuple(con.iterdump())
        account = party_account.page(con, self.admin, "customer", self.customer)
        self.assertEqual(account.metrics, (150000, 120000, 30000, 270000))
        self.assertEqual(account.metrics[0], customer_statement.statement(
            con, self.customer, "0001-01-01", self.day).closing)
        self.assertEqual(sum(row.kind == "sale" for row in account.records), 4)
        self.assertEqual({row.kind for row in account.records}, {
            "sale", "sale_return", "customer_receipt", "customer_deposit",
            "installment_contract", "installment_receipt"})
        self.assertEqual(len({row.key for row in account.records}), len(account.records))
        first = party_account.page(con, self.admin, "customer", self.customer, limit=2)
        second = party_account.page(con, self.admin, "customer", self.customer, limit=2, offset=2)
        self.assertTrue(first.has_more)
        self.assertEqual(first.records + second.records, account.records[:4])
        row = account.records[0]
        filtered = party_account.page(con, self.admin, "customer", self.customer, kind=row.kind, query=row.number)
        self.assertIn(row, filtered.records)
        self.assertEqual(filtered.metrics, account.metrics)
        supplier = party_account.page(con, self.admin, "supplier", self.supplier)
        self.assertEqual(supplier.metrics, (670000,))
        self.assertEqual(supplier.metrics[0], supplier_statement.statement(
            con, self.supplier, "0001-01-01", self.day).closing)
        self.assertEqual({row.kind for row in supplier.records}, {"purchase_invoice", "supplier_payment"})
        self.assertEqual(tuple(con.iterdump()), before)

    def test_reversal_and_party_identity(self):
        con = self.con
        receipt = con.execute("SELECT id FROM customer_receipts").fetchone()[0]
        deposit = con.execute("SELECT id FROM customer_deposits").fetchone()[0]
        customer_receipts.reverse_receipt(con, self.admin, request_key="account-reverse-receipt",
                                          receipt_id=receipt, reason="Test reversal")
        customer_deposits.reverse_document(con, self.admin, request_key="account-reverse-deposit",
                                           document_id=deposit, reason="Test reversal")
        account = party_account.page(con, self.admin, "customer", self.customer)
        self.assertEqual(account.metrics, (200000, 160000, 0, 360000))
        for kind, identity in (("customer_receipt", receipt), ("customer_deposit", deposit)):
            original = party_account.record(con, self.admin, "customer", self.customer, (kind, identity))
            self.assertTrue(original.reversed)
            self.assertFalse(original.reversible)
            self.assertEqual(sum(row.kind == kind and row.variant == "reversal" for row in account.records), 1)
        with self.assertRaises(ValueError):
            party_account.record(con, self.admin, "customer", self.customer + 100, ("customer_receipt", receipt))

    def test_no_new_document_permissions(self):
        con = self.con
        cashier = users.create_user(con, self.admin, "test_cashier", "Cashier", "Cashier12345", "cashier")
        for perm in ("sales.post", "sales.return", "installments.manage", "receipts.post", "reports.view"):
            users.set_permission(con, self.admin, cashier.id, perm, False)
        account = party_account.page(con, cashier, "customer", self.customer)
        self.assertEqual(set(account.kinds), {"customer_receipt", "customer_deposit", "opening_balance"})
        self.assertIsNone(account.metrics[1])
        self.assertIsNone(account.metrics[3])
        self.assertFalse(any(party_account.can_preview(con, cashier, "customer", row) for row in account.records))
        with self.assertRaises(ValueError):
            party_account.page(con, cashier, "supplier", self.supplier)

    def test_mixed_sale_pending_contract_and_purchase_return_reversal(self):
        con = self.con
        service = con.execute("SELECT id FROM items WHERE kind='service'").fetchone()[0]
        mixed = sales.post_sale(con, self.admin, request_key="account-mixed-sale", customer_id=self.customer,
                                sale_date=self.day, lines=[sales.SaleLineIn(service, 2, 50000)],
                                payments=[Payment("cash", 50000, 50000), Payment("credit", 50000)])
        pending = sales.post_sale(con, self.admin, request_key="account-pending-contract", customer_id=self.customer,
                                  sale_date=self.day, lines=[sales.SaleLineIn(service, 2, 50000)],
                                  payments=[Payment("installment", 100000)])
        account = party_account.page(con, self.admin, "customer", self.customer)
        self.assertEqual(account.metrics, (200000, 260000, 30000, 460000))
        row = party_account.record(con, self.admin, "customer", self.customer, ("sale", mixed.id))
        self.assertEqual(set(row.method.split(",")), {"cash", "credit"})
        self.assertEqual(row.amount, 100000)
        self.assertIn(("sale", pending.id), {row.key for row in account.records})
        self.assertEqual(sum(row.kind == "installment_contract" for row in account.records), 1)
        line = con.execute("SELECT l.id FROM purchase_lines l JOIN items i ON i.id=l.item_id "
                           "WHERE i.kind='battery'").fetchone()[0]
        returned = purchase_returns.post_return(con, self.admin, request_key="account-purchase-return",
                                                supplier_id=self.supplier, lines=[purchase_returns.ReturnLine(line, 1)],
                                                reason="Test return", return_date=self.day)
        self.assertEqual(party_account.page(con, self.admin, "supplier", self.supplier).metrics, (600000,))
        reversal = purchase_returns.reverse_return(con, self.admin, request_key="account-purchase-reversal",
                                                   return_id=returned.id, reason="Test reversal")
        account = party_account.page(con, self.admin, "supplier", self.supplier)
        self.assertEqual(account.metrics, (720000,))
        records = {row.key: row for row in account.records}
        self.assertTrue(records[("purchase_return", returned.id)].reversed)
        self.assertEqual(records[("purchase_return", reversal.id)].variant, "reversal")

    def test_bounded_pages_on_posted_history(self):
        con = self.con
        service = con.execute("SELECT id FROM items WHERE kind='service'").fetchone()[0]
        item = con.execute("SELECT id FROM items WHERE kind='battery'").fetchone()[0]
        sale_count = int(os.environ.get("MORV_ACCOUNT_BENCH_SALES", "1000"))
        buy_count = int(os.environ.get("MORV_ACCOUNT_BENCH_PURCHASES", "300"))
        self.assertGreaterEqual(sale_count, 1000)
        self.assertGreaterEqual(buy_count, 300)
        con.execute("PRAGMA synchronous=OFF")
        try:
            for i in range(sale_count):
                sales.post_sale(con, self.admin, request_key=f"account-perf-sale-{i:07d}",
                                customer_id=self.customer, sale_date=self.day,
                                lines=[sales.SaleLineIn(service, 1, 50000)],
                                payments=[Payment("cash", 50000, 50000)])
            for i in range(buy_count):
                purchasing.post_invoice(con, self.admin, request_key=f"account-perf-buy-{i:07d}",
                                        supplier_id=self.supplier, supplier_invoice_no=f"AC-{i:07d}",
                                        invoice_date=self.day, lines=[purchasing.PurchaseLine(item, 1, 120000)])
        finally:
            con.execute("PRAGMA synchronous=FULL")
        cases = (("customer", self.customer, "sale", sale_count + 4),
                 ("supplier", self.supplier, "purchase_invoice", buy_count + 2))
        for party, identity, kind, expected in cases:
            keys = []
            for offset in range(0, expected, 100):
                result = party_account.page(con, self.admin, party, identity, kind=kind, offset=offset)
                keys.extend(row.key for row in result.records)
                self.assertLessEqual(len(result.records), 100)
                self.assertEqual(result.has_more, offset + 100 < expected)
            self.assertEqual(len(keys), expected)
            self.assertEqual(len(set(keys)), expected)
            samples = []
            for _ in range(7):
                start = perf_counter()
                result = party_account.page(con, self.admin, party, identity, kind=kind, offset=100)
                samples.append((perf_counter() - start) * 1000)
                self.assertEqual(len(result.records), 100)
            print(f"PARTY_ACCOUNT_PERF {party} docs={expected} median_ms={median(samples):.2f} "
                  f"max_ms={max(samples):.2f}", flush=True)
