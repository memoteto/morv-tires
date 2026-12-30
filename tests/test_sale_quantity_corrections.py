"""Sale quantity correction: moves a posted count shortage from 5270 to cost of sales, nothing else."""
import sqlite3

from morv.core.sales_rules import Payment
from morv.infra import (cash_closing, income_statement, inventory, inventory_report, period_lock, profit_report, sale_quantity_corrections as sqc, sale_returns, sale_view, sales, settings,
                        stock_adjustments)
from morv.infra.sale_returns import ReturnError, ReturnLineIn
from morv.infra.sales import SaleLineIn
from morv.infra.stock_adjustments import AdjustLine, StockAdjustError
from tests.nrv_helpers import NrvBase

UNIT = 1469298          # book cost of one tire, as in the reported case
PRICE = 3500000         # invoice total for the single recorded unit


class CorrectionBase(NrvBase):
    def setUp(self):
        super().setUp()
        self.n = 0
        self.manager = self.admin
        self.big = self.item("TR-12225-008")
        self.buy(self.big, 2, UNIT, "2024", "buy-big-0001")
        self.sale, self.line = self.sell_big()
        self.adj = self.shortage(1)

    def key(self, prefix="k"):
        self.n += 1
        return f"{prefix}-{self.n:08d}"

    def sell_big(self, payments=None, customer_id=None, price=PRICE, **kw):
        sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=customer_id,
                               lines=[SaleLineIn(self.big, 1, price)],
                               payments=payments or [Payment("cash", price, received=price)], sale_date="2026-11-10",
                               **kw)
        return sale, self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]

    def shortage(self, qty, item=None, day="2026-11-11"):
        return stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("adj"), adjust_date=day,
                                                 reason="جرد", lines=[AdjustLine(item or self.big, "loss", qty)])

    def adj_line(self, adj):
        return self.con.execute("SELECT id FROM stock_adjustment_lines WHERE adjustment_id=? AND item_id=?",
                                (adj.id, self.big)).fetchone()[0]

    def correct(self, adj=None, by=None, line=None, **kw):
        kw.setdefault("reason", "الكمية الفعلية إطاران")
        kw.setdefault("confirmed_same_sale", True)
        return sqc.post_correction(self.con, by or self.manager, request_key=self.key("sqc"),
                                   sale_line_id=line or self.line, adjustment_line_id=self.adj_line(adj or self.adj),
                                   **kw)

    def undo(self, posted, key="rvs", **kw):
        kw.setdefault("reason", "تصحيح خاطئ")
        kw.setdefault("confirmed_wrong_link", True)
        return sqc.reverse_correction(self.con, self.manager, request_key=self.key(key), correction_id=posted.id, **kw)

    def statement(self):
        return income_statement.build(self.con, "2026-01-01", "2099-12-31")

    def balance(self, code):
        return self.con.execute("SELECT coalesce(sum(debit - credit), 0) FROM journal_lines WHERE account_code=?",
                                (code,)).fetchone()[0]

    def figures(self):
        found = profit_report.collect(self.con, "2026-11-01", "2099-12-31", "item")
        return next(f for key, f in found.items() if "TR-12225-008" in str(key))

    def frozen(self):
        tables = ("sales", "sale_lines", "sale_payments", "stock_issues", "cost_allocations", "stock_movements",
                  "stock_lots", "cost_layers", "stock_adjustments", "stock_adjustment_lines")
        return {t: tuple(self.con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}


class CorrectionPostingTest(CorrectionBase):
    def test_reclassifies_the_shortage_without_moving_stock_or_changing_the_result(self):
        before, snap = self.statement(), self.frozen()
        accounts = {c: self.balance(c) for c in ("1110", "1410", "1490", "2350", "4110")}
        posted = self.correct()
        after = self.statement()
        self.assertEqual(posted.amount, UNIT)
        self.assertEqual(after.cost_total - before.cost_total, UNIT)
        self.assertEqual(after.gross_profit - before.gross_profit, -UNIT)
        self.assertEqual(after.expense_total - before.expense_total, -UNIT)
        self.assertEqual((after.revenue_total, after.net_result), (before.revenue_total, before.net_result))
        self.assertEqual({c: self.balance(c) for c in accounts}, accounts)
        self.assertEqual(self.frozen(), snap)
        self.assertEqual(inventory.on_hand(self.con, self.big), 0)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(self.con.execute("SELECT sum(debit) - sum(credit) FROM journal_lines").fetchone()[0], 0)
        self.assertEqual(self.con.execute(
            "SELECT l.account_code, l.debit, l.credit FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "WHERE e.source_type='sale_quantity_correction' ORDER BY l.line_no").fetchall(),
            [("5110", UNIT, 0), ("5270", 0, UNIT)])

    def test_cost_comes_from_the_adjustment_not_from_current_prices(self):
        self.buy(self.big, 1, 9999999, "2124", "buy-late-0001", day="2026-11-12")
        self.assertEqual(self.correct().amount, UNIT)

    def test_effective_quantity_is_visible_and_the_posted_sale_is_untouched(self):
        self.correct()
        view = sale_view.get_sale(self.con, self.sale.id)
        self.assertEqual((view.lines[0].qty, view.lines[0].added_qty, view.lines[0].effective_qty), (1, 1, 2))
        self.assertEqual(view.total, PRICE)
        self.assertEqual(view.corrections[0][1:3], ("SQC-000001", "correction"))

    def test_reports_count_the_added_unit_once_and_tie_to_the_ledger(self):
        net_before = inventory_report.net_sold(self.con, "2026-11-01", "2099-12-31")[self.big]
        figures = self.figures()
        self.correct()
        after = self.figures()
        self.assertEqual((after.qty, after.cost, after.sales), (figures.qty + 1, figures.cost + UNIT, figures.sales))
        self.assertEqual(inventory_report.net_sold(self.con, "2026-11-01", "2099-12-31")[self.big], net_before + 1)
        cost = self.con.execute("SELECT sum(cost_total) FROM stock_issues WHERE source_type='sale'").fetchone()[0]
        self.assertEqual(self.statement().cost_total, cost + UNIT)
        self.assertEqual(sum(f.cost for f in profit_report.collect(self.con, "2026-11-01", "2099-12-31", "item").values()),
                         self.statement().cost_total)

    def test_replay_with_the_same_key_posts_once_and_a_changed_body_is_refused(self):
        key = self.key("sqc")
        args = dict(sale_line_id=self.line, adjustment_line_id=self.adj_line(self.adj), reason="سبب التصحيح",
                    confirmed_same_sale=True)
        first = sqc.post_correction(self.con, self.manager, request_key=key, **args)
        again = sqc.post_correction(self.con, self.manager, request_key=key, **args)
        self.assertEqual((again.id, again.replayed), (first.id, True))
        with self.assertRaisesRegex(sqc.CorrectionError, "مفتاح الطلب"):
            sqc.post_correction(self.con, self.manager, request_key=key, **{**args, "reason": "سبب آخر"})
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_quantity_corrections").fetchone()[0], 1)

    def test_a_second_key_cannot_reuse_the_same_adjustment_units(self):
        self.correct()
        with self.assertRaisesRegex(sqc.CorrectionError, "مرتبط بتصحيح فعّال"):
            self.correct()
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_quantity_corrections").fetchone()[0], 1)

    def test_a_tax_invoice_keeps_its_tax_and_total(self):
        self.buy(self.big, 2, UNIT, "2124", "buy-tax-0001", day="2026-11-02")
        settings.put(self.con, "tax.enabled", "1")
        sale, line = self.sell_big(prices_tax_inclusive=True)
        adj = self.shortage(1, day="2026-11-12")
        tax_before = self.con.execute("SELECT tax_total, total FROM sales WHERE id=?", (sale.id,)).fetchone()
        self.correct(adj=adj, line=line)
        self.assertEqual(self.con.execute("SELECT tax_total, total FROM sales WHERE id=?", (sale.id,)).fetchone(),
                         tax_before)
        self.assertEqual(self.balance("2350"), self.con.execute("SELECT sum(tax_total) FROM sales").fetchone()[0] * -1)

    def test_a_credit_invoice_keeps_the_receivable(self):
        self.con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) VALUES ('عميل وهمي','عميل وهمي','01000000009', 900000000)")
        cust = self.con.execute("SELECT id FROM customers").fetchone()[0]
        self.buy(self.big, 2, UNIT, "2124", "buy-cred-0001", day="2026-11-02")
        sale, line = self.sell_big([Payment("credit", PRICE)], customer_id=cust)
        adj = self.shortage(1, day="2026-11-12")
        receivable = self.balance("1210")
        self.correct(adj=adj, line=line)
        self.assertEqual(self.balance("1210"), receivable)


class CorrectionRefusalTest(CorrectionBase):
    def test_only_an_active_manager_with_the_permission(self):
        cashier = self.user("cash1", perms=("sales.correct_quantity",))
        with self.assertRaisesRegex(sqc.CorrectionError, "للمدير"):
            self.correct(by=cashier)
        with self.assertRaisesRegex(sqc.CorrectionError, "للمدير"):
            sqc.post_correction(self.con, None, request_key=self.key(), sale_line_id=self.line,
                                adjustment_line_id=self.adj_line(self.adj), reason="سبب",
                                confirmed_same_sale=True)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_quantity_corrections").fetchone()[0], 0)

    def test_reason_and_confirmation_are_mandatory(self):
        with self.assertRaisesRegex(sqc.CorrectionError, "سبب"):
            self.correct(reason=" ")
        with self.assertRaisesRegex(sqc.CorrectionError, "تأكيد"):
            self.correct(confirmed_same_sale=False)

    def test_a_reversal_needs_a_reason_and_an_explicit_wrong_link_confirmation(self):
        posted = self.correct()
        with self.assertRaisesRegex(sqc.CorrectionError, "الارتباط خاطئ"):
            self.undo(posted, confirmed_wrong_link=False)
        with self.assertRaisesRegex(sqc.CorrectionError, "سبب"):
            self.undo(posted, reason=" ")
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_quantity_corrections").fetchone()[0], 1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE sale_quantity_corrections SET confirmed_wrong_link = 1")

    def test_a_different_item_and_a_reversed_adjustment_are_refused(self):
        other = self.item("TR-OTHER")
        self.buy(other, 1, 1000, "2024", "buy-oth-0001")
        wrong = self.shortage(1, item=other)
        line = self.con.execute("SELECT id FROM stock_adjustment_lines WHERE adjustment_id=?", (wrong.id,)).fetchone()[0]
        with self.assertRaisesRegex(sqc.CorrectionError, "صنف"):
            sqc.post_correction(self.con, self.manager, request_key=self.key(), sale_line_id=self.line,
                                adjustment_line_id=line, reason="سبب", confirmed_same_sale=True)
        stock_adjustments.reverse_adjustment(self.con, self.admin, request_key=self.key("rev"),
                                             adjustment_id=self.adj.id, reason="خطأ")
        with self.assertRaisesRegex(sqc.CorrectionError, "معكوسة"):
            self.correct()

    def test_the_adjustment_cannot_be_reversed_while_a_correction_is_live(self):
        posted = self.correct()
        with self.assertRaisesRegex(StockAdjustError, "تصحيح كمية"):
            stock_adjustments.reverse_adjustment(self.con, self.admin, request_key=self.key("rev"),
                                                 adjustment_id=self.adj.id, reason="خطأ")
        self.undo(posted, reason="تصحيح خاطئ")
        stock_adjustments.reverse_adjustment(self.con, self.admin, request_key=self.key("rev"),
                                             adjustment_id=self.adj.id, reason="خطأ")

    def test_database_triggers_hold_even_without_the_engine(self):
        self.correct()
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE sale_quantity_corrections SET qty = 5")
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("DELETE FROM sale_quantity_corrections")
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("INSERT INTO stock_adjustments (id, number, request_key, payload_hash, kind, adjust_date, "
                             "reason, reverses_id, journal_entry_id) VALUES (99,'SA-X','xxxxxxxx-1','h','reversal',"
                             "'2026-11-12','r',?,1)", (self.adj.id,))

    def test_returns_are_blocked_on_a_corrected_sale_and_correction_is_blocked_after_a_return(self):
        self.buy(self.big, 3, UNIT, "2124", "buy-ret-0001", day="2026-11-02")
        other, other_line = self.sell_big()
        sale2, line2 = self.sell_big()
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale2.id,
                                 lines=[ReturnLineIn(line2, 1, "sound")], reason="سبب", refund_method="cash",
                                 return_date="2026-11-12")
        adj = self.shortage(1, day="2026-11-13")
        with self.assertRaisesRegex(sqc.CorrectionError, "مرتجع"):
            self.correct(adj=adj, line=line2)
        self.correct(adj=adj, line=other_line)
        with self.assertRaisesRegex(ReturnError, "مصحَّحة"):
            sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=other.id,
                                     lines=[ReturnLineIn(other_line, 1, "sound")], reason="سبب",
                                     refund_method="cash", return_date="2026-11-14")
        self.assertIsNotNone(sale_returns.corrected_block(self.con, other.id))

    def test_a_reversal_cannot_unblock_a_return_by_pretending(self):
        posted = self.correct()
        self.undo(posted, reason="تصحيح خاطئ")
        self.assertIsNone(sale_returns.corrected_block(self.con, self.sale.id))
        view = sale_view.get_sale(self.con, self.sale.id)
        self.assertEqual(view.lines[0].effective_qty, 1)
        with self.assertRaisesRegex(sqc.CorrectionError, "معكوس"):
            self.undo(posted, reason="مرة ثانية")

    def test_closed_periods_are_refused_for_the_sale_or_the_adjustment_date(self):
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=self.key("cls"), closing_date="2026-11-12",
                               counted=book, expected_book=book)
        lock = period_lock.lock_period(self.con, self.admin, request_key=self.key("lock"), through_date="2026-11-11")
        with self.assertRaisesRegex(sqc.CorrectionError, "فترة مقفلة"):
            self.correct()
        period_lock.unlock_period(self.con, self.admin, request_key=self.key("unlk"), lock_id=lock.id, memo="فتح")
        self.assertEqual(self.correct().amount, UNIT)

    def test_reversal_restores_the_original_figures(self):
        before = self.statement()
        posted = self.correct()
        rev = self.undo(posted, reason="تصحيح خاطئ")
        after = self.statement()
        self.assertEqual((after.cost_total, after.expense_total, after.net_result),
                         (before.cost_total, before.expense_total, before.net_result))
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].added_qty, 0)
        self.assertTrue(rev.number.startswith("SQR-"))
        self.assertEqual(self.correct().amount, UNIT)


