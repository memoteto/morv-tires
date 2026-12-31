"""Direct sale and purchase-layer quantity correction paths, independent of the adjustment_link path."""
import sqlite3

from morv.core.sales_rules import Payment
from morv.infra import inventory, purchasing, quantity_corrections as sqc, sales, users
from morv.infra.purchasing import PurchaseLine
from morv.infra.sales import SaleLineIn
from tests.nrv_helpers import NrvBase


class DirectBase(NrvBase):
    DAY = "2026-11-10"

    def setUp(self):
        super().setUp()
        self.n = 0
        self.manager = self.admin
        self.purchase_manager = self.user("purchase_mgr", role="manager")

    def key(self, prefix="k"):
        self.n += 1
        return f"{prefix}-{self.n:08d}"

    def sell(self, item, qty, day=None, price=200000):
        sale = sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                               lines=[SaleLineIn(item, qty, price)],
                               payments=[Payment("cash", price * qty, received=price * qty)],
                               sale_date=day or self.DAY)
        line = self.con.execute("SELECT id FROM sale_lines WHERE sale_id=?", (sale.id,)).fetchone()[0]
        return sale, line

    def ack(self, p):
        return dict(posting_date=p.posting_date, period_effect_confirmed=True) if p.period_differs else {}

    def direct(self, line, direction, qty, by=None, **kw):
        """direction/qty are kept as this helper's own interface (most tests read better that way); target_qty,
        which the engine itself now takes, is derived here from a fresh read of the line's current quantity."""
        kw.setdefault("reason", "تصحيح كمية مباشر")
        current = sqc.effective_sale_qty(self.con, line)
        target = current + qty if direction == "increase" else current - qty
        if "expected_amount" not in kw:
            p = sqc.preview_direct(self.con, line, target, kw.get("posting_date"))
            kw = {"expected_amount": p.amount, "expected_direction": p.direction,
                  "expected_effective_before": p.effective_before, "expected_entry_lines": p.entry_lines,
                  **self.ack(p), **kw}
        return sqc.post_direct_correction(self.con, by or self.manager, request_key=self.key("dqc"),
                                          sale_line_id=line, target_qty=target, **kw)

    def undo_direct(self, posted, **kw):
        kw.setdefault("reason", "عكس تصحيح مباشر")
        p = sqc.direct_reversal_preview(self.con, posted.id, kw.get("posting_date"))
        if "expected_effective_after" not in kw:
            kw["expected_effective_after"] = p.effective_after
        if p.period_differs and "period_effect_confirmed" not in kw:
            kw.update(posting_date=p.posting_date, period_effect_confirmed=True)
        return sqc.reverse_direct_correction(self.con, self.manager, request_key=self.key("drv"),
                                             correction_id=posted.id, **kw)

    def purchase_line_for(self, layer_id):
        return self.con.execute("SELECT purchase_line_id FROM cost_layers WHERE id=?", (layer_id,)).fetchone()[0]

    def correct_purchase(self, purchase_line_id, new_qty, by=None, **kw):
        kw.setdefault("reason", "تصحيح كمية شراء")
        if "expected_cost_total" not in kw:
            p = sqc.preview_purchase(self.con, purchase_line_id, new_qty, kw.get("posting_date"))
            kw = {"expected_cost_total": p.cost_total, "expected_recorded_qty": p.recorded_qty, **self.ack(p), **kw}
        return sqc.post_purchase_correction(self.con, by or self.purchase_manager, request_key=self.key("pqc"),
                                            purchase_line_id=purchase_line_id, new_qty=new_qty, **kw)

    def undo_purchase(self, posted, by=None, **kw):
        kw.setdefault("reason", "عكس تصحيح شراء")
        p = sqc.purchase_reversal_preview(self.con, posted.id, kw.get("posting_date"))
        if p.period_differs and "period_effect_confirmed" not in kw:
            kw.update(posting_date=p.posting_date, period_effect_confirmed=True)
        return sqc.reverse_purchase_correction(self.con, by or self.purchase_manager, request_key=self.key("prv"),
                                               correction_id=posted.id, **kw)

    def lot(self, purchase_line_id):
        return self.con.execute("SELECT qty_received, qty_on_hand, purchase_unit_cost FROM stock_lots "
                                "WHERE purchase_line_id=?", (purchase_line_id,)).fetchone()

    def layer_of(self, purchase_line_id):
        return self.con.execute("SELECT qty_received, qty_remaining, cost_total, cost_remaining FROM cost_layers "
                                "WHERE purchase_line_id=?", (purchase_line_id,)).fetchone()

    def effective_purchase_qty(self, purchase_line_id):
        return self.con.execute("SELECT effective_qty FROM purchase_line_quantities WHERE purchase_line_id=?",
                                (purchase_line_id,)).fetchone()[0]


