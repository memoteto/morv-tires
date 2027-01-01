"""Sale quantity correction: moves a posted count shortage from 5270 to cost of sales, nothing else."""
import sqlite3
from unittest import mock

from morv.core.sales_rules import Payment
from morv.infra import (cash_closing, income_statement, inventory, inventory_report, period_lock, profit_report, quantity_corrections as sqc, sale_returns, sale_view, sales, settings,
                        stock_adjustments, warranties)
from morv.infra.sale_returns import ReturnError, ReturnLineIn
from morv.infra.sales import SaleLineIn
from morv.infra.stock_adjustments import AdjustLine, StockAdjustError
from morv.infra import ledger, reorder_list, reports, stock_asof
from morv.infra.db.connection import open_db, transaction
from morv.infra.db.migrator import current_version, load_migrations, migrate
from tests.nrv_helpers import NrvBase

UNIT = 1469298          # book cost of one tire, as in the reported case
PRICE = 3500000         # invoice total for the single recorded unit


class CorrectionBase(NrvBase):
    SALE_DAY = "2026-11-10"
    ADJ_DAY = "2026-11-11"
    def setUp(self):
        super().setUp()
        self.n = 0
        self.manager = self.admin
        self.big = self.item("TR-12225-008")
        self.buy(self.big, 2, UNIT, "2024", "buy-big-0001")
        self.before_sale()
        self.sale, self.line = self.sell_big()
        self.adj = self.shortage(1)

    def before_sale(self):
        """Subclasses add what must exist before the reported invoice."""

    def key(self, prefix="k"):
        self.n += 1
        return f"{prefix}-{self.n:08d}"

    def sell_big(self, payments=None, customer_id=None, price=PRICE, **kw):
        sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=customer_id,
                               lines=[SaleLineIn(self.big, 1, price)],
                               payments=payments or [Payment("cash", price, received=price)], sale_date=self.SALE_DAY,
                               **kw)
        return sale, self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]

    def shortage(self, qty, item=None, day=None):
        day = day or self.ADJ_DAY
        return stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("adj"), adjust_date=day,
                                                 reason="جرد", lines=[AdjustLine(item or self.big, "loss", qty)])

    def adj_line(self, adj):
        return self.con.execute("SELECT id FROM stock_adjustment_lines WHERE adjustment_id=? AND item_id=?",
                                (adj.id, self.big)).fetchone()[0]

    def seen(self, line, adj_line, posting_date=None):
        """What the dialog read when the manager looked: the guards compare the post against it."""
        p = sqc.preview(self.con, line, adj_line, posting_date)
        return dict(expected_amount=p.amount, expected_qty=p.qty, expected_effective_before=p.recorded_qty + p.corrected_before,
                    **self.ack(p))

    @staticmethod
    def ack(p):
        """A posting day in another month than the documents is chosen and confirmed by the manager."""
        return dict(posting_date=p.posting_date, period_effect_confirmed=True) if p.period_differs else {}

    def correct(self, adj=None, by=None, line=None, **kw):
        kw.setdefault("reason", "الكمية الفعلية إطاران")
        kw.setdefault("confirmed_same_sale", True)
        line, adj_line = line or self.line, self.adj_line(adj or self.adj)
        if "expected_amount" not in kw:
            kw = {**self.seen(line, adj_line, kw.get("posting_date")), **kw}
        return sqc.post_correction(self.con, by or self.manager, request_key=self.key("sqc"), sale_line_id=line,
                                   adjustment_line_id=adj_line, **kw)

    def undo(self, posted, key="rvs", **kw):
        kw.setdefault("reason", "تصحيح خاطئ")
        kw.setdefault("confirmed_wrong_link", True)
        if "expected_effective_after" not in kw:
            kw["expected_effective_after"] = sqc.reversal_preview(self.con, posted.id, kw.get("posting_date")).effective_after
        if "period_effect_confirmed" not in kw:
            p = sqc.reversal_preview(self.con, posted.id, kw.get("posting_date"))
            if p.period_differs:
                kw.update(posting_date=p.posting_date, period_effect_confirmed=True)
        return sqc.reverse_correction(self.con, self.manager, request_key=self.key(key), correction_id=posted.id, **kw)

    def seen_on(self, con, line, adj):
        line_id = con.execute("SELECT id FROM stock_adjustment_lines WHERE adjustment_id=?", (adj.id,)).fetchone()[0]
        p = sqc.preview(con, line, line_id)
        return dict(expected_amount=p.amount, expected_qty=p.qty, expected_effective_before=p.recorded_qty + p.corrected_before,
                    **self.ack(p))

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
                    confirmed_same_sale=True, **self.seen(self.line, self.adj_line(self.adj)))
        first = sqc.post_correction(self.con, self.manager, request_key=key, **args)
        again = sqc.post_correction(self.con, self.manager, request_key=key, **args)
        self.assertEqual((again.id, again.replayed), (first.id, True))
        with self.assertRaisesRegex(sqc.CorrectionError, "مفتاح الطلب"):
            sqc.post_correction(self.con, self.manager, request_key=key, **{**args, "reason": "سبب آخر"})
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 1)

    def test_a_second_key_cannot_reuse_the_same_adjustment_units(self):
        self.correct()
        with self.assertRaisesRegex(sqc.CorrectionError, "مرتبط بتصحيح فعّال"):
            self.correct()
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 1)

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
                                confirmed_same_sale=True, expected_amount=0, expected_qty=0, expected_effective_before=0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)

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
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE quantity_corrections SET confirmed_wrong_link = 1")

    def test_a_different_item_and_a_reversed_adjustment_are_refused(self):
        other = self.item("TR-OTHER")
        self.buy(other, 1, 1000, "2024", "buy-oth-0001")
        wrong = self.shortage(1, item=other)
        line = self.con.execute("SELECT id FROM stock_adjustment_lines WHERE adjustment_id=?", (wrong.id,)).fetchone()[0]
        with self.assertRaisesRegex(sqc.CorrectionError, "صنف"):
            sqc.post_correction(self.con, self.manager, request_key=self.key(), sale_line_id=self.line,
                                adjustment_line_id=line, reason="سبب", confirmed_same_sale=True,
                                expected_amount=0, expected_qty=0, expected_effective_before=0)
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

    def raw(self, **over):
        """A complete, valid correction row written straight to the table (with its own ledger entry)."""
        self.n += 1
        with transaction(self.con):
            entry = ledger.post_entry(self.con, self.admin, "2026-12-30", "test", 800 + self.n, "قيد وهمي",
                                      [("5110", 1, 0), ("5270", 0, 1)])
        cols = dict(id=100 + self.n, number=f"SQX-{self.n:06d}", request_key=f"rawkey-{self.n:08d}", payload_hash="h",
                    kind="correction", doc_type="sale", path="adjustment_link", direction="increase",
                    sale_id=self.sale.id, sale_line_id=self.line, item_id=self.big, item_kind="tire",
                    adjustment_id=self.adj.id, adjustment_line_id=self.adj_line(self.adj), qty=1, amount=1,
                    cogs_account="5110", reason="سبب", confirmed_same_doc=1, correction_date="2026-12-30", posting_date="2026-12-30",
                    journal_entry_id=entry, user_id=self.admin.id)
        cols.update(over)
        self.con.execute(f"INSERT INTO quantity_corrections ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         tuple(cols.values()))
        return cols["id"]

    def test_database_triggers_hold_even_without_the_engine(self):
        self.raw()                                                  # control: a complete valid row is accepted
        with self.assertRaisesRegex(sqlite3.DatabaseError, "لا يُعدَّل"):
            self.con.execute("UPDATE quantity_corrections SET qty = 5")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "الحذف ممنوع"):
            self.con.execute("DELETE FROM quantity_corrections")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "اعكس التصحيح أولًا"):
            self.con.execute("INSERT INTO stock_adjustments (id, number, request_key, payload_hash, kind, adjust_date, "
                             "reason, reverses_id, journal_entry_id) VALUES (99,'SA-X','xxxxxxxx-1','h','reversal',"
                             "'2026-11-12','r',?,1)", (self.adj.id,))

    def test_the_link_triggers_refuse_for_the_intended_reason(self):
        self.buy(self.big, 5, UNIT, "2124", "buy-trg-0001", day="2026-11-02")
        early = self.shortage(1, day="2026-11-05")
        three = self.shortage(3, day="2026-11-13")
        two_lines = self.con.execute("SELECT id FROM stock_adjustment_lines WHERE adjustment_id=?", (three.id,)).fetchone()[0]
        with self.assertRaisesRegex(sqlite3.DatabaseError, "سابقة لتاريخ البيع"):
            self.raw(adjustment_id=early.id, adjustment_line_id=self.adj_line(early))
        with self.assertRaisesRegex(sqlite3.DatabaseError, "بكامل كميته فقط"):
            self.raw(adjustment_id=three.id, adjustment_line_id=two_lines, qty=1)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "لا يطابق الفاتورة"):
            self.raw(item_id=self.tire)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "تاريخ الترحيل سابق"):
            self.raw(posting_date="2026-11-10")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "لا يطابق تاريخ القيد"):
            self.raw(posting_date="2026-12-31")
        first = self.raw()
        with self.assertRaisesRegex(sqlite3.DatabaseError, "ترحيل العكس سابق"):
            self.raw(kind="reversal", reverses_id=first, confirmed_wrong_link=1, posting_date="2026-12-29")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "مرتبط بتصحيح فعّال"):
            self.raw()
        with self.assertRaisesRegex(sqlite3.DatabaseError, "يطابق التصحيح الأصلي"):
            self.raw(kind="reversal", reverses_id=first, confirmed_wrong_link=1, amount=2)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "CHECK"):
            self.raw(kind="reversal", reverses_id=first, confirmed_wrong_link=0)

    def test_the_return_and_reversed_adjustment_triggers_refuse_for_the_intended_reason(self):
        self.buy(self.big, 3, UNIT, "2124", "buy-trg-0002", day="2026-11-02")
        other, other_line = self.sell_big()
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=other.id,
                                 lines=[ReturnLineIn(other_line, 1, "sound")], reason="سبب", refund_method="cash",
                                 return_date="2026-11-12")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "عليه مرتجع"):
            self.raw(sale_id=other.id, sale_line_id=other_line)
        stock_adjustments.reverse_adjustment(self.con, self.admin, request_key=self.key("rev"),
                                             adjustment_id=self.adj.id, reason="خطأ")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "معكوسة"):
            self.raw()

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

    def test_reversing_an_adjustment_link_correction_is_refused_if_it_would_drop_to_zero(self):
        # recorded=1 -> +1 (adjustment_link, effective=2) -> a later direct decrease of 1 brings it back to 1.
        # Reversing the adjustment_link correction now would take the line to 1-1 = 0.
        posted = self.correct(posting_date="2026-11-11")
        self.assertEqual(sqc.effective_sale_qty(self.con, self.line), 2)
        target = sqc.effective_sale_qty(self.con, self.line) - 1
        dp = sqc.preview_direct(self.con, self.line, target, posting_date="2026-11-12")
        sqc.post_direct_correction(self.con, self.manager, request_key=self.key("dqc"), sale_line_id=self.line,
                                   target_qty=target, reason="تصحيح كمية مباشر", expected_amount=dp.amount,
                                   expected_direction=dp.direction,
                                   expected_effective_before=dp.effective_before, expected_entry_lines=dp.entry_lines, posting_date="2026-11-12",
                                   period_effect_confirmed=True)
        self.assertEqual(sqc.effective_sale_qty(self.con, self.line), 1)
        with self.assertRaises(sqc.CorrectionError):
            self.undo(posted)

    def test_a_reversal_restores_the_recorded_quantity_so_a_return_can_never_exceed_it(self):
        """The manager's word is not the protection: after a reversal the books and quantity are the recorded ones."""
        self.buy(self.big, 1, UNIT, "2124", "buy-rv-0001", day="2026-11-02")
        before = self.statement()
        posted = self.correct()
        self.assertIsNotNone(sale_returns.corrected_block(self.con, self.sale.id))
        self.undo(posted)
        after = self.statement()
        self.assertEqual((after.cost_total, after.expense_total), (before.cost_total, before.expense_total))
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 1)
        with self.assertRaises(ReturnError):                       # the old quantity is the ceiling again
            sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=self.sale.id,
                                     lines=[ReturnLineIn(self.line, 2, "sound")], reason="سبب",
                                     refund_method="cash", return_date="2026-11-14")
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=self.sale.id,
                                 lines=[ReturnLineIn(self.line, 1, "sound")], reason="سبب", refund_method="cash",
                                 return_date="2026-11-14")
        with self.assertRaisesRegex(sqc.CorrectionError, "مرتجع"):
            self.correct()
        row = self.con.execute("SELECT confirmed_wrong_link FROM quantity_corrections WHERE kind='reversal'").fetchone()
        self.assertEqual(row[0], 1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='sale.qty_correct.reverse'").fetchone()[0], 1)
        with self.assertRaisesRegex(sqc.CorrectionError, "معكوس"):
            self.undo(posted, key="rvs2")

    def test_a_stale_preview_is_refused_when_the_quantity_or_the_adjustment_changed(self):
        self.buy(self.big, 2, UNIT, "2124", "buy-cc-0001", day="2026-11-02")
        second = self.shortage(1, day="2026-11-12")
        seen = self.seen(self.line, self.adj_line(self.adj))
        other = open_db(self.dir / "t.db")
        self.addCleanup(other.close)
        sqc.post_correction(other, self.manager, request_key="other-0000001", sale_line_id=self.line,
                            adjustment_line_id=self.con.execute(
                                "SELECT id FROM stock_adjustment_lines WHERE adjustment_id=?", (second.id,)).fetchone()[0],
                            reason="سبب", confirmed_same_sale=True,
                            **self.seen_on(other, self.line, second))
        with self.assertRaisesRegex(sqc.CorrectionError, "تغيّرت بيانات"):
            self.correct(**seen)
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 1)
        self.correct()                                              # a fresh preview posts
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 3)

    def test_two_connections_cannot_both_post_the_same_adjustment(self):
        seen = self.seen(self.line, self.adj_line(self.adj))
        other = open_db(self.dir / "t.db")
        self.addCleanup(other.close)
        sqc.post_correction(other, self.manager, request_key="other-0000002", sale_line_id=self.line,
                            adjustment_line_id=self.adj_line(self.adj), reason="سبب", confirmed_same_sale=True, **seen)
        with self.assertRaisesRegex(sqc.CorrectionError, "مرتبط بتصحيح فعّال"):
            self.correct(**seen)
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 1)

    def test_closed_periods_are_refused_for_the_sale_or_the_adjustment_date(self):
        with mock.patch.object(sqc, "_today", return_value="2026-12-30"):
            book = cash_closing.book_snapshot(self.con)[1]
            cash_closing.close_day(self.con, self.admin, request_key=self.key("cls"), closing_date="2026-11-12",
                                   counted=book, expected_book=book)
            lock = period_lock.lock_period(self.con, self.admin, request_key=self.key("lock"), through_date="2026-11-10")
            with self.assertRaisesRegex(sqc.CorrectionError, "فترة مقفلة"):           # the sale date alone is closed
                self.correct()
            period_lock.unlock_period(self.con, self.admin, request_key=self.key("unlk"), lock_id=lock.id, memo="فتح")
            lock = period_lock.lock_period(self.con, self.admin, request_key=self.key("lock"), through_date="2026-11-11")
            with self.assertRaisesRegex(sqc.CorrectionError, "فترة مقفلة"):
                self.correct()
            self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)
            period_lock.unlock_period(self.con, self.admin, request_key=self.key("unlk"), lock_id=lock.id, memo="فتح")
            self.assertEqual(self.correct().amount, UNIT)

    def test_a_locked_correction_day_is_refused_by_the_ledger(self):
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=self.key("cls"), closing_date="2026-12-29",
                               counted=book, expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key=self.key("lock"), through_date="2026-12-29")
        with mock.patch.object(sqc, "_today", return_value="2026-12-20"):       # the entry day itself is closed
            with self.assertRaises(sqc.CorrectionError):
                self.correct()
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)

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
            self.con.execute("INSERT INTO quantity_corrections (id, number, request_key, payload_hash, kind, "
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
        live = self.con.execute("SELECT sum(amount) FROM active_quantity_corrections").fetchone()[0]
        self.assertEqual(live, first.amount)

    def test_a_reversal_is_never_trapped_by_a_later_lock_and_never_lands_inside_it(self):
        posted = self.correct()
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=self.key("cls"), closing_date="2026-12-29",
                               counted=book, expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key=self.key("lock"), through_date="2026-12-29")
        with self.assertRaises(sqc.CorrectionError):                       # a day inside the closed period
            self.undo(posted, posting_date="2026-12-29")
        undone = self.undo(posted)                                         # the open day after it is fine
        self.assertGreater(self.con.execute("SELECT posting_date FROM quantity_corrections WHERE id=?",
                                            (undone.id,)).fetchone()[0], "2026-12-29")
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 2)

    def test_a_shortage_dated_before_the_sale_is_refused(self):
        self.buy(self.big, 1, UNIT, "2124", "buy-early-0001", day="2026-11-02")
        early = self.shortage(1, day="2026-11-05")
        with self.assertRaisesRegex(sqc.CorrectionError, "سابقة لتاريخ البيع"):
            self.correct(adj=early)
        self.assertNotIn(early.id, [c.adjustment_id for c in sqc.candidates(self.con, self.line)])
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("INSERT INTO quantity_corrections (id, number, request_key, payload_hash, kind, "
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
        wd_before = self.balance("1490")
        posted = self.correct(adj=adj)
        self.assertEqual((posted.amount, sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty), (value - released, 3))
        self.assertEqual(self.balance("1490"), wd_before)           # the writedown allowance is not touched
        self.undo(posted)
        self.assertEqual(self.balance("1490"), wd_before)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_candidates_list_only_open_shortages_of_the_same_item(self):
        found = sqc.candidates(self.con, self.line)
        self.assertEqual([c.adjustment_id for c in found], [self.adj.id])
        self.correct()
        self.assertEqual(sqc.candidates(self.con, self.line), [])

    def test_a_battery_correction_raises_the_warranty_registration_cap_instead_of_drifting(self):
        self.con.execute("UPDATE items SET kind='battery' WHERE id=?", (self.big,))
        self.assertEqual(warranties.net_qty(self.con, self.line), 1)
        two = [warranties.Entry("SN-0001", self.SALE_DAY, "2027-11-10"),
              warranties.Entry("SN-0002", self.SALE_DAY, "2027-11-10")]
        with self.assertRaises(warranties.WarrantyError):
            warranties.record(self.con, self.admin, sale_line_id=self.line, entries=two)
        self.correct()
        self.assertEqual(warranties.net_qty(self.con, self.line), 2)
        ids = warranties.record(self.con, self.admin, sale_line_id=self.line, entries=two)
        self.assertEqual(len(ids), 2)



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


class CorrectionDatingAndDemandTest(CorrectionBase):
    def test_a_later_correction_or_reversal_never_changes_a_report_for_an_earlier_period(self):
        window = ("2026-11-01", "2026-12-29")
        before = (self.pair(*window), inventory_report.net_sold(self.con, *window),
                  reports.top_items(self.con, *window).rows)
        with mock.patch.object(sqc, "_today", return_value="2026-12-30"):
            posted = self.correct()
        self.assertEqual((self.pair(*window), inventory_report.net_sold(self.con, *window),
                          reports.top_items(self.con, *window).rows), before)
        later = self.figures_for("2026-12-30", "2026-12-31")
        self.assertEqual((later.qty, later.cost), (1, UNIT))
        with mock.patch.object(sqc, "_today", return_value="2026-12-31"):
            self.undo(posted)
        self.assertEqual(self.pair(*window), before[0])
        self.assertEqual(self.figures_for("2026-12-30", "2026-12-30").qty, 1)
        self.assertEqual(self.figures_for("2026-12-31", "2026-12-31").qty, -1)
        total = self.figures_for("2026-11-01", "2026-12-31")
        self.assertEqual((total.qty, total.cost), (1, self.statement().cost_total))

    def pair(self, start, end):
        f = self.figures_for(start, end)
        return (f.qty, f.cost, f.sales)

    def figures_for(self, start, end):
        found = profit_report.collect(self.con, start, end, "item")
        return next((f for key, f in found.items() if "TR-12225-008" in str(key)), profit_report.Figures())

    def test_the_added_units_are_demand_on_the_correction_date_without_any_stock_movement(self):
        moves = self.con.execute("SELECT count(*) FROM stock_movements").fetchone()[0]
        sig = reorder_list.inputs_signature(self.con)
        with mock.patch.object(sqc, "_today", return_value="2026-12-30"):
            posted = self.correct()
        self.assertNotEqual(reorder_list.inputs_signature(self.con), sig)       # a plan read before is now stale
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_movements").fetchone()[0], moves + 1 - 1 + 0)
        flow = stock_asof.flow(self.con, "2026-12-01", "2026-12-31")
        self.assertEqual((flow.sold.get(self.big, 0), flow.demand.get(self.big, {}).get("2026-12-30")), (1, 1))
        self.assertEqual(stock_asof.flow(self.con, "2026-11-01", "2026-12-29").demand.get(self.big, {}).get("2026-12-30"), None)
        signed = reorder_list.inputs_signature(self.con)
        with mock.patch.object(sqc, "_today", return_value="2026-12-31"):
            self.undo(posted)
        self.assertNotEqual(reorder_list.inputs_signature(self.con), signed)
        flow = stock_asof.flow(self.con, "2026-12-01", "2026-12-31")
        self.assertEqual(flow.sold.get(self.big, 0), 0)


class SI000002ReferenceTest(CorrectionBase):
    """The reported case rebuilt on synthetic data: every figure below is read from the statements."""

    def before_sale(self):
        other = self.item("TR-OTHER-REF")
        self.buy(other, 1, 4192983, "2024", "buy-ref-0001")
        sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                        lines=[SaleLineIn(other, 1, 4460526)], payments=[Payment("cash", 4460526, received=4460526)],
                        sale_date="2026-11-09")
        with transaction(self.con):
            ledger.post_entry(self.con, self.admin, "2026-11-09", "test", 990, "مصروفات وهمية",
                              [("5210", 6786300, 0), ("3200", 0, 6786300)])

    def test_figures_before_and_after(self):
        self.assertEqual(self.sale.number, "SI-000002")
        before, frozen = self.statement(), self.frozen()
        accounts = {c: self.balance(c) for c in ("1110", "1210", "2350", "4110", "1410", "1490")}
        self.assertEqual((before.cost_total, before.expense_total), (5662281, 8255598))
        self.assertEqual(before.net_result, -5957353)
        posted = self.correct()
        after = self.statement()
        self.assertEqual(posted.amount, 1469298)
        self.assertEqual((after.cost_total, after.gross_profit, after.expense_total, after.net_result),
                         (7131579, 828947, 6786300, -5957353))            # 71,315.79 · 8,289.47 · 67,863.00 · -59,573.53
        self.assertEqual({c: self.balance(c) for c in accounts}, accounts)  # cash, receivable, tax, revenue, stock
        self.assertEqual(self.frozen(), frozen)                             # no stock, sale, lot or layer change
        line = sale_view.get_sale(self.con, self.sale.id).lines[0]
        self.assertEqual((line.qty, line.effective_qty), (1, 2))
        self.assertEqual(self.con.execute("SELECT total FROM sales WHERE id=?", (self.sale.id,)).fetchone()[0], PRICE)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_contracts").fetchone()[0], 0)
        self.assertEqual(inventory.reconcile(self.con), [])