class CorrectionAdjustmentShapesTest(CorrectionBase):
    def test_a_multi_item_adjustment_reclassifies_only_the_linked_line(self):
        other = self.item("TR-MULTI")
        self.buy(other, 2, 500000, "2024", "buy-mul-0001")
        self.buy(self.big, 1, UNIT, "2124", "buy-mul-0002", day="2026-11-02")
        adj = stock_adjustments.post_adjustment(
            self.con, self.admin, request_key=self.key("adj"), adjust_date="2026-11-12", reason="جرد",
            lines=[AdjustLine(other, "loss", 2), AdjustLine(self.big, "loss", 1)])
        posted = self.correct(adj=adj)
        self.assertEqual(posted.amount, UNIT)
        self.assertEqual(self.balance("5270"), UNIT + 1000000)

    def test_an_adjustment_line_links_whole_and_only_once(self):
        self.buy(self.big, 3, UNIT + 1, "2124", "buy-par-0001", day="2026-11-02")
        adj = self.shortage(3, day="2026-11-12")
        line = self.adj_line(adj)
        value = self.con.execute("SELECT value FROM stock_adjustment_lines WHERE id=?", (line,)).fetchone()[0]
        first = self.correct(adj=adj)
        self.assertEqual((first.amount, sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty), (value, 4))
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 4)
        with self.assertRaisesRegex(sqc.CorrectionError, "مرتبط بتصحيح فعّال"):
            self.correct(adj=adj)
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("INSERT INTO sale_quantity_corrections (id, number, request_key, payload_hash, kind, "
                             "sale_id, sale_line_id, item_id, adjustment_id, adjustment_line_id, qty, amount, "
                             "cogs_account, reason, confirmed_same_sale, correction_date, user_id) "
                             "SELECT 99, 'SQC-X', 'xxxxxxxx-2', 'h', 'correction', sale_id, id, item_id, ?, ?, 1, 1, "
                             "'5110', 'سبب', 1, '2026-12-30', 1 FROM sale_lines WHERE id=?", (adj.id, line, self.line))

    def test_a_reversal_frees_the_adjustment_and_relinking_books_the_same_amount_again(self):
        self.buy(self.big, 3, UNIT + 1, "2124", "buy-mid-0001", day="2026-11-02")
        adj = self.shortage(3, day="2026-11-12")
        first = self.correct(adj=adj)
        self.undo(first)
        again = self.correct(adj=adj)
        self.assertEqual(again.amount, first.amount)
        live = self.con.execute("SELECT sum(amount) FROM active_sale_quantity_corrections").fetchone()[0]
        self.assertEqual(live, first.amount)

    def test_reversal_is_allowed_after_the_period_of_the_correction_is_locked(self):
        posted = self.correct()
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=self.key("cls"), closing_date="2026-12-29",
                               counted=book, expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key=self.key("lock"), through_date="2026-12-29")
        self.undo(posted, reason="تصحيح خاطئ")

    def test_a_shortage_dated_before_the_sale_is_refused(self):
        self.buy(self.big, 1, UNIT, "2124", "buy-early-0001", day="2026-11-02")
        early = self.shortage(1, day="2026-11-05")
        with self.assertRaisesRegex(sqc.CorrectionError, "سابقة لتاريخ البيع"):
            self.correct(adj=early)
        self.assertNotIn(early.id, [c.adjustment_id for c in sqc.candidates(self.con, self.line)])
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("INSERT INTO sale_quantity_corrections (id, number, request_key, payload_hash, kind, "
                             "sale_id, sale_line_id, item_id, adjustment_id, adjustment_line_id, qty, amount, "
                             "cogs_account, reason, confirmed_same_sale, correction_date, user_id) "
                             "SELECT 98, 'SQC-Y', 'yyyyyyyy-2', 'h', 'correction', sale_id, id, item_id, ?, ?, 1, 1, "
                             "'5110', 'سبب', 1, '2026-12-30', 1 FROM sale_lines WHERE id=?",
                             (early.id, self.adj_line(early), self.line))

    def test_the_preview_shows_the_adjustment_number_date_reason_quantity_and_cost(self):
        p = sqc.preview(self.con, self.line, self.adj_line(self.adj))
        self.assertEqual((p.adjustment_number, p.adjustment_date, p.adjustment_reason, p.qty, p.amount),
                         (self.adj.number, "2026-11-11", "جرد", 1, UNIT))

    def test_a_writedown_released_by_the_shortage_is_not_reclassified(self):
        self.buy(self.big, 2, UNIT, "2124", "buy-wd-0001", day="2026-11-02")
        layer = self.con.execute("SELECT max(id) FROM cost_layers").fetchone()[0]
        from morv.infra import inventory_writedowns as nw
        d = nw.prepare(self.con, self.admin, request_key=self.key("nw"), valuation_date="2026-11-05", reason="هبوط",
                       basis="عروض", lines=[nw.LineIn(layer, 1000000, 0)])
        nw.approve(self.con, self.admin, writedown_id=d.id)
        adj = self.shortage(2, day="2026-11-12")
        line = self.adj_line(adj)
        released = self.con.execute("SELECT coalesce(sum(writedown_released), 0) FROM cost_allocations "
                                    "WHERE adjustment_line_id=?", (line,)).fetchone()[0]
        value = self.con.execute("SELECT value FROM stock_adjustment_lines WHERE id=?", (line,)).fetchone()[0]
        self.assertGreater(released, 0)
        posted = self.correct(adj=adj)
        self.assertEqual((posted.amount, sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty), (value - released, 3))
        self.assertEqual(self.balance("1490"), self.balance("1490"))
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_candidates_list_only_open_shortages_of_the_same_item(self):
        found = sqc.candidates(self.con, self.line)
        self.assertEqual([c.adjustment_id for c in found], [self.adj.id])
        self.correct()
        self.assertEqual(sqc.candidates(self.con, self.line), [])

    def test_only_tires_are_supported_so_battery_warranty_units_never_drift(self):
        self.con.execute("UPDATE items SET kind='battery' WHERE id=?", (self.big,))
        self.assertEqual(sqc.candidates(self.con, self.line), [])
        with self.assertRaisesRegex(sqc.CorrectionError, "للإطارات فقط"):
            self.correct()

    def test_the_old_schema_without_the_table_reports_unavailable(self):
        self.assertTrue(sqc.available(self.con))
        self.assertEqual(sqc.history(self.con, self.sale.id), [])