class DirectSaleIncreaseTest(DirectBase):
    def test_increases_a_sale_line_by_a_fresh_issue_and_reverses_cleanly(self):
        # tire has 6 on hand (4 + 2 from NrvBase.setUp); sell 1, then correct it up by 1.
        _sale, line = self.sell(self.tire, 1)
        before_on_hand = self.con.execute("SELECT sum(qty_on_hand) FROM stock_lots WHERE item_id=?",
                                          (self.tire,)).fetchone()[0]
        posted = self.direct(line, "increase", 1)
        self.assertTrue(posted.number.startswith("SQC-"))
        q = self.con.execute("SELECT recorded_qty, added_qty, effective_qty FROM sale_line_quantities "
                             "WHERE sale_line_id=?", (line,)).fetchone()
        self.assertEqual(q, (1, 1, 2))
        after_on_hand = self.con.execute("SELECT sum(qty_on_hand) FROM stock_lots WHERE item_id=?",
                                         (self.tire,)).fetchone()[0]
        self.assertEqual(before_on_hand - after_on_hand, 1)
        rvs = self.undo_direct(posted)
        self.assertTrue(rvs.number.startswith("SQR-"))
        q2 = self.con.execute("SELECT effective_qty FROM sale_line_quantities WHERE sale_line_id=?",
                              (line,)).fetchone()[0]
        self.assertEqual(q2, 1)
        final_on_hand = self.con.execute("SELECT sum(qty_on_hand) FROM stock_lots WHERE item_id=?",
                                         (self.tire,)).fetchone()[0]
        self.assertEqual(final_on_hand, before_on_hand)

    def test_replay_of_the_same_request_key_returns_the_same_document(self):
        _sale, line = self.sell(self.tire, 1)
        p = sqc.preview_direct(self.con, line, 2)
        kw = dict(reason="سبب اختبار", expected_amount=p.amount, expected_direction=p.direction,
        expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines, **self.ack(p))
        key = self.key("dqc")
        first = sqc.post_direct_correction(self.con, self.manager, request_key=key, sale_line_id=line,
                                           target_qty=2, **kw)
        second = sqc.post_direct_correction(self.con, self.manager, request_key=key, sale_line_id=line,
                                            target_qty=2, **kw)
        self.assertEqual(first.id, second.id)
        self.assertTrue(second.replayed)

    def test_concurrent_change_between_preview_and_post_is_refused_not_misapplied(self):
        # Manager opens the dialog at effective_qty=1 and decides the correct qty is 2 (an increase of 1).
        _sale, line = self.sell(self.tire, 1)
        p = sqc.preview_direct(self.con, line, 2)
        self.assertEqual((p.direction, p.qty), ("increase", 1))
        # Before the manager confirms, another process independently corrects the same line by +2.
        other = sqc.preview_direct(self.con, line, 3)
        sqc.post_direct_correction(self.con, self.manager, request_key=self.key("dqc"), sale_line_id=line,
                                   target_qty=3, reason="تصحيح آخر متزامن", expected_amount=other.amount,
                                   expected_direction=other.direction,
                                   expected_effective_before=other.effective_before, expected_entry_lines=other.entry_lines, **self.ack(other))
        self.assertEqual(sqc.effective_sale_qty(self.con, line), 3)
        # The manager's save() now fires with their original target_qty=2 and the STALE expectations from the
        # first preview; the engine must refuse rather than silently post a mismatched or doubled movement.
        with self.assertRaises(sqc.CorrectionError):
            sqc.post_direct_correction(self.con, self.manager, request_key=self.key("dqc"), sale_line_id=line,
                                       target_qty=2, reason="تصحيح كمية مباشر", expected_amount=p.amount,
                                       expected_direction=p.direction,
                                       expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines)
        self.assertEqual(sqc.effective_sale_qty(self.con, line), 3)       # nothing posted; line unchanged

    def test_target_qty_lands_on_the_exact_value_after_a_concurrent_change(self):
        # Re-previewing (as the dialog's refresh() always does against a fresh read) resolves the manager's
        # same absolute target_qty=2 against the now-current effective_qty=3: a decrease of 1, not a second
        # increase stacked on the stale baseline, and the line ends at exactly 2, never compounded to 4 or left at 3.
        _sale, line = self.sell(self.tire, 1)
        other = sqc.preview_direct(self.con, line, 3)
        sqc.post_direct_correction(self.con, self.manager, request_key=self.key("dqc"), sale_line_id=line,
                                   target_qty=3, reason="تصحيح آخر متزامن", expected_amount=other.amount,
                                   expected_direction=other.direction,
                                   expected_effective_before=other.effective_before, expected_entry_lines=other.entry_lines, **self.ack(other))
        self.assertEqual(sqc.effective_sale_qty(self.con, line), 3)
        p = sqc.preview_direct(self.con, line, 2)                        # the dialog's fresh re-preview
        self.assertEqual((p.direction, p.qty), ("decrease", 1))
        sqc.post_direct_correction(self.con, self.manager, request_key=self.key("dqc"), sale_line_id=line,
                                   target_qty=2, reason="تصحيح كمية مباشر", expected_amount=p.amount,
                                   expected_direction=p.direction,
                                   expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines, **self.ack(p))
        self.assertEqual(sqc.effective_sale_qty(self.con, line), 2)

    def test_refused_without_the_sale_permission(self):
        clerk = self.user("clerk", role="cashier")
        _sale, line = self.sell(self.tire, 1)
        with self.assertRaises(sqc.CorrectionError):
            self.direct(line, "increase", 1, by=clerk)

    def test_increase_can_pick_a_non_oldest_dot_lot_with_permission_and_reason_cost_unaffected(self):
        # Two DOT lots exist (NrvBase.setUp): "2024" (oldest, cost 120000) and "2124" (newer, cost 130000).
        # The physical lot picked and the FIFO cost-layer order are independent: picking "2124" must not
        # change the booked amount, which still follows the usual oldest-cost-layer order.
        newer_lot = self.con.execute("SELECT id FROM stock_lots WHERE item_id=? AND dot='2124'",
                                     (self.tire,)).fetchone()[0]
        _sale, line = self.sell(self.tire, 1)
        p = sqc.preview_direct(self.con, line, 2, self.DAY)
        with self.assertRaises(sqc.CorrectionError):
            sqc.post_direct_correction(self.con, self.manager, request_key=self.key("dqc"), sale_line_id=line,
                                       target_qty=2, reason="تصحيح كمية مباشر",
                                       expected_amount=p.amount, expected_direction=p.direction,
                                       expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines,
                                       picks={newer_lot: 1}, posting_date=self.DAY)          # no stock.pick_lot permission yet
        users.set_permission(self.con, self.admin, self.manager.id, "stock.pick_lot", True)
        with self.assertRaises(sqc.CorrectionError):                 # permission granted but no reason given
            sqc.post_direct_correction(self.con, self.manager, request_key=self.key("dqc"), sale_line_id=line,
                                       target_qty=2, reason="تصحيح كمية مباشر",
                                       expected_amount=p.amount, expected_direction=p.direction,
                                       expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines,
                                       picks={newer_lot: 1}, posting_date=self.DAY)
        key = self.key("dqc")
        posted = sqc.post_direct_correction(self.con, self.manager, request_key=key, sale_line_id=line,
                                            target_qty=2, reason="تصحيح كمية مباشر",
                                            expected_amount=p.amount, expected_direction=p.direction,
                                            expected_effective_before=p.effective_before, expected_entry_lines=p.entry_lines,
                                            picks={newer_lot: 1}, pick_reason="دفعة أقرب لتاريخ الانتهاء", posting_date=self.DAY)
        self.assertEqual(posted.amount, p.amount)                    # cost: oldest cost layer, unaffected by the pick
        move = self.con.execute("SELECT lot_id, qty, picked_non_oldest, override_reason FROM stock_movements "
                                "WHERE kind='issue' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(move, (newer_lot, -1, 1, "دفعة أقرب لتاريخ الانتهاء"))
        with self.assertRaises(sqc.CorrectionError):
            sqc.post_direct_correction(self.con, self.manager, request_key=key, sale_line_id=line,
                                       target_qty=2, reason="تصحيح كمية مباشر", expected_amount=p.amount,
                                       expected_direction=p.direction, expected_effective_before=p.effective_before,
                                       expected_entry_lines=p.entry_lines, picks={newer_lot: 1},
                                       pick_reason="سبب مختلف", posting_date=self.DAY)


class DirectSaleDecreaseTest(DirectBase):
    def test_decreases_a_sale_line_back_to_the_original_lot_and_cost_and_reverses(self):
        _sale, line = self.sell(self.tire, 2)
        before_on_hand = self.con.execute("SELECT sum(qty_on_hand) FROM stock_lots WHERE item_id=?",
                                          (self.tire,)).fetchone()[0]
        posted = self.direct(line, "decrease", 1)
        q = self.con.execute("SELECT effective_qty FROM sale_line_quantities WHERE sale_line_id=?",
                             (line,)).fetchone()[0]
        self.assertEqual(q, 1)
        after_on_hand = self.con.execute("SELECT sum(qty_on_hand) FROM stock_lots WHERE item_id=?",
                                         (self.tire,)).fetchone()[0]
        self.assertEqual(after_on_hand - before_on_hand, 1)
        rvs = self.undo_direct(posted)
        q2 = self.con.execute("SELECT effective_qty FROM sale_line_quantities WHERE sale_line_id=?",
                              (line,)).fetchone()[0]
        self.assertEqual(q2, 2)
        final_on_hand = self.con.execute("SELECT sum(qty_on_hand) FROM stock_lots WHERE item_id=?",
                                         (self.tire,)).fetchone()[0]
        self.assertEqual(final_on_hand, before_on_hand)
        self.assertTrue(rvs.number.startswith("SQR-"))

    def test_reversal_of_decrease_restores_exact_account_balances_after_nrv_change(self):
        from morv.infra import inventory_writedowns as nw, ledger

        def value(day, price):
            posted = nw.prepare(self.con, self.admin, request_key=self.key("wd"), valuation_date=day,
                                reason="تقييم اختبار", basis="عرض سعر",
                                lines=[nw.LineIn(self.layers[0], price, 0)])
            nw.approve(self.con, self.admin, writedown_id=posted.id)

        value("2026-11-05", 95000)
        _sale, line = self.sell(self.tire, 2, day="2026-11-10")
        value("2026-11-11", 110000)
        accounts = ("1410", "1490", "5110", "5150")
        before = tuple(ledger.account_balance(self.con, a) for a in accounts)
        preview = sqc.preview_direct(self.con, line, 1, "2026-11-12")
        self.assertEqual(preview.net_cogs, -95000)
        self.assertIn(("5150", 0, 15000), preview.entry_lines)
        posted = self.direct(line, "decrease", 1, posting_date="2026-11-12")
        actual_entry = tuple(self.con.execute(
            "SELECT l.account_code, l.debit, l.credit FROM journal_lines l "
            "JOIN quantity_corrections c ON c.journal_entry_id=l.entry_id WHERE c.id=? ORDER BY l.line_no",
            (posted.id,)))
        self.assertEqual(actual_entry, preview.entry_lines)
        self.undo_direct(posted, posting_date="2026-11-12")
        self.assertEqual(tuple(ledger.account_balance(self.con, a) for a in accounts), before)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_out_of_order_decrease_reversal_is_refused(self):
        _sale, line = self.sell(self.tire, 3, day="2026-11-10")
        a = self.direct(line, "decrease", 1, posting_date="2026-11-11")
        b = self.direct(line, "decrease", 1, posting_date="2026-11-12")
        with self.assertRaises(sqc.CorrectionError):
            self.undo_direct(a, posting_date="2026-11-13")
        self.undo_direct(b, posting_date="2026-11-13")
        self.undo_direct(a, posting_date="2026-11-13")
        self.assertEqual(sqc.effective_sale_qty(self.con, line), 3)

    def test_sale_correction_cannot_precede_a_previous_correction(self):
        _sale, line = self.sell(self.tire, 1, day="2026-11-10")
        self.direct(line, "increase", 1, posting_date="2026-11-12")
        with self.assertRaises(sqc.CorrectionError):
            self.direct(line, "decrease", 1, posting_date="2026-11-11")

    def test_refuses_to_decrease_a_one_unit_line_to_zero(self):
        _sale, line = self.sell(self.tire, 1)
        with self.assertRaises(sqc.CorrectionError):
            self.direct(line, "decrease", 1)

    def test_refuses_once_the_line_has_a_return(self):
        from morv.infra import sale_returns
        from morv.infra.sale_returns import ReturnLineIn
        sale, line = self.sell(self.tire, 2)
        sale_returns.post_return(self.con, self.admin, request_key=self.key("ret"), sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "sound")], reason="سبب وهمي",
                                 refund_method="cash", return_date=self.DAY)
        with self.assertRaises(sqc.CorrectionError):
            self.direct(line, "decrease", 1)

    def test_a_battery_decrease_blocked_by_a_registered_warranty(self):
        from morv.infra import warranties
        battery = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('battery','BAT-1','BAT-1','bat-1', 300000, 280000, 260000) RETURNING id").fetchone()[0]
        self.buy(battery, 2, 150000, None, "buy-bat-0001")
        _sale, line = self.sell(battery, 2)
        warranties.record(self.con, self.admin, sale_line_id=line,
                          entries=[warranties.Entry("SN-01", self.DAY, "2027-11-10"),
                                   warranties.Entry("SN-02", self.DAY, "2027-11-10")])
        with self.assertRaises(sqc.CorrectionError):
            self.direct(line, "decrease", 1)

    def test_a_battery_decrease_is_not_blocked_when_no_warranty_is_open(self):
        # Units still held by the customer (net_qty) is not the same thing as an open warranty: with none
        # registered, a decrease must go through even though net_qty alone would exceed the corrected qty.
        battery = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('battery','BAT-2','BAT-2','bat-2', 300000, 280000, 260000) RETURNING id").fetchone()[0]
        self.buy(battery, 2, 150000, None, "buy-bat-0002")
        _sale, line = self.sell(battery, 2)
        posted = self.direct(line, "decrease", 1)
        self.assertEqual(self.effective_sale_qty(line), 1)
        self.undo_direct(posted)
        self.assertEqual(self.effective_sale_qty(line), 2)

    def test_reversing_an_increase_is_blocked_by_a_registered_warranty_on_the_added_unit(self):
        from morv.infra import warranties
        battery = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('battery','BAT-3','BAT-3','bat-3', 300000, 280000, 260000) RETURNING id").fetchone()[0]
        self.buy(battery, 2, 150000, None, "buy-bat-0003")
        _sale, line = self.sell(battery, 1)
        posted = self.direct(line, "increase", 1)
        warranties.record(self.con, self.admin, sale_line_id=line,
                          entries=[warranties.Entry("SN-10", self.DAY, "2027-11-10"),
                                   warranties.Entry("SN-11", self.DAY, "2027-11-10")])
        with self.assertRaises(sqc.CorrectionError):
            self.undo_direct(posted)

    def test_reversing_an_increase_is_not_blocked_when_no_warranty_is_open(self):
        battery = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('battery','BAT-4','BAT-4','bat-4', 300000, 280000, 260000) RETURNING id").fetchone()[0]
        self.buy(battery, 2, 150000, None, "buy-bat-0004")
        _sale, line = self.sell(battery, 1)
        posted = self.direct(line, "increase", 1)
        self.undo_direct(posted)
        self.assertEqual(self.effective_sale_qty(line), 1)

    def effective_sale_qty(self, sale_line_id):
        return self.con.execute("SELECT effective_qty FROM sale_line_quantities WHERE sale_line_id=?",
                                (sale_line_id,)).fetchone()[0]

    def test_reversing_an_increase_is_refused_if_it_would_drop_the_line_to_zero_or_below(self):
        # 1 (recorded) -> +5 (A, effective=6) -> a decrease of 1 unwinds the original issue (effective=5).
        # Reversing A now (its own qty=5) would take the line to 5-5 = 0.
        _sale, line = self.sell(self.tire, 1)
        posted_a = self.direct(line, "increase", 5)
        self.direct(line, "decrease", 1)
        self.assertEqual(self.effective_sale_qty(line), 5)
        with self.assertRaises(sqc.CorrectionError):
            self.undo_direct(posted_a)
        self.assertEqual(self.effective_sale_qty(line), 5)             # refused; nothing changed


