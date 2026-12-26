"""Journal, daily sales, top items, slow-moving items and supplier balance reports."""
import unittest

from morv.core.sales_rules import Payment
from morv.infra import ledger, purchasing, reports, sale_returns, sales, treasury
from morv.infra.db.connection import transaction
from morv.infra.purchasing import PurchaseLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.sales import SaleLineIn
from tests.test_reports_batch2 import _Base


class _Shop(_Base):
    def setUp(self):
        super().setUp()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        self.sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.tire, self.idle_tire = self.item("tire", "TR-1"), self.item("tire", "TR-2")
        self.service = self.item("service", "SV-1")
        self.cust = self.con.execute(
            "INSERT INTO customers (name,name_norm,mobile,credit_limit) VALUES ('عميل وهمي','عميل وهمي','01000000011',500000) "
            "RETURNING id").fetchone()[0]
        for item, qty, cost, dot in ((self.tire, 2, 100000, "2024"), (self.tire, 2, 120000, "2124"),
                                     (self.idle_tire, 1, 90000, "2024")):
            purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                    supplier_invoice_no=self.key("S"), invoice_date="2026-11-01",
                                    lines=[PurchaseLine(item, qty, cost, dot)])
        self.sale = self.sell("2026-11-10", [SaleLineIn(self.tire, 3, 200000)], [Payment("cash", 600000, received=600000)])

    def sell(self, day, lines, payments, customer=None):
        return sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=customer,
                               lines=lines, payments=payments, sale_date=day)


class JournalTest(_Shop):
    def test_entries_come_with_their_lines_and_balance(self):
        t = reports.journal(self.con, "2026-11-01", "2026-11-30")
        heads = [cells for kind, cells in t.rows if kind == "head"]
        self.assertTrue(any(h[1].startswith("بيع #") for h in heads))
        self.assertTrue(any(h[1].startswith("فاتورة شراء #") for h in heads))
        total = t.rows[-1][1]
        self.assertEqual(total[4], total[5])
        self.assertGreater(total[4], 0)

    def test_screen_limit_truncates_but_the_full_export_does_not(self):
        original = reports.JOURNAL_LIMIT
        reports.JOURNAL_LIMIT = 3
        self.addCleanup(setattr, reports, "JOURNAL_LIMIT", original)
        short = reports.journal(self.con, "2026-11-01", "2026-11-30")
        full = reports.journal(self.con, "2026-11-01", "2026-11-30", full=True)
        self.assertIn("أول", short.subtitle)
        self.assertLess(len(short.rows), len(full.rows))
        self.assertNotIn("أول", full.subtitle)

    def test_dates_outside_the_range_are_empty(self):
        self.assertEqual([k for k, _c in reports.journal(self.con, "2027-01-01", "2027-01-31").rows], ["grand"])


