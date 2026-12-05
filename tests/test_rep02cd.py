"""Deposit balances, bank reconciliation history and partner distributions with independent expected numbers."""
from datetime import date
from unittest.mock import patch

from morv.core import report_access
from morv.core.sales_rules import Payment
from morv.infra import (bank_reconciliation as br, cash_closing, customer_deposits, deposit_report, distribution_report,
                        ledger, period_lock, profit, purchasing, reports, sales, treasury, users)
from morv.infra.db.connection import transaction
from morv.infra.purchasing import PurchaseLine
from morv.infra.reports import ReportError
from morv.infra.sales import SaleLineIn
from tests import test_reports_batch2 as base

TODAY = date.today().isoformat()


class _Rep(base._Base):
    def entry(self, debit, credit, amount, day="2026-11-01", source="test", source_id=1):
        with transaction(self.con):
            return ledger.post_entry(self.con, self.admin, day, source, source_id, "قيد وهمي",
                                     [(debit, amount, 0), (credit, 0, amount)])

    def line_rows(self, table):
        return [cells for kind, cells in table.rows if kind == "line"]

    def user_with(self, name, *perms):
        user = users.create_user(self.con, self.admin, name, name, "Karim12345", "cashier")
        for perm in perms:
            users.set_permission(self.con, self.admin, user.id, perm, True)
        return users.get_user(self.con, user.id)


class DepositBalancesTest(_Rep):
    def setUp(self):
        super().setUp()
        sup = self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('م','م','01000000001') "
                               "RETURNING id").fetchone()[0]
        self.a, self.b = (self.con.execute(
            "INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES (?,?,?,100000000) RETURNING id",
            (n, n, m)).fetchone()[0] for n, m in (("أحمد", "01000000012"), ("بسمة", "01000000013")))
        tire = self.item("tire", "TR-1")
        purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=sup,
                                supplier_invoice_no=self.key("S"), invoice_date="2026-10-01",
                                lines=[PurchaseLine(tire, 4, 100_000, "2024")])
        sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=self.a,
                        lines=[SaleLineIn(tire, 2, 200_000)], payments=[Payment("credit", 400_000)],
                        sale_date="2026-11-01")

    def doc(self, customer, kind, amount, day, method="cash"):
        return customer_deposits.post_document(
            self.con, self.admin, request_key=self.key("d"), customer_id=customer, kind=kind, amount=amount,
            method=None if kind == "apply" else method, doc_date=day)

    def reverse(self, document):
        return customer_deposits.reverse_document(self.con, self.admin, request_key=self.key("rv"),
                                                  document_id=document.id, reason="خطأ")

    def seed(self):
        self.doc(self.a, "deposit", 100_000, "2026-11-02", "transfer")
        self.doc(self.a, "deposit", 50_000, "2026-11-03")
        extra = self.doc(self.a, "deposit", 10_000, "2026-11-04")
        self.reverse(extra)
        self.doc(self.a, "apply", 40_000, "2026-11-05")
        undone = self.doc(self.a, "apply", 10_000, "2026-11-06")
        self.reverse(undone)
        refund = self.doc(self.a, "refund", 20_000, "2026-11-07")
        self.reverse(refund)
        self.doc(self.b, "deposit", 30_000, "2026-11-08", "card")

    def test_each_kind_and_its_reversal_land_in_their_own_column_and_the_balance_ties_to_2340(self):
        self.seed()
        # Expected by hand: A collected 160k, applied 50k, refunded 20k; reversals +20k refund +10k apply -10k deposit.
        s = deposit_report.build(self.con, TODAY)
        self.assertEqual([(r.customer, r.collected, r.applied, r.refunded, r.reversed_effect, r.balance)
                          for r in s.rows],
                         [("أحمد", 160_000, 50_000, 20_000, 20_000, 110_000), ("بسمة", 30_000, 0, 0, 0, 30_000)])
        self.assertEqual((s.total, s.ledger, s.difference), (140_000, 140_000, 0))
        table = reports.build(self.con, "deposit_balances", "", TODAY)
        self.assertIn("يطابق حساب 2340", table.subtitle)
        self.assertEqual(table.rows[-1], ("grand", ("الإجمالي", 190_000, 50_000, 20_000, 20_000, 140_000)))

    def test_the_balance_at_an_earlier_date_ignores_later_documents_and_still_ties(self):
        self.seed()
        s = deposit_report.build(self.con, "2026-11-05")
        # Reversals are dated today, so on the 5th A still holds 160k deposited less 40k applied.
        self.assertEqual([(r.collected, r.applied, r.refunded, r.reversed_effect, r.balance) for r in s.rows],
                         [(160_000, 40_000, 0, 0, 120_000)])
        self.assertEqual((s.ledger, s.difference), (120_000, 0))

    def test_a_ledger_only_movement_on_2340_is_reported_as_a_difference(self):
        self.seed()
        self.entry("1110", "2340", 5_000, "2026-11-09")
        table = reports.build(self.con, "deposit_balances", "", TODAY)
        self.assertIn("لا يطابق حساب 2340: الفرق 50.00", table.subtitle)

    def test_a_negative_customer_balance_is_flagged_not_hidden(self):
        s = deposit_report.Statement(TODAY, (deposit_report.Row("س", 1_000, 0, 5_000, 0),), -4_000)
        rows = deposit_report.table_rows(s)
        self.assertEqual(rows[0][0], "head")
        self.assertIn("سالب", rows[0][1][0])
        self.assertEqual(rows[1], ("line", ("س", 1_000, 0, 5_000, 0, -4_000)))

    def test_it_is_safe_without_cost_rights_and_needs_only_the_view_right(self):
        self.assertIn("deposit_balances", report_access.SAFE_WITHOUT_COST)
        viewer = self.user_with("dep_view", "reports.view")
        self.assertEqual(reports.build_for(self.con, viewer, "deposit_balances", "", TODAY).key, "deposit_balances")
        with self.assertRaises(ReportError):
            reports.build_for(self.con, self.user_with("dep_none"), "deposit_balances", "", TODAY)


