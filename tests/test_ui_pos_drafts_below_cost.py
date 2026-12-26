"""Resuming a sale draft re-checks prices against the engine's below-cost rule without touching them."""
import unittest

from morv.core.sales_rules import Payment
from morv.infra import sales, users
from tests.draft_fixture import ShopFixture, ledger_rows, posted_signature
from tests.qt_app import require_qt

LOW = "850.00"          # above the oldest tire layer (800.00), below the next one (900.00)


@require_qt()
class ResumeBelowCostTest(ShopFixture):
    def cashier_page(self, *, below_cost=False, cost_view=False):
        from morv.ui.pos_page import PosPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        for perm, on in (("sales.price_override", True), ("sales.below_cost", below_cost),
                         ("items.cost_view", cost_view)):
            users.set_permission(self.con, self.admin, self.cashier.id, perm, on)
        session = Session(self.con, self.cashier)
        page = PosPage(session)
        self.addCleanup(dispose, page, self.app)
        page.show()
        return page

    def consume_oldest_layer(self):
        sales.post_sale(self.con, self.admin, request_key="other-sale-cost", customer_id=None,
                        lines=[sales.SaleLineIn(self.ids["tire"], 2, 150000)],
                        payments=[Payment("cash", 300000, 300000, None)])

    def suspend_cheap_tire(self, page, price=LOW):
        row = self.add(page, "tire", 1, price=price)
        page.drafts.suspend()
        return row

    def resume(self, page):
        self.assertTrue(page.drafts.resume(page.drafts.others()[0].id))
        return " | ".join(self.reviews.call_args.args[1]) if self.reviews.called else ""

    def test_a_cost_that_rose_while_suspended_flags_the_line_and_keeps_the_price(self):
        page = self.cashier_page()
        self.suspend_cheap_tire(page)
        self.consume_oldest_layer()
        before = ledger_rows(self.con)
        text = self.resume(page)
        self.assertIn("أقل من الحد المسموح", text)
        self.assertEqual(page._rows[0]["price_edit"].text(), LOW)
        self.assertTrue(page._rows[0]["name_lbl"].text().startswith("⚠ "))
        self.assertIn("أقل من الحد المسموح", page._rows[0]["widget"].toolTip())
        self.assertEqual(ledger_rows(self.con), before)

    def test_the_cost_value_is_hidden_from_a_user_who_may_not_see_it(self):
        page = self.cashier_page()
        self.assertFalse(page.session.can_see_cost())
        self.suspend_cheap_tire(page)
        self.consume_oldest_layer()
        text = self.resume(page) + page._rows[0]["widget"].toolTip()
        for cost in ("900.00", "900", "90000"):
            self.assertNotIn(cost, text)

    def test_a_cost_viewer_sees_the_cost_in_the_warning(self):
        page = self.cashier_page(cost_view=True)
        self.assertTrue(page.session.can_see_cost())
        self.suspend_cheap_tire(page)
        self.consume_oldest_layer()
        text = self.resume(page)
        self.assertIn("900.00", text)
        self.assertIn("850.00", text)
        self.assertEqual(page._rows[0]["price_edit"].text(), LOW)

    def test_nothing_is_flagged_while_the_price_still_clears_the_cost(self):
        page = self.cashier_page()
        self.suspend_cheap_tire(page)
        text = self.resume(page)
        self.assertNotIn("الحد المسموح", text)
        self.assertFalse(page._rows[0]["name_lbl"].text().startswith("⚠ "))

    def test_only_the_affected_line_is_flagged(self):
        page = self.cashier_page()
        self.add(page, "tire", 1, price=LOW)
        self.add(page, "service", 1)
        page.drafts.suspend()
        self.consume_oldest_layer()
        self.resume(page)
        flagged = [r["kind"] for r in page._rows if r["name_lbl"].text().startswith("⚠ ")]
        self.assertEqual(flagged, ["tire"])

    def test_a_user_allowed_to_sell_below_cost_gets_no_warning(self):
        page = self.cashier_page(below_cost=True)
        self.suspend_cheap_tire(page)
        self.consume_oldest_layer()
        text = self.resume(page)
        self.assertNotIn("الحد المسموح", text)

    def test_posting_still_follows_the_engine_and_leaves_stock_untouched_on_refusal(self):
        page = self.cashier_page()
        self.suspend_cheap_tire(page)
        self.consume_oldest_layer()
        self.resume(page)
        before, signature = ledger_rows(self.con), posted_signature(self.con)
        page.pay1_received.setText("9999.00")
        page.post()
        self.assertIsNone(page.posted)
        self.assertEqual((ledger_rows(self.con), posted_signature(self.con)), (before, signature))

    def test_the_preview_names_exactly_the_lines_the_engine_refuses(self):
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.price_override", True)
        users.set_permission(self.con, self.admin, self.cashier.id, "sales.below_cost", False)
        lines = [sales.SaleLineIn(self.ids["tire"], 1, 85000) for _ in range(3)]
        found = sales.below_cost_lines(self.con, self.cashier, lines)
        self.assertEqual([hit.line_no for hit in found], [3])
        with self.assertRaisesRegex(sales.SaleError, "الصنف 3: السعر أقل من التكلفة"):
            sales.post_sale(self.con, self.cashier, request_key="parity-sale-1", customer_id=None, lines=lines,
                            payments=[Payment("cash", 255000, 255000, None)])
        self.assertEqual(sales.below_cost_lines(self.con, self.admin, lines), [])

    def test_the_preview_writes_nothing(self):
        lines = [sales.SaleLineIn(self.ids["tire"], 1, 85000) for _ in range(3)]
        before, signature = ledger_rows(self.con), posted_signature(self.con)
        sales.below_cost_lines(self.con, self.cashier, lines)
        self.assertEqual((ledger_rows(self.con), posted_signature(self.con)), (before, signature))
        self.assertFalse(self.con.in_transaction)


if __name__ == "__main__":
    unittest.main()