class DailySalesTest(_Shop):
    def test_days_split_payment_classes_and_net_of_returns(self):
        self.sell("2026-11-10", [SaleLineIn(self.tire, 1, 200000)], [Payment("credit", 200000)], customer=self.cust)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (self.sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=self.sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="عيب في الصنف", return_date="2026-11-12")
        t = reports.daily_sales(self.con, "2026-11-01", "2026-11-30")
        rows = {cells[0]: cells for kind, cells in t.rows if kind == "line"}
        self.assertEqual(rows["2026-11-10"][1:], ("2", 800000, 0, 800000, 600000, 0, 200000, 0, 0, 0))
        self.assertEqual(rows["2026-11-12"][1:5], ("0", 0, 200000, -200000))
        grand = t.rows[-1][1]
        self.assertEqual((grand[2], grand[3], grand[4]), (800000, 200000, 600000))

    def test_old_goods_is_its_own_column_matching_the_ledger_and_not_a_payment_class(self):
        from morv.core.old_goods import TradeIn
        sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None, sale_date="2026-11-15",
                        lines=[SaleLineIn(self.tire, 1, 300000)], payments=[Payment("cash", 240000, received=240000)],
                        trade_ins=[TradeIn("battery", "بطارية قديمة", 2, 60000)])
        t = reports.daily_sales(self.con, "2026-11-01", "2026-11-30")
        self.assertEqual(t.headers[-3:], ("قديم مستلم", "قديم مردود", "صافي القديم المستلم"))
        rows = {cells[0]: cells for kind, cells in t.rows if kind == "line"}
        day = rows["2026-11-15"]
        self.assertEqual((day[2], day[5], day[6], day[7], day[8]), (300000, 240000, 0, 0, 60000))
        self.assertEqual(day[2], day[5] + day[6] + day[7] + day[8])         # sales = money classes + old goods
        self.assertEqual(rows["2026-11-10"][8], 0)
        self.assertEqual(day[10], 60000)
        ledger_old = self.con.execute(
            "SELECT coalesce(sum(l.debit), 0) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "WHERE l.account_code = '1420' AND e.source_type = 'sale'").fetchone()[0]
        self.assertEqual(t.rows[-1][1][8], ledger_old)

    def test_returning_the_old_item_is_its_own_movement_and_a_refund_of_its_value_is_not(self):
        from morv.core.old_goods import TradeIn

        purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                supplier_invoice_no=self.key("S"), invoice_date="2026-11-02",
                                lines=[PurchaseLine(self.tire, 2, 100000, "2024")])

        def sale_with_old(day):
            sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None, sale_date=day,
                                   lines=[SaleLineIn(self.tire, 1, 300000)],
                                   payments=[Payment("cash", 240000, received=240000)],
                                   trade_ins=[TradeIn("battery", "بطارية قديمة", 1, 60000)])
            line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
            return sale, line
        item_sale, item_line = sale_with_old("2026-11-15")
        value_sale, value_line = sale_with_old("2026-11-16")
        for sale, line, handling, day in ((item_sale, item_line, "item", "2026-11-17"),
                                          (value_sale, value_line, "value", "2026-11-18")):
            sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale.id,
                                     lines=[ReturnLineIn(line, 1, "sound")], reason="عيب في الصنف", return_date=day,
                                     old_goods_handling=handling)
        t = reports.daily_sales(self.con, "2026-11-15", "2026-11-18")
        rows = {cells[0]: cells for kind, cells in t.rows if kind == "line"}
        self.assertEqual((rows["2026-11-15"][8], rows["2026-11-16"][8]), (60000, 60000))   # received stays gross
        self.assertEqual((rows["2026-11-17"][8], rows["2026-11-17"][9]), (0, 60000))      # the item handed back
        self.assertEqual((rows["2026-11-18"][8], rows["2026-11-18"][9]), (0, 0))          # a cash value refund is not
        grand = t.rows[-1][1]
        ledger_back = self.con.execute(
            "SELECT coalesce(sum(l.credit), 0) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "WHERE l.account_code = '1420' AND e.source_type = 'sale_return'").fetchone()[0]
        self.assertEqual(grand[9], ledger_back)
        self.assertEqual([rows[d][10] for d in ("2026-11-15", "2026-11-16", "2026-11-17", "2026-11-18")],
                         [60000, 60000, -60000, 0])                     # received minus handed back, per day
        ledger_net = self.con.execute(
            "SELECT coalesce(sum(l.debit - l.credit), 0) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "WHERE l.account_code = '1420' AND e.source_type IN ('sale', 'sale_return')").fetchone()[0]
        self.assertEqual(grand[10], ledger_net)
        self.assertEqual(grand[10], grand[8] - grand[9])
        self.assertEqual(rows["2026-11-17"][3], 300000)                      # the return's own effect counted once

    def test_instalment_and_credit_are_never_counted_as_electronic_and_each_class_matches_its_ledger_account(self):
        self.sell("2026-11-16", [SaleLineIn(self.service, 1, 100000)], [Payment("installment", 100000)],
                  customer=self.cust)
        self.sell("2026-11-16", [SaleLineIn(self.service, 1, 50000)],
                  [Payment("card", 20000), Payment("credit", 30000)], customer=self.cust)
        row = next(c for k, c in reports.daily_sales(self.con, "2026-11-16", "2026-11-16").rows if k == "line")
        cash, electronic, credit = row[5], row[6], row[7]
        self.assertEqual((cash, electronic, credit), (0, 20000, 130000))

        def ledger_net(*codes):
            marks = ",".join("?" * len(codes))
            return self.con.execute(
                "SELECT coalesce(sum(l.debit), 0) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
                f"WHERE e.entry_date = '2026-11-16' AND e.source_type = 'sale' AND l.account_code IN ({marks})",
                codes).fetchone()[0]
        self.assertEqual(credit, ledger_net("1310", "1320"))
        self.assertEqual(electronic, ledger_net("1210", "1220", "1230"))


class TopItemsTest(_Shop):
    def test_items_rank_by_net_sales_value_with_shares(self):
        self.sell("2026-11-11", [SaleLineIn(self.service, 1, 100000)], [Payment("cash", 100000, received=100000)])
        t = reports.top_items(self.con, "2026-11-01", "2026-11-30")
        lines = [cells for kind, cells in t.rows if kind == "line"]
        self.assertEqual([(c[0], c[1], c[4]) for c in lines], [("1", "TR-1", 600000), ("2", "SV-1", 100000)])
        self.assertEqual(lines[0][5], "85.7%")
        self.assertEqual(t.rows[-1][1][4], 700000)

    def test_returns_reduce_the_ranking_value(self):
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (self.sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=self.sale.id,
                                 lines=[ReturnLineIn(line, 3, "sound")], reason="عيب في الصنف", return_date="2026-11-12")
        t = reports.top_items(self.con, "2026-11-01", "2026-11-30")
        rows = [c for _k, c in t.rows]                                  # fully returned: shown, but not ranked
        self.assertEqual([(c[1], c[4], c[7]) for c in rows], [("TR-1", 0, "غير مصنف"), ("", 0, "")])


    def test_return_without_a_sale_in_the_period_is_shown_unclassified(self):
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (self.sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=self.sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="عيب في الصنف", return_date="2026-12-05")
        t = reports.top_items(self.con, "2026-12-01", "2026-12-31")
        lines = [cells for kind, cells in t.rows if kind == "line"]
        self.assertEqual([(c[1], c[3], c[4], c[7]) for c in lines], [("TR-1", "-1", -200000, "غير مصنف")])
        self.assertEqual(t.rows[-1][1][4], -200000)


    def test_negative_net_stays_out_of_the_abc_base_but_in_the_actual_total(self):
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (self.sale.id,)).fetchone()[0]
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=self.sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="عيب في الصنف", return_date="2026-12-05")
        self.sell("2026-12-05", [SaleLineIn(self.idle_tire, 1, 100000)], [Payment("cash", 100000, received=100000)])
        t = reports.top_items(self.con, "2026-12-05", "2026-12-05")
        lines = [(c[1], c[4], c[5], c[6], c[7]) for k, c in t.rows if k == "line"]
        self.assertEqual(lines, [("TR-2", 100000, "100.0%", "100.0%", "A"), ("TR-1", -200000, "", "", "غير مصنف")])
        self.assertEqual(t.rows[-1][1][4], -100000)
        self.assertIn("أساس التصنيف", t.subtitle)

    def test_abc_classes_cut_at_80_and_95_percent_and_equal_values_share_a_class(self):
        for n, price in enumerate((700000, 100000, 100000, 50000, 50000), start=1):
            code = self.item("tire", f"AB-{n}")
            purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                    supplier_invoice_no=self.key("S"), invoice_date="2026-11-01",
                                    lines=[PurchaseLine(code, 1, 1000, "2024")])
            self.sell("2026-11-20", [SaleLineIn(code, 1, price)], [Payment("cash", price, received=price)])
        t = reports.top_items(self.con, "2026-11-20", "2026-11-20")
        got = [(c[1], c[7]) for k, c in t.rows if k == "line"]
        # base 1,000,000: AB-1 starts at 0% (A); AB-2 and AB-3 tie and start at 70% (A both, 90% after);
        # AB-4 and AB-5 tie and start at 90% (B).
        self.assertEqual(got, [("AB-1", "A"), ("AB-2", "A"), ("AB-3", "A"), ("AB-4", "B"), ("AB-5", "B")])