class BankReconciliationReportTest(_Rep):
    def setUp(self):
        super().setUp()
        self.entry("1210", "3250", 500_000, "2026-10-05", source_id=1)
        self.entry("1220", "3250", 90_000, "2026-10-06", source_id=2)

    def rec(self, account, day, statement, **kw):
        return br.reconcile(self.con, self.admin, request_key=self.key("br"), account=account, statement_date=day,
                            statement_balance=statement, expected_program=br.program_balance(self.con, account, day),
                            **kw)

    def test_saved_program_balances_survive_later_movements_and_are_never_summed(self):
        first = self.rec("1210", "2026-10-31", 500_000, reference="كشف أكتوبر")
        self.entry("1210", "3250", 100_000, "2026-11-10", source_id=3)
        second = self.rec("1210", "2026-11-30", 590_000, memo="رسوم لم تُسجَّل")
        table = reports.build(self.con, "bank_reconciliations", "2026-10-01", "2026-11-30", account="1210")
        rows = self.line_rows(table)
        self.assertEqual([(r[0], r[3], r[5], r[6], r[7]) for r in rows],
                         [(second.number, "2026-11-30", 590_000, 600_000, -10_000),
                          (first.number, "2026-10-31", 500_000, 500_000, 0)])
        self.assertEqual(br.program_balance(self.con, "1210", TODAY), 600_000)      # the current balance differs
        self.assertEqual([k for k, _ in table.rows], ["line", "line"])               # no total row of balances
        self.assertEqual((rows[1][9], rows[0][9]), ("كشف أكتوبر", "رسوم لم تُسجَّل"))

    def test_all_three_accounts_by_default_and_each_can_be_filtered_alone(self):
        self.entry("1230", "3250", 40_000, "2026-10-07", source_id=4)
        for account in ("1210", "1220", "1230"):
            self.rec(account, "2026-10-31", br.program_balance(self.con, account, "2026-10-31"))
        everything = reports.build(self.con, "bank_reconciliations", "2026-10-01", "2026-10-31", account="")
        self.assertEqual(sorted(r[1] for r in self.line_rows(everything)), sorted(["بنك التحويلات", "بنك البطاقات", "المحافظ الإلكترونية"]))
        self.assertEqual(self.line_rows(reports.build(self.con, "bank_reconciliations", "2026-10-01",
                                                      "2026-10-31", account="all")), self.line_rows(everything))
        only = reports.build(self.con, "bank_reconciliations", "2026-10-01", "2026-10-31", account="1220")
        self.assertEqual([(r[1], r[5]) for r in self.line_rows(only)], [("بنك البطاقات", 90_000)])
        with self.assertRaises(ReportError):
            reports.build(self.con, "bank_reconciliations", "2026-10-01", "2026-10-31", account="1110")
        self.assertEqual([c for c, _l in reports.param_choices(self.con, "bank_reconciliations")],
                         ["all", "1210", "1220", "1230"])

    def test_a_cancel_shows_both_dates_the_original_number_and_marks_the_original_cancelled(self):
        record = self.rec("1210", "2026-10-31", 500_000, reference="مرجع 9")
        cancel = br.cancel(self.con, self.admin, request_key=self.key("cn"), reconciliation_id=record.id, memo="خطأ")
        rows = {r[0]: r for r in self.line_rows(
            reports.build(self.con, "bank_reconciliations", "2026-10-01", "2026-10-31", account="1210"))}
        original, undo = rows[record.number], rows[cancel.number]
        self.assertEqual((original[2], original[3], original[4], original[8], original[9]),
                         ("مطابقة (ملغاة)", "2026-10-31", TODAY, "", "مرجع 9"))
        self.assertEqual((undo[2], undo[3], undo[4], undo[8], undo[9]), ("إلغاء", "2026-10-31", TODAY, record.number, "خطأ"))
        self.assertEqual((undo[5], undo[6], undo[7]), (original[5], original[6], original[7]))

    def test_the_period_filters_by_statement_date(self):
        self.rec("1210", "2026-10-31", 500_000)
        table = reports.build(self.con, "bank_reconciliations", "2026-11-01", "2026-11-30", account="1210")
        self.assertEqual(self.line_rows(table), [])

    def test_access_needs_view_and_treasury_view_but_not_the_right_to_reconcile(self):
        self.rec("1210", "2026-10-31", 500_000)
        args = ("bank_reconciliations", "2026-10-01", "2026-10-31", "all")
        expected = reports.build(self.con, *args)
        self.assertIn("bank_reconciliations", report_access.SAFE_WITHOUT_COST)
        viewer = self.user_with("bank_ok", "reports.view", "treasury.view")
        self.assertEqual(reports.build_for(self.con, viewer, *args), expected)
        for name, perms in {"only_reports": ["reports.view"], "only_treasury": ["treasury.view"], "cost_only": [
                "reports.view", "items.cost_view"]}.items():
            actor = self.user_with("bank_" + name, *perms)
            with self.subTest(name), patch.object(reports, "build", wraps=reports.build) as build:
                with self.assertRaises(ReportError):
                    reports.build_for(self.con, actor, *args)
                build.assert_not_called()

    def test_rights_withdrawn_after_loading_stop_the_next_check(self):
        actor = self.user_with("bank_live", "reports.view", "treasury.view")
        table = reports.build_for(self.con, actor, "bank_reconciliations", "2026-10-01", "2026-10-31", "all")
        reports.require_table(self.con, actor, table)
        users.set_permission(self.con, self.admin, actor.id, "treasury.view", False)
        with self.assertRaises(ReportError):
            reports.require_table(self.con, users.get_user(self.con, actor.id), table)


