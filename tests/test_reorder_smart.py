"""Smart purchase list on real stock events: availability days, sellable demand, settings and minimum approval."""
from morv.core import reorder_plan as rp
from morv.core.sales_rules import Payment
from morv.infra import defective_disposals as dd
from morv.infra import inventory_report, items, reorder_list, reorder_settings, sales, settings, stock_asof
from morv.infra.sales import SaleLineIn
from tests.defective_helpers import Stage1Base
from tests.nrv_helpers import NrvBase

TODAY = "2026-12-01"
START = "2026-11-02"                      # a 30-day window ending TODAY
GUARDED = ("journal_entries", "journal_lines", "stock_lots", "stock_movements", "cost_layers", "cost_allocations",
           "purchase_invoices", "purchase_lines", "purchase_requests", "purchase_request_revisions",
           "purchase_request_lines", "sales", "sale_lines", "sale_returns", "defective_stock")


class SmartBase(NrvBase):
    def setUp(self):
        super().setUp()
        self.con.execute("UPDATE items SET min_qty=0 WHERE id=?", (self.tire,))
        # A: bought long ago, 60 sold in the window, 12 left, minimum 10: above the minimum, running out fast
        self.a = self.item("A-1")
        self.buy(self.a, 72, 100000, "2024", "smart-buy-a", day="2026-09-01")
        self.sell(60, "smart-sale-a", day="2026-11-20", item=self.a)
        self.con.execute("UPDATE items SET min_qty=10 WHERE id=?", (self.a,))
        # B: received 11 days before the end of the window, 20 sold since, 4 left, minimum 5
        self.b = self.item("B-1")
        self.buy(self.b, 24, 100000, "2124", "smart-buy-b", day="2026-11-21")
        self.sell(20, "smart-sale-b", day="2026-11-25", item=self.b)
        self.con.execute("UPDATE items SET min_qty=5 WHERE id=?", (self.b,))

    def build(self, **kw):
        return reorder_list.build(self.con, self.admin, today=TODAY, **kw)

    def row(self, result, item_id):
        return next((r for r in result.rows if r.item_id == item_id), None)

    def snapshot(self):
        return {t: self.con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in GUARDED}


class ListTest(SmartBase):
    def test_without_supply_days_the_list_keeps_the_old_rule_and_misses_the_fast_item(self):
        result = self.build()
        self.assertIsNone(self.row(result, self.a))                     # 12 on hand, minimum 10: not a shortage
        b = self.row(result, self.b)
        self.assertEqual((b.qty, b.suggestion.qty, b.plan), (16, 16, None))   # 20 sold over 30 days, cover 30
        self.assertEqual(b.reason, rp.reason_text(b.suggestion))

    def test_with_supply_days_a_fast_item_above_its_minimum_is_listed_with_the_reason(self):
        reorder_settings.set_general(self.con, self.admin, 10, 5)
        a = self.row(self.build(), self.a)
        self.assertIsNotNone(a)
        self.assertEqual((a.on_hand, a.min_qty, a.priority), (12, 10, rp.URGENT))
        self.assertEqual((a.plan.suggested_min, a.plan.effective_min, a.qty), (30, 30, 48))   # 2 a day * 15; 60 - 12
        self.assertIn("قبل وصول الشحنة", a.reason)

    def test_speed_uses_the_days_the_item_was_available_not_the_whole_window(self):
        reorder_settings.set_general(self.con, self.admin, 3, 2)
        b = self.row(self.build(), self.b)
        self.assertEqual(b.plan.available_days, 11)                     # received 2026-11-21 .. 2026-12-01
        self.assertEqual(b.plan.window_days, 30)
        self.assertEqual((b.plan.suggested_min, b.plan.target, b.qty), (10, 55, 51))   # not 16 from 20 / 30 days
        self.assertEqual(b.suggestion.qty, 16)                          # the old figure is still computed for comparison

    def test_per_item_override_beats_the_general_setting_and_zero_is_a_value(self):
        reorder_settings.set_general(self.con, self.admin, 10, 5)
        reorder_settings.set_item(self.con, self.admin, self.a, 0, 0)
        self.assertNotEqual(self.row(self.build(), self.a).priority, rp.URGENT)    # lead 0: 6 days left, not late
        reorder_settings.set_item(self.con, self.admin, self.a, None, None)
        self.assertIsNotNone(self.row(self.build(), self.a))            # the override is cleared: general applies

    def test_listing_changes_nothing_in_stock_movements_costs_or_the_ledger(self):
        reorder_settings.set_general(self.con, self.admin, 10, 5)
        before = self.snapshot()
        self.build()
        self.build(days=90, cover_days=60)
        self.assertEqual(self.snapshot(), before)

    def test_the_accounting_net_sold_is_untouched_by_the_demand_reader(self):
        net = inventory_report.net_sold(self.con, START, TODAY)
        stock_asof.flow(self.con, START, TODAY)
        self.assertEqual(inventory_report.net_sold(self.con, START, TODAY), net)
        self.assertEqual((net[self.a], net[self.b]), (60, 20))


