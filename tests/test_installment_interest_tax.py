"""Installment-interest VAT: reference limit, both bases, snapshot, entries, settings changes and refusals."""
import unittest
from dataclasses import replace

from morv.core import installment_tax as calc
from morv.core.sales_rules import Payment
from morv.infra import installments, interest_recognition, ledger, reports, sale_returns, settings, tax_settings
from morv.infra.installments import ContractError
from morv.infra.sale_returns import ReturnError, ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests.test_sale_output_vat import _Fixture

REF = 2725          # fake central-bank rate for tests only
NID = "29001011201234"


class CalculatorTest(unittest.TestCase):
    def run_calc(self, method, financed=114000, gross=114000, goods_tax=14000, rate=3000, months=12, ref=REF):
        markup = (financed * rate + 5000) // 10000
        return calc.compute(method, financed, gross, goods_tax, markup, months, ref, 1400)

    def test_both_bases_when_interest_is_above_the_reference(self):
        after = self.run_calc(calc.AFTER_TAX)
        self.assertEqual((after.base, after.reference_interest, after.taxable_interest, after.tax),
                         (114000, 31065, 3135, 439))
        before = self.run_calc(calc.BEFORE_TAX)
        self.assertEqual((before.base, before.reference_interest, before.taxable_interest, before.tax),
                         (100000, 27250, 6950, 973))

    def test_interest_below_or_equal_to_the_reference_is_not_taxed(self):
        for method in calc.BASES:
            self.assertEqual(self.run_calc(method, rate=2000).tax, 0)
        equal = self.run_calc(calc.AFTER_TAX, rate=REF)
        self.assertEqual((equal.reference_interest, equal.taxable_interest, equal.tax), (31065, 0, 0))

    def test_partial_down_payment_and_term_change_the_limit(self):
        partial = self.run_calc(calc.BEFORE_TAX, financed=100000)
        self.assertEqual((partial.base, partial.reference_interest), (87719, 23903))
        short = self.run_calc(calc.AFTER_TAX, months=6)
        self.assertEqual(short.reference_interest, 15533)       # 31065 / 2 rounded half-up
        self.assertEqual(self.run_calc(calc.BEFORE_TAX, goods_tax=0).base, 114000)

    def test_rounding_is_half_up_in_piasters(self):
        self.assertEqual(calc.compute(calc.AFTER_TAX, 1000, 1000, 0, 200, 1, 1200, 1400).reference_interest, 10)
        self.assertEqual(calc.compute(calc.AFTER_TAX, 1000, 1000, 0, 100, 1, 1000, 1400).reference_interest, 8)
        self.assertEqual(calc.compute(calc.AFTER_TAX, 1, 1, 0, 1, 12, 5000, 5000).reference_interest, 1)
        self.assertEqual(calc._half_up(5, 2), 3)

    def test_invalid_inputs_are_refused(self):
        for bad in ({"method": "x"}, {"months": 0}, {"markup": -1}, {"goods_tax": 200000}):
            args = dict(method=calc.AFTER_TAX, financed=1000, gross=1000, goods_tax=0, markup=10, months=3,
                        reference_bp=REF, rate_bp=1400) | bad
            with self.assertRaises(calc.InterestTaxError):
                calc.compute(**args)


class TaxHelpers(_Fixture):
    version = 44

    def setUp(self):
        super().setUp()
        self.n = 0
        self.configure()

    def key(self, prefix="it"):
        self.n += 1
        return f"{prefix}-key-{self.n:05d}"

    def configure(self, **changes):
        base = replace(tax_settings.load(self.con), enabled=True, installment_enabled=True,
                       reference_rate_bp=REF, reference_date="2026-11-01")
        tax_settings.save(self.con, self.admin, replace(base, **changes), "إعداد اختبار", confirmed=True)

    def sale(self):
        return self.post(self.key("s"), [SaleLineIn(self.service, 1, 100000)], [Payment("installment", 114000)],
                         customer_id=self.customer, prices_tax_inclusive=False)

    def contract(self, *, down=0, rate=3000, months=12, tax_method="cash", **kw):
        return installments.post_contract(
            self.con, self.admin, request_key=self.key("c"), sale_id=self.sale().id, down=down, rate_bp=rate,
            months=months, first_due="2026-12-10", national_id=NID, contract_date="2026-11-10",
            down_method="cash" if down else None, tax_method=tax_method, **kw)

    def row(self, contract_id):
        cols = ("tax_method", "tax_reference_bp", "tax_reference_date", "tax_rate_bp", "tax_base",
                "tax_reference_interest", "tax_taxable_interest", "tax_amount", "tax_pay_method")
        return self.con.execute(f"SELECT {', '.join(cols)} FROM installment_contracts WHERE id=?",
                                (contract_id,)).fetchone()


