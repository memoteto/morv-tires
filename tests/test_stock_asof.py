"""Past stock quantity and cost rebuilt from events must tie to ledger 1410 on every day, per stock path."""
from datetime import date, timedelta

from morv.infra import (opening_balances, purchase_returns, quantity_corrections as sqc, reports, sale_returns,
                        stock_adjustments, stock_asof)
from morv.infra.opening_balances import OpeningLine
from morv.infra.purchase_returns import ReturnLine
from morv.infra.sale_returns import ReturnLineIn
from morv.infra.stock_adjustments import AdjustLine
from morv.core.sales_rules import Payment
from morv.infra import purchasing, sales
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn
from tests import test_reports_batch2 as base

DAYS = [(date(2026, 10, 30) + timedelta(days=n)).isoformat() for n in range(33)]


class StockAsOfTest(base._Base):
    def setUp(self):
        super().setUp()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.tire = self.item("tire", "TR-1")
        for qty, cost, dot in ((2, 100000, "2024"), (2, 120000, "2124")):
            purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=sup,
                                    supplier_invoice_no=self.key("S"), invoice_date="2026-11-01",
                                    lines=[PurchaseLine(self.tire, qty, cost, dot)])
        self.sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                                    lines=[SaleLineIn(self.tire, 3, 200000)],
                                    payments=[Payment("cash", 600000, received=600000)], sale_date="2026-11-10")

    def ledger_1410(self, day):
        return self.con.execute(
            "SELECT coalesce(sum(l.debit) - sum(l.credit), 0) FROM journal_lines l JOIN journal_entries e "
            "ON e.id = l.entry_id WHERE e.status = 'posted' AND l.account_code = '1410' AND e.entry_date <= ?",
            (day,)).fetchone()[0]

    def tied(self, day):
        return sum(c for _q, c in stock_asof.per_item(self.con, day).values())

    def assert_every_day_ties(self):
        for day in DAYS:
            self.assertEqual(self.tied(day), self.ledger_1410(day), day)

    def assert_moves_on(self, day):
        before = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        self.assertNotEqual(self.tied(before), self.tied(day), day)

    def sale_line(self):
        return self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (self.sale.id,)).fetchone()[0]

    def test_purchase_and_sale_tie_on_every_day(self):
        self.assert_every_day_ties()
        self.assertEqual(stock_asof.per_item(self.con, "2026-11-09")[self.tire], (4, 440000))
        self.assertEqual(stock_asof.per_item(self.con, "2026-11-10")[self.tire], (1, 120000))
        self.assertEqual(stock_asof.per_item(self.con, "2026-10-31"), {})

    def test_sound_and_defective_sale_returns_tie(self):
        for key, condition, day in (("r1", "sound", "2026-11-12"), ("r2", "defective", "2026-11-15")):
            sale_returns.post_return(self.con, self.admin, request_key=self.key(key), sale_id=self.sale.id,
                                     lines=[ReturnLineIn(self.sale_line(), 1, condition)], reason="سبب وهمي",
                                     return_date=day)
        self.assert_every_day_ties()

    def test_purchase_return_ties(self):
        line = self.con.execute("SELECT id FROM purchase_lines ORDER BY id DESC LIMIT 1").fetchone()[0]
        purchase_returns.post_return(self.con, self.admin, request_key=self.key("pr"), supplier_id=1,
                                     lines=[ReturnLine(line, 1)], reason="سبب وهمي", return_date="2026-11-20")
        self.assert_every_day_ties()

    def test_adjustment_gain_and_loss_tie(self):
        stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("ag"), adjust_date="2026-11-22",
                                          reason="سبب وهمي", lines=[AdjustLine(self.tire, "gain", 1, dot="2224",
                                                                                source_lot_id=1)])
        stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("al"), adjust_date="2026-11-23",
                                          reason="سبب وهمي", lines=[AdjustLine(self.tire, "loss", 1)])
        self.assert_every_day_ties()
        self.assert_moves_on("2026-11-22")
        self.assert_moves_on("2026-11-23")

    def test_reversed_purchase_return_ties_with_the_reversal_on_its_own_day(self):
        line = self.con.execute("SELECT id FROM purchase_lines ORDER BY id DESC LIMIT 1").fetchone()[0]
        back = purchase_returns.post_return(self.con, self.admin, request_key=self.key("pr"), supplier_id=1,
                                            lines=[ReturnLine(line, 1)], reason="سبب وهمي", return_date="2026-11-20")
        purchase_returns.reverse_return(self.con, self.admin, request_key=self.key("rv"), return_id=back.id,
                                        reason="سبب وهمي")
        self.assert_every_day_ties()
        self.assertEqual(self.tied("2026-11-21"), 0)
        self.assertEqual(self.tied(date.today().isoformat()), 120000)

    def test_reversed_adjustment_ties(self):
        adj = stock_adjustments.post_adjustment(self.con, self.admin, request_key=self.key("al"),
                                                adjust_date="2026-11-23", reason="سبب وهمي",
                                                lines=[AdjustLine(self.tire, "loss", 1)])
        stock_adjustments.reverse_adjustment(self.con, self.admin, request_key=self.key("ra"), adjustment_id=adj.id,
                                             reason="سبب وهمي")
        self.assert_every_day_ties()
        self.assertEqual(self.tied("2026-11-24"), 0)

    def test_opening_inventory_ties(self):
        opening_balances.post_opening(self.con, self.admin, request_key=self.key("op"), opening_date="2026-10-15",
                                      lines=[OpeningLine("inventory", item_id=self.tire, qty=2, unit_cost=90000,
                                                         dot="2224"),
                                             OpeningLine("retained", amount=180000)])
        self.assert_every_day_ties()
        self.assert_moves_on("2026-10-15")

    def test_reports_follow_the_requested_date(self):
        past = reports.stock_valuation(self.con, "2026-11-05")
        self.assertEqual(past.rows[-1][1][2:4], ("4", 440000))
        self.assertIn("يطابق", past.subtitle)
        self.assertIn("الرصيد في 2026-11-05", past.subtitle)
        now = reports.stock_valuation(self.con, date.today().isoformat())
        self.assertEqual(now.rows[-1][1][2:4], ("1", 120000))
        self.assertIn("الرصيد الحالي", now.subtitle)

    def test_rebuilt_stock_equals_the_live_layers_today(self):
        live = {i: (q, v) for i, q, v in self.con.execute(
            "SELECT item_id, sum(qty_remaining), sum(cost_remaining) FROM cost_layers WHERE qty_remaining > 0 "
            "GROUP BY item_id")}
        self.assertEqual(stock_asof.per_item(self.con, date.today().isoformat()), live)

    def test_slow_moving_uses_stock_and_value_of_the_report_date(self):
        past = reports.slow_moving(self.con, "2026-11-05", "0")
        self.assertEqual([c for k, c in past.rows if k == "line"], [("TR-1", "صنف TR-1", "4", 440000, "لم يُبع", "4")])
        later = reports.slow_moving(self.con, "2026-11-30", "0")
        self.assertEqual([c for k, c in later.rows if k == "line"], [("TR-1", "صنف TR-1", "1", 120000, "2026-11-10", "20")])

    def test_purchase_quantity_correction_moves_stock_on_its_own_posting_day(self):
        # cost_total is fixed (no journal entry), so 1410 is untouched; the quantity must still date-gate on the
        # correction's own posting_date, never on the lot's received_date or be invisible to history entirely.
        purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=1,
                                supplier_invoice_no=self.key("S"), invoice_date="2026-11-25",
                                lines=[PurchaseLine(self.tire, 10, 100000, "2224")])
        pl = self.con.execute("SELECT id FROM purchase_lines ORDER BY id DESC LIMIT 1").fetchone()[0]
        p = sqc.preview_purchase(self.con, pl, 11, posting_date="2026-11-27")
        sqc.post_purchase_correction(self.con, self.admin, request_key=self.key("pqc"), purchase_line_id=pl,
                                     new_qty=11, reason="تصحيح اختبار", expected_cost_total=p.cost_total,
                                     expected_recorded_qty=p.recorded_qty, posting_date="2026-11-27")
        self.assert_every_day_ties()                                           # cost never moves
        self.assertEqual(stock_asof.per_item(self.con, "2026-11-26")[self.tire][0], 1 + 10)   # before correction
        self.assertEqual(stock_asof.per_item(self.con, "2026-11-27")[self.tire][0], 1 + 11)   # on correction day

    def test_sale_direct_correction_ties_to_the_ledger_on_its_own_posting_day(self):
        line = self.sale_line()
        target = sqc.effective_sale_qty(self.con, line) - 1
        p = sqc.preview_direct(self.con, line, target, posting_date="2026-11-18")
        sqc.post_direct_correction(self.con, self.admin, request_key=self.key("dqc"), sale_line_id=line,
                                   target_qty=target, reason="تصحيح اختبار", expected_amount=p.amount,
                                   expected_direction=p.direction,
                                   expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines, posting_date="2026-11-18")
        self.assert_every_day_ties()
        self.assert_moves_on("2026-11-18")

    def test_oldest_dot_follows_the_lots_still_held_on_the_date(self):
        self.assertEqual(stock_asof.lot_facts(self.con, "2026-11-05")[0][self.tire], "2024")
        self.assertEqual(stock_asof.lot_facts(self.con, "2026-11-30")[0][self.tire], "2124")