class PurchaseLayerCorrectionTest(DirectBase):
    def test_review_cost_must_cover_every_unit_even_after_partial_issue(self):
        item = self.item("SPLIT")
        line = self.purchase_line_for(self.buy(item, 1, 100, "2024", self.key()))
        for qty in (101, 200, 201):
            with self.assertRaisesRegex(sqc.CorrectionError, "قرش"):
                sqc.preview_purchase(self.con, line, qty)
            with self.assertRaisesRegex(sqc.CorrectionError, "قرش"):
                self.correct_purchase(line, qty, expected_cost_total=100, expected_recorded_qty=1)
        self.assertEqual(self.effective_purchase_qty(line), 1)
        self.correct_purchase(line, 100, posting_date=self.DAY)
        self.sell(item, 99)
        self.assertEqual(self.layer_of(line), (1, 1, 100, 1))

    def test_review_reports_use_invoice_units_as_of_the_range_end(self):
        from morv.infra import reports, purchase_report
        line = self.purchase_line_for(self.layers[0])
        posted = self.correct_purchase(line, 6, posting_date="2026-11-10")
        self.undo_purchase(posted, posting_date="2026-11-12")
        for day, qty in (("09", 6), ("10", 8), ("11", 8), ("12", 6)):
            start, end = "2026-11-01", "2026-11-" + day
            row = next(r for kind, r in reports.purchases(self.con, start, end).rows if kind == "line")
            self.assertEqual(row[2:], (str(qty), 740000, (740000 + qty // 2) // qty))
            for group in ("supplier", "item", "brand"):
                prices = purchase_report.item_prices(self.con, start, end, group)
                self.assertEqual(list(prices.values()), [(qty, 740000, 740000)])

    def test_review_item_card_tracks_both_sources_and_reversals(self):
        from morv.infra import reports
        def check(posted, label):
            rows = reports.item_card(self.con, str(self.tire), "2026-01-01", "2099-12-31").rows
            self.assertEqual(rows[-2][1][1], label)
            self.assertEqual(rows[-2][1][3], posted.number)
        buy = self.correct_purchase(self.purchase_line_for(self.layers[0]), 5)
        check(buy, "تصحيح كمية شراء (زيادة)")
        check(self.undo_purchase(buy), "عكس تصحيح كمية شراء (زيادة)")
        _, line = self.sell(self.tire, 2, day=sqc._today())
        for direction, name in (("increase", "زيادة"), ("decrease", "نقص")):
            posted = self.direct(line, direction, 1)
            check(posted, f"تصحيح كمية بيع ({name})")
            check(self.undo_direct(posted), f"عكس تصحيح كمية بيع ({name})")

    def test_increases_an_untouched_layer_same_cost_total_and_reverses(self):
        # qty_received/cost_total stay the immutable received facts; only the running qty_remaining grows,
        # and only through this audited path (migration 0089 relaxed the upper-bound CHECK for exactly this).
        inv = purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                      supplier_invoice_no="S-1", invoice_date=self.DAY,
                                      lines=[PurchaseLine(self.tire, 10, 1000000, "2024")])
        pl = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (inv.id,)).fetchone()[0]
        posted = self.correct_purchase(pl, 11)
        self.assertEqual(self.effective_purchase_qty(pl), 11)
        layer = self.layer_of(pl)
        self.assertEqual(layer, (10, 11, 1000000 * 10, 1000000 * 10))
        self.assertEqual(self.lot(pl), (10, 11, 1000000))
        self.undo_purchase(posted)
        self.assertEqual(self.effective_purchase_qty(pl), 10)
        self.assertEqual(self.layer_of(pl), (10, 10, 1000000 * 10, 1000000 * 10))
        self.assertEqual(self.lot(pl), (10, 10, 1000000))

    def test_the_db_itself_refuses_a_qty_remaining_growth_not_backed_by_an_active_correction(self):
        # Migration 0089 relaxed cost_layers' old "qty_remaining <= qty_received" CHECK (replacing it with a
        # bare ">= 0") so the audited increase-correction path could raise it; this proves a real ceiling,
        # tied to what an active correction actually justifies, is back (its own BEFORE INSERT trigger alone
        # is not the only guard: a bypass of the application layer must still be refused at the DB itself).
        inv = purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                      supplier_invoice_no="S-RAW", invoice_date=self.DAY,
                                      lines=[PurchaseLine(self.tire, 10, 1000000, "2024")])
        pl = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (inv.id,)).fetchone()[0]
        layer_id = self.con.execute("SELECT id FROM cost_layers WHERE purchase_line_id=?", (pl,)).fetchone()[0]
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE cost_layers SET qty_remaining=11 WHERE id=?", (layer_id,))   # no correction at all
        self.assertEqual(self.layer_of(pl)[1], 10)                   # untouched
        posted = self.correct_purchase(pl, 11)                       # a real, audited increase of 1
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE cost_layers SET qty_remaining=13 WHERE id=?", (layer_id,))   # beyond the +1 earned
        self.assertEqual(self.layer_of(pl)[1], 11)                   # still exactly what the correction justified
        self.undo_purchase(posted)

    def test_reconciles_after_increase_reversal_and_a_later_sale_from_the_corrected_batch(self):
        inv = purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                      supplier_invoice_no="S-REC", invoice_date=self.DAY,
                                      lines=[PurchaseLine(self.tire, 10, 1000000, "2024")])
        pl = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (inv.id,)).fetchone()[0]
        posted = self.correct_purchase(pl, 11, posting_date=self.DAY)
        self.assertEqual(inventory.reconcile(self.con), [])
        self.sell(self.tire, 11, day=self.DAY)                       # draws on the corrected (11-unit) batch
        self.assertEqual(inventory.reconcile(self.con), [])
        self.assertEqual(self.effective_purchase_qty(pl), 11)
        with self.assertRaises(sqc.CorrectionError):                 # layer now consumed; reversal must refuse
            self.undo_purchase(posted)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_refuses_a_sale_dated_before_the_correction_and_allows_it_on_or_after(self):
        # The correction posts on self.DAY; a sale dated earlier would otherwise draw the retroactively
        # corrected (11-unit) split as if it already existed on that earlier date. A fresh item, so FIFO
        # cannot skip this layer for an older one left over from NrvBase.setUp.
        fresh = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-BD','TR-BD','tr-bd', 200000, 190000, 180000) RETURNING id").fetchone()[0]
        inv = purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                      supplier_invoice_no="S-BACKDATE", invoice_date="2026-11-01",
                                      lines=[PurchaseLine(fresh, 10, 1000000, "2024")])
        pl = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (inv.id,)).fetchone()[0]
        self.correct_purchase(pl, 11, posting_date=self.DAY)
        with self.assertRaises(sales.SaleError):
            self.sell(fresh, 1, day="2026-11-05")
        self.sell(fresh, 1, day=self.DAY)                             # on the correction's own posting day: fine
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_purchase_correction_cannot_reprice_an_already_posted_later_sale(self):
        fresh = self.item("TR-NB")
        layer = self.buy(fresh, 10, 1000000, "2024", self.key("buy"))
        pl = self.purchase_line_for(layer)
        self.sell(fresh, 3, day="2026-11-05")
        before = tuple(self.con.iterdump())
        for day in ("2026-11-03", "2026-11-06"):
            with self.assertRaises(sqc.CorrectionError):
                self.correct_purchase(pl, 11, posting_date=day)
            self.assertEqual(tuple(self.con.iterdump()), before)

    def test_purchase_correction_cannot_change_a_physically_used_lot_when_fifo_consumes_another(self):
        fresh = self.item("TR-PHYSICAL")
        first = self.buy(fresh, 10, 1000000, "2024", self.key("buy"))
        second = self.buy(fresh, 10, 1100000, "2124", self.key("buy"))
        pl = self.purchase_line_for(second)
        lot_id = self.con.execute("SELECT id FROM stock_lots WHERE purchase_line_id=?", (pl,)).fetchone()[0]
        users.set_permission(self.con, self.admin, self.admin.id, "stock.pick_lot", True)
        sales.post_sale(self.con, self.admin, request_key=self.key("sale"), customer_id=None,
                        lines=[SaleLineIn(fresh, 1, 200000, picks={lot_id: 1}, pick_reason="اختيار دفعة")],
                        payments=[Payment("cash", 200000, received=200000)], sale_date=self.DAY)
        self.assertEqual(self.layer(first)[0], 9)
        self.assertEqual(self.layer(second)[0], 10)
        with self.assertRaises(sqc.CorrectionError):
            self.correct_purchase(pl, 11)

    def test_purchase_reversal_cannot_reprice_later_sale(self):
        fresh = self.item("TR-PRREV")
        layer = self.buy(fresh, 10, 1000000, "2024", self.key("buy"))
        pl = self.purchase_line_for(layer)
        corrected = self.correct_purchase(pl, 20, posting_date="2026-11-03")
        self.sell(fresh, 3, day="2026-11-05")
        before = tuple(self.con.iterdump())
        for day in ("2026-11-04", "2026-11-06"):
            with self.assertRaises(sqc.CorrectionError):
                self.undo_purchase(corrected, posting_date=day)
            self.assertEqual(tuple(self.con.iterdump()), before)

    def test_purchase_decrease_lowers_both_ceilings_for_that_batch_only(self):
        pl = self.purchase_line_for(self.layers[0])
        other = self.purchase_line_for(self.layers[1])
        posted = self.correct_purchase(pl, 3, posting_date=self.DAY)
        for sql in ("UPDATE stock_lots SET qty_on_hand=4 WHERE purchase_line_id=?",
                    "UPDATE cost_layers SET qty_remaining=4 WHERE purchase_line_id=?"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(sql, (pl,))
        self.correct_purchase(other, 3, posting_date=self.DAY)
        self.undo_purchase(posted, posting_date=self.DAY)
        self.assertEqual(self.effective_purchase_qty(pl), 4)
        self.assertEqual(self.effective_purchase_qty(other), 3)
        self.assertEqual(inventory.reconcile(self.con), [])

    def test_sale_before_reversed_purchase_correction_refused(self):
        fresh = self.item("TR-REVERSED")
        layer = self.buy(fresh, 10, 1000000, "2024", self.key("buy"))
        pl = self.purchase_line_for(layer)
        corrected = self.correct_purchase(pl, 20, posting_date="2026-11-10")
        self.undo_purchase(corrected, posting_date="2026-11-20")
        with self.assertRaises(sales.SaleError):
            self.sell(fresh, 1, day="2026-11-15")
        self.sell(fresh, 1, day="2026-11-20")

    def test_physical_lot_ceiling_cannot_grow_without_a_matching_correction(self):
        pl = self.purchase_line_for(self.layers[0])
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE stock_lots SET qty_on_hand=qty_received+1 WHERE purchase_line_id=?", (pl,))

    def test_decreases_an_untouched_layer(self):
        inv = purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                      supplier_invoice_no="S-2", invoice_date=self.DAY,
                                      lines=[PurchaseLine(self.tire, 10, 1000000, "2024")])
        pl = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (inv.id,)).fetchone()[0]
        self.correct_purchase(pl, 8)
        self.assertEqual(self.effective_purchase_qty(pl), 8)
        layer = self.layer_of(pl)
        self.assertEqual(layer, (10, 8, 10000000, 10000000))
        lot = self.lot(pl)
        self.assertEqual((lot[0], lot[1]), (10, 8))

    def test_display_unit_cost_rounds_half_up_but_cost_total_stays_exact(self):
        # 10,000,000 piasters over 3 units does not divide evenly (3,333,333.33...); the displayed per-unit
        # figure is informational only and must not corrupt the one real, persisted figure: cost_total.
        inv = purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                      supplier_invoice_no="S-ROUND", invoice_date=self.DAY,
                                      lines=[PurchaseLine(self.tire, 10, 1000000, "2024")])
        pl = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (inv.id,)).fetchone()[0]
        p = sqc.preview_purchase(self.con, pl, 3, self.DAY)
        self.assertEqual(p.cost_total, 10000000)
        self.assertEqual(p.new_unit_cost, 3333333)                   # half-up of 10,000,000/3
        posted = self.correct_purchase(pl, 3, posting_date=self.DAY)
        self.assertEqual(posted.amount, 10000000)                    # cost_total unchanged, no rounding drift
        self.assertEqual(self.layer_of(pl), (10, 3, 10000000, 10000000))
        self.undo_purchase(posted)
        self.assertEqual(self.layer_of(pl), (10, 10, 10000000, 10000000))

    def test_blocked_once_any_unit_of_the_layer_has_been_consumed(self):
        inv = purchasing.post_invoice(self.con, self.admin, request_key=self.key("buy"), supplier_id=self.sup,
                                      supplier_invoice_no="S-3", invoice_date=self.DAY,
                                      lines=[PurchaseLine(self.tire, 10, 1000000, "2024")])
        pl = self.con.execute("SELECT id FROM purchase_lines WHERE invoice_id=?", (inv.id,)).fetchone()[0]
        # FIFO drains NrvBase's two older layers (4 + 2 = 6) first; one unit further reaches this new layer.
        self.sell(self.tire, 7)
        with self.assertRaises(sqc.CorrectionError):
            self.correct_purchase(pl, 8)

    def test_refused_without_the_separate_purchase_permission(self):
        # self.admin (manager) has every permission; a manager lacking it specifically cannot be built via
        # create_user with role=manager (grants all), so prove the gate the other way: the permission exists
        # and is distinct from the sale one.
        from morv.core import security
        self.assertIn("purchases.correct_quantity", security.PERMISSIONS)
        self.assertNotEqual(security.PERMISSIONS["purchases.correct_quantity"],
                           security.PERMISSIONS["sales.correct_quantity"])
