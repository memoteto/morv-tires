"""REP03: reorder level, ABC, DOT ages, inventory turnover and count variance reports on fake data."""
import tempfile
from datetime import date, timedelta
from pathlib import Path

from morv.infra import inventory_report, ledger, reports, sale_returns, stock_adjustments as sa, stock_asof, users
from morv.infra.db.connection import transaction
from morv.infra.reports import ReportError
from morv.infra.sale_returns import ReturnLineIn
from tests.nrv_helpers import NrvBase

TODAY = date.today().isoformat()


class _Rep03(NrvBase):
    def user_with(self, name, *perms):
        user = users.create_user(self.con, self.admin, name, name, "Karim12345", "cashier")
        for perm in perms:
            users.set_permission(self.con, self.admin, user.id, perm, True)
        return users.get_user(self.con, user.id)

    def lines(self, table):
        return [cells for kind, cells in table.rows if kind == "line"]


class ReorderLevelTest(_Rep03):
    def test_only_active_stocked_items_below_a_minimum_worst_first(self):
        self.con.execute("UPDATE items SET min_qty = 10 WHERE id = ?", (self.tire,))          # 6 on hand -> 4 short
        short = self.item("TR-2")
        self.con.execute("UPDATE items SET min_qty = 3 WHERE id = ?", (short,))                # none on hand -> 3 short
        for code, kind, active, minimum in (("TR-3", "tire", 0, 5), ("SV-1", "service", 1, 5), ("TR-4", "tire", 1, 0)):
            self.con.execute("INSERT INTO items (kind, code, name, name_norm, active, min_qty, price_retail, price_wholesale, "
                             "price_super) VALUES (?,?,?,?,?,?,1,1,1)", (kind, code, code, code.lower(), active, minimum))
        enough = self.item("TR-5")
        self.buy(enough, 5, 1000, "2024", "reorder-buy-01")
        self.con.execute("UPDATE items SET min_qty = 5 WHERE id = ?", (enough,))               # exactly at the minimum
        table = reports.build(self.con, "reorder_level", TODAY, TODAY)
        self.assertEqual(self.lines(table), [("TR-1", "TR-1", "6", "10", "4"), ("TR-2", "TR-2", "0", "3", "3")])
        self.assertIn(TODAY, table.subtitle)

    def test_defective_returns_do_not_count_as_available_stock(self):
        self.con.execute("UPDATE items SET min_qty = 6 WHERE id = ?", (self.tire,))
        sale, line = self.sell(1, "rl-sale-0001")
        self.assertEqual(self.lines(reports.build(self.con, "reorder_level", TODAY, TODAY))[0][2:], ("5", "6", "1"))
        sale_returns.post_return(self.con, self.admin, request_key="rl-ret-0001", sale_id=sale.id,
                                 lines=[ReturnLineIn(line, 1, "defective")], reason="سبب وهمي", refund_method="cash",
                                 return_date="2026-11-12")
        self.assertEqual(self.lines(reports.build(self.con, "reorder_level", TODAY, TODAY))[0][2:], ("5", "6", "1"))

    def test_report_is_the_same_for_any_requested_dates_and_changes_nothing(self):
        self.con.execute("UPDATE items SET min_qty = 10 WHERE id = ?", (self.tire,))
        before = self.con.execute("SELECT sum(qty_on_hand), count(*) FROM stock_lots").fetchone()
        a = reports.build(self.con, "reorder_level", "2020-01-01", "2020-01-02")
        b = reports.build(self.con, "reorder_level", TODAY, TODAY)
        self.assertEqual(a, b)
        self.assertEqual(self.con.execute("SELECT sum(qty_on_hand), count(*) FROM stock_lots").fetchone(), before)

    def test_needs_only_the_view_right(self):
        self.assertIn("reorder_level", reports.report_access.SAFE_WITHOUT_COST)
        viewer = self.user_with("reorder_ok", "reports.view")
        reports.build_for(self.con, viewer, "reorder_level", TODAY, TODAY)
        with self.assertRaises(ReportError):
            reports.build_for(self.con, self.user_with("reorder_none"), "reorder_level", TODAY, TODAY)


