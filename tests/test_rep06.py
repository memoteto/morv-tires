"""REP06 purchase reports: grouping and price trend, supplier returns, supplier performance and access."""
from datetime import date

from morv.core import report_access
from morv.infra import purchase_returns, reports, settings, users
from morv.infra.purchase_returns import ReturnLine
from morv.infra.purchasing import PurchaseLine
from morv.infra.reports import ReportError
from tests import test_purchasing as fixture

NOV = ("2026-11-01", "2026-11-30")
TODAY = date.today().isoformat()


class _Shop(fixture.Base):
    """Supplier A buys in October and November, supplier B in November; two returns on the October line."""

    def setUp(self):
        super().setUp()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد ثانٍ','مورد ثانٍ','01000000002')")
        self.sup_b = self.con.execute("SELECT id FROM suppliers WHERE name = 'مورد ثانٍ'").fetchone()[0]
        self.buy(self.tire, 4, 100000, invoice_date="2026-10-10")
        self.buy(self.tire, 2, 120000, invoice_date="2026-11-05")
        self.buy(self.tire2, 1, 50000, invoice_date="2026-11-06")
        self.buy(self.tire, 2, 110000, invoice_date="2026-11-07", supplier_id=self.sup_b)
        self.october_line = self.con.execute(
            "SELECT pl.id FROM purchase_lines pl JOIN purchase_invoices p ON p.id = pl.invoice_id "
            "WHERE p.invoice_date = '2026-10-10'").fetchone()[0]

    def give_back(self, qty, settlement=None, day="2026-11-12"):
        self.n += 1
        extra = {"settlement_amount": settlement, "settlement_reason": "خصم المورد"} if settlement else {}
        return purchase_returns.post_return(
            self.con, self.admin, request_key=f"ret-key-{self.n:04d}", supplier_id=self.sup,
            lines=[ReturnLine(self.october_line, qty)], reason="عيب تصنيع", return_date=day, **extra)

    def table(self, key, start=NOV[0], end=NOV[1], account="", compare=False):
        return reports.build(self.con, key, start, end, account, compare)


class PurchasePriceTrendTest(_Shop):
    def test_default_view_is_unchanged_and_ties(self):
        t = self.table("purchases")
        self.assertEqual(t.headers[0], "المورد / الصنف")
        self.assertEqual(t.rows[-1][1][3], 510000)
        self.assertIn("يطابق الدفتر", t.subtitle)

    def test_item_grouping_merges_suppliers_and_ties(self):
        t = self.table("purchases", account="item")
        rows = {c[0]: c for k, c in t.rows if k == "line"}
        self.assertEqual((rows["TR-1"][2], rows["TR-1"][3], rows["TR-1"][4]), ("4", 460000, 115000))
        self.assertEqual(rows["TR-2"][4], 50000)
        self.assertEqual(t.rows[-1][1][3], 510000)
        self.assertIn("يطابق الدفتر", t.subtitle)

    def test_unknown_grouping_is_refused(self):
        with self.assertRaises(ReportError):
            self.table("purchases", account="customer")

    def test_brand_grouping_names_items_without_a_brand(self):
        self.con.execute("UPDATE items SET brand = 'Michelin' WHERE id = ?", (self.tire,))
        rows = {c[0]: c for k, c in self.table("purchases", account="brand").rows if k == "line"}
        self.assertEqual((rows["Michelin"][1], rows["Michelin"][3]), ("4", 115000))
        self.assertEqual(rows["بلا ماركة"][1], "1")

    def test_price_is_quantity_weighted_against_the_previous_period(self):
        t = self.table("purchases", account="item", compare=True)
        rows = {c[0]: c for k, c in t.rows if k == "line"}
        # November: 2 at 120000 and 2 at 110000 average 115000; October: 4 at 100000
        self.assertEqual(rows["TR-1"][2:], ("4", 115000, "4", 100000, "15.0%"))
        self.assertEqual(rows["TR-2"][2:], ("1", 50000, "0", None, ""))
        self.assertIn("2026-10-01 إلى 2026-10-30", t.subtitle)

    def test_supplier_grouping_compares_each_suppliers_own_price(self):
        t = self.table("purchases", account="supplier", compare=True)
        rows = {(c[0], c[1]): c for k, c in t.rows if k == "line"}
        self.assertEqual(rows[("مورد وهمي", "TR-1")][3:], ("2", 120000, "4", 100000, "20.0%"))
        self.assertEqual(rows[("مورد ثانٍ", "TR-1")][4], 110000)

    def test_inclusive_and_exclusive_invoices_compare_on_the_same_tax_free_basis(self):
        settings.put(self.con, "tax.enabled", "1")
        settings.put(self.con, "tax.rate", "1400")
        item = self.item("tire", "TX-1")
        self.buy(item, 1, 10000, invoice_date="2026-10-15", lines=[PurchaseLine(item, 1, 10000, "2324", input_tax_rate=1400,
                                                                                  input_tax_deductible=True)],
                 prices_tax_inclusive=False)
        self.buy(item, 1, 11400, invoice_date="2026-11-15", lines=[PurchaseLine(item, 1, 11400, "2324", input_tax_rate=1400,
                                                                                  input_tax_deductible=True)],
                 prices_tax_inclusive=True)
        rows = {c[0]: c for k, c in self.table("purchases", account="item", compare=True).rows if k == "line"}
        self.assertEqual(rows["TX-1"][2:], ("1", 10000, "1", 10000, "0.0%"))