class PartnerDistributionsReportTest(_Rep):
    def setUp(self):
        super().setUp()
        self.a = treasury.add_partner(self.con, self.admin, "أحمد")
        self.b = treasury.add_partner(self.con, self.admin, "بسمة")
        self.entry("1110", "4110", 100_000)
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key="close-key-01", closing_date="2026-11-01",
                               counted=book, expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key="lock-key-001", through_date="2026-11-01")
        profit.set_shares(self.con, self.admin, request_key="share-key-01", effective_from="2026-11-01",
                          shares=[(self.a.id, 6000), (self.b.id, 4000)], memo="محضر وهمي")

    def distribute(self, amount, key="dist-key-001"):
        return profit.distribute(self.con, self.admin, request_key=key, through_date="2026-11-01", amount=amount,
                                 memo="توزيع")

    def table(self):
        return reports.build(self.con, "partner_distributions", TODAY, TODAY)

    def entry_lines(self, number):
        return dict(((a, (d, c)) for a, d, c in self.con.execute(
            "SELECT l.account_code, sum(l.debit), sum(l.credit) FROM journal_lines l JOIN profit_distributions p "
            "ON p.journal_entry_id = l.entry_id WHERE p.number = ? GROUP BY l.account_code", (number,))))

    def test_a_distribution_lists_each_partner_share_and_matches_its_actual_entry(self):
        doc = self.distribute(60_000)
        self.assertEqual(self.entry_lines(doc.number),
                         {"3200": (60_000, 0), "3301": (0, 36_000), "3302": (0, 24_000)})
        s = distribution_report.build(self.con, TODAY, TODAY)
        self.assertEqual(s.problems, ())
        head = s.docs[0]
        self.assertEqual((head.amount, head.reserve, head.period_net), (60_000, 0, 100_000))
        self.assertEqual([(x.partner, x.bp, x.amount) for x in head.shares], [("أحمد", 6000, 36_000), ("بسمة", 4000, 24_000)])
        self.assertIn("القيود تطابق المستندات", self.table().subtitle)

    def test_the_reserve_is_its_own_line_and_the_entry_holds_it(self):
        profit.set_reserve_bp(self.con, self.admin, 1000)
        doc = self.distribute(50_000)
        self.assertEqual(self.entry_lines(doc.number),
                         {"3200": (60_000, 0), "3250": (0, 10_000), "3301": (0, 30_000), "3302": (0, 20_000)})
        s = distribution_report.build(self.con, TODAY, TODAY)
        self.assertEqual((s.docs[0].amount, s.docs[0].reserve, s.problems), (50_000, 10_000, ()))
        self.assertEqual((s.net_amount, s.net_reserve), (50_000, 10_000))

    def test_a_reversal_takes_the_shares_from_the_original_with_opposite_signs_and_no_second_period_net(self):
        original = self.distribute(60_000)
        undone = profit.reverse_distribution(self.con, self.admin, request_key="rev-key-0001",
                                             distribution_id=original.id, memo="خطأ")
        self.assertEqual(self.entry_lines(undone.number),
                         {"3200": (0, 60_000), "3301": (36_000, 0), "3302": (24_000, 0)})
        s = distribution_report.build(self.con, TODAY, TODAY)
        first, second = s.docs
        self.assertEqual((second.kind, second.original, second.amount, second.period_net),
                         ("reversal", original.number, -60_000, None))
        self.assertEqual([x.amount for x in second.shares], [-36_000, -24_000])
        self.assertEqual((s.net_amount, s.net_reserve, s.problems), (0, 0, ()))
        self.assertEqual(sum(d.period_net or 0 for d in s.docs), first.period_net)      # counted once
        rows = distribution_report.table_rows(s)
        nets = {cells[5]: cells[7] for kind, cells in rows if kind == "total"}
        self.assertEqual(nets, {"صافي الاحتياطي": 0, "صافي حصة أحمد": 0, "صافي حصة بسمة": 0})

    def test_the_actual_entry_is_checked_line_by_line_not_just_by_totals(self):
        doc = self.distribute(60_000)
        entry_id = self.con.execute("SELECT journal_entry_id FROM profit_distributions WHERE number = ?",
                                    (doc.number,)).fetchone()[0]
        self.con.execute("DROP TRIGGER journal_lines_no_update")
        # Moving 1000 between the two partner lines keeps both the entry and the share total balanced.
        self.con.execute("UPDATE journal_lines SET credit = credit + 1000 WHERE entry_id = ? AND account_code = '3301'",
                         (entry_id,))
        self.con.execute("UPDATE journal_lines SET credit = credit - 1000 WHERE entry_id = ? AND account_code = '3302'",
                         (entry_id,))
        s = distribution_report.build(self.con, TODAY, TODAY)
        self.assertEqual(s.problems, (f"{doc.number}: سطور القيد لا تطابق المستند",))
        self.assertIn("1 تنبيه", self.table().subtitle)
        self.assertEqual(self.table().rows[0][0], "head")

    def test_shares_that_do_not_add_up_to_the_amount_are_flagged(self):
        doc = self.distribute(60_000)
        self.con.execute("DROP TRIGGER profit_distribution_lines_no_update")
        self.con.execute("UPDATE profit_distribution_lines SET amount = amount + 1 WHERE amount = 24000")
        s = distribution_report.build(self.con, TODAY, TODAY)
        self.assertIn(f"{doc.number}: مجموع حصص الشركاء لا يساوي المبلغ", s.problems)

    def test_period_is_the_entry_date_and_an_empty_period_has_no_totals(self):
        self.distribute(60_000)
        empty = reports.build(self.con, "partner_distributions", "2026-11-01", "2026-11-30")
        self.assertEqual(empty.rows, ())

    def test_it_needs_both_the_view_right_and_the_cost_right(self):
        self.assertIn("partner_distributions", report_access.DENIED_WITHOUT_COST)
        self.distribute(60_000)
        expected = self.table()
        args = ("partner_distributions", TODAY, TODAY)
        self.assertEqual(reports.build_for(self.con, self.user_with("pd_ok", "reports.view", "items.cost_view"), *args),
                         expected)
        for name, perms in {"view": ["reports.view"], "cost": ["items.cost_view"], "none": []}.items():
            actor = self.user_with("pd_" + name, *perms)
            with self.subTest(name), patch.object(reports, "build", wraps=reports.build) as build:
                with self.assertRaises(ReportError):
                    reports.build_for(self.con, actor, *args)
                build.assert_not_called()