class FlowTest(SmartBase):
    def test_flow_reads_dated_events_not_the_posting_time(self):
        flow = stock_asof.flow(self.con, START, TODAY)
        self.assertEqual(flow.events[self.b][0], ("2026-11-21", 24))    # the receipt date, not today's clock
        self.assertEqual(flow.opening.get(self.a), 72)
        self.assertEqual(flow.sold[self.a], 60)

    def test_an_item_sold_out_now_still_has_its_history(self):
        self.sell(12, "smart-sale-a2", day="2026-11-28", item=self.a)
        flow = stock_asof.flow(self.con, START, TODAY)
        days = rp.available_days(flow.opening.get(self.a, 0), flow.events.get(self.a, []), START, 30)
        self.assertEqual(days, 27)                                      # available until the day it sold out (11-28)

    def test_a_stock_adjustment_loss_is_not_customer_demand_but_does_lower_availability(self):
        from morv.infra import stock_adjustments
        before = stock_asof.flow(self.con, START, TODAY)
        stock_adjustments.post_adjustment(
            self.con, self.admin, request_key="smart-adj-0001", adjust_date="2026-11-22", reason="جرد فعلي",
            lines=[stock_adjustments.AdjustLine(self.a, "loss", 2)])
        after = stock_asof.flow(self.con, START, TODAY)
        self.assertEqual((after.sound_net(self.a), after.sold[self.a]), (before.sound_net(self.a), 60))
        self.assertEqual(sum(q for _d, q in after.events[self.a]) - sum(q for _d, q in before.events[self.a]), -2)
        self.assertEqual(inventory_report.net_sold(self.con, START, TODAY)[self.a], 60)


class SettingsTest(SmartBase):
    def test_unset_is_not_zero(self):
        self.assertEqual(reorder_settings.general(self.con), (None, None))
        reorder_settings.set_general(self.con, self.admin, 0, None)
        self.assertEqual(reorder_settings.general(self.con), (0, None))
        self.assertEqual(reorder_settings.resolve((0, None), (None, 4)), (0, 4))
        self.assertEqual(reorder_settings.resolve((7, 3), (0, None)), (0, 3))

    def test_bad_values_are_refused_whole(self):
        for bad in (-1, 366, 2.5, "7", True):
            with self.subTest(bad=bad), self.assertRaises(reorder_settings.ReorderSettingsError):
                reorder_settings.set_general(self.con, self.admin, bad, 1)
        self.assertEqual(reorder_settings.general(self.con), (None, None))

    def test_rights_and_audit(self):
        cashier = self.user("cashr")
        with self.assertRaises(reorder_settings.ReorderSettingsError):
            reorder_settings.set_general(self.con, cashier, 5, 1)
        with self.assertRaises(reorder_settings.ReorderSettingsError):
            reorder_settings.set_item(self.con, cashier, self.a, 5, 1)
        reorder_settings.set_general(self.con, self.admin, 5, 1)
        reorder_settings.set_item(self.con, self.admin, self.a, 9, None)
        logged = [r[0] for r in self.con.execute(
            "SELECT detail FROM audit_log WHERE action IN ('settings.reorder','item.reorder_settings') ORDER BY id")]
        self.assertEqual(len(logged), 2)
        self.assertIn("غير محدد → 5", logged[0])
        self.assertIn("غير محدد → 9", logged[1])
        reorder_settings.set_general(self.con, self.admin, 5, 1)       # no change, no new audit line
        self.assertEqual(self.con.execute(
            "SELECT count(*) FROM audit_log WHERE action='settings.reorder'").fetchone()[0], 1)

    def test_an_unknown_item_is_refused(self):
        with self.assertRaises(reorder_settings.ReorderSettingsError):
            reorder_settings.set_item(self.con, self.admin, 99999, 3, 1)