class PurchaseReturnsTest(_Shop):
    def setUp(self):
        super().setUp()
        self.give_back(1)
        self.second = self.give_back(1, settlement=90000)

    def test_settlement_is_separate_from_stock_value_and_ties_to_2110(self):
        t = self.table("purchase_returns")
        by_supplier = {c[0]: c for k, c in t.rows if k == "line" and c[0] == "مورد وهمي"}
        self.assertEqual(by_supplier["مورد وهمي"][1:], ("2", "0", "2", 190000, 200000, -10000))
        self.assertIn("يطابق الدفتر", t.subtitle)
        self.assertEqual(sum(1 for k, _c in t.rows if k == "total"), 3)

    def test_a_reversal_subtracts_on_its_own_posting_date_not_the_original_date(self):
        purchase_returns.reverse_return(self.con, self.admin, request_key="rev-key-0001", return_id=self.second.id,
                                        reason="رفض المورد")
        november = self.table("purchase_returns")
        self.assertEqual([c for k, c in november.rows if k == "total"][0][4], 190000)
        whole = self.table("purchase_returns", NOV[0], TODAY)
        self.assertEqual([c for k, c in whole.rows if k == "total"][0][1:], ("2", "1", "1", 100000, 100000, 0))
        self.assertIn("يطابق الدفتر", whole.subtitle)
        reasons = {c[0]: c for k, c in whole.rows if k == "line" and c[0] == "عيب تصنيع"}
        self.assertEqual(reasons["عيب تصنيع"][4], 100000)

    def test_a_period_without_returns_is_empty_and_ties(self):
        t = self.table("purchase_returns", "2026-12-01", "2026-12-02")
        self.assertEqual({k for k, _c in t.rows}, {"head", "total"})
        self.assertIn("يطابق الدفتر", t.subtitle)


