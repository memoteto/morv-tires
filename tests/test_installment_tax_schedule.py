"""Interest VAT spread over the instalments: split, ledger, collection, rounding, refusals and old contracts."""
import sqlite3
import unittest
from datetime import date

from morv.core import installment_tax as calc
from morv.infra import installment_view, installments, interest_recognition, ledger, party_ledger, reports, sale_returns
from morv.infra.installments import ContractError
from morv.infra.sale_returns import ReturnError, ReturnLineIn
from tests.test_installment_interest_tax import NID, TaxHelpers

M = calc.MONTHLY
TAX = 973                       # before-tax base, 30% interest over 12 months, 27.25% reference


class SplitTest(unittest.TestCase):
    def test_shares_sum_to_the_tax_and_the_last_carries_the_difference(self):
        for tax, months in ((973, 12), (5, 10), (0, 3), (1000, 7), (1, 1), (11, 12)):
            shares = calc.split_monthly(tax, months)
            self.assertEqual((len(shares), sum(shares)), (months, tax))
            self.assertTrue(all(s == shares[0] for s in shares[:-1]))
            self.assertGreaterEqual(shares[-1], shares[0])
        self.assertEqual(calc.split_monthly(973, 12), (81,) * 11 + (82,))

    def test_figures_at_signing_and_in_total(self):
        self.assertEqual(calc.customer_figures(14000, 973, 148200, calc.UPFRONT), (14973, 149173))
        self.assertEqual(calc.customer_figures(14000, 973, 148200, M), (14000, 149173))
        with self.assertRaises(calc.InterestTaxError):
            calc.split_monthly(10, 0)


