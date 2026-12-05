"""REP04: profit grouping, previous-period comparison, discounts and the returns document list."""
import unittest

from morv.core.sales_rules import Payment
from morv.infra import income_statement, profit_report, reports, sale_returns, sales, users
from morv.infra.reports import ReportError
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests.test_reports_batch3 import _Shop

NOV = ("2026-11-01", "2026-11-30")
DEC = ("2026-12-01", "2026-12-31")


class _Profit(_Shop):
    def setUp(self):
        super().setUp()
        for item, brand, size in ((self.tire, "Michelin", "205/55R16"), (self.idle_tire, "Pirelli", "195/65R15")):
            self.con.execute("UPDATE items SET brand = ? WHERE id = ?", (brand, item))
            self.con.execute("INSERT INTO item_attrs (item_id, field_key, value) VALUES (?, 'size', ?)", (item, size))

    def user_with(self, name, *perms):
        user = users.create_user(self.con, self.admin, name, name, "Karim12345", "cashier")
        for perm in perms:
            users.set_permission(self.con, self.admin, user.id, perm, True)
        return users.get_user(self.con, user.id)

    def discounted_sale(self):
        """One TR-2 unit at 150000 with a 10000 line discount and a 5000 invoice discount, to a named customer."""
        return sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=self.cust,
                               lines=[SaleLineIn(self.idle_tire, 1, 150000, line_discount=10000)],
                               payments=[Payment("cash", 135000, received=135000)], sale_date="2026-11-15", invoice_discount=5000)

    def give_back(self, sale, qty, day, line_index=0):
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=? ORDER BY id", (sale.id,)).fetchall()[line_index][0]
        return sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale.id,
                                        lines=[ReturnLineIn(line, qty, "sound")], reason="عيب في الصنف", return_date=day)

    def rows(self, table):
        return {cells[: len(cells) - 8 if len(cells) > 8 else 1]: cells for kind, cells in table.rows if kind == "line"}

    def table(self, group="item", compare=False, period=NOV):
        return reports.build(self.con, "sales_profit", *period, group, compare)


class GroupingTest(_Profit):
    def setUp(self):
        super().setUp()
        self.discounted_sale()
        self.sell("2026-11-16", [SaleLineIn(self.service, 1, 50000)], [Payment("cash", 50000, received=50000)])

    def totals(self, table):
        return table.rows[-1][1][-6:]

    def test_item_rows_hand_computed_with_discounts_counted_once(self):
        rows = {c[0]: c for k, c in self.table().rows if k == "line"}
        self.assertEqual(rows["TR-1"][2:], ("3", 600000, 0, 320000, 280000, "46.7%", 0))
        self.assertEqual(rows["TR-2"][2:], ("1", 135000, 0, 90000, 45000, "33.3%", 15000))
        self.assertEqual(rows["SV-1"][2:], ("1", 50000, 0, 0, 50000, "100.0%", 0))
        stored = self.con.execute("SELECT sum(line_discount + invoice_discount) FROM sales").fetchone()[0]
        self.assertEqual((stored, self.table().rows[-1][1][-1]), (15000, 15000))

    def test_every_grouping_sums_to_the_same_totals_and_the_income_statement(self):
        gross = income_statement.build(self.con, *NOV).gross_profit
        grand = {g: self.totals(self.table(g)) for g, _l in profit_report.CHOICES}
        self.assertEqual(len({v for v in grand.values()}), 1)
        self.assertEqual(grand["item"][3], gross)                                              # profit column
        self.assertEqual(grand["item"][0:2], (785000, 0))

    def test_brand_kind_size_and_customer_groups(self):
        def table_rows(group):
            return {c[0]: c[1:] for k, c in self.table(group).rows if k == "line"}
        self.assertEqual(table_rows("brand")["Michelin"][1], 600000)
        self.assertEqual(table_rows("brand")["بلا ماركة"][1], 50000)                          # the service has no brand
        self.assertEqual({k: v[1] for k, v in table_rows("kind").items()}, {"إطارات": 735000, "خدمات": 50000})
        self.assertEqual(table_rows("size")["195/65R15"][1], 135000)
        self.assertEqual(table_rows("size")["بلا مقاس"][1], 50000)
        customers = table_rows("customer")
        self.assertEqual((customers["عميل وهمي"][1], customers["عميل وهمي"][4]), (135000, 45000))   # gross profit of the customer
        self.assertEqual(customers["بيع بلا عميل"][1], 650000)

    def test_brand_and_size_are_labelled_as_current_card_data(self):
        self.assertIn("بيانات الصنف الحالية", self.table("brand").subtitle)
        self.assertIn("بيانات الصنف الحالية", self.table("size").subtitle)
        self.assertNotIn("بيانات الصنف الحالية", self.table("item").subtitle)
        self.assertIn("قبل المصروفات", self.table("customer").subtitle)

    def test_an_unknown_grouping_is_refused_and_the_default_is_by_item(self):
        with self.assertRaises(ReportError):
            self.table("colour")
        self.assertEqual(reports.build(self.con, "sales_profit", *NOV), self.table("item"))

    def test_returns_reduce_sales_cost_and_quantity_in_every_group(self):
        sale = self.sale
        self.give_back(sale, 1, "2026-11-20")                                                   # returned unit cost 100000
        for group in ("item", "brand", "kind", "size", "customer"):
            with self.subTest(group):
                self.assertEqual(self.totals(self.table(group))[1], 200000)
        gross = income_statement.build(self.con, *NOV).gross_profit
        self.assertEqual(self.totals(self.table("brand"))[3], gross)
        rows = {c[0]: c for k, c in self.table().rows if k == "line"}
        self.assertEqual(rows["TR-1"][2:], ("2", 600000, 200000, 220000, 180000, "45.0%", 0))