class CorrectionMigrationTest(CorrectionBase):
    def test_a_populated_0086_database_upgrades_without_touching_posted_rows(self):
        import tempfile
        from pathlib import Path
        from morv.infra import purchasing, users
        from morv.infra.purchasing import PurchaseLine
        temp = tempfile.TemporaryDirectory(prefix="morv_mig87_")
        self.addCleanup(temp.cleanup)
        con = open_db(Path(temp.name) / "old.db", create=True)
        self.addCleanup(con.close)
        migrations = load_migrations()
        target = next(m for m in migrations if m.name == "quantity_corrections")
        migrate(con, [m for m in migrations if m.version < target.version])
        self.assertFalse(sqc.available(con))
        admin = users.create_user(con, None, "mg_admin", "مدير", "Admin12345", "manager")
        con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد','مورد','01000000001')")
        tire = con.execute("INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                           "VALUES ('tire', 'MG-TR', 'إطار', 'اطار', 200000, 200000, 200000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(con, admin, request_key="mg87-buy-0001", supplier_id=1, supplier_invoice_no="S-1",
                                invoice_date="2026-11-01", lines=[PurchaseLine(tire, 3, 100000, "2423")])
        sale = sales.post_sale(con, admin, request_key="mg87-sale-0001", customer_id=None,
                               lines=[SaleLineIn(tire, 1, 300000)], payments=[Payment("cash", 300000, received=300000)],
                               sale_date="2026-11-10")
        adj = stock_adjustments.post_adjustment(con, admin, request_key="mg87-adj-00001", adjust_date="2026-11-11",
                                                reason="جرد", lines=[AdjustLine(tire, "loss", 1)])
        self.assertEqual(profit_report.collect(con, "2026-11-01", "2026-11-30", "item") is not None, True)
        tables = ("sales", "sale_lines", "sale_payments", "stock_issues", "cost_allocations", "stock_movements",
                  "stock_lots", "cost_layers", "stock_adjustments", "stock_adjustment_lines", "journal_entries",
                  "journal_lines", "audit_log")
        before = {t: tuple(con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}
        migrate(con, [m for m in migrations if m.version <= target.version])
        self.assertEqual(current_version(con), target.version)
        self.assertEqual({t: tuple(con.execute(f"SELECT * FROM {t} ORDER BY id")) for t in tables}, before)
        self.assertTrue(sqc.available(con))
        line = con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        adj_line = con.execute("SELECT id FROM stock_adjustment_lines WHERE adjustment_id=?", (adj.id,)).fetchone()[0]
        with mock.patch.object(sqc, "_today", return_value="2026-12-30"):
            p = sqc.preview(con, line, adj_line)
            sqc.post_correction(con, admin, request_key="mg87-sqc-00001", sale_line_id=line, adjustment_line_id=adj_line,
                                reason="سبب", confirmed_same_sale=True, expected_amount=p.amount, expected_qty=p.qty,
                                expected_effective_before=1, posting_date=p.posting_date,
                                period_effect_confirmed=p.period_differs)
        self.assertEqual(con.execute("SELECT effective_qty FROM sale_line_quantities WHERE sale_line_id=?",
                                     (line,)).fetchone()[0], 2)
        self.assertEqual(con.execute("SELECT count(*) FROM stock_movements").fetchone()[0], before["stock_movements"].__len__())

    def test_a_copy_of_the_database_keeps_the_documents_views_and_triggers(self):
        with mock.patch.object(sqc, "_today", return_value="2026-12-30"):
            self.correct()
        figures = (self.statement().cost_total, self.statement().net_result)
        self.con.commit()
        copy = sqlite3.connect(self.dir / "restored.db")
        self.con.backup(copy)
        copy.close()
        con = open_db(self.dir / "restored.db")
        self.addCleanup(con.close)
        self.assertEqual(con.execute("SELECT count(*) FROM active_quantity_corrections").fetchone()[0], 1)
        self.assertEqual(sale_view.get_sale(con, self.sale.id).lines[0].effective_qty, 2)
        statement = income_statement.build(con, "2026-01-01", "2099-12-31")
        self.assertEqual((statement.cost_total, statement.net_result), figures)
        with self.assertRaisesRegex(sqlite3.DatabaseError, "لا يُعدَّل"):
            con.execute("UPDATE quantity_corrections SET qty = 9")
        self.assertEqual(inventory.reconcile(con), [])


class CorrectionPostingDayTest(CorrectionBase):
    """An invoice of 28 December 2026 and a shortage of 30 December, corrected in January 2027."""
    SALE_DAY = "2026-12-28"
    ADJ_DAY = "2026-12-30"
    JAN = "2027-01-05"

    def on(self, day):
        return mock.patch.object(sqc, "_today", return_value=day)

    def entry_day(self, posted_id):
        return self.con.execute("SELECT e.entry_date FROM quantity_corrections c JOIN journal_entries e "
                                "ON e.id = c.journal_entry_id WHERE c.id=?", (posted_id,)).fetchone()[0]

    def test_an_open_period_takes_the_correction_in_january_without_touching_anything_else(self):
        frozen, moves = self.frozen(), self.con.execute("SELECT count(*) FROM stock_movements").fetchone()[0]
        accounts = {c: self.balance(c) for c in ("1110", "1210", "2350", "4110", "1410", "1490")}
        with self.on(self.JAN):
            posted = self.correct()
        row = self.con.execute("SELECT correction_date, posting_date FROM quantity_corrections").fetchone()
        self.assertEqual((row[0], row[1], self.entry_day(posted.id)), (self.JAN, self.JAN, self.JAN))
        self.assertEqual(self.frozen(), frozen)
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_movements").fetchone()[0], moves)
        self.assertEqual({c: self.balance(c) for c in accounts}, accounts)
        self.assertEqual(self.con.execute("SELECT total FROM sales WHERE id=?", (self.sale.id,)).fetchone()[0], PRICE)
        self.assertEqual(self.con.execute("SELECT count(*) FROM installment_contracts").fetchone()[0], 0)
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 2)

    def test_a_chosen_posting_day_in_an_open_period_dates_the_entry_and_the_reports(self):
        with self.on(self.JAN):
            posted = self.correct(posting_date="2026-12-31")
        row = self.con.execute("SELECT correction_date, posting_date FROM quantity_corrections").fetchone()
        self.assertEqual((row[0], row[1], self.entry_day(posted.id)), (self.JAN, "2026-12-31", "2026-12-31"))
        december = self.figures_between("2026-12-01", "2026-12-31")
        january = self.figures_between("2027-01-01", "2027-01-31")
        self.assertEqual((december.qty, december.cost), (2, UNIT + UNIT))
        self.assertEqual((january.qty, january.cost), (0, 0))
        statement = income_statement.build(self.con, "2026-12-01", "2026-12-31")
        self.assertEqual(statement.cost_total, december.cost)
        with self.on("2027-01-06"):
            self.undo(posted, posting_date="2027-01-02")
        self.assertEqual(self.figures_between("2027-01-01", "2027-01-31").qty, -1)
        total = self.figures_between("2026-12-01", "2027-01-31")
        self.assertEqual(total.cost, income_statement.build(self.con, "2026-12-01", "2027-01-31").cost_total)
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action LIKE 'sale.qty_correct%'").fetchone()[0], 2)

    def figures_between(self, start, end):
        found = profit_report.collect(self.con, start, end, "item")
        return next((f for key, f in found.items() if "TR-12225-008" in str(key)), profit_report.Figures())

    def test_a_posting_day_before_the_invoice_or_shortage_or_in_the_future_is_refused(self):
        with self.on(self.JAN):
            for day, message in (("2026-12-29", "لا يسبق"), ("2026-12-27", "لا يسبق"), ("2027-01-06", "المستقبل"),
                                 ("not-a-date", "غير صالح")):
                with self.assertRaisesRegex(sqc.CorrectionError, message):
                    self.correct(posting_date=day)
            self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)
            posted = self.correct()
        with self.on("2027-01-06"):
            with self.assertRaisesRegex(sqc.CorrectionError, "لا يسبق"):
                self.undo(posted, posting_date="2027-01-04")
            with self.assertRaisesRegex(sqc.CorrectionError, "المستقبل"):
                self.undo(posted, posting_date="2027-01-07")

    def test_a_relink_cannot_be_dated_before_the_latest_reversal_of_the_same_adjustment(self):
        """Correction, reversal and re-correction on three different days never overlap in the books."""
        with self.on("2027-01-03"):
            first = self.correct(posting_date="2027-01-03", period_effect_confirmed=True)
        with self.on("2027-01-10"):
            self.undo(first, posting_date="2027-01-10", period_effect_confirmed=True)
        adj_line = self.adj_line(self.adj)
        with self.on("2027-01-12"):
            with self.assertRaisesRegex(sqc.CorrectionError, "يسبق آخر عكس"):
                self.correct(posting_date="2027-01-05", period_effect_confirmed=True)
            with self.assertRaisesRegex(sqc.CorrectionError, "يسبق آخر عكس"):
                sqc.preview(self.con, self.line, adj_line, "2027-01-09")
            with self.assertRaises(sqlite3.DatabaseError) as raised:     # the database refuses it as well
                self.con.execute(
                    "INSERT INTO quantity_corrections (number, request_key, payload_hash, kind, doc_type, path,"
                    " direction, sale_id, sale_line_id, item_id, item_kind, adjustment_id, adjustment_line_id, qty,"
                    " amount, cogs_account, reason, confirmed_same_doc, correction_date, posting_date,"
                    " journal_entry_id, user_id) SELECT 'X-1', 'raw-relink-0001', 'h', "
                    "'correction', doc_type, path, direction, sale_id, sale_line_id, item_id, item_kind, "
                    "adjustment_id, adjustment_line_id, qty, amount, "
                    "cogs_account, 'raw', 1, '2027-01-12', '2027-01-05', journal_entry_id, user_id "
                    "FROM quantity_corrections WHERE kind='correction'")
            self.assertIn("يسبق آخر عكس", str(raised.exception))
            again = self.correct(posting_date="2027-01-10", period_effect_confirmed=True)   # the reversal day itself is allowed
        self.assertEqual(self.entry_day(again.id), "2027-01-10")
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 2)
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 3)

    def test_another_period_needs_a_chosen_day_and_an_explicit_confirmation_of_the_effect(self):
        with self.on(self.JAN):
            seen = self.seen(self.line, self.adj_line(self.adj))
            seen.pop("period_effect_confirmed"); seen.pop("posting_date")
            args = dict(sale_line_id=self.line, adjustment_line_id=self.adj_line(self.adj), reason="سبب",
                        confirmed_same_sale=True, **seen)
            with self.assertRaisesRegex(sqc.CorrectionError, "اختر تاريخ الترحيل صراحةً"):
                sqc.post_correction(self.con, self.manager, request_key=self.key("a"), **args)
            with self.assertRaisesRegex(sqc.CorrectionError, "أكّد أثر القيد"):
                sqc.post_correction(self.con, self.manager, request_key=self.key("b"), posting_date="2027-01-05", **args)
            self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)
            posted = sqc.post_correction(self.con, self.manager, request_key=self.key("c"), posting_date="2026-12-31", **args)
        with self.on("2027-01-06"):                          # the reversal is in January, the correction in December
            with self.assertRaisesRegex(sqc.CorrectionError, "اختر تاريخ الترحيل صراحةً"):
                sqc.reverse_correction(self.con, self.manager, request_key=self.key("d"), correction_id=posted.id,
                                       reason="خطأ", confirmed_wrong_link=True, expected_effective_after=1)
            with self.assertRaisesRegex(sqc.CorrectionError, "أكّد أثر القيد"):
                sqc.reverse_correction(self.con, self.manager, request_key=self.key("e"), correction_id=posted.id,
                                       reason="خطأ", confirmed_wrong_link=True, expected_effective_after=1,
                                       posting_date="2027-01-06")
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 1)

    def test_top_items_counts_corrected_units_of_an_item_with_no_sale_in_the_window(self):
        from morv.infra import inventory_report, reports
        with self.on(self.JAN):
            self.correct(posting_date="2027-01-05")
            rows = reports.top_items(self.con, "2027-01-01", "2027-01-31")
        grand = next(values for kind, values in rows.rows if kind == "grand")
        self.assertEqual(grand[3], "1")                                    # the unit appears although nothing sold in January
        net = inventory_report.net_sold(self.con, "2027-01-01", "2027-01-31")
        self.assertEqual(net.get(self.big), 1)

    def test_a_posting_day_must_be_a_canonical_calendar_date(self):
        with self.on(self.JAN):
            for bad in ("20261230", "2026-W52-3", "2026-12-3", "٢٠٢٦-١٢-٣٠"):
                seen = self.seen(self.line, self.adj_line(self.adj))
                seen["posting_date"] = bad
                with self.assertRaisesRegex(sqc.CorrectionError, "تاريخ الترحيل غير صالح"):
                    sqc.post_correction(self.con, self.manager, request_key=self.key("x" + bad[:4]),
                                        sale_line_id=self.line, adjustment_line_id=self.adj_line(self.adj),
                                        reason="سبب", confirmed_same_sale=True, **seen)

    def test_the_reversal_confirmation_must_match_the_quantity_that_remains_with_more_than_one_correction(self):
        self.buy(self.big, 2, UNIT, "2124", "buy-cc-0001", day="2026-11-02")
        second_adj = self.shortage(1, day="2026-12-29")
        with self.on(self.JAN):
            first = self.correct(posting_date="2026-12-31", period_effect_confirmed=True)
            second = self.correct(adj=second_adj, posting_date="2026-12-31", period_effect_confirmed=True)
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 3)
        with self.on("2027-01-06"):
            p = sqc.reversal_preview(self.con, first.id, "2027-01-06")
            self.assertEqual((p.effective_now, p.effective_after), (3, 2))     # not the recorded quantity 1
            with self.assertRaisesRegex(sqc.CorrectionError, "الكمية المتبقية بعد العكس 2"):
                self.undo(first, expected_effective_after=1, posting_date="2027-01-06", period_effect_confirmed=True)
            self.undo(first, expected_effective_after=2, posting_date="2027-01-06", period_effect_confirmed=True)
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 2)
        with self.on("2027-01-06"):
            self.assertEqual(sqc.reversal_preview(self.con, second.id, "2027-01-06").effective_after, 1)

    def test_a_closed_previous_period_stops_a_new_correction_but_not_the_reversal_of_an_existing_one(self):
        with self.on(self.JAN):
            posted = self.correct()
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=self.key("cls"), closing_date="2026-12-29",
                               counted=book, expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key=self.key("lock"), through_date="2026-12-29")
        with self.on("2027-01-06"):
            undone = self.undo(posted)
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 2)
        self.assertEqual(self.con.execute("SELECT posting_date FROM quantity_corrections WHERE id=?",
                                          (undone.id,)).fetchone()[0], "2027-01-06")

    def test_the_same_invoice_is_refused_when_its_period_is_closed_before_the_correction(self):
        book = cash_closing.book_snapshot(self.con)[1]
        cash_closing.close_day(self.con, self.admin, request_key=self.key("cls"), closing_date="2026-12-29",
                               counted=book, expected_book=book)
        period_lock.lock_period(self.con, self.admin, request_key=self.key("lock"), through_date="2026-12-29")
        with self.on(self.JAN):
            for day in (None, "2027-01-02"):
                with self.assertRaisesRegex(sqc.CorrectionError, "لا تُنقل التكلفة تلقائيًا"):
                    self.correct(posting_date=day)
        self.assertEqual(self.con.execute("SELECT count(*) FROM quantity_corrections").fetchone()[0], 0)
        self.assertEqual(self.balance("5270"), UNIT)                 # the shortage stays where it was booked


