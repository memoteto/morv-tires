"""REP05: installment expected collection, efficiency, late contracts and unrecognised interest."""
import unittest

from morv.core.report_access import SAFE_WITHOUT_COST
from morv.infra import installments, ledger, reports, users
from morv.infra.reports import ReportError
from tests.test_installment_return_eir import FullInstallmentReturnTest

KEYS = ("installment_expected", "installment_efficiency", "installment_late", "installment_interest")
START = "2025-01-01"


class _Contract(unittest.TestCase):
    """One 10-month contract of 115000 a row, due on the 13th from 2025-08-13."""

    def setUp(self):
        self.f = FullInstallmentReturnTest("make_sale")
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.con = self.f.con
        self.sale, self.line = self.f.make_sale()
        self.contract = self.f.contract(self.sale)
        self.n = 0

    def pay(self, amount, day):
        self.n += 1
        return installments.collect_payment(self.con, self.f.manager, request_key=f"rep05-payment-{self.n:04d}",
                                            contract_id=self.contract.id, amount=amount, method="cash", payment_date=day)

    def lines(self, key, start, end):
        return [c for k, c in reports.build(self.con, key, start, end).rows if k == "line"]


class MixedCollectionTest(_Contract):
    def setUp(self):
        super().setUp()
        self.pay(115000, "2025-08-13")      # row 1 on its due date
        self.pay(20000, "2025-08-30")       # row 2 before its month: prepaid
        self.pay(90000, "2025-09-20")       # row 2, leaving 5000
        self.pay(25000, "2025-10-05")       # 5000 arrears of row 2, 20000 of row 3
        self.pay(10000, "2025-10-06")       # partial payment on row 3
        self.pay(200000, "2025-10-07")      # 85000 closes row 3, 115000 is early payment of row 4

    def test_september_efficiency_with_prepaid_and_a_balance_still_open(self):
        rows = {c[0]: c for c in self.lines("installment_efficiency", "2025-09-01", "2025-09-30")}
        self.assertEqual(rows["مستحقات الفترة بعد المرتجعات"][1], 115000)
        self.assertEqual(rows["مسدّد قبل بداية الفترة"][1], 20000)
        self.assertEqual(rows["المطلوب تحصيله في الفترة"][1], 95000)
        self.assertEqual(rows["محصَّل من مستحقات الفترة"][1:], (90000, "94.7%"))
        self.assertEqual((rows["متبقٍ من مستحقات الفترة"][1], rows["تحصيل متأخرات من فترات سابقة"][1],
                          rows["سداد مبكر لأقساط لاحقة"][1]), (5000, 0, 0))
        table = reports.build(self.con, "installment_efficiency", "2025-09-01", "2025-09-30")
        self.assertEqual(table.rows[-1][1][:2], ("إجمالي التحصيل في الفترة", 90000))
        self.assertIn("يطابق الدفتر", table.subtitle)

    def test_october_separates_arrears_and_early_payment_from_the_periods_own_collection(self):
        rows = {c[0]: c for c in self.lines("installment_efficiency", "2025-10-01", "2025-10-31")}
        self.assertEqual(rows["محصَّل من مستحقات الفترة"][1:], (115000, "100.0%"))
        self.assertEqual((rows["تحصيل متأخرات من فترات سابقة"][1], rows["سداد مبكر لأقساط لاحقة"][1]), (5000, 115000))
        table = reports.build(self.con, "installment_efficiency", "2025-10-01", "2025-10-31")
        self.assertEqual(table.rows[-1][1][1], 235000)
        self.assertIn("يطابق الدفتر", table.subtitle)

    def test_a_period_without_dues_says_not_applicable_instead_of_zero_percent(self):
        rows = {c[0]: c for c in self.lines("installment_efficiency", "2024-01-01", "2024-12-31")}
        self.assertEqual(rows["محصَّل من مستحقات الفترة"][2], "غير منطبقة")
        self.assertNotIn("0.0%", [c[2] for c in rows.values()])

    def test_expected_collection_is_stated_as_of_the_end_date(self):
        sept = self.lines("installment_expected", "2025-09-01", "2025-09-30")
        self.assertEqual(sept, [("IC-2025-000001", "عميل وهمي", 1, 115000, 110000, 5000)])
        both = self.lines("installment_expected", "2025-09-01", "2025-10-31")
        self.assertEqual([c[3:] for c in both], [(115000, 115000, 0), (115000, 115000, 0)])
        self.assertIn("حتى 2025-09-30", reports.build(self.con, "installment_expected", "2025-09-01", "2025-09-30").subtitle)

    def test_late_contract_shows_count_amount_oldest_days_and_last_payment_at_the_historical_date(self):
        self.assertEqual(self.lines("installment_late", START, "2025-09-30"),
                         [("IC-2025-000001", "عميل وهمي", 1, 5000, "2025-09-13", "17", "2025-09-20")])
        self.assertEqual(self.lines("installment_late", START, "2025-10-20"), [])
        self.assertEqual(self.lines("installment_late", START, "2025-12-31"),
                         [("IC-2025-000001", "عميل وهمي", 1, 115000, "2025-12-13", "18", "2025-10-07")])    # row 4 was paid early

    def test_late_report_hides_identity_documents_and_guarantor_data(self):
        table = reports.build(self.con, "installment_late", START, "2025-12-31")
        self.assertEqual(table.headers, ("العقد", "العميل", "الأقساط المتأخرة", "المبلغ المتأخر", "أقدم استحقاق",
                                         "أيام التأخر", "آخر سداد"))
        text = repr(table.rows)
        self.assertNotIn("29001011201234", text)