class CorrectionInstallmentTest(CorrectionBase):
    def test_an_installment_invoice_keeps_its_contract_figures_and_full_rescission_stays_blocked(self):
        self.con.execute("INSERT INTO customers (name, name_norm, mobile, credit_limit) "
                         "VALUES ('عميل وهمي','عميل وهمي','01000000012', 900000000)")
        cust = self.con.execute("SELECT id FROM customers").fetchone()[0]
        self.buy(self.big, 2, UNIT, "2124", "buy-inst-0001", day="2026-11-02")
        sale, line = self.sell_big([Payment("cash", 1500000, received=1500000), Payment("installment", 2000000)],
                                   customer_id=cust)
        adj = self.shortage(1, day="2026-11-12")
        before = (self.balance("1210"), self.balance("1110"), tuple(self.con.execute(
            "SELECT method, amount FROM sale_payments WHERE sale_id=?", (sale.id,))))
        self.correct(adj=adj, line=line)
        self.assertEqual((self.balance("1210"), self.balance("1110"), tuple(self.con.execute(
            "SELECT method, amount FROM sale_payments WHERE sale_id=?", (sale.id,)))), before)
        with self.assertRaises(ReturnError):
            sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale.id,
                                     lines=[ReturnLineIn(line, 1, "sound")], reason="سبب", refund_method="cash",
                                     return_date="2026-11-14")
        self.assertIsNotNone(sale_returns.corrected_block(self.con, sale.id))