class DotAgesTest(_Rep03):
    def bands(self, end):
        out: dict = {}
        for band, code, _n, _r, _d, _w, qty in inventory_report.dot_lots(self.con, end):
            out[code] = (band, out.get(code, (band, 0))[1] + qty)
        return out

    def test_band_boundaries_at_52_104_and_156_weeks(self):
        item = self.item("DB-1")
        self.buy(item, 1, 1000, "0124", "dot-edge-0001", day="2024-02-01")                       # week 1 of 2024 starts 2024-01-07
        start = date(2024, 1, 7)
        for weeks, band in ((51, 0), (52, 1), (103, 1), (104, 2), (155, 2), (156, 3)):
            end = (start + timedelta(weeks=weeks)).isoformat()
            self.assertEqual(self.bands(end)["DB-1"], (band, 1), (weeks, end))

    def sa_gain_without_dot(self):
        lot = self.con.execute("SELECT min(id) FROM stock_lots").fetchone()[0]
        sa.post_adjustment(self.con, self.admin, request_key="dot-gain-0001", adjust_date="2026-11-12", reason="جرد وهمي",
                           lines=[sa.AdjustLine(self.tire, "gain", 2, source_lot_id=lot)])

    def test_lot_without_a_usable_dot_is_unspecified_and_shares_sum_to_the_total(self):
        self.sa_gain_without_dot()
        table = reports.build(self.con, "dot_ages", TODAY, TODAY)
        heads = {cells[0]: cells for kind, cells in table.rows if kind == "head"}
        self.assertEqual(heads["غير محدد"][5], "2")
        self.assertEqual(table.rows[-1][1][5], str(sum(int(c[5]) for c in heads.values())))
        self.assertEqual(table.rows[-1][1][5], "8")
        self.assertEqual(heads["غير محدد"][6], "25.0%")

    def test_no_book_value_column_and_available_with_the_view_right_only(self):
        table = reports.build(self.con, "dot_ages", TODAY, TODAY)
        self.assertNotIn("القيمة", " ".join(table.headers))
        self.assertIn("dot_ages", reports.report_access.SAFE_WITHOUT_COST)
        reports.build_for(self.con, self.user_with("dot_ok", "reports.view"), "dot_ages", TODAY, TODAY)

    def test_past_date_is_rebuilt_from_movements_not_the_current_balance(self):
        self.sell(1, "dot-sale-0001", day="2026-11-20")                                           # oldest DOT first
        before, after = self.bands("2026-11-15"), self.bands("2026-11-25")
        self.assertEqual(sum(q for _b, q in before.values()), 6)
        self.assertEqual(sum(q for _b, q in after.values()), 5)
        self.assertEqual(stock_asof.is_current("2026-11-25"), False)
        live = reports.build(self.con, "dot_ages", "2026-11-25", TODAY)
        self.assertEqual(live.rows[-1][1][5], "5")

    def test_zero_stock_gives_an_empty_report_with_a_zero_total(self):
        table = reports.build(self.con, "dot_ages", "2026-10-01", "2026-10-01")
        self.assertEqual([k for k, _c in table.rows], ["grand"])
        self.assertEqual(table.rows[0][1][5], "0")


    def test_physical_lot_chosen_out_of_order_differs_from_the_fifo_layer_and_the_report_follows_the_lot(self):
        from morv.core.sales_rules import Payment
        from morv.infra import sales
        from morv.infra.sales import SaleLineIn
        users.set_permission(self.con, self.admin, self.admin.id, "stock.pick_lot", True)
        admin = users.get_user(self.con, self.admin.id)
        older, newer = [r[0] for r in self.con.execute("SELECT id FROM stock_lots ORDER BY mfg_key, id")]
        sales.post_sale(self.con, admin, request_key="dot-pick-0001", customer_id=None,
                        lines=[SaleLineIn(self.tire, 2, 200000, picks={newer: 2}, pick_reason="طلب العميل")],
                        payments=[Payment("cash", 400000, received=400000)], sale_date="2026-11-20")
        held = stock_asof.held_lots(self.con, "2026-11-25")
        live = dict(self.con.execute("SELECT id, qty_on_hand FROM stock_lots WHERE qty_on_hand > 0"))
        self.assertEqual((held[older], newer in held), (4, False))
        self.assertEqual(held, live)                                                          # physical lots, not FIFO layers
        self.assertEqual(self.con.execute("SELECT sum(qty_remaining) FROM cost_layers").fetchone()[0], 4)


