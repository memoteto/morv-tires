"""Balance sheet ties every line to the ledger, shows the unclosed result apart and flags bad balances."""
from datetime import date

from morv.core.sales_rules import Payment
from morv.infra import (balance_sheet, cash_closing, customer_deposits, income_statement, ledger, opening_balances,
                        period_lock, profit, purchasing, reports, sale_returns, sales, treasury)
from morv.infra.db.connection import transaction
from morv.infra.opening_balances import OpeningLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests import test_reports_batch2 as base

DAY = "2026-11-10"
END = "2026-11-30"


class BalanceSheetTest(base._Base):
    def setUp(self):
        super().setUp()
        self.entries = 0

    def post(self, day, debit, credit, amount):
        self.entries += 1
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, day, "test", 900 + self.entries, "قيد وهمي",
                              [(debit, amount, 0), (credit, 0, amount)])

    def sheet(self, day=END):
        return balance_sheet.build(self.con, day)

    def lines(self, s):
        every = [line for sec in (*s.assets, *s.liabilities) for line in sec.lines] + list(s.equity.lines)
        return {line.code: line for line in every if line.code}

    def natural(self, code, day):
        debit, credit = self.con.execute(
            "SELECT coalesce(sum(l.debit),0), coalesce(sum(l.credit),0) FROM journal_lines l JOIN journal_entries e "
            "ON e.id = l.entry_id WHERE e.status='posted' AND l.account_code=? AND e.entry_date<=?",
            (code, day)).fetchone()
        kind = self.con.execute("SELECT kind FROM accounts WHERE code=?", (code,)).fetchone()[0]
        return debit - credit if kind == "asset" else credit - debit

    def assert_sound(self, day=END):
        """Equation, per-line tie to the ledger and the result against the income statement."""
        s = self.sheet(day)
        self.assertEqual(s.difference, 0)
        self.assertEqual(s.assets_total, s.liabilities_total + s.equity.total)
        shown = self.lines(s)
        for code, line in shown.items():
            self.assertEqual(line.amount, self.natural(code, day), code)
        used = {r[0] for r in self.con.execute(
            "SELECT DISTINCT l.account_code FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "JOIN accounts a ON a.code = l.account_code WHERE e.status='posted' AND e.entry_date<=? "
            "AND a.kind IN ('asset','liability','equity')", (day,))}
        for code in used - set(shown):
            self.assertEqual(self.natural(code, day), 0, code)
        self.assertEqual(s.result, income_statement.build(self.con, "0001-01-01", day).net_result)
        table = reports.balance_sheet(self.con, day)
        self.assertIn("الأصول = الالتزامات + حقوق الملكية", table.subtitle)
        return s

    def test_a_new_shop_has_an_empty_balanced_sheet_with_the_result_line(self):
        s = self.assert_sound()
        self.assertEqual((s.assets_total, s.liabilities_total, s.equity.total, s.warnings), (0, 0, 0, ()))
        self.assertEqual([line.name for line in s.equity.lines], [balance_sheet.RESULT_LABEL])

    def test_profit_and_loss_flow_into_the_cumulative_result(self):
        self.post(DAY, "1110", "4110", 100_000)
        self.post(DAY, "5110", "1410", 40_000)
        self.post(DAY, "5210", "1110", 10_000)
        s = self.assert_sound()
        self.assertEqual((s.result, s.assets_total, s.equity.total), (50_000, 90_000 - 40_000, 50_000))
        self.post("2026-11-20", "5210", "1110", 80_000)
        self.assertEqual(self.assert_sound().result, -30_000)
        self.assertEqual(self.assert_sound("2026-11-15").result, 50_000)       # as of an earlier day

    def test_the_result_is_cumulative_across_years_not_the_period_shown(self):
        self.post("2025-12-01", "1110", "4110", 70_000)
        self.post("2026-11-10", "1110", "4110", 30_000)
        self.assertEqual(self.assert_sound().result, 100_000)

    def test_opening_balances_and_partners(self):
        a = treasury.add_partner(self.con, self.admin, "أحمد")
        b = treasury.add_partner(self.con, self.admin, "بهاء")
        sup = self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('م','م','01000000001') "
                               "RETURNING id").fetchone()[0]
        cust = self.con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES "
                                "('ع','ع','01000000012',0) RETURNING id").fetchone()[0]
        opening_balances.post_opening(self.con, self.admin, request_key="open-key-0001", opening_date="2026-11-01", lines=[
            OpeningLine("account", 500_000, account="1110"), OpeningLine("supplier", 200_000, supplier_id=sup),
            OpeningLine("customer", 100_000, customer_id=cust),
            OpeningLine("partner_capital", 250_000, partner_id=a.id), OpeningLine("partner_capital", 100_000, partner_id=b.id),
            OpeningLine("partner_current", 50_000, partner_id=b.id)])
        s = self.assert_sound()
        shown = self.lines(s)
        self.assertEqual((shown["1110"].amount, shown["2110"].amount, shown[a.capital_account].amount), (500_000, 200_000, 250_000))
        self.assertEqual(shown[b.account].amount, 50_000)
        self.assertEqual(s.warnings, ())           # 3500 netted to zero

    def test_one_partner_in_debit_and_one_in_credit_reduce_and_raise_equity(self):
        a = treasury.add_partner(self.con, self.admin, "أحمد")
        b = treasury.add_partner(self.con, self.admin, "بهاء")
        self.post(DAY, "1110", a.capital_account, 300_000)
        treasury.post_movement(self.con, self.admin, request_key="mov-key-0001", kind="partner_withdrawal", amount=40_000,
                               memo="سحب", money_account="1110", partner_id=a.id, movement_date=DAY,
                               confirmed=True)
        treasury.post_movement(self.con, self.admin, request_key="mov-key-0002", kind="partner_deposit", amount=25_000,
                               memo="إيداع", money_account="1110", partner_id=b.id, movement_date=DAY)
        s = self.assert_sound()
        shown = self.lines(s)
        self.assertEqual((shown[a.account].amount, shown[b.account].amount), (-40_000, 25_000))
        self.assertEqual(shown[a.account].note, "يخصم من حقوق الملكية")
        self.assertEqual(s.equity.total, 300_000 - 40_000 + 25_000)

    def test_distribution_reserve_and_reversal_never_change_total_equity(self):
        a = treasury.add_partner(self.con, self.admin, "أحمد")
        b = treasury.add_partner(self.con, self.admin, "بهاء")
        today = date.today().isoformat()
        self.post("2026-11-01", "1110", "4110", 100_000)
        self.post("2026-11-01", "5110", "1410", 40_000)
        self.post("2026-11-01", "5210", "1110", 10_000)
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key="close-key-01", closing_date="2026-11-01", counted=book,
                               expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key="lock-key-001", through_date="2026-11-01")
        profit.set_shares(self.con, self.admin, request_key="share-key-01", effective_from="2026-11-01",
                          shares=[(a.id, 6000), (b.id, 4000)], memo="محضر وهمي")
        profit.set_reserve_bp(self.con, self.admin, 1000)
        before = self.assert_sound(today).equity.total
        posted = profit.distribute(self.con, self.admin, request_key="dist-key-001", through_date="2026-11-01",
                                   amount=30_000, memo="توزيع")
        after = self.assert_sound(today)
        self.assertEqual(after.equity.total, before)
        shown = self.lines(after)
        self.assertEqual(shown["3200"].amount, -(30_000 + 5_000))          # debit: deducted, not hidden
        self.assertEqual((shown["3250"].amount, shown[a.account].amount, shown[b.account].amount), (5_000, 18_000, 12_000))
        self.assertEqual(after.result, 50_000)                              # the result is not counted twice
        profit.reverse_distribution(self.con, self.admin, request_key="rev-key-0001", distribution_id=posted.id,
                                    memo="تصحيح")
        self.assertEqual(self.assert_sound(today).equity.total, before)
        self.assertNotIn("3200", self.lines(self.sheet(today)))

    def test_closing_the_result_by_hand_moves_it_without_counting_it_twice(self):
        self.post(DAY, "1110", "4110", 60_000)
        before = self.assert_sound()
        self.post("2026-11-20", "4110", "3200", 60_000)
        after = self.assert_sound()
        self.assertEqual((before.result, after.result), (60_000, 0))
        self.assertEqual((self.lines(after)["3200"].amount, after.equity.total), (60_000, before.equity.total))

    def test_a_non_zero_transitional_account_is_shown_with_a_warning_and_no_automatic_entry(self):
        self.post(DAY, "1110", "3500", 25_000)
        count = self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0]
        s = self.assert_sound()
        self.assertEqual(self.lines(s)["3500"].amount, 25_000)
        self.assertTrue(any("3500" in w for w in s.warnings))
        table = reports.balance_sheet(self.con, END)
        self.assertEqual(table.rows[0][0], "head")
        self.assertIn("3500", table.rows[0][1][1])
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0], count)

    def test_abnormal_balances_and_contra_accounts_are_told_apart(self):
        self.post(DAY, "1110", "1310", 5_000)                 # customers in credit: abnormal
        self.post(DAY, "5270", "1490", 7_000)                 # write-down allowance: normal contra
        self.post(DAY, "1110", "4110", 20_000)
        s = self.assert_sound()
        shown = self.lines(s)
        self.assertEqual(shown["1310"].note, "رصيد على غير طبيعته")
        self.assertEqual((shown["1490"].amount, shown["1490"].note), (-7_000, ""))
        self.assertEqual(len([w for w in s.warnings if "غير طبيعته" in w]), 1)

    def test_an_account_classified_against_its_group_is_reported(self):
        self.con.execute("INSERT INTO accounts (code, name, parent_code, kind, normal_side, postable, system, active) "
                         "VALUES ('3290','حساب شاذ','3','asset','debit',1,0,1)")
        self.post(DAY, "3290", "1110", 1_000)
        self.post(DAY, "1110", "4110", 1_000)
        s = self.assert_sound()
        self.assertTrue(any("3290" in w and "مجموعته" in w for w in s.warnings))
        self.assertEqual(self.lines(s)["3290"].amount, 1_000)          # follows its own kind, not the prefix

    def test_card_bank_is_its_own_line_with_the_unsettled_cards_note(self):
        self.post(DAY, "1220", "4110", 12_000)
        shown = self.lines(self.assert_sound())
        self.assertEqual((shown["1220"].name, shown["1220"].note), ("بنك البطاقات", balance_sheet.CARD_NOTE))
        self.assertNotIn("1120", shown)

    def test_sales_purchases_returns_vat_and_deposits_keep_the_sheet_sound(self):
        sup = self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('م','م','01000000002') "
                               "RETURNING id").fetchone()[0]
        cust = self.con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES "
                                "('ع','ع','01000000012',0) RETURNING id").fetchone()[0]
        tire = self.item("tire", "TR-1")
        purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(tire, 4, 100_000, "2024")])
        self.assert_sound("2026-11-01")
        sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                               lines=[SaleLineIn(tire, 3, 200_000)], payments=[Payment("card", 600_000)],
                               sale_date="2026-11-10")
        self.assert_sound("2026-11-10")
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="سبب", return_date="2026-11-12")
        customer_deposits.post_document(self.con, self.admin, request_key=self.key("dep"), customer_id=cust, kind="deposit",
                                        amount=50_000, method="cash", doc_date="2026-11-13")
        s = self.assert_sound()
        shown = self.lines(s)
        self.assertEqual(shown["2340"].amount, 50_000)
        self.assertEqual(shown["1220"].amount, self.natural("1220", END))
        customer_deposits.post_document(self.con, self.admin, request_key=self.key("ref"), customer_id=cust, kind="refund",
                                        amount=50_000, method="cash", doc_date="2026-11-14")
        self.assertNotIn("2340", self.lines(self.assert_sound()))
        self.assert_sound("2026-11-05")              # before the sale: stock only, supplier owed

    def test_the_sheet_follows_the_report_access_policy_like_the_income_statement(self):
        from morv.core import report_access
        self.assertIn("balance_sheet", report_access.DENIED_WITHOUT_COST)
        self.assertIn("balance_sheet", reports.KEYS)
        self.assertEqual(reports.build(self.con, "balance_sheet", "2026-01-01", END).key, "balance_sheet")