class SlowMovingTest(_Shop):
    def names(self, end, days):
        t = reports.slow_moving(self.con, end, days)
        return [cells[0] for kind, cells in t.rows if kind == "line"]

    def test_threshold_uses_last_sale_or_first_receipt(self):
        # TR-1 last sold 10 Nov (40 days before 20 Dec); TR-2 never sold, received 1 Nov (49 days)
        self.assertEqual(self.names("2026-12-20", "30"), ["TR-2", "TR-1"])
        self.assertEqual(self.names("2026-12-20", "45"), ["TR-2"])
        self.assertEqual(self.names("2026-12-20", "60"), [])

    def test_sold_out_items_and_services_never_appear(self):
        self.sell("2026-11-11", [SaleLineIn(self.service, 1, 100000)], [Payment("cash", 100000, received=100000)])
        self.assertNotIn("SV-1", self.names("2027-06-01", "30"))
        self.sell("2026-11-12", [SaleLineIn(self.idle_tire, 1, 200000)], [Payment("cash", 200000, received=200000)])
        self.assertNotIn("TR-2", self.names("2027-06-01", "30"))

    def test_value_comes_from_the_cost_layers_and_bad_days_are_refused(self):
        t = reports.slow_moving(self.con, "2026-12-20", "30")
        self.assertEqual(t.rows[-1][1][3], 120000 + 90000)             # one TR-1 unit left (1,200) + TR-2 (900)
        with self.assertRaises(reports.ReportError):
            reports.slow_moving(self.con, "2026-12-20", "")