class TurnoverTest(_Rep03):
    def turn(self, start, end):
        return inventory_report.turnover(self.con, start, end)

    def test_hand_computed_period_ties_to_layers_and_ledger(self):
        self.sell(3, "turn-sale-0001", day="2026-11-10")                                          # FIFO: 3 x 120000
        t = self.turn("2026-11-05", "2026-11-30")
        self.assertEqual((t.opening, t.closing, t.average, t.net_cogs), (740000, 380000, 560000, 360000))
        self.assertEqual((t.ratio_hundredths, t.days_in_stock, t.days), (64, 40, 26))
        self.assertEqual(t.opening, sum(c for _q, c in stock_asof.per_item(self.con, "2026-11-04").values()))
        self.assertEqual(t.ledger_gross, t.layers_closing)
        table = reports.build(self.con, "inventory_turnover", "2026-11-05", "2026-11-30")
        self.assertIn("يطابق الدفتر", table.subtitle)
        self.assertIn("ليس سنويًا", table.subtitle)
        self.assertEqual(table.rows[-2][1][2], "0.64")
        self.assertEqual(table.rows[-1][1][2], "40")

    def test_a_return_lowers_net_cost_and_raises_closing_value(self):
        sale, line = self.sell(3, "turn-sale-0002", day="2026-11-10")
        self.give_back(sale, line, 1, "turn-ret-0001", "2026-11-15")
        t = self.turn("2026-11-05", "2026-11-30")
        self.assertEqual((t.net_cogs, t.closing, t.average), (240000, 500000, 620000))
        self.assertEqual((t.ratio_hundredths, t.days_in_stock), (39, 67))

    def test_writedown_and_its_release_use_value_net_of_1490(self):
        nw = __import__("morv.infra.inventory_writedowns", fromlist=["x"])
        d = nw.prepare(self.con, self.admin, request_key="turn-nw-0001", valuation_date="2026-11-05", reason="هبوط السوق",
                       basis="عروض", lines=[nw.LineIn(self.layers[0], 95000, 0)])
        nw.approve(self.con, self.admin, writedown_id=d.id)
        self.sell(1, "turn-sale-0003", day="2026-11-10")                                          # expense 95000, release 25000
        t = self.turn("2026-11-06", "2026-11-30")
        self.assertEqual((t.opening, t.closing, t.net_cogs), (640000, 545000, 95000))
        self.assertEqual(t.ratio_hundredths, 16)
        self.assertEqual(t.ledger_gross, t.layers_closing)

    def test_unusable_cases_show_not_computable_instead_of_zero(self):
        empty = reports.build(self.con, "inventory_turnover", "2026-10-01", "2026-10-31")
        self.assertEqual([r[1][2] for r in empty.rows[-2:]], ["غير قابل للحساب", "غير قابل للحساب"])
        quiet = reports.build(self.con, "inventory_turnover", "2026-11-02", "2026-11-04")        # stock held, nothing sold
        self.assertEqual([r[1][2] for r in quiet.rows[-2:]], ["0.00", "غير قابل للحساب"])

    def test_period_start_before_the_first_entry_does_not_overflow(self):
        t = self.turn("0001-01-01", "2026-11-30")
        self.assertEqual((t.opening, t.closing), (0, 740000))

    def test_days_before_the_books_began_are_not_days_of_holding_stock(self):
        self.sell(3, "turn-sale-0004", day="2026-11-10")
        first = self.con.execute("SELECT min(entry_date) FROM journal_entries WHERE status = 'posted'").fetchone()[0]
        everything, from_the_start = self.turn("0001-01-01", "2026-11-30"), self.turn(first, "2026-11-30")
        self.assertEqual(everything.days, from_the_start.days)
        self.assertEqual(everything.days_in_stock, from_the_start.days_in_stock)
        self.assertLess(everything.days_in_stock, 365)
        table = reports.build(self.con, "inventory_turnover", "0001-01-01", "2026-11-30")
        self.assertEqual(table.rows[-1][1][2], str(from_the_start.days_in_stock))
        self.assertIn(f"{from_the_start.days} يومًا", table.subtitle)

    def test_needs_view_and_cost_rights_and_exports_do_not_fail_on_blank_amounts(self):
        self.assertIn("inventory_turnover", reports.report_access.DENIED_WITHOUT_COST)
        args = ("inventory_turnover", "2026-11-05", "2026-11-30")
        with self.assertRaises(ReportError):
            reports.build_for(self.con, self.user_with("turn_view", "reports.view"), *args)
        actor = self.user_with("turn_ok", "reports.view", "items.cost_view")
        table = reports.build_for(self.con, actor, *args)
        with tempfile.TemporaryDirectory() as tmp:
            reports.export_for(self.con, actor, table, str(Path(tmp) / "t.csv"), reports.to_csv)
            self.assertTrue((Path(tmp) / "t.csv").read_text(encoding="utf-8-sig").strip())
        users.set_permission(self.con, self.admin, actor.id, "items.cost_view", False)
        with self.assertRaises(ReportError):
            reports.require_table(self.con, users.get_user(self.con, actor.id), table)


