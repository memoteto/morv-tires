"""Suggested purchase list: period and returns netting, unknowns, offers, rights and read-only guarantees."""
from datetime import date, timedelta

from morv.core import reorder_plan as plan
from morv.core.rfq import QuoteLine, QuoteTerms
from morv.infra import reorder_list, rfq
from tests.nrv_helpers import NrvBase

TODAY = "2026-12-01"
TABLES = ("journal_entries", "journal_lines", "stock_lots", "stock_movements", "cost_layers", "purchase_invoices",
          "purchase_lines", "purchase_requests", "purchase_request_revisions", "purchase_request_lines",
          "sales", "sale_lines", "sale_returns", "items")


class ReorderListTest(NrvBase):
    def setUp(self):
        super().setUp()
        self.seq = 0
        # B: 20 bought, sold 2 (10-01) and 4 (11-20), returns 1 (10-05) and 1 (11-25): on hand 16
        self.b = self.item("B-1")
        self.buy(self.b, 20, 100000, "2024", "reorder-buy-b", day="2026-09-01")
        old, old_line = self.sell(2, "reorder-sale-b1", day="2026-10-01", item=self.b)
        recent, recent_line = self.sell(4, "reorder-sale-b2", day="2026-11-20", item=self.b)
        self.give_back(old, old_line, 1, "reorder-ret-b1", "2026-10-05")
        self.give_back(recent, recent_line, 1, "reorder-ret-b2", "2026-11-25")
        # C: 50 bought, 45 sold inside the period: on hand 5, demand above the minimum
        self.c = self.item("C-1")
        self.buy(self.c, 50, 100000, "2024", "reorder-buy-c", day="2026-09-01")
        self.sell(45, "reorder-sale-c", day="2026-11-15", item=self.c)
        self.con.execute("UPDATE items SET min_qty=30 WHERE id=?", (self.b,))
        self.con.execute("UPDATE items SET min_qty=10 WHERE id=?", (self.c,))
        self.con.execute("UPDATE items SET min_qty=0 WHERE id=?", (self.tire,))

    def snapshot(self):
        return {t: self.con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in TABLES}

    def build(self, by=None, **kw):
        return reorder_list.build(self.con, by or self.admin, today=TODAY, **kw)

    def row(self, result, item_id):
        return next(r for r in result.rows if r.item_id == item_id)

    def offer(self, item, supplier, *, issued=None, expires=None, price=12500, key=None):
        self.seq += 1
        today = date.today()
        return rfq.save_quote(
            self.con, self.admin, request_key=key or f"reorder-offer-{self.seq:04d}", rfq_revision_id=None,
            supplier_id=supplier, reference=f"REF-{self.seq}", issued=issued or today.isoformat(),
            expires=expires or (today + timedelta(days=10)).isoformat(), terms=QuoteTerms(price_mode="none"),
            lines=(QuoteLine(None, f"stable-{self.seq}", 10, price, offered_item_id=item, dot="2324"),))

    def second_supplier(self):
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد ثان','مورد ثان','01000000002')")
        return self.con.execute("SELECT max(id) FROM suppliers").fetchone()[0]

    def test_period_and_returns_netting_match_hand_computed_values(self):
        # 30d: 4 sold - 1 returned; 60d starts 2026-10-03: the 10-01 sale is out, the 10-05 return is in;
        # 90d: 2 + 4 sold - 1 - 1 returned
        by_days = {30: 3, 60: 2, 90: 4}
        for days, expected in by_days.items():
            with self.subTest(days=days):
                result = self.build(days=days)
                self.assertEqual(self.row(result, self.b).sold, expected)
        self.assertEqual(self.build(days=90).start, "2026-09-03")
        self.assertEqual(self.row(self.build(days=30), self.c).sold, 45)
        self.assertEqual(self.row(self.build(days=7), self.c).sold, 0)

    def test_on_hand_and_minimum_come_from_the_shortage_report(self):
        from morv.infra import inventory_report
        result = self.build()
        expected = {r[0]: (r[3], r[4]) for r in inventory_report.reorder_items(self.con)}
        self.assertEqual({r.item_id: (r.on_hand, r.min_qty) for r in result.rows}, expected)
        self.assertEqual(expected[self.b], (16, 30))
        self.assertEqual(expected[self.c], (5, 10))

    def test_suggested_quantities_and_reasons(self):
        result = self.build(days=30, cover_days=30)
        b, c = self.row(result, self.b), self.row(result, self.c)
        self.assertEqual((b.suggestion.code, b.suggestion.qty), (plan.MINIMUM, 14))
        self.assertEqual((c.suggestion.code, c.suggestion.qty), (plan.COVER, 40))
        self.assertEqual(c.reason, plan.reason_text(c.suggestion))
        self.assertIn("45", c.reason)
        longer = self.row(self.build(days=30, cover_days=60), self.c)
        self.assertEqual(longer.suggestion.qty, 85)

    def test_item_without_stock_history_is_unknown_not_zero(self):
        fresh = self.item("NEW-1")
        self.con.execute("UPDATE items SET min_qty=5 WHERE id=?", (fresh,))
        row = self.row(self.build(), fresh)
        self.assertIsNone(row.on_hand)
        self.assertIsNone(row.suggestion.qty)
        self.assertEqual(row.suggestion.code, plan.UNKNOWN_STOCK)
        self.assertNotIn(self.tire, {r.item_id for r in self.build().rows})

    def test_sold_out_item_with_history_is_a_confirmed_zero(self):
        gone = self.item("GONE-1")
        self.buy(gone, 3, 100000, "2024", "reorder-buy-gone", day="2026-09-01")
        self.sell(3, "reorder-sale-gone", day="2026-11-10", item=gone)
        self.con.execute("UPDATE items SET min_qty=4 WHERE id=?", (gone,))
        row = self.row(self.build(), gone)
        self.assertEqual((row.on_hand, row.sold, row.suggestion.qty), (0, 3, 4))

    def test_stopped_and_service_items_and_no_minimum_are_not_listed(self):
        self.con.execute("UPDATE items SET active=0 WHERE id=?", (self.c,))
        service = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super, min_qty) "
            "VALUES ('service','SV-1','SV-1','sv-1',1000,1000,1000,9) RETURNING id").fetchone()[0]
        ids = {r.item_id for r in self.build().rows}
        self.assertEqual(ids, {self.b})
        self.assertNotIn(service, ids)
        self.assertNotIn(self.tire, ids)

    def test_invalid_periods_are_refused(self):
        for kw in ({"days": 0}, {"days": 4000}, {"cover_days": 0}, {"days": "30"}):
            with self.subTest(kw=kw), self.assertRaises(reorder_list.ReorderListError):
                self.build(**kw)

    def test_offers_are_shown_with_prices_but_never_count_as_stock(self):
        other = self.second_supplier()
        before = self.row(self.build(), self.b)
        stock_before = self.snapshot()["stock_lots"]
        cheap, dear = self.offer(self.b, self.sup, price=11000), self.offer(self.b, other, price=13000)
        row = self.row(self.build(), self.b)
        self.assertEqual([(o.offer_id, o.unit_price) for o in row.offers],
                         [(cheap.offer_id, 11000), (dear.offer_id, 13000)])
        self.assertEqual(row.offers[0].supplier, "مورد وهمي")
        self.assertEqual((row.on_hand, row.suggestion), (before.on_hand, before.suggestion))
        self.assertEqual(self.snapshot()["stock_lots"], stock_before)
        self.assertEqual(self.row(self.build(), self.c).offers, ())

    def test_expired_and_withdrawn_offers_are_excluded(self):
        other = self.second_supplier()
        self.offer(self.b, self.sup, issued="2026-01-01", expires="2026-01-31")
        withdrawn = self.offer(self.b, other)
        rfq.withdraw_quote(self.con, self.admin, quote_id=withdrawn.revision_id,
                           request_key="reorder-withdraw-1", reason="supplier withdrew")
        self.assertEqual(self.row(self.build(), self.b).offers, ())
        live = self.offer(self.b, self.sup, price=9000)
        self.assertEqual([o.offer_id for o in self.row(self.build(), self.b).offers], [live.offer_id])

    def test_cost_and_supplier_data_follow_the_cost_rights(self):
        self.offer(self.b, self.sup)
        manager = self.build()
        self.assertTrue(manager.offers_visible)
        self.assertTrue(self.row(manager, self.b).offers)
        cases = {
            "cashierlike": (("purchases.requests.view",), False),
            "offersnocost": (("purchases.requests.view", "purchases.rfq.view"), False),
            "costnooffers": (("purchases.requests.view", "items.cost_view"), False),
            "both": (("purchases.requests.view", "purchases.rfq.view", "items.cost_view"), True),
        }
        for name, (perms, visible) in cases.items():
            with self.subTest(name):
                user = self.user(name, perms=perms)
                for perm in ("purchases.rfq.view", "items.cost_view"):      # cashier defaults aside
                    if perm not in perms:
                        from morv.infra import users
                        users.set_permission(self.con, self.admin, user.id, perm, False)
                result = self.build(user)
                self.assertEqual(result.offers_visible, visible)
                self.assertEqual(bool(self.row(result, self.b).offers), visible)
                self.assertEqual(self.row(result, self.b).on_hand, 16)

    def test_a_user_without_stock_rights_cannot_read_the_list(self):
        user = self.user("nobody")
        self.assertFalse(reorder_list.can_view(self.con, user))
        with self.assertRaises(reorder_list.ReorderListError):
            self.build(user)
        with self.assertRaises(reorder_list.ReorderListError):
            reorder_list.build(self.con, None, today=TODAY)

    def test_building_the_list_writes_nothing(self):
        self.offer(self.b, self.sup)
        before = self.snapshot()
        audit = self.con.execute("SELECT count(*) FROM audit_log").fetchone()[0]
        self.build()
        self.build(days=90, cover_days=60)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.con.execute("SELECT count(*) FROM audit_log").fetchone()[0], audit)
