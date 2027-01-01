"""Independent account-by-account acceptance across tax, funding, stock and instalments."""
from datetime import date

from morv.core.sales_rules import Payment
from morv.infra import (balance_sheet, cash_flow, customer_receipts, income_statement,
                        installments, interest_recognition, inventory, inventory_writedowns,
                        ledger, opening_balances, purchase_payment, purchase_returns, purchasing,
                        sale_returns, sales, settings, stock_adjustments, treasury)
from tests import test_opening_balances as opening


class IndependentAccountingTest(opening.OpeningBase):
    def setUp(self):
        super().setUp()
        self.expected = {}

    def key(self):
        self.n += 1
        return f"fqa11-independent-{self.n:04d}"

    def item(self, kind, code, exempt=False):
        return self.con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super,tax_treatment) "
            "VALUES (?,?,?,?,?,?,?,?) RETURNING id",
            (kind, code, code, code.lower(), 150000, 150000, 150000, "exempt" if exempt else "standard")
        ).fetchone()[0]

    def checkpoint(self, day, delta, stocks=(), creditor=None):
        self.assertEqual(sum(delta.values()), 0, "Unbalanced reference entry")
        for code, amount in delta.items():
            self.expected[code] = self.expected.get(code, 0) + amount
        e = {code: amount for code, amount in self.expected.items() if amount}
        actual = dict(self.con.execute(
            "SELECT account_code,sum(debit-credit) FROM journal_lines GROUP BY account_code "
            "HAVING sum(debit-credit)<>0"))
        self.assertEqual(actual, e)
        self.assertEqual(customer_receipts.customer_balance(self.con, self.cust), e.get("1310", 0))
        self.assertEqual(treasury.supplier_owed(self.con, self.sup), -e.get("2110", 0))
        self.assertEqual(treasury.partner_balance(self.con, self.p2.id), -e.get(self.p2.account, 0))
        if creditor is not None:
            claims = {i: amount for i, _, amount in treasury.personal_claims(self.con, self.admin)}
            self.assertEqual(claims, {creditor: -e.get("2360", 0)})
        for item, qty, cost in stocks:
            self.assertEqual((inventory.on_hand(self.con, item), inventory.book_value(self.con, item)),
                             (qty, cost), item)
        self.assertFalse(self.con.in_transaction)
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(ledger.incomplete_entries(self.con), [])
        self.assertEqual(ledger.open_entries(self.con), [])
        self.assertEqual(inventory.reconcile(self.con), [])

        def total(prefix):
            return sum(amount for code, amount in e.items() if code.startswith(prefix))

        revenue, cost, expense = -total("4"), total("51"), total("52")
        profit = revenue - cost - expense
        result = income_statement.build(self.con, "0001-01-01", day)
        self.assertEqual((result.revenue_total, result.cost_total, result.expense_total,
                          result.gross_profit, result.net_result),
                         (revenue, cost, expense, revenue - cost, profit))
        sheet = balance_sheet.build(self.con, day)
        self.assertEqual((sheet.assets_total, sheet.liabilities_total, sheet.equity.total,
                          sheet.result, sheet.difference),
                         (total("1"), -total("2"), -total("3") + profit, profit, 0))
        flow = cash_flow.build(self.con, "0001-01-01", day)
        money = sum(e.get(code, 0) for code in ("1110", "1130", "1210", "1220", "1230"))
        self.assertEqual((flow.closing, flow.difference, flow.unclassified), (money, 0, ()))

    def sale(self, day, lines, payments, *, customer=None, inclusive=False):
        return sales.post_sale(self.con, self.admin, request_key=self.key(), customer_id=customer,
                               sale_date=day, lines=lines, payments=payments,
                               prices_tax_inclusive=inclusive)

    def test_taxed_trade_funding_returns_and_stock_valuation(self):
        day = date.today().isoformat()
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")
        settings.put(self.con, inventory_writedowns.ENABLED_KEY, "1")
        tire = self.item("tire", "FQA11-A")
        other = self.item("tire", "FQA11-B")
        exempt = self.item("service", "FQA11-E", exempt=True)
        service = self.item("service", "FQA11-S")
        person = treasury.add_personal_creditor(self.con, self.admin, "Audit creditor")
        opening_balances.post_opening(
            self.con, self.admin, request_key=self.key(), opening_date=day,
            lines=[opening_balances.OpeningLine("account", 1_000_000, account="1110"),
                   opening_balances.OpeningLine("partner_capital", 1_000_000, partner_id=self.p1.id)])
        self.checkpoint(day, {"1110": 1_000_000, self.p1.capital_account: -1_000_000})

        buy = purchasing.post_invoice(
            self.con, self.admin, request_key=self.key(), supplier_id=self.sup,
            supplier_invoice_no="FQA-A", invoice_date=day,
            lines=[purchasing.PurchaseLine(tire, 4, 100_000, "2024",
                                           input_tax_rate=1400, input_tax_deductible=True)])
        self.assertEqual(buy.total, 456_000)
        self.checkpoint(day, {"1410": 400_000, "1520": 56_000, "2110": -456_000},
                        [(tire, 4, 400_000)])
        req = purchasing.PurchaseRequest(
            request_key=self.key(), supplier_id=self.sup, supplier_invoice_no="FQA-B", invoice_date=day,
            prices_tax_inclusive=True,
            lines=[purchasing.PurchaseLine(other, 1, 114_000, "2124",
                                           input_tax_rate=1400, input_tax_deductible=False)])
        paid = purchase_payment.post_invoice_with_payment(
            self.con, self.admin, req, paid=114_000, money_account="1110")
        self.assertEqual((paid.invoice.total, paid.payment.amount), (114_000, 114_000))
        self.checkpoint(day, {"1410": 114_000, "1110": -114_000}, [(other, 1, 114_000)])
        treasury.pay_supplier_personal(self.con, self.admin, request_key=self.key(), creditor_id=person,
                                       supplier_id=self.sup, amount=100_000, memo="Audit payment")
        self.checkpoint(day, {"2110": 100_000, "2360": -100_000}, creditor=person)

        pl = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (buy.id,)).fetchone()[0]
        returned = purchase_returns.post_return(
            self.con, self.admin, request_key=self.key(), supplier_id=self.sup,
            lines=[purchase_returns.ReturnLine(pl, 1)], reason="Audit return", return_date=day)
        self.assertEqual(returned.total, 100_000)
        self.checkpoint(day, {"1410": -100_000, "1520": -14_000, "2110": 114_000},
                        [(tire, 3, 300_000)])
        purchase_returns.reverse_return(self.con, self.admin, request_key=self.key(),
                                        return_id=returned.id, reason="Audit correction")
        self.checkpoint(day, {"1410": 100_000, "1520": 14_000, "2110": -114_000},
                        [(tire, 4, 400_000)])

        sold = self.sale(day, [sales.SaleLineIn(tire, 3, 150_000), sales.SaleLineIn(exempt, 1, 10_001)],
                         [Payment("cash", 200_000, received=200_000), Payment("credit", 323_001)],
                         customer=self.cust)
        self.assertEqual(sold.total, 523_001)
        self.checkpoint(day, {"1110": 200_000, "1310": 323_001, "4110": -450_000,
                              "4130": -10_001, "2350": -63_000, "5110": 300_000, "1410": -300_000},
                        [(tire, 1, 100_000)])
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=? AND item_id=?",
                                (sold.id, tire)).fetchone()[0]
        settings.put(self.con, "tax.rate", "2000")
        sound = sale_returns.post_return(
            self.con, self.admin, request_key=self.key(), sale_id=sold.id, return_date=day,
            lines=[sale_returns.ReturnLineIn(line, 1, "sound")], reason="Audit return", refund_method="cash")
        self.assertEqual(sound.total, 171_000)
        self.checkpoint(day, {"1110": -171_000, "4190": 150_000, "2350": 21_000,
                              "1410": 100_000, "5110": -100_000}, [(tire, 2, 200_000)])
        damaged = sale_returns.post_return(
            self.con, self.admin, request_key=self.key(), sale_id=sold.id, return_date=day,
            lines=[sale_returns.ReturnLineIn(line, 1, "defective")], reason="Audit defect", refund_method="cash")
        self.assertEqual(damaged.total, 171_000)
        self.checkpoint(day, {"1110": -29_000, "1310": -142_000, "4190": 150_000,
                              "2350": 21_000, "1430": 100_000, "5110": -100_000}, [(tire, 2, 200_000)])
        settings.put(self.con, "tax.rate", "1400")
        rounded = self.sale(day, [sales.SaleLineIn(service, 1, 999)],
                            [Payment("cash", 999, received=999)], inclusive=True)
        self.assertEqual(rounded.total, 999)
        self.checkpoint(day, {"1110": 999, "4130": -876, "2350": -123})

        def movement(kind, amount, **kwargs):
            return treasury.post_movement(self.con, self.admin, request_key=self.key(), kind=kind, amount=amount,
                                          memo="Audit movement", movement_date=day, **kwargs)

        movement("partner_deposit", 50_000, money_account="1210", partner_id=self.p2.id)
        self.checkpoint(day, {"1210": 50_000, self.p2.account: -50_000})
        movement("transfer", 100_000, money_account="1110", other_account="1210")
        self.checkpoint(day, {"1110": -100_000, "1210": 100_000})
        movement("expense", 10_000, money_account="1210", other_account="5210")
        self.checkpoint(day, {"1210": -10_000, "5210": 10_000})
        treasury.repay_personal(self.con, self.admin, request_key=self.key(), creditor_id=person,
                                amount=50_000, money_account="1110", memo="Audit repayment")
        self.checkpoint(day, {"1110": -50_000, "2360": 50_000}, creditor=person)

        stock_adjustments.post_adjustment(
            self.con, self.admin, request_key=self.key(), adjust_date=day, reason="Audit shortage",
            lines=[stock_adjustments.AdjustLine(tire, "loss", 1)])
        self.checkpoint(day, {"1410": -100_000, "5270": 100_000}, [(tire, 1, 100_000)])
        layer = self.con.execute("SELECT id FROM cost_layers WHERE item_id=?", (other,)).fetchone()[0]
        doc = inventory_writedowns.prepare(
            self.con, self.admin, request_key=self.key(), valuation_date=day, reason="Audit NRV",
            basis="Audit quotation", lines=[inventory_writedowns.LineIn(layer, 95_000, 5_000)])
        self.checkpoint(day, {}, [(other, 1, 114_000)])
        inventory_writedowns.approve(self.con, self.admin, writedown_id=doc.id)
        self.checkpoint(day, {"5150": 24_000, "1490": -24_000}, [(other, 1, 114_000)])
        self.assertEqual(self.expected["1110"], 736_999)
        self.assertEqual(self.expected["1310"], 181_001)
        self.assertEqual(self.expected["2110"], -356_000)
        self.assertEqual(self.expected["1410"] + self.expected["1490"], 190_000)
        inventory_writedowns.void(self.con, self.admin, request_key=self.key(), writedown_id=doc.id,
                                  void_date=day, reason="Audit correction")
        self.checkpoint(day, {"1490": 24_000, "5150": -24_000}, [(other, 1, 114_000)])

    def test_eir_independent_reference_early_collection_and_full_return(self):
        settings.put(self.con, "tax.enabled", "0")
        service = self.item("service", "FQA11-EIR")
        self.con.execute("UPDATE customers SET credit_limit=100000000 WHERE id=?", (self.cust,))
        sold = self.sale("2025-07-10", [sales.SaleLineIn(service, 1, 1_200_000)],
                         [Payment("installment", 1_200_000)], customer=self.cust)
        self.checkpoint("2025-07-10", {"1320": 1_200_000, "4130": -1_200_000})
        contract = installments.post_contract(
            self.con, self.admin, request_key=self.key(), sale_id=sold.id, down=200_000,
            rate_bp=1500, months=10, first_due="2025-08-13", national_id="29001011201234",
            down_method="cash", contract_date="2025-07-13")
        self.assertEqual(self.con.execute(
            "SELECT financed,markup,instalments_total FROM installment_contracts WHERE id=?", (contract.id,)
        ).fetchone(), (1_000_000, 150_000, 1_150_000))
        self.assertEqual([r[0] for r in self.con.execute(
            "SELECT amount FROM installment_rows WHERE contract_id=? ORDER BY no", (contract.id,))],
            [115_000] * 10)
        self.checkpoint("2025-07-13", {"1110": 200_000, "1320": -50_000, "2410": -150_000})
        installments.collect_payment(self.con, self.admin, request_key=self.key(), contract_id=contract.id,
                                     amount=115_000, method="cash", payment_date="2025-07-25")
        self.assertEqual(sum(r[4] for r in installments.remaining_rows(self.con, contract.id)), 1_035_000)
        self.checkpoint("2025-07-25", {"1110": 115_000, "1320": -115_000})
        # Independent ACT/365F reference: Newton PV root 0.3625855220433777924.
        # Cumulative accrual at July/August month-end: 15374.28056 and 40640.29439 piasters.
        for period, day, amount in (("2025-07", "2025-08-01", 15_374), ("2025-08", "2025-09-01", 25_266)):
            posted = interest_recognition.recognise_month(
                self.con, self.admin, contract_id=contract.id, period=period, entry_date=day)
            self.assertEqual(posted.amount, amount)
            self.checkpoint(day, {"2410": amount, "4140": -amount})
        self.assertEqual(-self.expected["2410"], 109_360)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sold.id,)).fetchone()[0]
        returned = sale_returns.post_return(
            self.con, self.admin, request_key=self.key(), sale_id=sold.id, return_date="2025-09-02",
            lines=[sale_returns.ReturnLineIn(line, 1, "sound")], reason="Audit cancellation")
        self.assertEqual(returned.total, 1_200_000)
        self.checkpoint("2025-09-02", {"4190": 1_200_000, "1110": -315_000, "1320": -1_035_000,
                                       "2410": 109_360, "4140": 40_640})
        self.assertEqual(installments.remaining_rows(self.con, contract.id), [])
