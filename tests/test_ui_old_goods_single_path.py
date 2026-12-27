"""Old goods have one path: rows of the items table. Old drafts convert into them without loss or duplication."""
import copy
from unittest import mock

from morv.infra import drafts
from morv.ui import pos_drafts
from morv.ui.draft_ui import DraftPayloadError
from tests.draft_fixture import ShopFixture, posted_signature
from tests.qt_app import require_qt

TRADE_ROWS = "SELECT category, qty, value, description FROM sale_trade_ins ORDER BY line_no"


def shown(page):
    return [(r.category, r.description.text(), r.qty.text(), r.unit_value.text()) for r in page.old_rows]


@require_qt()
class OldGoodsSinglePathTest(ShopFixture):
    def invoice(self, page):
        self.add(page, "tire", 2)
        self.assertEqual(page.total_minor(), 300000)

    def legacy(self, page):
        """What a draft saved before the unification held: dialog lines plus the two fixed rows."""
        payload = copy.deepcopy(pos_drafts.capture(page))
        payload["old"] = {
            "items": [{"category": "battery", "description": "بطارية قديمة", "qty": 2, "value": 20000},
                      {"category": "tire", "description": "إطار 205", "qty": 3, "value": 1001}],
            "battery": {"description": "", "qty": "1", "unit": ""},
            "tire": {"description": "إطار صف", "qty": "2", "unit": "7.50"}}
        return payload

    def test_the_old_dialog_and_card_no_longer_exist(self):
        from morv.ui import trade_in_dialog
        self.assertFalse({"TradeInControl", "TradeInDialog"} & set(vars(trade_in_dialog)))
        page = self.page()
        self.assertEqual(page.old_rows, [])
        self.assertFalse(hasattr(page, "trade_in"))
        self.assertFalse(hasattr(page, "old_battery") or hasattr(page, "old_tire"))

    def test_both_entries_end_in_rows_of_the_items_table_and_never_stack_empty_rows(self):
        page = self.page()
        self.add(page, "battery", 1)
        page.item_search.extra[2]()                                        # the search action
        with mock.patch("morv.ui.pos_page.ask_forgotten_old_battery", return_value="register"):
            page.post()                                                    # the forgotten-battery answer
        self.assertEqual(len(page.old_rows), 1)                            # the waiting empty row was reused
        row = page.old_rows[0]
        self.assertIs(row.parentWidget(), page._line_table)
        self.assertGreaterEqual(page._rows_container.indexOf(row), 0)
        self.assertIsNone(page.posted)
        row.unit_value.setText("100")
        page.item_search.extra[2]()                                        # a filled row: the next request adds another
        self.assertEqual(len(page.old_rows), 2)

    def test_rows_round_trip_through_a_draft_without_loss_or_duplication(self):
        page = self.page()
        self.fill_rich(page)
        before = shown(page)
        self.assertEqual([r[0] for r in before], ["battery", "tire"])
        original = pos_drafts.capture(page)
        self.assertTrue(page.drafts.suspend())
        self.assertEqual(page.old_rows, [])
        draft = drafts.list_mine(self.con, self.admin, "sale")[0]
        self.assertTrue(page.drafts.resume(draft.id))
        self.assertEqual(shown(page), before)
        self.assertEqual(pos_drafts.capture(page), original)
        pos_drafts.restore(page, original)                                 # restoring again never doubles the rows
        pos_drafts.restore(page, original)
        self.assertEqual(shown(page), before)

    def test_an_old_draft_converts_into_rows_keeping_every_value(self):
        page = self.page()
        self.invoice(page)
        pos_drafts.restore(page, self.legacy(page))
        self.assertEqual([(i.category, i.qty, i.value) for i in page._old_row_items()],
                         [("battery", 2, 20000), ("tire", 2, 668), ("tire", 1, 333), ("tire", 2, 1500)])
        self.assertEqual(page._old_value(), 22501)
        self.assertEqual(sum(i.qty for i in page._old_row_items() if i.description == "إطار 205"), 3)
        self.assertEqual([r.description.text() for r in page.old_rows[1:3]], ["إطار 205"] * 2)   # text never altered
        again = pos_drafts.capture(page)
        self.assertIn("rows", again["old"])
        self.assertNotIn("items", again["old"])                            # saved again in the one shape

    def test_an_old_draft_posts_exactly_what_the_same_rows_post(self):
        baseline = self.clone_db()
        from morv.ui.pos_page import PosPage
        from morv.ui.session import Session
        from morv.ui.widgets import dispose
        from morv.infra import users
        other = PosPage(Session(baseline, users.get_user(baseline, self.admin.id)))
        self.addCleanup(dispose, other, self.app)
        other.show()
        self.invoice(other)
        for category, text, qty, unit in (("battery", "بطارية قديمة", "2", "100.00"), ("tire", "إطار 205", "2", "3.34"),
                                          ("tire", "إطار 205", "1", "3.33"), ("tire", "إطار صف", "2", "7.50")):
            row = other.add_old_row(category)
            row.description.setText(text)
            row.qty.setText(qty)
            row.unit_value.setText(unit)
        other.pay1_received.setText("2774.99")
        other.post()
        self.assertIsNotNone(other.posted, other.notice.text())
        expected = (posted_signature(baseline), baseline.execute(TRADE_ROWS).fetchall())

        page = self.page()
        self.invoice(page)
        pos_drafts.restore(page, self.legacy(page))
        page.pay1_received.setText("2774.99")
        page.post()
        self.assertIsNotNone(page.posted, page.notice.text())
        self.assertEqual((posted_signature(self.con), self.con.execute(TRADE_ROWS).fetchall()), expected)
        self.assertEqual(self.con.execute("SELECT count(*) FROM sale_trade_ins").fetchone()[0], 4)   # none received twice
        self.assertEqual(page.old_rows, [])

    def odd_legacy(self, page, *lines):
        payload = copy.deepcopy(pos_drafts.capture(page))
        payload["old"] = {"items": [{"category": "tire", "description": d, "qty": q, "value": v} for d, q, v in lines],
                          "battery": {"description": "", "qty": "1", "unit": ""},
                          "tire": {"description": "", "qty": "1", "unit": ""}}
        return payload

    def test_an_odd_total_keeps_the_real_piece_count_and_exact_value_through_posting_resale_and_reversal(self):
        from morv.infra import old_goods
        page = self.page()
        self.invoice(page)
        pos_drafts.restore(page, self.odd_legacy(page, ("إطار 205", 3, 1001), ("إطار 195", 7, 1000), ("إطار 185", 5, 7)))
        self.assertEqual([(i.description, i.qty, i.value) for i in page._old_row_items()],
                         [("إطار 205", 2, 668), ("إطار 205", 1, 333), ("إطار 195", 6, 858), ("إطار 195", 1, 142),
                          ("إطار 185", 2, 4), ("إطار 185", 3, 3)])
        pos_drafts.restore(page, pos_drafts.capture(page))                 # resuming again changes nothing
        self.assertEqual(len(page.old_rows), 6)
        page.pay1_received.setText("2979.92")
        page.post()
        self.assertIsNotNone(page.posted, page.notice.text())
        con = self.con
        recorded = con.execute("SELECT description, sum(qty), sum(value) FROM sale_trade_ins GROUP BY description "
                               "ORDER BY description").fetchall()
        self.assertEqual(recorded, [("إطار 185", 5, 7), ("إطار 195", 7, 1000), ("إطار 205", 3, 1001)])
        held = old_goods.stock(con)
        self.assertEqual((sum(r.qty for r in held), old_goods.stock_value(con)), (15, 2008))
        debit, credit = con.execute("SELECT sum(debit), sum(credit) FROM journal_lines").fetchone()
        self.assertEqual(debit, credit)
        sold = old_goods.sell(con, self.admin, request_key="odd-resale-001", method="cash",
                              lines=[(r.id, r.qty, r.value + 500) for r in held])
        self.assertEqual(sold.cost_total, 2008)                             # the cost is the recorded value, no drift
        self.assertEqual(old_goods.stock(con), [])
        old_goods.reverse_sale(con, self.admin, request_key="odd-reverse-01", sale_id=sold.id, reason="اختبار العكس")
        back = old_goods.stock(con)
        self.assertEqual((sum(r.qty for r in back), old_goods.stock_value(con)), (15, 2008))
        self.assertEqual(con.execute("SELECT count(*) FROM sale_trade_ins").fetchone()[0], 6)

    def test_the_delete_button_names_the_old_item_not_a_line(self):
        page = self.page()
        row = page.add_old_row("battery")
        self.assertEqual(row.clear_btn.toolTip(), "حذف صنف القديم")

    def test_an_unreadable_old_draft_is_refused_whole_before_any_widget_changes(self):
        page = self.page()
        self.invoice(page)
        payload = self.legacy(page)
        payload["old"]["items"][0]["category"] = "spare"
        too_many = self.legacy(page)
        too_many["old"]["items"] = too_many["old"]["items"] * 3
        for bad in (payload, too_many):
            with self.assertRaises(DraftPayloadError):
                pos_drafts.restore(page, bad)
            self.assertEqual(page.old_rows, [])
            self.assertEqual(len(page._rows), 1)

    def test_the_summary_states_the_value_received_and_what_is_still_due(self):
        page = self.page()
        self.invoice(page)
        page.show()
        self.assertTrue(page.old_row.isHidden() and page.old_due_row.isHidden())
        row = page.request_old_row("tire")
        self.assertTrue(page.old_row.isHidden())                           # an empty row states nothing
        row.unit_value.setText("250")
        self.assertFalse(page.old_row.isHidden())
        self.assertIn("250.00", page.old_value_label.text())
        self.assertIn("2,750.00", page.old_due_label.text())
        row.clear_btn.click()
        self.assertTrue(page.old_row.isHidden() and page.old_due_row.isHidden())

    @staticmethod
    def box(page, widget):
        from PySide6.QtCore import QPoint
        corner = widget.mapTo(page, QPoint(0, 0))
        return corner.x(), corner.y(), corner.x() + widget.width(), corner.y() + widget.height()

    def settle(self):
        for _ in range(4):
            self.app.processEvents()

    def test_the_description_sits_beside_the_kind_in_one_line_at_every_size(self):
        from morv.ui.widgets import dispose
        from tests.test_ui_notice_docking import NoticeDockingTest
        for size in ((1093, 614), (1366, 768), (1920, 1080)):
            with self.subTest(size=size):
                window, page = NoticeDockingTest.open_page(self, "sales", size)
                try:
                    page._add_row(self.ids["tire"], "tire", "إطار")
                    row = page.request_old_row("tire")
                    row.description.setText("إطار قديم 195/65R15")
                    for _ in range(4):
                        self.app.processEvents()

                    kind, text, qty = (self.box(page, w) for w in (row.kind, row.description, row.qty))
                    self.assertTrue(kind[1] <= (text[1] + text[3]) // 2 <= kind[3], (kind, text))      # one line
                    self.assertLessEqual(abs(kind[0] - text[2]), 24, (kind, text))                      # side by side
                    self.assertGreater(text[0], qty[2], (text, qty))        # never in the discount or count columns
                    self.assertGreaterEqual(row.description.width(), 96)
                finally:
                    dispose(window, self.app)

    def test_the_search_action_offers_a_battery_row_by_default(self):
        page = self.page()
        self.add(page, "tire", 1)                                          # even beside a tire line
        page.item_search.extra[2]()
        self.assertEqual(page.old_rows[0].category, "battery")
        self.assertEqual(page.old_rows[0].kind.currentData(), "battery")
