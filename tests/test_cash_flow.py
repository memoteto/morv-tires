"""Cash flow: each document type lands in its own category with expected actual receipts and payments."""
from datetime import date

from morv.core.sales_rules import Payment
from morv.infra import (users, cash_closing, cash_flow, customer_deposits, customer_receipts, installments, ledger,
                        opening_balances, purchase_returns, purchasing, reports, sale_returns, sales, settings,
                        treasury)
from morv.infra.db.connection import transaction
from morv.infra.opening_balances import OpeningLine
from morv.infra.purchase_returns import ReturnLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests import test_reports_batch2 as base

START = "2026-11-01"
TODAY = date.today().isoformat()


class CashFlowTest(base._Base):
    def setUp(self):
        super().setUp()
        self.sup = self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('م','م','01000000001') "
                                    "RETURNING id").fetchone()[0]
        self.cust = self.con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES "
                                     "('ع','ع','01000000012',100000000) RETURNING id").fetchone()[0]
        self.tire = self.item("tire", "TR-1")
        self.service = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('service','SV-1','خدمة','خدمه',1200000,1200000,1200000) RETURNING id").fetchone()[0]
        self.entries = 0

    def buy(self, qty=4, cost=100_000, day="2026-10-01", **kw):
        return purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                       supplier_invoice_no=self.key("S"), invoice_date=day,
                                       lines=[PurchaseLine(self.tire, qty, cost, "2024", **kw)])

    def sell(self, qty, payments, day="2026-11-10", customer=None, **kw):
        total = qty * 200_000
        return sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=customer,
                               lines=[SaleLineIn(self.tire, qty, 200_000)], payments=[Payment(*p) for p in payments],
                               sale_date=day, **kw) if total else None

    def move(self, kind, amount, account="1110", **kw):
        kw.setdefault("movement_date", "2026-11-12")
        return treasury.post_movement(self.con, self.admin, request_key=self.key("mv"), kind=kind, amount=amount,
                                      memo="حركة", money_account=account, **kw)

    def statement(self, start=START, end=TODAY):
        return cash_flow.build(self.con, start, end)

    def flows(self, s):
        return {f.key: (f.receipts, f.payments) for f in s.flows}

    def post(self, source, debit, credit, amount, day="2026-11-15", source_id=1):
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, day, source, source_id, "قيد وهمي",
                              [(debit, amount, 0), (credit, 0, amount)])

    def assert_ties(self, s):
        self.assertEqual(s.difference, 0)
        self.assertEqual(s.opening + sum(f.receipts - f.payments for f in s.flows)
                         + sum(r - p for _s, _n, r, p in s.unclassified) + s.adjustment, s.closing)

    def test_all_periods_from_year_one_does_not_overflow_and_ties(self):
        self.buy()
        self.sell(1, [("cash", 200_000, 200_000)])
        s = cash_flow.build(self.con, "0001-01-01", date.today().isoformat())
        self.assertEqual(s.opening, 0)
        self.assertEqual(self.flows(s), {"sales": (200_000, 0)})
        self.assert_ties(s)

    # ---- sales and customers ----
    def test_cash_card_and_wallet_sales_are_receipts_and_credit_sales_are_not(self):
        self.buy()
        self.sell(1, [("cash", 200_000, 200_000)])
        self.sell(1, [("card", 200_000)])
        self.sell(1, [("wallet", 200_000)])
        self.sell(1, [("credit", 200_000)], customer=self.cust)
        s = self.statement()
        self.assertEqual(self.flows(s), {"sales": (600_000, 0)})
        self.assertEqual(s.unclassified, ())
        self.assert_ties(s)

    def test_a_part_credit_sale_shows_only_the_cash_actually_received(self):
        self.buy()
        self.sell(2, [("cash", 150_000, 150_000), ("credit", 250_000)], customer=self.cust)
        s = self.statement()
        self.assertEqual(self.flows(s), {"sales": (150_000, 0)})       # no invented outflow for the credit part
        self.assert_ties(s)

    def test_collections_and_their_reversal(self):
        self.buy()
        self.sell(1, [("credit", 200_000)], customer=self.cust)
        r = customer_receipts.post_receipt(self.con, self.admin, request_key=self.key("r"), customer_id=self.cust,
                                           amount=60_000, method="cash", receipt_date="2026-11-12")
        self.assertEqual(self.flows(self.statement()), {"collections": (60_000, 0)})
        customer_receipts.reverse_receipt(self.con, self.admin, request_key=self.key("rr"), receipt_id=r.id,
                                          reason="خطأ")
        s = self.statement()
        self.assertEqual(self.flows(s), {"collections": (60_000, 60_000)})
        self.assert_ties(s)

    def test_a_sale_return_refund_is_a_payment_in_its_own_category(self):
        self.buy()
        sale = self.sell(3, [("cash", 600_000, 600_000)])
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="سبب", refund_method="cash",
                                 return_date="2026-11-12")
        s = self.statement()
        self.assertEqual(self.flows(s), {"sales": (600_000, 0), "sale_returns": (0, 200_000)})
        self.assert_ties(s)

    def test_deposit_refund_and_reversal_but_applying_it_moves_no_cash(self):
        def doc(kind, amount, day, method="cash"):
            return customer_deposits.post_document(
                self.con, self.admin, request_key=self.key("d"), customer_id=self.cust, kind=kind, amount=amount,
                method=None if kind == "apply" else method, doc_date=day)
        doc("deposit", 80_000, "2026-11-02", "transfer")
        self.buy()
        self.sell(1, [("credit", 200_000)], day="2026-11-05", customer=self.cust)
        doc("apply", 50_000, "2026-11-06")
        self.assertEqual(self.flows(self.statement()), {"deposits": (80_000, 0)})
        self.move("transfer", 30_000, account="1210", other_account="1110", movement_date="2026-11-07")
        self.assertEqual(self.flows(self.statement()), {"deposits": (80_000, 0)})
        refund = doc("refund", 30_000, "2026-11-07")
        self.assertEqual(self.flows(self.statement()), {"deposits": (80_000, 30_000)})
        customer_deposits.reverse_document(self.con, self.admin, request_key=self.key("rv"), document_id=refund.id,
                                           reason="خطأ")
        s = self.statement()
        self.assertEqual(self.flows(s), {"deposits": (110_000, 30_000)})
        self.assert_ties(s)

    def test_instalment_down_payment_and_collections_are_separate_from_sales(self):
        sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=self.cust,
                               lines=[SaleLineIn(self.service, 1, 1_200_000)],
                               payments=[Payment("installment", 1_200_000)], sale_date="2026-10-10")
        contract = installments.post_contract(
            self.con, self.admin, request_key=self.key("ic"), sale_id=sale.id, down=200_000, rate_bp=1500, months=10,
            first_due="2026-11-13", national_id="29001011201234", down_method="card", contract_date="2026-11-02")
        installments.collect_payment(self.con, self.admin, request_key=self.key("pay"), contract_id=contract.id,
                                     amount=115_000, method="cash", payment_date="2026-11-13")
        s = self.statement()
        self.assertEqual(self.flows(s), {"installment_down": (200_000, 0), "installment_collections": (115_000, 0)})
        self.assert_ties(s)

    # ---- suppliers, expenses, equity ----
    def test_purchases_on_credit_and_their_return_move_no_cash_and_supplier_payment_does(self):
        self.buy()
        line = self.con.execute("SELECT id FROM purchase_lines").fetchone()[0]
        purchase_returns.post_return(self.con, self.admin, request_key=self.key("pr"), supplier_id=self.sup,
                                     lines=[ReturnLine(line, 1)], reason="سبب", return_date="2026-11-03")
        self.assertEqual(self.flows(self.statement()), {})
        funder = treasury.add_partner(self.con, self.admin, "ممول الاختبار")
        self.move("partner_deposit", 50_000, partner_id=funder.id, movement_date="2026-10-31")
        paid = self.move("supplier_payment", 50_000, supplier_id=self.sup, confirmed=True)
        self.assertEqual(self.flows(self.statement()), {"supplier_payments": (0, 50_000)})
        treasury.reverse_movement(self.con, self.admin, request_key=self.key("rv"), movement_id=paid.id, memo="خطأ")
        s = self.statement()
        self.assertEqual(self.flows(s), {"supplier_payments": (50_000, 50_000)})
        self.assert_ties(s)

    def test_bank_fee_expense_and_partner_money_land_in_their_activities(self):
        a = treasury.add_partner(self.con, self.admin, "أحمد")
        self.move("partner_capital", 15_000, partner_id=a.id, movement_date="2026-10-31")
        self.move("partner_capital", 500_000, "1210", partner_id=a.id)
        self.move("partner_deposit", 25_000, partner_id=a.id)
        self.move("partner_withdrawal", 40_000, partner_id=a.id, confirmed=True)
        self.move("expense", 1_500, "1210", other_account="5260")
        s = self.statement()
        self.assertEqual(self.flows(s), {"expenses": (0, 1_500), "partner_capital": (500_000, 0),
                                         "partner_deposits": (25_000, 0), "partner_withdrawals": (0, 40_000)})
        self.assert_ties(s)

    def test_internal_transfers_are_excluded(self):
        a = treasury.add_partner(self.con, self.admin, "أحمد")
        self.move("partner_capital", 100_000, partner_id=a.id)
        before = self.statement()
        self.move("transfer", 30_000, "1110", other_account="1130")
        self.move("transfer", 10_000, "1110", other_account="1210")
        after = self.statement()
        self.assertEqual(self.flows(after), self.flows(before))
        self.assertEqual(after.closing, before.closing)
        self.assert_ties(after)

    def test_a_profit_distribution_moves_no_cash(self):
        a = treasury.add_partner(self.con, self.admin, "أحمد")
        self.post("test", "1110", "4110", 100_000, "2026-11-01")
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key="close-key-01", closing_date="2026-11-01", counted=book,
                               expected_book=book)
        from morv.infra import period_lock, profit
        period_lock.lock_period(self.con, self.admin, request_key="lock-key-001", through_date="2026-11-01")
        profit.set_shares(self.con, self.admin, request_key="share-key-01", effective_from="2026-11-01",
                          shares=[(a.id, 10000)], memo="محضر وهمي")
        profit.distribute(self.con, self.admin, request_key="dist-key-001", through_date="2026-11-01", amount=60_000,
                          memo="توزيع")
        s = self.statement(TODAY, TODAY)
        self.assertEqual((self.flows(s), s.unclassified, s.adjustment), ({}, (), 0))
        self.assert_ties(s)

    # ---- tills, opening, tax ----
    def test_till_shortage_and_overage_are_their_own_flow(self):
        self.buy()
        self.sell(3, [("cash", 600_000, 600_000)])
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=self.key("cl"), closing_date="2026-11-10",
                               counted=book - 10_000, expected_book=book, memo="عجز")
        s = self.statement()
        self.assertEqual(self.flows(s), {"sales": (600_000, 0), "till_differences": (0, 10_000)})
        self.assert_ties(s)

    def test_opening_balances_are_a_start_up_adjustment_not_a_flow(self):
        opening_balances.post_opening(self.con, self.admin, request_key="open-key-0001", opening_date="2026-11-01",
                                      lines=[OpeningLine("account", 500_000, account="1110"),
                                             OpeningLine("retained", 500_000)])
        inside = self.statement("2026-11-01", "2026-11-30")
        self.assertEqual((self.flows(inside), inside.adjustment, inside.opening, inside.closing), ({}, 500_000, 0, 500_000))
        self.assert_ties(inside)
        later = self.statement("2026-11-02", "2026-11-30")
        self.assertEqual((later.adjustment, later.opening, later.closing), (0, 500_000, 500_000))

    def test_vat_paid_to_the_authority_is_its_own_line_and_collected_vat_is_not_assumed(self):
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")
        self.buy(1, 50_000, input_tax_rate=1400, input_tax_deductible=True)
        sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=self.cust,
                               lines=[SaleLineIn(self.tire, 1, 100_000)], payments=[Payment("credit", 114_000)],
                               sale_date="2026-11-10", prices_tax_inclusive=False)
        self.assertEqual(self.flows(self.statement()), {})              # an unpaid taxable invoice: no cash, no tax
        customer_receipts.post_receipt(self.con, self.admin, request_key=self.key("r"), customer_id=self.cust,
                                       amount=57_000, method="cash", receipt_date="2026-11-11")
        self.assertEqual(self.flows(self.statement()), {"collections": (57_000, 0)})   # half paid: not "7000 tax"
        pos = treasury.vat_position(self.con, "2026-11-10", "2026-11-12")
        treasury.post_vat_movement(self.con, self.admin, request_key=self.key("vs"), kind="vat_settlement",
                                   amount=pos.offset, memo="تسوية", expected=pos)
        pos = treasury.vat_position(self.con, "2026-11-10", "2026-11-12")
        self.assertEqual(self.flows(self.statement()), {"collections": (57_000, 0)})   # a settlement moves no cash
        treasury.post_vat_movement(self.con, self.admin, request_key=self.key("vp"), kind="vat_payment",
                                   amount=pos.payable, memo="سداد", expected=pos, money_account="1110",
                                   reference="RECEIPT-1")
        s = self.statement()
        self.assertEqual(self.flows(s), {"collections": (57_000, 0), "vat_paid": (0, pos.payable)})
        self.assertGreater(sale.id, 0)
        self.assert_ties(s)

    # ---- the unclear stay visible ----
    def test_unknown_sources_custody_and_cash_on_a_distribution_are_shown_with_warnings(self):
        self.post("test", "1110", "4110", 10_000, source_id=1)
        self.post("test", "1120", "1110", 4_000, source_id=2)
        self.post("profit_distribution", "1110", "3250", 7_000, source_id=3)
        s = self.statement()
        self.assertEqual(self.flows(s), {})
        self.assertEqual({u[0]: (u[1], u[2], u[3]) for u in s.unclassified},
                         {"test": (2, 10_000, 4_000), "profit_distribution": (1, 7_000, 0)})
        self.assertEqual(len(s.warnings), 3)
        self.assertTrue(any("\u2066test\u2069" in w for w in s.warnings))
        self.assertTrue(any("1120" in w for w in s.warnings))
        self.assert_ties(s)
        table = reports.cash_flow(self.con, START, TODAY)
        self.assertEqual(table.rows[0][0], "head")
        self.assertIn("تنبيه", table.rows[0][1][0])
        self.assertIn("فيه 3 تنبيه", table.subtitle)

    def test_the_counter_line_identity_holds_independently_of_the_classification(self):
        self.buy()
        sale = self.sell(3, [("cash", 300_000, 300_000), ("credit", 300_000)], customer=self.cust)
        self.sell(1, [("card", 200_000)])
        customer_receipts.post_receipt(self.con, self.admin, request_key=self.key("r"), customer_id=self.cust,
                                       amount=100_000, method="cash", receipt_date="2026-11-12")
        self.move("supplier_payment", 50_000, supplier_id=self.sup, confirmed=True)
        self.assertGreater(sale.id, 0)
        cash = ("1110", "1130", "1210", "1220", "1230")
        for entry_id in [r[0] for r in self.con.execute("SELECT id FROM journal_entries")]:
            lines = self.con.execute("SELECT account_code, debit, credit FROM journal_lines WHERE entry_id=?",
                                     (entry_id,)).fetchall()
            cash_net = sum(d - c for a, d, c in lines if a in cash)
            counter = sum(c - d for a, d, c in lines if a not in cash)
            self.assertEqual(cash_net, counter, entry_id)
        s = self.statement()
        self.assert_ties(s)
        self.assertEqual(s.closing - s.opening, 300_000 + 200_000 + 100_000 - 50_000)

    def test_access_follows_the_balance_sheet_rule(self):
        from morv.core import report_access
        self.assertIn("cash_flow", report_access.DENIED_WITHOUT_COST)
        self.assertEqual(reports.build(self.con, "cash_flow", START, TODAY).key, "cash_flow")

    def test_access_needs_both_rights_and_is_refused_before_building(self):
        from unittest.mock import patch

        from morv.infra.reports import ReportError
        self.post("test", "1110", "4110", 1_000)
        expected = reports.build(self.con, "cash_flow", START, TODAY)
        cases = {"view": (["reports.view"], False), "cost": (["items.cost_view"], False), "none": ([], False),
                 "both": (["reports.view", "items.cost_view"], True)}
        for name, (perms, allowed) in cases.items():
            user = users.create_user(self.con, self.admin, "cf_" + name, name, "Karim12345", "cashier")
            for perm in perms:
                users.set_permission(self.con, self.admin, user.id, perm, True)
            actor = users.get_user(self.con, user.id)
            with self.subTest(name):
                if allowed:
                    self.assertEqual(reports.build_for(self.con, actor, "cash_flow", START, TODAY), expected)
                    continue
                with patch.object(reports, "build", wraps=reports.build) as build:
                    with self.assertRaises(ReportError):
                        reports.build_for(self.con, actor, "cash_flow", START, TODAY)
                    build.assert_not_called()