class ReturnsTest(_Contract):
    def test_a_full_cancellation_removes_the_dues_it_cancelled_and_keeps_the_paid_row(self):
        self.pay(115000, "2025-08-13")
        self.f.cancel(self.sale, self.f.lines(self.line))                     # 2025-09-02
        self.assertEqual(self.lines("installment_late", START, "2025-12-31"), [])
        sept = self.lines("installment_expected", "2025-09-01", "2025-09-30")
        self.assertEqual(sept[0][3:], (0, 0, 0))
        rows = {c[0]: c for c in self.lines("installment_efficiency", "2025-09-01", "2025-09-30")}
        self.assertEqual(rows["محصَّل من مستحقات الفترة"][2], "غير منطبقة")
        before = self.lines("installment_late", START, "2025-08-31")
        self.assertEqual(before, [])

    def test_before_the_return_date_the_unpaid_row_is_still_late(self):
        self.f.cancel(self.sale, self.f.lines(self.line))
        self.assertEqual(self.lines("installment_late", START, "2025-08-31"),
                         [("IC-2025-000001", "عميل وهمي", 1, 115000, "2025-08-13", "18", "")])
        self.assertEqual(self.lines("installment_late", START, "2025-09-30"), [])


class InterestTest(_Contract):
    def test_pending_interest_plus_future_interest_equals_the_deferred_account(self):
        table = reports.build(self.con, "installment_interest", START, "2025-12-31")
        book = ledger.account_balance(self.con, "2410") * -1
        totals = {c[1]: c[3] for k, c in table.rows if k in ("total", "grand")}
        self.assertEqual(totals["رصيد الفوائد المؤجلة 2410"], book)
        self.assertEqual(totals["إجمالي غير المعترف به"] + totals["فوائد مستقبلية غير مستحقة"], book)
        lines = [c for k, c in table.rows if k == "line"]
        self.assertEqual(len(lines), 6)                                       # Jul..Dec months ended by 2025-12-31
        self.assertEqual(sum(c[3] for c in lines), totals["إجمالي غير المعترف به"])
        self.assertTrue(all(c[4] == "جاهز للترحيل" for c in lines))

    def test_an_early_date_has_nothing_pending_and_all_interest_is_future(self):
        table = reports.build(self.con, "installment_interest", START, "2025-07-12")
        totals = {c[1]: c[3] for k, c in table.rows if k in ("total", "grand")}
        self.assertEqual(totals["إجمالي غير المعترف به"], 0)
        self.assertEqual(totals["فوائد مستقبلية غير مستحقة"], totals["رصيد الفوائد المؤجلة 2410"])


class AccessAndSafetyTest(_Contract):
    def test_every_report_is_view_only_and_needs_no_cost_permission(self):
        self.assertTrue(set(KEYS) <= SAFE_WITHOUT_COST)
        viewer = users.create_user(self.con, self.f.manager, "rep05_view", "عارض", "Karim12345", "cashier")
        users.set_permission(self.con, self.f.manager, viewer.id, "reports.view", True)
        viewer = users.get_user(self.con, viewer.id)
        for key in KEYS:
            with self.subTest(key):
                self.assertEqual(reports.build_for(self.con, viewer, key, START, "2025-12-31").key, key)

    def test_building_changes_no_row(self):
        self.pay(115000, "2025-08-13")
        tables = ("installment_payments", "installment_payment_lines", "interest_recognitions", "journal_entries",
                  "journal_lines", "audit_log")
        count = lambda: [self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables]  # noqa: E731
        before = count()
        for key in KEYS:
            reports.build(self.con, key, START, "2025-12-31")
        self.assertEqual(count(), before)

    def test_an_invalid_range_is_refused(self):
        with self.assertRaises(ReportError):
            reports.build(self.con, "installment_efficiency", "2025-10-01", "2025-09-01")


if __name__ == "__main__":
    unittest.main()