class SameNameCustomersTest(_Profit):
    def test_two_customers_with_one_name_stay_separate_and_are_told_apart_by_phone(self):
        twin = self.con.execute("INSERT INTO customers (name,name_norm,mobile,credit_limit) VALUES "
                                "('عميل وهمي','عميل وهمي','01000000022',500000) RETURNING id").fetchone()[0]
        for cust, qty in ((self.cust, 1), (twin, 2)):
            sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=cust,
                            lines=[SaleLineIn(self.service, qty, 150000)], payments=[Payment("credit", 150000 * qty)],
                            sale_date="2026-11-15")
        rows = {c[0]: c for k, c in self.table("customer").rows if k == "line"}
        self.assertEqual(sorted(r for r in rows if r.startswith("عميل")), ["عميل وهمي · 01000000011", "عميل وهمي · 01000000022"])
        self.assertEqual((rows["عميل وهمي · 01000000011"][1], rows["عميل وهمي · 01000000022"][1]), ("1", "2"))
        self.assertEqual((rows["عميل وهمي · 01000000011"][2], rows["عميل وهمي · 01000000022"][2]), (150000, 300000))


    def assert_customer_totals(self, period, sales_total, gross):
        customer = self.table("customer", period=period)
        item = self.table("item", period=period)
        self.assertEqual(customer.rows[-1][1][2:], item.rows[-1][1][3:])
        self.assertEqual(customer.rows[-1][1][2], sales_total)
        self.assertEqual(customer.rows[-1][1][5], gross)
        self.assertEqual(gross, income_statement.build(self.con, *period).gross_profit)

    def test_named_customer_does_not_overwrite_anonymous_sales(self):
        self.con.execute("UPDATE customers SET name=?, name_norm=? WHERE id=?",
                         (profit_report.NO_CUSTOMER, profit_report.NO_CUSTOMER, self.cust))
        self.discounted_sale()
        self.sell("2026-11-16", [SaleLineIn(self.service, 1, 50000)], [Payment("cash", 50000, received=50000)])
        for customer, amount in ((None, 100000), (self.cust, 200000)):
            self.sell("2026-12-10", [SaleLineIn(self.service, 1, amount)],
                      [Payment("cash", amount, received=amount)], customer=customer)
        self.assert_customer_totals(NOV, 785000, 375000)
        self.assert_customer_totals(DEC, 300000, 300000)
        t = self.table("customer", True, DEC)
        rows = {c[0]: c for k, c in t.rows if k == "line"}
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[profit_report.NO_CUSTOMER][2:4], (100000, 650000))
        self.assertEqual(rows[f"{profit_report.NO_CUSTOMER} · #{self.cust}"][2:4], (200000, 135000))
        grand = t.rows[-1][1]
        self.assertEqual((grand[2], grand[3], grand[6], grand[7]), (300000, 785000, 300000, 375000))

    def test_generated_customer_labels_do_not_merge_distinct_ids_across_periods(self):
        base = "عميل وهمي"
        composite = f"{base} · 01000000011"
        ids = [self.cust]
        for name, phone in ((base, "01000000022"), (composite, "01000000033"),
                            (f"{composite} · #{self.cust}", "01000000044")):
            ids.append(self.con.execute(
                "INSERT INTO customers(name,name_norm,mobile,credit_limit) VALUES (?,?,?,500000) RETURNING id",
                (name, name, phone)).fetchone()[0])
        for customer, amount, day in ((ids[0], 100000, "2026-11-12"), (ids[1], 200000, "2026-11-13"),
                                      (ids[2], 300000, "2026-11-14"), (ids[3], 400000, "2026-12-14"),
                                      (ids[2], 500000, "2026-12-15")):
            self.sell(day, [SaleLineIn(self.service, 1, amount)], [Payment("cash", amount, received=amount)],
                      customer=customer)
        self.assert_customer_totals(NOV, 1200000, 880000)
        self.assert_customer_totals(DEC, 900000, 900000)
        t = self.table("customer", True, DEC)
        rows = [c for k, c in t.rows if k == "line"]
        self.assertEqual(len(rows), 5)
        self.assertEqual(len({c[0] for c in rows}), 5)
        self.assertEqual(sorted((c[2], c[3]) for c in rows),
                         [(0, 100000), (0, 200000), (0, 600000), (400000, 0), (500000, 300000)])
        grand = t.rows[-1][1]
        self.assertEqual((grand[2], grand[3], grand[6], grand[7]), (900000, 1200000, 900000, 880000))