class SupplierPerformanceTest(_Shop):
    def setUp(self):
        super().setUp()
        self.give_back(1)
        self.give_back(1, settlement=90000)

    def test_volume_share_and_return_rate_on_the_period_purchases(self):
        t = self.table("supplier_performance")
        rows = {c[0]: c for k, c in t.rows if k == "line"}
        self.assertEqual(rows["مورد وهمي"][1:], ("2", 290000, "56.9%", 190000, "65.5%", "2", "2"))
        self.assertEqual(rows["مورد ثانٍ"][1:], ("1", 220000, "43.1%", 0, "0.0%", "0", "0"))
        self.assertEqual(t.rows[-1][1][1:4], ("3", 510000, "100.0%"))
        self.assertEqual(t.rows[-1][1][4:6], (190000, "37.3%"))
        self.assertIn("يطابق الدفتر", t.subtitle)
        self.assertIn("فواتير الفترات السابقة", t.subtitle)

    def test_returns_without_purchases_in_the_period_show_no_percentage(self):
        t = self.table("supplier_performance", "2026-11-10", "2026-11-30")
        rows = {c[0]: c for k, c in t.rows if k == "line"}
        self.assertEqual(rows["مورد وهمي"][2:6], (0, "", 190000, ""))
        self.assertEqual(rows["مورد وهمي"][6:], ("2", "2"))

    def test_purchases_in_the_period_with_no_activity_before_are_all_current(self):
        t = self.table("supplier_performance", "2026-10-01", "2026-10-31")
        rows = {c[0]: c for k, c in t.rows if k == "line"}
        self.assertEqual(rows["مورد وهمي"][2:6], (400000, "100.0%", 0, "0.0%"))


class AccessTest(_Shop):
    def setUp(self):
        super().setUp()
        self.give_back(1, settlement=90000)
        self.viewer = users.create_user(self.con, self.admin, "rep06v", "عارض", "Karim12345", "cashier")
        users.set_permission(self.con, self.admin, self.viewer.id, "reports.view", True)
        self.viewer = users.get_user(self.con, self.viewer.id)

    def test_purchases_stay_refused_without_cost_rights(self):
        with self.assertRaises(ReportError):
            reports.build_for(self.con, self.viewer, "purchases", *NOV, "item", True)

    def test_returns_hide_units_book_value_and_gap_for_a_view_only_reader(self):
        full = reports.build_for(self.con, self.admin, "purchase_returns", *NOV)
        t = reports.build_for(self.con, self.viewer, "purchase_returns", *NOV)
        self.assertEqual(t.headers, ("البيان", "مرتجعات", "عكوس", "قيمة التسوية"))
        self.assertEqual(len(t.rows), len(full.rows))
        for _kind, cells in t.rows:
            self.assertEqual(len(cells), len(t.headers))
        self.assertFalse(report_access.leaks("purchase_returns", t.headers, False))

    def test_performance_hides_units_so_no_unit_price_can_be_derived(self):
        t = reports.build_for(self.con, self.viewer, "supplier_performance", *NOV)
        self.assertNotIn("كمية مرتجعة", t.headers)
        self.assertNotIn("منها لفواتير قبل الفترة", t.headers)
        self.assertIn("نسبة المرتجع", t.headers)
        self.assertNotIn("القيمة", t.subtitle)

    def test_manager_sees_every_column(self):
        t = reports.build_for(self.con, self.admin, "supplier_performance", *NOV)
        self.assertIn("كمية مرتجعة", t.headers)

    def test_building_changes_no_row(self):
        tables = ("purchase_returns", "journal_entries", "journal_lines", "purchase_invoices", "stock_movements")
        before = [self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables]
        for key in ("purchases", "purchase_returns", "supplier_performance"):
            self.table(key)
        self.assertEqual(before, [self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables])


class CatalogueTest(_Shop):
    def test_new_reports_join_the_purchases_group(self):
        group = dict(reports.GROUPS)["المشتريات والمخزون"]
        self.assertIn("purchase_returns", group)
        self.assertIn("supplier_performance", group)
        for key in ("purchase_returns", "supplier_performance"):
            self.assertIn(key, reports.TITLES)
        self.assertEqual(reports.NEEDS_PARAM["purchases"], "purchase_group")
        self.assertEqual([v for v, _l in reports.param_choices(self.con, "purchases")], ["supplier", "item", "brand"])
