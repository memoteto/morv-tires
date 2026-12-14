"""Independent multi-party balances, dated statements and deposit/payment reversals."""
from datetime import date, timedelta

from morv.core.sales_rules import Payment
from morv.infra import (balance_sheet, customer_deposits, customer_receipts, customer_statement,
                        inventory, ledger, opening_balances, party_account, party_ledger, purchasing, reports, sales,
                        settings, supplier_statement, treasury)
from tests import test_opening_balances as opening


class PartyReconciliationTest(opening.OpeningBase):
    def key(self):
        self.n += 1
        return f"fqa11-party-{self.n:04d}"

    def check(self, day, ar, ap, cash, held, stock, revenue):
        con = self.con
        self.assertEqual(tuple(customer_receipts.customer_balance(con, i) for i in self.customers), ar)
        self.assertEqual(tuple(treasury.supplier_owed(con, i) for i in self.suppliers), ap)
        self.assertEqual(tuple(customer_receipts.deposit_balance(con, i) for i in self.customers), held)
        for identity, debt, deposit in zip(self.customers, ar, held, strict=True):
            page = party_account.page(con, self.admin, "customer", identity)
            self.assertEqual(page.metrics, (debt, 0, deposit, debt))
            self.assertEqual(len({r.key for r in page.records}), len(page.records))
            self.assertTrue(any(r.kind == "opening_balance" for r in page.records))
            for mode, expected in (("1310", debt), ("2340", deposit)):
                ledger_view = party_ledger.page(con, self.admin, "customer", identity, mode=mode, end=day)
                self.assertEqual(ledger_view.period.closing, expected)
        for identity, owed in zip(self.suppliers, ap, strict=True):
            page = party_account.page(con, self.admin, "supplier", identity)
            self.assertEqual(page.metrics, (owed,))
            self.assertEqual(len({r.key for r in page.records}), len(page.records))
            self.assertTrue(any(r.kind == "opening_balance" for r in page.records))
            ledger_view = party_ledger.page(con, self.admin, "supplier", identity, mode="2110", end=day)
            self.assertEqual(ledger_view.period.closing, owed)
        expected = {"1110": cash, "1310": sum(ar), "2110": -sum(ap), "2340": -sum(held),
                    "1410": stock, "4130": -revenue, self.p1.capital_account: -950_000}
        actual = dict(con.execute("SELECT account_code,sum(debit-credit) FROM journal_lines "
                                  "GROUP BY account_code HAVING sum(debit-credit)<>0"))
        self.assertEqual(actual, {code: amount for code, amount in expected.items() if amount})
        self.assertEqual(inventory.book_value(con), stock)
        self.assertEqual(inventory.reconcile(con), [])
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(ledger.incomplete_entries(con), [])
        self.assertEqual(ledger.open_entries(con), [])
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertFalse(con.in_transaction)
        self.historical(day, ar, ap)
        sheet = balance_sheet.build(con, day)
        advances = sum(-amount for amount in ap if amount < 0)
        payables = sum(amount for amount in ap if amount > 0)
        self.assertEqual((sheet.assets_total, sheet.liabilities_total, sheet.equity.total, sheet.difference),
                         (cash + sum(ar) + stock + advances, payables + sum(held), 950_000 + revenue, 0),
                         "Supplier advances must not offset amounts owed to other suppliers")
        self.assertEqual(sum(line.amount for section in sheet.assets for line in section.lines
                             if line.code == "2110"), advances)
        self.assertEqual(sum(line.amount for section in sheet.liabilities for line in section.lines
                             if line.code == "2110"), payables)

    def historical(self, day, ar, ap):
        con = self.con
        before = tuple(con.iterdump())
        for i, expected in zip(self.customers, ar, strict=True):
            self.assertEqual(customer_statement.statement(con, i, "0001-01-01", day).closing, expected)
        for i, expected in zip(self.suppliers, ap, strict=True):
            self.assertEqual(supplier_statement.statement(con, i, "0001-01-01", day).closing, expected)
        for report, names, amounts in ((reports.credit_aging, self.customer_names, ar),
                                       (reports.supplier_balances, self.supplier_names, ap),
                                       (reports.supplier_aging, self.supplier_names, ap)):
            table = report(con, day)
            self.assertEqual({row[0]: row[-1] for kind, row in table.rows if kind == "line" and row[-1]},
                             {name: amount for name, amount in zip(names, amounts, strict=True) if amount})
            self.assertEqual(table.rows[-1][1][-1], sum(amounts))
        self.assertEqual(tuple(con.iterdump()), before)

    def test_opening_debts_deposits_advances_and_dated_reversals(self):
        today = date.today()
        first, trade, settle, now = [(today - timedelta(days=n)).isoformat() for n in (4, 3, 2, 0)]
        settings.put(self.con, "tax.enabled", "0")
        second_customer = self.con.execute(
            "INSERT INTO customers(name,name_norm,mobile,credit_limit,credit_days) "
            "VALUES ('Audit B','audit b','01000000099',500000,30) RETURNING id").fetchone()[0]
        second_supplier = self.con.execute(
            "INSERT INTO suppliers(name,name_norm,mobile,payment_days) "
            "VALUES ('Audit supplier B','audit supplier b','01000000098',15) RETURNING id").fetchone()[0]
        self.customers = (self.cust, second_customer)
        self.suppliers = (self.sup, second_supplier)
        self.customer_names = tuple(self.con.execute("SELECT name FROM customers WHERE id=?", (i,)).fetchone()[0]
                                    for i in self.customers)
        self.supplier_names = tuple(self.con.execute("SELECT name FROM suppliers WHERE id=?", (i,)).fetchone()[0]
                                    for i in self.suppliers)
        item = self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES ('tire','FQA11-P','Audit tire','audit tire',50000,50000,50000) RETURNING id").fetchone()[0]
        service = self._service()
        lines = [opening_balances.OpeningLine("account", 1_000_000, account="1110"),
                 opening_balances.OpeningLine("partner_capital", 950_000, partner_id=self.p1.id)]
        lines += [opening_balances.OpeningLine("customer", amount, customer_id=i)
                  for i, amount in zip(self.customers, (100_000, 50_000), strict=True)]
        lines += [opening_balances.OpeningLine("supplier", amount, supplier_id=i)
                  for i, amount in zip(self.suppliers, (120_000, 80_000), strict=True)]
        opening_balances.post_opening(self.con, self.admin, request_key=self.key(), opening_date=first, lines=lines)
        self.check(first, (100_000, 50_000), (120_000, 80_000), 1_000_000, (0, 0), 0, 0)

        for i, amount in zip(self.customers, (60_000, 90_000), strict=True):
            sales.post_sale(self.con, self.admin, request_key=self.key(), customer_id=i, sale_date=trade,
                            lines=[sales.SaleLineIn(service, 1, amount)], payments=[Payment("credit", amount)])
        self.check(trade, (160_000, 140_000), (120_000, 80_000), 1_000_000, (0, 0), 0, 150_000)
        for i, qty, cost, dot in ((self.sup, 4, 20_000, "2024"), (second_supplier, 2, 30_000, "2124")):
            key = self.key()
            purchasing.post_invoice(self.con, self.admin, request_key=key, supplier_id=i,
                                    supplier_invoice_no=key, invoice_date=trade,
                                    lines=[purchasing.PurchaseLine(item, qty, cost, dot)])
        self.assertEqual(inventory.on_hand(self.con, item), 6)
        self.check(trade, (160_000, 140_000), (200_000, 140_000), 1_000_000, (0, 0), 140_000, 150_000)

        def deposit(kind, amount, day, method=None):
            return customer_deposits.post_document(self.con, self.admin, request_key=self.key(),
                                                    customer_id=self.cust, kind=kind, amount=amount,
                                                    doc_date=day, method=method)

        deposit("deposit", 40_000, settle, "cash")
        self.check(settle, (160_000, 140_000), (200_000, 140_000), 1_040_000, (40_000, 0), 140_000, 150_000)
        applied = deposit("apply", 30_000, settle)
        self.check(settle, (130_000, 140_000), (200_000, 140_000), 1_040_000, (10_000, 0), 140_000, 150_000)
        receipt = customer_receipts.post_receipt(
            self.con, self.admin, request_key=self.key(), customer_id=second_customer,
            amount=70_000, method="cash", receipt_date=settle)
        self.check(settle, (130_000, 70_000), (200_000, 140_000), 1_110_000, (10_000, 0), 140_000, 150_000)

        def pay(i, amount, confirmed=False):
            return treasury.post_movement(self.con, self.admin, request_key=self.key(),
                                          kind="supplier_payment", amount=amount, memo="Audit payment",
                                          money_account="1110", supplier_id=i, movement_date=settle,
                                          confirmed=confirmed)

        pay(self.sup, 100_000)
        self.check(settle, (130_000, 70_000), (100_000, 140_000), 1_010_000, (10_000, 0), 140_000, 150_000)
        advance = pay(second_supplier, 160_000, confirmed=True)
        # The current policy represents an advance as a debit on the supplier control account.
        self.check(settle, (130_000, 70_000), (100_000, -20_000), 850_000, (10_000, 0), 140_000, 150_000)

        customer_deposits.reverse_document(self.con, self.admin, request_key=self.key(),
                                           document_id=applied.id, reason="Audit correction")
        self.check(now, (160_000, 70_000), (100_000, -20_000), 850_000, (40_000, 0), 140_000, 150_000)
        customer_receipts.reverse_receipt(self.con, self.admin, request_key=self.key(),
                                          receipt_id=receipt.id, reason="Audit correction")
        self.check(now, (160_000, 140_000), (100_000, -20_000), 780_000, (40_000, 0), 140_000, 150_000)
        treasury.reverse_movement(self.con, self.admin, request_key=self.key(),
                                  movement_id=advance.id, memo="Audit correction")
        self.check(now, (160_000, 140_000), (100_000, 140_000), 940_000, (40_000, 0), 140_000, 150_000)
        deposit("refund", 40_000, now, "cash")
        self.check(now, (160_000, 140_000), (100_000, 140_000), 900_000, (0, 0), 140_000, 150_000)
        self.historical(first, (100_000, 50_000), (120_000, 80_000))
        self.historical(trade, (160_000, 140_000), (200_000, 140_000))
        self.historical(settle, (130_000, 70_000), (100_000, -20_000))
        prior = balance_sheet.build(self.con, settle)
        self.assertEqual((prior.assets_total, prior.liabilities_total, prior.equity.total, prior.difference),
                         (1_210_000, 110_000, 1_100_000, 0))
        self.assertEqual(customer_statement.unassigned(self.con), [])

        treasury.post_movement(self.con, self.admin, request_key=self.key(), kind="supplier_payment",
                               amount=240_000, memo="Audit advance", money_account="1110",
                               supplier_id=second_supplier, movement_date=now, confirmed=True)
        self.check(now, (160_000, 140_000), (100_000, -100_000), 660_000, (0, 0), 140_000, 150_000)
        treasury.post_movement(self.con, self.admin, request_key=self.key(), kind="supplier_payment",
                               amount=100_000, memo="Audit final payment", money_account="1110",
                               supplier_id=self.sup, movement_date=now)
        self.check(now, (160_000, 140_000), (0, -100_000), 560_000, (0, 0), 140_000, 150_000)

    def test_unassigned_supplier_entry_warns_without_hiding_ledger_balance(self):
        from morv.infra.db.connection import transaction

        day = date.today().isoformat()
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, day, "test", 900, "Audit unmapped",
                              [("1410", 20_000, 0), ("2110", 0, 20_000)])
        before = tuple(self.con.iterdump())
        sheet = balance_sheet.build(self.con, day)
        self.assertEqual((sheet.assets_total, sheet.liabilities_total, sheet.difference), (20_000, 20_000, 0))
        self.assertTrue(any("2110" in warning for warning in sheet.warnings))
        self.assertEqual(tuple(self.con.iterdump()), before)