class CompareTest(_Profit):
    def setUp(self):
        super().setUp()
        self.sell("2026-11-11", [SaleLineIn(self.service, 1, 100000)], [Payment("cash", 100000, received=100000)])
        self.give_back(self.sale, 1, "2026-12-02")                                              # a return without a December sale
        sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                        lines=[SaleLineIn(self.idle_tire, 1, 150000)], payments=[Payment("cash", 150000, received=150000)],
                        sale_date="2026-12-03")

    def rows(self, table):
        return {c[0]: c for k, c in table.rows if k == "line"}

    def test_difference_and_percentage_are_hand_computed_for_every_case(self):
        t = self.table(compare=True, period=DEC)
        self.assertEqual(t.headers[:3], ("الكود", "الصنف", "الكمية الصافية"))
        rows = self.rows(t)
        # TR-1: December has only the return; November sold 3 at 200000 against a cost of 320000.
        self.assertEqual(rows["TR-1"][2:], ("-1", -200000, 600000, -800000, "-133.3%", -100000, 280000, -380000, "-135.7%"))
        self.assertEqual(rows["TR-2"][2:], ("1", 150000, 0, 150000, "جديد", 60000, 0, 60000, "جديد"))   # new this month
        self.assertEqual(rows["SV-1"][2:], ("0", 0, 100000, -100000, "-100.0%", 0, 100000, -100000, "-100.0%"))
        grand = t.rows[-1][1]
        self.assertEqual(grand[3:], (-50000, 700000, -750000, "-107.1%", -40000, 380000, -420000, "-110.5%"))

    def test_both_periods_tie_to_the_income_statement(self):
        t = self.table(compare=True, period=DEC)
        grand = t.rows[-1][1]
        self.assertEqual(grand[7], income_statement.build(self.con, *DEC).gross_profit)
        self.assertEqual(grand[8], income_statement.build(self.con, *NOV).gross_profit)

    def test_previous_period_follows_the_same_rule_as_the_income_statement(self):
        self.assertIn("2026-11-01 إلى 2026-11-30", self.table(compare=True, period=DEC).subtitle)
        with self.assertRaises(ReportError):
            self.table(compare=True, period=("0001-01-01", "0001-12-31"))

    def test_comparison_works_for_every_group(self):
        for group, _label in profit_report.CHOICES:
            with self.subTest(group):
                t = self.table(group, True, DEC)
                self.assertEqual(len(t.rows[-1][1]), len(t.headers))
                self.assertEqual(t.rows[-1][1][-8], sum(c[-8] for k, c in t.rows if k == "line"))