class AdjustmentLinkBatteryWarrantyGuardTest(NrvBase):
    """Reversing an adjustment_link correction (always an increase) is guarded the same as a direct decrease:
    against the actual open warranty count, never net_qty."""

    def setUp(self):
        super().setUp()
        self.n = 0
        self.battery = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('battery','BAT-9','BAT-9','bat-9', 300000, 280000, 260000) RETURNING id").fetchone()[0]
        self.buy(self.battery, 2, 150000, None, "buy-bat-0009")
        self.sale = sales.post_sale(self.con, self.admin, request_key="sale-key-09", customer_id=None,
                                    lines=[SaleLineIn(self.battery, 1, 300000)],
                                    payments=[Payment("cash", 300000, received=300000)], sale_date="2026-11-10")
        self.line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (self.sale.id,)).fetchone()[0]
        self.adj = stock_adjustments.post_adjustment(self.con, self.admin, request_key="adj-key-09",
                                                     adjust_date="2026-11-11", reason="جرد",
                                                     lines=[AdjustLine(self.battery, "loss", 1)])
        self.adj_line = self.con.execute("SELECT id FROM stock_adjustment_lines WHERE adjustment_id=? AND item_id=?",
                                         (self.adj.id, self.battery)).fetchone()[0]

    def key(self, prefix):
        self.n += 1
        return f"{prefix}-{self.n:08d}"

    def correct(self):
        p = sqc.preview(self.con, self.line, self.adj_line)
        ack = dict(posting_date=p.posting_date, period_effect_confirmed=True) if p.period_differs else {}
        return sqc.post_correction(self.con, self.admin, request_key=self.key("sqc"), sale_line_id=self.line,
                                   adjustment_line_id=self.adj_line, reason="الكمية الفعلية وحدتان",
                                   confirmed_same_sale=True, expected_amount=p.amount, expected_qty=p.qty,
                                   expected_effective_before=p.recorded_qty + p.corrected_before, **ack)

    def test_reversing_is_blocked_by_a_registered_warranty_on_the_added_unit(self):
        posted = self.correct()
        warranties.record(self.con, self.admin, sale_line_id=self.line,
                          entries=[warranties.Entry("SN-20", "2026-11-10", "2027-11-10"),
                                   warranties.Entry("SN-21", "2026-11-10", "2027-11-10")])
        with self.assertRaises(sqc.CorrectionError):
            sqc.reversal_preview(self.con, posted.id)

    def test_reversing_is_not_blocked_when_no_warranty_is_open(self):
        posted = self.correct()
        p = sqc.reversal_preview(self.con, posted.id)
        ack = dict(posting_date=p.posting_date, period_effect_confirmed=True) if p.period_differs else {}
        sqc.reverse_correction(self.con, self.admin, request_key=self.key("rvs"), correction_id=posted.id,
                               reason="تصحيح خاطئ", confirmed_wrong_link=True, expected_effective_after=p.effective_after,
                               **ack)
        self.assertEqual(sale_view.get_sale(self.con, self.sale.id).lines[0].effective_qty, 1)