class ApproveTest(SmartBase):
    def test_only_min_qty_changes_and_the_audit_keeps_old_and_new(self):
        row = self.con.execute("SELECT price_retail, name, notes, active FROM items WHERE id=?", (self.a,)).fetchone()
        before = self.snapshot()
        done = reorder_list.approve_minimums(self.con, self.admin, [(self.a, 10, 30), (self.b, 5, 5)])
        self.assertEqual(done, 1)
        self.assertEqual(self.con.execute("SELECT min_qty FROM items WHERE id=?", (self.a,)).fetchone()[0], 30)
        self.assertEqual(self.con.execute("SELECT price_retail, name, notes, active FROM items WHERE id=?",
                                          (self.a,)).fetchone(), row)
        self.assertEqual(self.snapshot(), before)
        detail = self.con.execute("SELECT detail FROM audit_log WHERE action='item.min_qty'").fetchone()[0]
        self.assertIn("10 → 30", detail)
        who = self.con.execute("SELECT user_id FROM audit_log WHERE action='item.min_qty'").fetchone()[0]
        self.assertEqual(who, self.admin.id)

    def test_a_minimum_changed_meanwhile_refuses_the_whole_batch(self):
        self.con.execute("UPDATE items SET min_qty=7 WHERE id=?", (self.b,))
        with self.assertRaises(reorder_list.MinimumChangeError):
            reorder_list.approve_minimums(self.con, self.admin, [(self.a, 10, 30), (self.b, 5, 20)])
        self.assertEqual([r[0] for r in self.con.execute("SELECT min_qty FROM items WHERE id IN (?,?) ORDER BY id",
                                                         (self.a, self.b))], [10, 7])
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='item.min_qty'").fetchone()[0], 0)

    def test_approving_again_is_a_no_op_and_a_stale_second_session_is_refused(self):
        reorder_list.approve_minimums(self.con, self.admin, [(self.a, 10, 30)])
        with self.assertRaises(reorder_list.MinimumChangeError):
            reorder_list.approve_minimums(self.con, self.admin, [(self.a, 10, 30)])    # saw 10, now 30
        self.assertEqual(reorder_list.approve_minimums(self.con, self.admin, [(self.a, 30, 30)]), 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log WHERE action='item.min_qty'").fetchone()[0], 1)

    def test_rights_inactive_items_and_bad_values(self):
        cashier = self.user("cashm")
        with self.assertRaises(reorder_list.MinimumChangeError):
            reorder_list.approve_minimums(self.con, cashier, [(self.a, 10, 30)])
        self.con.execute("UPDATE items SET active=0 WHERE id=?", (self.b,))
        for bad in ([], [(self.b, 5, 6)], [(self.a, 10, -1)], [(self.a, 10, 2**31)], [(self.a, 10, 5), (self.a, 10, 6)],
                    [(self.a, 10, True)], [(self.a, 10, "9")]):
            with self.subTest(bad=bad), self.assertRaises(reorder_list.MinimumChangeError):
                reorder_list.approve_minimums(self.con, self.admin, bad)
        self.assertEqual(self.con.execute("SELECT min_qty FROM items WHERE id=?", (self.a,)).fetchone()[0], 10)

    def test_the_item_card_save_records_the_same_old_and_new_minimum(self):
        item = items.get(self.con, self.a)
        item.min_qty, item.brand = 44, "برند"
        item.attrs = {**item.attrs, "size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial"}
        items.update(self.con, self.admin, item)
        detail = self.con.execute("SELECT detail FROM audit_log WHERE action='item.update' ORDER BY id DESC").fetchone()[0]
        self.assertIn("حد الطلب 10 → 44", detail)

    def test_settings_default_is_unset_in_a_fresh_database(self):
        self.assertEqual(settings.get(self.con, reorder_settings.LEAD_KEY, ""), "")


class DefectiveDemandTest(Stage1Base):
    def test_ten_sound_sales_two_sound_returns_one_defective_return_two_defective_sales_is_eight(self):
        self.buy(self.tire, 30, 120000, "2524", "def-buy-0001", day="2026-11-01")
        self.writedown([self.layers[0]], 95000)
        sale_a, line_a = self.sell(4, "def-sale-0001", day="2026-11-10")
        self.defect(sale_a, line_a, 3, "def-ret-0001")                          # one defective return of 3 units
        sale_b, line_b = self.sell(6, "def-sale-0002", day="2026-11-11")
        self.give_back(sale_b, line_b, 2, "def-ret-0002", "2026-11-12")         # two sound units come back
        seg = self.con.execute("SELECT id FROM defective_stock").fetchone()[0]
        dd.classify(self.con, self.admin, request_key="def-cls-0001", segment_ids=[seg], status="cosmetic",
                    disposal_date="2026-11-15", reason="فحص", reference="فحص-1")
        for n in (1, 2):                                                        # two sales out of defective stock
            sales.post_sale(self.con, self.admin, request_key=f"def-dsale-000{n}", customer_id=None,
                            sale_date="2026-11-15", lines=[SaleLineIn(self.tire, 1, 70000, defective=((seg, 1),))],
                            payments=[Payment("cash", 70000, received=70000)])
        accounting = inventory_report.net_sold(self.con, "2026-11-01", "2026-11-30")[self.tire]
        before = {t: self.con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
                  for t in ("stock_movements", "stock_lots", "journal_lines")}
        flow = stock_asof.flow(self.con, "2026-11-01", "2026-11-30")
        self.assertEqual((flow.sold[self.tire], flow.returned[self.tire], flow.sound_net(self.tire)), (10, 2, 8))
        self.assertEqual(accounting, 7)                                         # 12 sold less 5 returned: a different number
        self.assertEqual({t: self.con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in before}, before)


class ReviewFindingsTest(NrvBase):
    """Review findings: normal items short of the cover target, new items, manager-only and lowered minimums."""

    def setUp(self):
        super().setUp()
        self.con.execute("UPDATE items SET min_qty=0 WHERE id=?", (self.tire,))

    def build(self, **kw):
        return reorder_list.build(self.con, self.admin, today=TODAY, **kw)

    def test_a_normal_item_short_of_the_cover_target_is_listed_with_its_quantity(self):
        item = self.item("N-1")                                  # 70 left, 2 a day, 60 days of cover wanted
        self.buy(item, 130, 100000, "2024", "find-buy-n", day="2026-09-01")
        self.sell(60, "find-sale-n", day="2026-11-20", item=item)
        reorder_settings.set_general(self.con, self.admin, 5, 2)
        row = next((r for r in self.build(cover_days=60).rows if r.item_id == item), None)
        self.assertIsNotNone(row)
        self.assertEqual((row.on_hand, row.priority, row.qty), (70, rp.NORMAL, 50))

    def test_a_new_item_with_few_available_days_uses_its_approved_minimum_not_the_old_rule(self):
        item = self.item("W-1")                                  # received 3 days before the end: speed untrusted
        self.buy(item, 10, 100000, "2124", "find-buy-w", day="2026-11-28")
        self.sell(6, "find-sale-w", day="2026-11-30", item=item)
        self.con.execute("UPDATE items SET min_qty=10 WHERE id=?", (item,))
        row = next(r for r in self.build().rows if r.item_id == item)
        self.assertEqual((row.on_hand, row.qty, row.plan.speed_per_day), (4, 6, None))
        self.assertEqual((row.priority, row.plan.effective_min), (rp.NEAR, 10))

    def test_only_a_manager_can_approve_minimums(self):
        item = self.item("M-1")
        self.con.execute("UPDATE items SET min_qty=5 WHERE id=?", (item,))
        clerk = self.user("clerkone", perms=("items.manage", "purchases.requests.view"))
        with self.assertRaises(reorder_list.MinimumChangeError):
            reorder_list.approve_minimums(self.con, clerk, [(item, 5, 9)])
        self.assertEqual(self.con.execute("SELECT min_qty FROM items WHERE id=?", (item,)).fetchone()[0], 5)

    def test_a_lower_minimum_can_be_approved_and_is_audited(self):
        item = self.item("L-1")
        self.con.execute("UPDATE items SET min_qty=40 WHERE id=?", (item,))
        self.assertEqual(reorder_list.approve_minimums(self.con, self.admin, [(item, 40, 12)]), 1)
        self.assertEqual(self.con.execute("SELECT min_qty FROM items WHERE id=?", (item,)).fetchone()[0], 12)
        self.assertIn("40 → 12", self.con.execute("SELECT detail FROM audit_log WHERE action='item.min_qty'").fetchone()[0])

    def test_the_offer_lead_days_are_read_with_the_offer(self):
        from datetime import date, timedelta
        from morv.core.rfq import QuoteLine, QuoteTerms
        from morv.infra import rfq
        item = self.item("O-1")
        self.buy(item, 5, 100000, "2024", "find-buy-o", day="2026-09-01")
        self.con.execute("UPDATE items SET min_qty=9 WHERE id=?", (item,))
        today = date.today()
        rfq.save_quote(self.con, self.admin, request_key="find-offer-0001", rfq_revision_id=None,
                       supplier_id=self.sup, reference="REF-F", issued=today.isoformat(),
                       expires=(today + timedelta(days=10)).isoformat(), terms=QuoteTerms(price_mode="none", lead_days=14),
                       lines=(QuoteLine(None, "lead-find", 10, 11000, offered_item_id=item, dot="2324"),))
        row = next(r for r in reorder_list.build(self.con, self.admin, today=today.isoformat()).rows if r.item_id == item)
        self.assertEqual([o.lead_days for o in row.offers], [14])


class MovementListTest(SmartBase):
    def test_rows_carry_the_movement_from_real_sales_and_availability(self):
        reorder_settings.set_general(self.con, self.admin, 10, 5)
        result = self.build()
        a, b = self.row(result, self.a), self.row(result, self.b)
        self.assertEqual((a.movement.kind, a.movement.new, a.movement.speed), (rp.FAST, False, 2))
        self.assertEqual((b.movement.kind, b.movement.new), (rp.FAST, True))       # received inside the window
        self.assertEqual(b.movement.trend, rp.TREND_UNKNOWN)                        # only 11 available days

    def test_a_new_item_with_a_short_history_is_not_classified(self):
        item = self.item("W-2")
        self.buy(item, 10, 100000, "2124", "mv-buy-w", day="2026-11-28")
        self.sell(6, "mv-sale-w", day="2026-11-30", item=item)
        self.con.execute("UPDATE items SET min_qty=10 WHERE id=?", (item,))
        row = self.row(self.build(), item)
        self.assertEqual((row.movement.kind, row.movement.speed), (rp.MOVE_UNSURE, None))
        self.assertIn("بيانات غير كافية", row.movement.reason)

    def test_reading_the_movement_writes_nothing(self):
        before = self.snapshot()
        self.build()
        self.assertEqual(self.snapshot(), before)


class RestockedItemTest(SmartBase):
    def test_an_item_sold_out_before_the_window_and_received_again_is_not_new(self):
        item = self.item("R-1")
        self.buy(item, 5, 100000, "2024", "restock-buy-1", day="2026-09-01")
        self.sell(5, "restock-sale-1", day="2026-09-20", item=item)
        self.buy(item, 30, 100000, "2124", "restock-buy-2", day="2026-11-10")
        self.sell(20, "restock-sale-2", day="2026-11-25", item=item)
        self.con.execute("UPDATE items SET min_qty=20 WHERE id=?", (item,))
        row = self.row(self.build(), item)
        self.assertFalse(row.movement.new)
        self.assertEqual(stock_asof.flow(self.con, START, TODAY).first_seen[item], "2026-09-01")
        fresh = self.row(self.build(), self.b)
        self.assertTrue(fresh.movement.new)                           # B was first received inside the window


class DeleteWithOverrideTest(SmartBase):
    def test_an_unused_item_with_a_supply_override_can_still_be_deleted(self):
        from morv.infra import items
        item = self.item("D-1")
        reorder_settings.set_item(self.con, self.admin, item, 3, 2)
        items.delete(self.con, self.admin, item)
        self.assertIsNone(self.con.execute("SELECT 1 FROM items WHERE id=?", (item,)).fetchone())
        self.assertEqual(self.con.execute("SELECT count(*) FROM item_reorder_settings").fetchone()[0], 0)