class SupplierBalancesTest(_Shop):
    def test_balance_is_invoices_less_payments_and_ties_to_the_ledger(self):
        t = reports.supplier_balances(self.con, "2026-12-31")
        self.assertEqual(t.rows[0][1][1:], (530000, 0, 530000))
        self.assertIn("يطابق الدفتر", t.subtitle)
        funder = treasury.add_partner(self.con, self.admin, "ممول الاختبار")
        treasury.post_movement(self.con, self.admin, request_key=self.key("fund"), kind="partner_deposit",
                               amount=100000, memo="تمويل اختبار", money_account="1230",
                               partner_id=funder.id, movement_date="2026-11-14")
        moved = treasury.post_movement(self.con, self.admin, request_key=self.key("pay"), kind="supplier_payment",
                                       amount=100000, memo="سداد", money_account="1230", supplier_id=self.sup,
                                       movement_date="2026-11-15", confirmed=True)
        t = reports.supplier_balances(self.con, "2026-12-31")
        self.assertEqual(t.rows[0][1][1:], (530000, 100000, 430000))
        self.assertIn("يطابق الدفتر", t.subtitle)
        self.assertEqual(reports.supplier_balances(self.con, "2026-11-14").rows[0][1][3], 530000)   # before the payment
        treasury.reverse_movement(self.con, self.admin, request_key=self.key("rev"), movement_id=moved.id, memo="خطأ")
        self.assertEqual(reports.supplier_balances(self.con, "2099-01-01").rows[0][1][3], 530000)

    def test_a_ledger_difference_is_flagged(self):
        self.n += 1
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-20", "test", 900, "تسوية خارج المستندات",
                              [("2110", 5000, 0), ("1110", 0, 5000)])
        self.assertIn("تحذير", reports.supplier_balances(self.con, "2026-12-31").subtitle)


if __name__ == "__main__":
    unittest.main()