class AccessTest(_Profit):
    COST_DERIVED = ("التكلفة", "الربح", "الهامش", "الربح السابق", "فرق الربح", "تغير الربح")

    def setUp(self):
        super().setUp()
        self.discounted_sale()

    def test_a_view_only_reader_gets_no_cost_or_profit_in_any_group_or_comparison(self):
        viewer = self.user_with("rep04_view", "reports.view")
        admin_seen = reports.build_for(self.con, self.admin, "sales_profit", *DEC, "item", True)
        for group, _label in profit_report.CHOICES:
            for compare in (False, True):
                with self.subTest(group=group, compare=compare):
                    t = reports.build_for(self.con, viewer, "sales_profit", *NOV, group, compare)
                    self.assertFalse(set(t.headers) & set(self.COST_DERIVED), t.headers)
                    self.assertTrue(all(len(c) == len(t.headers) for _k, c in t.rows))
                    self.assertNotIn("التكلفة", t.subtitle)
        self.assertIn("الربح", admin_seen.headers)

    def test_a_table_built_with_cost_rights_cannot_be_exported_after_they_are_withdrawn(self):
        actor = self.user_with("rep04_cost", "reports.view", "items.cost_view")
        t = reports.build_for(self.con, actor, "sales_profit", *NOV, "brand", True)
        self.assertIn("الربح", t.headers)
        reports.require_table(self.con, actor, t)
        users.set_permission(self.con, self.admin, actor.id, "items.cost_view", False)
        with self.assertRaises(ReportError):
            reports.require_table(self.con, users.get_user(self.con, actor.id), t)


class ReturnsListTest(_Profit):
    def test_documents_list_ties_to_the_sections_and_to_account_4190(self):
        self.give_back(self.sale, 1, "2026-11-12")
        sale = self.discounted_sale()
        self.give_back(sale, 1, "2026-11-20")
        t = reports.build(self.con, "returns", *NOV)
        heads = [i for i, (k, c) in enumerate(t.rows) if k == "head"]
        self.assertEqual(t.rows[heads[-1]][1][0], "قائمة المستندات")
        docs = [c for k, c in t.rows[heads[-1] + 1:] if k == "line"]
        self.assertEqual(len(docs), 2)
        self.assertIn("عميل وهمي", docs[1][0])
        self.assertIn(sale.number, docs[1][0])
        self.assertEqual(sum(d[4] for d in docs), 200000 + 135000)
        by_reason = next(c for k, c in t.rows if k == "total")
        self.assertEqual(t.rows[-1][1][4], by_reason[4])
        self.assertIn("يطابق الدفتر", t.subtitle)

    def test_no_returns_leaves_an_empty_list_with_a_zero_total(self):
        t = reports.build(self.con, "returns", *NOV)
        self.assertEqual(t.rows[-1][1][4], 0)


class ReadOnlyTest(_Profit):
    def test_building_changes_no_row(self):
        self.discounted_sale()
        tables = ("sales", "sale_lines", "sale_returns", "stock_issues", "cost_allocations", "journal_entries", "audit_log")
        counts = lambda: [self.con.execute(f"SELECT count(*), coalesce(sum(rowid), 0) FROM {t}").fetchone() for t in tables]  # noqa: E731
        before = counts()
        for group, _l in profit_report.CHOICES:
            self.table(group, True, DEC)
        reports.build(self.con, "returns", *NOV)
        self.assertEqual(counts(), before)


if __name__ == "__main__":
    unittest.main()