class ContractTaxTest(TaxHelpers, unittest.TestCase):
    def test_default_base_is_before_tax_and_snapshot_is_stored(self):
        c = self.contract()
        self.assertEqual(self.row(c.id), ("before_tax", REF, "2026-11-01", 1400, 100000, 27250, 6950, 973, "cash"))
        self.assertEqual(-self.balance("2350"), 14000 + 973)      # goods VAT plus interest VAT
        self.assertEqual(c.contract_total, 114000 + 34200)       # tax is outside the contract total
        self.assertEqual(self.con.execute("SELECT sum(amount) FROM installment_rows WHERE contract_id=?",
                                          (c.id,)).fetchone()[0], c.contract_total)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])

    def test_after_tax_option_gives_a_higher_limit(self):
        self.configure(installment_base="after_tax")
        c = self.contract()
        self.assertEqual(self.row(c.id)[4:8], (114000, 31065, 3135, 439))

    def test_partial_down_payment_uses_the_financed_amount_only(self):
        c = self.contract(down=14000)
        self.assertEqual(self.row(c.id)[4:8], (87719, 23903, 6097, 854))     # markup is 30% of the 100000 financed

    def test_tax_is_paid_at_signing_and_collection_never_repeats_it(self):
        c = self.contract()
        tax_in = self.balance("2350")
        installments.collect_payment(self.con, self.admin, request_key=self.key("p"), contract_id=c.id,
                                     amount=10000, method="cash", payment_date="2026-11-10")
        self.assertEqual(self.balance("2350"), tax_in)
        lines = self.con.execute(
            "SELECT account_code, debit, credit FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id "
            "WHERE e.source_type='installment_contract' AND e.source_id=?", (c.id,)).fetchall()
        self.assertIn(("2350", 0, 973), lines)
        self.assertIn(("1110", 973, 0), lines)
        self.assertEqual(sum(d for _, d, _ in lines), sum(k for _, _, k in lines))

    def test_interest_below_reference_posts_a_zero_tax_snapshot_and_no_tax_line(self):
        c = self.contract(rate=2000)
        self.assertEqual(self.row(c.id)[7:], (0, None))
        self.assertEqual(self.balance("2350"), -14000)

    def test_eir_recognition_is_unchanged_by_the_tax(self):
        c = self.contract()
        result = interest_recognition.evaluate(self.con, c.id, "2026-11", __import__("datetime").date(2026, 11, 30))
        self.assertIn(result[0], ("posted", "zero", "ready"))

    def test_settings_changes_do_not_touch_old_contracts(self):
        old = self.contract()
        before = self.row(old.id)
        self.configure(installment_base="after_tax", reference_rate_bp=2000)
        self.assertEqual(self.row(old.id), before)
        new = self.contract()
        self.assertEqual(self.row(new.id)[0:2], ("after_tax", 2000))

    def test_missing_or_future_reference_data_blocks_approval(self):
        settings.put(self.con, "tax.installment.reference_rate", "")
        with self.assertRaises(ContractError):
            self.contract()
        settings.put(self.con, "tax.installment.reference_rate", str(REF))
        settings.put(self.con, "tax.installment.reference_date", "2026-12-01")
        with self.assertRaises(ContractError):
            self.contract()
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_contracts").fetchone()[0], 0)

    def test_payment_method_and_expected_tax_are_enforced(self):
        with self.assertRaises(ContractError):
            self.contract(tax_method=None)
        with self.assertRaises(ContractError):
            self.contract(expected_tax=1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_contracts").fetchone()[0], 0)
        self.assertEqual(self.row(self.contract(expected_tax=973).id)[7], 973)

    def test_feature_off_leaves_no_trace(self):
        self.configure(installment_enabled=False)
        c = self.contract(tax_method=None)
        self.assertEqual(self.row(c.id), (None,) * 9)
        self.assertEqual(self.balance("2350"), -14000)

    def test_vat_report_shows_the_interest_tax_and_ties_to_the_ledger(self):
        self.contract()
        table = reports.build(self.con, "vat", "2020-01-01", "2099-12-31")
        self.assertIn("تطابق الدفتر", table.subtitle)
        rows = dict(c for _, c in table.rows)
        self.assertEqual((rows["ضريبة فوائد التقسيط"], rows["صافي ضريبة المخرجات"]), (973, 14000 + 973))

    def test_vat_report_has_no_interest_line_when_never_used(self):
        self.configure(installment_enabled=False)
        self.contract(tax_method=None)
        table = reports.build(self.con, "vat", "2020-01-01", "2099-12-31")
        self.assertNotIn("ضريبة فوائد التقسيط", dict(c for _, c in table.rows))

    def test_cancelling_a_taxed_contract_is_refused_even_after_the_setting_is_switched_off(self):
        c = self.contract()
        sale_id, line_id = self.con.execute(
            "SELECT s.id, l.id FROM installment_contracts c JOIN sales s ON s.id=c.sale_id "
            "JOIN sale_lines l ON l.sale_id=s.id WHERE c.id=?", (c.id,)).fetchone()
        self.configure(installment_enabled=False)
        with self.assertRaises(ReturnError) as ctx:
            sale_returns.preview_installment_refund(self.con, sale_id, [ReturnLineIn(line_id, 1)], "2026-11-12")
        self.assertIn("ضريبة فوائد", str(ctx.exception))

    def test_contract_view_exposes_the_tax_only_when_it_exists(self):
        from morv.infra import installment_view
        taxed = self.contract()
        self.assertEqual(installment_view.get_contract(self.con, taxed.id).interest_tax, 973)
        self.configure(installment_enabled=False)
        plain = self.contract(tax_method=None)
        self.assertEqual(installment_view.get_contract(self.con, plain.id).interest_tax, 0)

    def test_replay_returns_the_same_contract_without_a_second_tax(self):
        sale = self.sale()
        args = dict(request_key="replay-key-1", sale_id=sale.id, down=0, rate_bp=3000, months=12,
                    first_due="2026-12-10", national_id=NID, contract_date="2026-11-10", tax_method="cash")
        first = installments.post_contract(self.con, self.admin, **args)
        again = installments.post_contract(self.con, self.admin, **args)
        self.assertTrue(again.replayed)
        self.assertEqual((first.id, self.balance("2350")), (again.id, -(14000 + 973)))


if __name__ == "__main__":
    unittest.main()