class MonthlyTaxTest(TaxHelpers, unittest.TestCase):
    def monthly(self, **kw):
        return self.contract(tax_collection=M, tax_method=None, **kw)

    def rows(self, contract_id):
        return self.con.execute("SELECT amount, tax FROM installment_rows WHERE contract_id=? ORDER BY no",
                                (contract_id,)).fetchall()

    def tax_lines(self):
        return self.con.execute(
            "SELECT e.source_type, l.account_code, l.debit, l.credit FROM journal_lines l "
            "JOIN journal_entries e ON e.id=l.entry_id WHERE l.account_code='2350' ORDER BY e.id").fetchall()

    def test_full_tax_is_booked_at_signing_to_the_receivable_not_to_cash(self):
        c = self.monthly()
        lines = self.con.execute(
            "SELECT account_code, debit, credit FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id "
            "WHERE e.source_type='installment_contract' AND e.source_id=?", (c.id,)).fetchall()
        self.assertIn(("2350", 0, TAX), lines)
        self.assertIn(("1320", TAX, 0), lines)
        self.assertEqual(self.balance("1110"), 0)
        self.assertEqual((self.balance("1320"), -self.balance("2350")), (114000 + 34200 + TAX, 14000 + TAX))
        self.assertEqual(self.balance("2410"), -34200)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(self.row(c.id)[7:], (TAX, None))
        self.assertEqual(self.con.execute("SELECT tax_collection FROM installment_contracts WHERE id=?",
                                          (c.id,)).fetchone()[0], M)

    def test_credit_limit_includes_monthly_tax_but_not_tax_paid_at_signing(self):
        sale = self.sale()
        self.con.execute("UPDATE customers SET credit_limit=? WHERE id=?", (148200, self.customer))
        args = dict(request_key=self.key("c"), sale_id=sale.id, down=0, rate_bp=3000, months=12,
                    first_due="2026-12-10", national_id=NID, contract_date="2026-11-10")
        with self.assertRaisesRegex(ContractError, "حد ائتمان"):
            installments.post_contract(self.con, self.admin, tax_collection=M, **args)
        self.assertEqual(self.balance("1320"), 114000)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_contracts").fetchone()[0], 0)
        installments.post_contract(self.con, self.admin, tax_method="cash", **args)
        self.assertEqual(self.balance("1320"), 148200)

    def test_schedule_separates_tax_from_principal_and_interest(self):
        c = self.monthly()
        rows = self.rows(c.id)
        self.assertEqual([t for _, t in rows], [81] * 11 + [82])
        self.assertEqual(sum(a for a, _ in rows), c.contract_total)          # EIR input is unchanged
        self.assertEqual(sum(t for _, t in rows), TAX)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_rows "
                                          "WHERE amount <> principal + markup").fetchone()[0], 0)

    def test_collecting_everything_clears_receivable_and_never_repeats_the_tax(self):
        c = self.monthly()
        tax_before = self.tax_lines()
        view = installment_view.collection_view(self.con, c.id, "2026-11-10")
        self.assertEqual((view.remaining_total, view.monthly), (c.contract_total + TAX, (c.contract_total + TAX) // 12))
        for _ in range(12):
            row = installments.remaining_rows(self.con, c.id)[0]
            installments.collect_payment(self.con, self.admin, request_key=self.key("p"), contract_id=c.id,
                                         amount=row[4], method="cash", payment_date="2026-11-10")
        self.assertEqual(installments.remaining_rows(self.con, c.id), [])
        self.assertEqual(self.balance("1320"), 0)
        self.assertEqual(self.balance("1110"), c.contract_total + TAX)
        self.assertEqual(self.tax_lines(), tax_before)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_partial_and_early_payment_follow_oldest_first_with_the_tax_inside_the_row(self):
        c = self.monthly()
        first = installments.remaining_rows(self.con, c.id)[0]
        self.assertEqual(first[3], self.rows(c.id)[0][0] + 81)
        installments.collect_payment(self.con, self.admin, request_key=self.key("p"), contract_id=c.id,
                                     amount=first[3] - 1, method="cash", payment_date="2026-11-10")
        self.assertEqual(installments.remaining_rows(self.con, c.id)[0][4], 1)
        total_left = sum(r[4] for r in installments.remaining_rows(self.con, c.id))
        self.assertEqual(total_left, c.contract_total + TAX - (first[3] - 1))
        with self.assertRaises(ContractError):                               # more than the remaining
            installments.collect_payment(self.con, self.admin, request_key=self.key("p"), contract_id=c.id,
                                         amount=total_left + 1, method="cash", payment_date="2026-11-10")
        installments.collect_payment(self.con, self.admin, request_key=self.key("p"), contract_id=c.id,
                                     amount=total_left, method="cash", payment_date="2026-11-10")   # early, all
        self.assertEqual(installments.remaining_rows(self.con, c.id), [])
        self.assertEqual(len(self.tax_lines()), 2)                           # the sale and the contract only

    def test_down_payment_cases_leave_no_tax_cash_at_signing(self):
        contract = self.monthly(down=14000)
        view = party_ledger.page(self.con, self.admin, "customer", self.customer, mode="1320", oldest=True)
        movement = next(r for r in view.rows if r.key == ("installment_contract", contract.id))
        actual = self.con.execute(
            "SELECT sum(l.debit),sum(l.credit) FROM journal_entries e JOIN journal_lines l ON l.entry_id=e.id "
            "WHERE e.source_type='installment_contract' AND e.source_id=? AND l.account_code='1320'",
            (contract.id,)).fetchone()
        self.assertEqual((movement.debit, movement.credit), actual)
        self.assertGreater(movement.debit, 0)
        self.assertEqual(movement.credit, 14000)
        self.assertEqual(view.period.closing, self.balance("1320"))
        self.assertEqual(sum(r.kind == "installment_contract" for r in view.rows), 1)
        self.assertEqual(self.balance("1110"), 14000)
        zero = self.monthly()
        self.assertEqual(self.balance("1110"), 14000)
        self.assertEqual(self.row(zero.id)[8], None)

    def test_overdue_and_aging_include_the_tax_and_default_posts_nothing(self):
        c = self.monthly()
        entries = self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0]
        view = installment_view.collection_view(self.con, c.id, "2027-12-31")
        self.assertEqual((view.overdue_count, view.overdue_amount), (12, c.contract_total + TAX))
        listed = installment_view.list_view(self.con, today="2027-12-31")
        self.assertEqual(listed.kpis.late_amount, c.contract_total + TAX)
        table = reports.build(self.con, "aging", "2020-01-01", "2027-12-31")
        self.assertEqual(table.rows[-1][1][-1], c.contract_total + TAX)        # grand total of the aging report
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_entries").fetchone()[0], entries)

    def test_eir_inputs_and_recognition_are_identical_in_both_modes(self):
        up, mo = self.contract(), self.monthly()
        closed = date(2026, 11, 30)
        a = interest_recognition.evaluate(self.con, up.id, "2026-11", closed)
        b = interest_recognition.evaluate(self.con, mo.id, "2026-11", closed)
        self.assertEqual((a[0], a[1]), (b[0], b[1]))
        cashflows = [self.con.execute("SELECT due_date, amount FROM installment_rows WHERE contract_id=? "
                                      "ORDER BY no", (c.id,)).fetchall() for c in (up, mo)]
        self.assertEqual(cashflows[0], cashflows[1])

    def test_displayed_totals_match_the_schedule_and_the_receivable_in_both_modes(self):
        for kw in ({"tax_collection": M, "tax_method": None}, {}, {"tax_collection": M, "tax_method": None, "down": 14000}):
            before = self.balance("1320")
            view = installment_view.get_contract(self.con, self.contract(**kw).id)
            due = sum(r[2] + r[6] for r in view.rows)
            spread = sum(r[6] for r in view.rows)
            self.assertEqual(view.instalments_due, due)
            self.assertEqual(view.customer_total, view.down + due + (view.interest_tax - spread))
            self.assertEqual(self.balance("1320") - before, due)              # the receivable is the schedule
            self.assertEqual(installment_view.collection_view(self.con, view.id).remaining_total, due)
            self.assertEqual(spread, view.interest_tax if view.tax_collection == M else 0)

    def test_cancelling_or_returning_is_refused_in_this_mode_too(self):
        c = self.monthly()
        sale_id, line_id = self.con.execute(
            "SELECT s.id, l.id FROM installment_contracts c JOIN sales s ON s.id=c.sale_id "
            "JOIN sale_lines l ON l.sale_id=s.id WHERE c.id=?", (c.id,)).fetchone()
        with self.assertRaises(ReturnError):
            sale_returns.preview_installment_refund(self.con, sale_id, [ReturnLineIn(line_id, 1)], "2026-11-12")

    def test_vat_report_ties_and_settings_changes_do_not_touch_the_contract(self):
        c = self.monthly()
        table = reports.build(self.con, "vat", "2020-01-01", "2099-12-31")
        self.assertIn("تطابق الدفتر", table.subtitle)
        self.assertEqual(dict(x for _, x in table.rows)["ضريبة فوائد التقسيط"], TAX)
        before = self.rows(c.id)
        self.configure(installment_base="after_tax", reference_rate_bp=2000)
        self.assertEqual(self.rows(c.id), before)
        view = installment_view.get_contract(self.con, c.id)
        self.assertEqual((view.tax_collection, view.interest_tax, sum(r[6] for r in view.rows)), (M, TAX, TAX))

    def test_feature_off_and_old_contracts_are_untouched(self):
        self.configure(installment_enabled=False)
        c = self.contract(tax_method=None)
        self.assertEqual((self.rows(c.id)[0][1], self.row(c.id)), (0, (None,) * 9))
        self.assertIsNone(installment_view.get_contract(self.con, c.id).tax_collection)

    def test_choice_is_validated_fixed_and_part_of_the_replay_identity(self):
        with self.assertRaises(ContractError):
            self.contract(tax_collection="weekly")
        sale = self.sale()
        args = dict(request_key="collect-key-1", sale_id=sale.id, down=0, rate_bp=3000, months=12,
                    first_due="2026-12-10", national_id=NID, contract_date="2026-11-10")
        first = installments.post_contract(self.con, self.admin, tax_method=None, tax_collection=M, **args)
        self.assertTrue(installments.post_contract(self.con, self.admin, tax_method=None, tax_collection=M,
                                                   **args).replayed)
        with self.assertRaises(ContractError):
            installments.post_contract(self.con, self.admin, tax_method="cash", **args)
        with self.assertRaises(sqlite3.DatabaseError):                       # fixed after approval
            self.con.execute("UPDATE installment_contracts SET tax_collection='upfront' WHERE id=?", (first.id,))
        with self.assertRaises(sqlite3.DatabaseError):                       # a tax share needs a monthly contract
            up = self.contract()
            self.con.execute("INSERT INTO installment_rows (contract_id, no, due_date, principal, markup, amount, "
                             "balance_after, tax) VALUES (?,99,'2030-01-01',1,0,1,0,1)", (up.id,))

    def test_reference_rate_is_checked_on_the_sale_date_not_the_contract_date(self):
        from morv.infra import settings
        sale = self.sale()                                                   # sold on 2026-11-10
        args = dict(sale_id=sale.id, down=0, rate_bp=3000, months=12, first_due="2026-12-20", national_id=NID,
                    contract_date="2026-11-15", tax_method="cash")
        settings.put(self.con, "tax.installment.reference_date", "2026-11-12")     # after the sale, before the contract
        with self.assertRaises(ContractError) as ctx:
            installments.post_contract(self.con, self.admin, request_key="sale-date-1", **args)
        self.assertIn("البيع", str(ctx.exception))
        settings.put(self.con, "tax.installment.reference_date", "2026-11-10")
        self.assertEqual(self.row(installments.post_contract(self.con, self.admin, request_key="sale-date-2",
                                                             **args).id)[7], TAX)


if __name__ == "__main__":
    unittest.main()