class ReadOnlyTest(_Rep03):
    def test_building_every_rep03_report_changes_no_row(self):
        self.sell(3, "ro-sale-00001", day="2026-11-10")
        self.con.execute("UPDATE items SET min_qty = 10 WHERE id = ?", (self.tire,))
        tables = ("stock_lots", "stock_movements", "cost_layers", "cost_allocations", "journal_entries", "journal_lines",
                  "stock_adjustments", "audit_log")
        counts = lambda: [self.con.execute(f"SELECT count(*), coalesce(sum(rowid), 0) FROM {t}").fetchone() for t in tables]  # noqa: E731
        before = counts()
        for key in ("reorder_level", "top_items", "dot_ages", "inventory_turnover", "count_variances"):
            reports.build(self.con, key, "2026-11-01", TODAY)
        self.assertEqual(counts(), before)


class CountVariancesTest(_Rep03):
    def lot(self):
        return self.con.execute("SELECT min(id) FROM stock_lots").fetchone()[0]

    def post(self, key, lines, day="2026-11-12", reason="جرد وهمي"):
        return sa.post_adjustment(self.con, self.admin, request_key=key, adjust_date=day, reason=reason, lines=lines)

    def test_gain_loss_and_reversal_are_reported_once_with_the_ledger_tie(self):
        loss = self.post("cv-loss-0001", [sa.AdjustLine(self.tire, "loss", 1)])
        self.post("cv-gain-0001", [sa.AdjustLine(self.tire, "gain", 2, dot="2224", source_lot_id=self.lot())], day="2026-11-13")
        sa.reverse_adjustment(self.con, self.admin, request_key="cv-rev-00001", adjustment_id=loss.id, reason="خطأ في العد")
        table = reports.build(self.con, "count_variances", "2026-11-01", TODAY)                  # a reversal is dated today
        got = [(c[0], c[2], c[4], c[5], c[6], c[7]) for c in self.lines(table)]
        self.assertEqual(got, [("SA-000001", "تسوية", "", "1", 0, 120000), ("SA-000002", "تسوية", "2", "", 240000, 0),
                               ("SA-000003", "عكس SA-000001", "1", "", 120000, 0)])
        grand, net = table.rows[-2][1], table.rows[-1][1]
        self.assertEqual((grand[4], grand[5], grand[6], grand[7]), ("3", "1", 360000, 120000))
        self.assertEqual((net[4], net[6]), ("2", 240000))
        self.assertIn("يطابق الدفتر", table.subtitle)

    def test_loss_after_a_writedown_ties_on_1410_and_shows_the_released_allowance(self):
        nw = __import__("morv.infra.inventory_writedowns", fromlist=["x"])
        d = nw.prepare(self.con, self.admin, request_key="cv-nw-00001", valuation_date="2026-11-05", reason="هبوط السوق",
                       basis="عروض", lines=[nw.LineIn(self.layers[0], 95000, 0)])
        nw.approve(self.con, self.admin, writedown_id=d.id)
        self.post("cv-loss-0002", [sa.AdjustLine(self.tire, "loss", 1)])
        table = reports.build(self.con, "count_variances", "2026-11-01", "2026-11-30")
        self.assertEqual(self.lines(table)[0][7], 120000)
        self.assertIn("يطابق الدفتر", table.subtitle)
        self.assertIn("250.00", table.subtitle)

    def test_defective_repair_gains_are_excluded_by_their_entry_not_by_the_reason_text(self):
        with transaction(self.con):
            entry = ledger.post_entry(self.con, self.admin, "2026-11-12", "defective_disposal", 7, "إصلاح وهمي",
                                      [("1410", 50000, 0), ("1430", 0, 50000)])
            priced = sa.Priced(sa.AdjustLine(self.tire, "gain", 1, dot="2224"), 50000, "manual", None, 50000, (), {}, "2224")
            sa.link_gains(self.con, self.admin, key="cv-link-00001", digest="d", day="2026-11-12", reason="إصلاح معيب",
                          entry_id=entry, priced=[priced])
        self.post("cv-loss-0003", [sa.AdjustLine(self.tire, "loss", 1)], reason="إصلاح معيب")   # same wording, real count
        table = reports.build(self.con, "count_variances", "2026-11-01", "2026-11-30")
        self.assertEqual([c[0] for c in self.lines(table)], ["SA-000002"])
        self.assertIn("يطابق الدفتر", table.subtitle)

    def test_period_filter_and_cost_right(self):
        self.post("cv-loss-0004", [sa.AdjustLine(self.tire, "loss", 1)], day="2026-11-12")
        self.assertEqual(self.lines(reports.build(self.con, "count_variances", "2026-11-13", "2026-11-30")), [])
        self.assertIn("count_variances", reports.report_access.DENIED_WITHOUT_COST)
        with self.assertRaises(ReportError):
            reports.build_for(self.con, self.user_with("cv_view", "reports.view"), "count_variances", "2026-11-01", "2026-11-30")
        reports.build_for(self.con, self.user_with("cv_ok", "reports.view", "items.cost_view"), "count_variances",
                          "2026-11-01", "2026-11-30")
