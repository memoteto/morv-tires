"""Verify unified party document identities, current balances and independent read permissions."""
import os
import tempfile
import unittest
from datetime import date
from statistics import median
from time import perf_counter
from pathlib import Path
from unittest.mock import patch

from morv.infra import customer_deposits, customer_receipts, customer_statement, installments, party_account, party_ledger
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
        for party, identity, mode, expected, debit, credit in (
                ("customer", self.customer, "1310", 150000, 200000, 50000),
                ("customer", self.customer, "1320", 120000, 200000, 80000),
                ("customer", self.customer, "2340", 30000, 0, 30000),
                ("supplier", self.supplier, "2110", 670000, 50000, 720000)):
            with self.subTest(mode=mode):
                args = (con, self.admin, party, identity)
                view = party_ledger.page(*args, mode=mode, oldest=True)
                self.assertEqual((view.period.opening, view.period.debit_total,
                                  view.period.credit_total, view.period.closing), (0, debit, credit, expected))
                self.assertEqual(view.rows[-1].balance, expected)
                self.assertEqual(len({row.key for row in view.rows}), len(view.rows))
                self.assertTrue(all(row.document and row.document.key == row.key for row in view.rows))
                for row in view.rows:
                    filtered = party_ledger.page(*args, mode=mode, query=row.number)
                    self.assertIn(row, filtered.rows)
                    self.assertEqual(filtered.period, view.period)
                self.assertEqual(party_ledger.page(*args, mode=mode).rows, tuple(reversed(view.rows)))
                if len(view.rows) > 1:
                    self.assertEqual(party_ledger.page(*args, mode=mode, oldest=True, limit=1, offset=1).rows,
                                     view.rows[1:2])
                table = party_ledger.report(*args, mode=mode)
                self.assertEqual(table.rows[-1][1][-1], expected)
                if mode in ("1310", "2110"):
                    from morv.infra import statement_document
                    original = statement_document.build(con, party, identity, view.account.name,
                                                        view.period.start, view.period.end)[-1]
                    self.assertEqual(table, original)
        operations = party_ledger.page(con, self.admin, "customer", self.customer)
        self.assertEqual(operations.rows, account.records)
        self.assertEqual(operations.types[("installment_contract", contract)], "التقسيط")
        self.assertEqual(operations.types[next(r.key for r in operations.rows if r.kind == "customer_deposit")],
                         "العربون")
        self.assertEqual(operations.types[next(r.key for r in operations.rows if r.kind == "sale"
                                               and r.method == "cash")], "—")
        self.assertEqual(party_ledger.report(con, self.admin, "customer", self.customer, mode="all").headers[4],
                         "نوع الحساب")
        self.assertEqual(tuple(con.iterdump()), before)

    def test_installment_entry_without_a_document_is_shown_as_a_diagnostic_and_attributed_to_no_one(self):
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        con = self.con
        before = party_ledger.page(con, self.admin, "customer", self.customer, mode="1320")
        self.assertEqual(before.diagnostics, ())
        with transaction(con):
            entry = ledger.post_entry(con, self.admin, self.day, "manual", 901, "قيد يدوي وهمي",
                                      [("1320", 25000, 0), ("4130", 0, 25000)])
        snapshot = tuple(con.iterdump())
        view = party_ledger.page(con, self.admin, "customer", self.customer, mode="1320")
        self.assertEqual(view.diagnostics, ((entry, self.day, 25000, 0),))
        self.assertEqual((view.period, view.rows), (before.period, before.rows))
        self.assertEqual(party_account.page(con, self.admin, "customer", self.customer).metrics[1],
                         before.account.metrics[1])
        self.assertEqual(party_ledger.report(con, self.admin, "customer", self.customer, mode="1320").rows[-1][1][-1],
                         before.period.closing)
        for mode in ("all", "1310", "2340"):
            self.assertEqual(party_ledger.page(con, self.admin, "customer", self.customer, mode=mode).diagnostics, ())
        self.assertEqual(tuple(con.iterdump()), snapshot)

    def test_the_unattributed_installment_entry_reaches_only_those_who_may_read_the_1320_statement(self):
        from morv.infra import ledger
        from morv.infra.db.connection import transaction
        con = self.con
        with transaction(con):
            ledger.post_entry(con, self.admin, self.day, "manual", 902, "قيد يدوي وهمي",
                              [("1320", 25000, 0), ("4130", 0, 25000)])
        cashier = users.create_user(con, self.admin, "diag_cashier", "Cashier", "Cashier12345", "cashier")
        for mode in ("1320", "all"):
            with self.subTest(mode=mode):
                try:
                    seen = party_ledger.page(con, cashier, "customer", self.customer, mode=mode).diagnostics
                except ValueError:
                    seen = ()
                self.assertEqual(seen, ())
        users.set_permission(con, self.admin, cashier.id, "installments.manage", True)
        self.assertEqual(len(party_ledger.page(con, cashier, "customer", self.customer, mode="1320").diagnostics), 1)
        self.assertEqual(len(party_ledger.page(con, self.admin, "customer", self.customer, mode="1320").diagnostics), 1)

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
        view = party_ledger.page(con, cashier, "customer", self.customer)
        self.assertEqual(view.modes, ("all", "1310", "2340"))
        for reader in (party_ledger.page, party_ledger.report):
            with self.assertRaises(ValueError):
                reader(con, cashier, "customer", self.customer, mode="1320")
            with self.assertRaises(ValueError):
                reader(con, cashier, "supplier", self.supplier, mode="2110")
        credit = party_ledger.page(con, cashier, "customer", self.customer, mode="1310")
        self.assertEqual(credit.period.closing, account.metrics[0])
        self.assertTrue(any(r.kind == "sale" and r.document is None for r in credit.rows))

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
        credit = party_ledger.page(con, self.admin, "customer", self.customer, mode="1310")
        mixed_move = next(r for r in credit.rows if r.key == ("sale", mixed.id))
        self.assertEqual((mixed_move.debit, mixed_move.credit), (50000, 0))
        installment = party_ledger.page(con, self.admin, "customer", self.customer, mode="1320")
        self.assertEqual(installment.period.closing, 260000)
        self.assertIn(("sale", pending.id), {r.key for r in installment.rows})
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
                                payments=[Payment("cash", 49999, 49999), Payment("credit", 1)])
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
        for party, identity, mode, expected, closing in (
                ("customer", self.customer, "1310", sale_count+2, 150000+sale_count),
                ("supplier", self.supplier, "2110", buy_count+2, 720000+buy_count*120000)):
            keys = []
            for offset in range(0, expected, 100):
                view = party_ledger.page(con, self.admin, party, identity, mode=mode, offset=offset)
                keys.extend(r.key for r in view.rows)
                self.assertLessEqual(len(view.rows), 100)
                self.assertEqual(view.has_more, offset+100 < expected)
                self.assertEqual(view.period.closing, closing)
            self.assertEqual(len(keys), expected)
            self.assertEqual(len(set(keys)), expected)
            for selected_mode in ("all", mode):
                samples = []
                for _ in range(7):
                    start = perf_counter()
                    result = party_ledger.page(con, self.admin, party, identity,
                                               mode=selected_mode, offset=100)
                    samples.append((perf_counter()-start)*1000)
                    self.assertEqual(len(result.rows), 100)
                print(f"PARTY_LEDGER_PERF {party} mode={selected_mode} rows={expected} "
                      f"median_ms={median(samples):.2f} max_ms={max(samples):.2f}", flush=True)
