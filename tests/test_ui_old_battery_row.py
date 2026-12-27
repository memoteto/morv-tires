"""POS old-goods rows in the items table: placement, never forced, due amount, the question, rights."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from morv.core.text import ltr
from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class OldBatteryRowTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import items, purchasing, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        self.battery = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('battery','BT-1','بطارية وهمية','بطاريه وهميه',300000,290000,280000) RETURNING id").fetchone()[0]
        self.acc = items.create(self.con, self.admin, items.Item(
            None, "accessory", "AC-001", "دعاسة أرضية", brand="Generic", price_retail=10000,
            price_wholesale=9000, price_super=8000)).id
        self.tire = self.con.execute(
            "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
            "VALUES ('tire','TR-1','إطار وهمي','اطار وهمي',150000,140000,130000) RETURNING id").fetchone()[0]
        purchasing.post_invoice(self.con, self.admin, request_key="buy-key-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[purchasing.PurchaseLine(self.battery, 10, 200000),
                                       purchasing.PurchaseLine(self.acc, 10, 6000),
                                       purchasing.PurchaseLine(self.tire, 10, 100000, "2425")])
        self.refused = []
        patcher = mock.patch("morv.ui.pos_page.refuse", side_effect=lambda parent, text, title: self.refused.append(text))
        patcher.start()
        self.addCleanup(patcher.stop)

    def page(self, session=None, *, battery=True):
        from morv.ui.pos_page import PosPage
        page = own_widget(self, PosPage(session or self.session))
        if battery:
            page._add_row(self.battery, "battery", "بطارية وهمية")
        return page

    def old(self, page, category="battery"):
        """The row of that kind: what the cashier's explicit request (or the question's answer) puts in the table."""
        return next((r for r in page.old_rows if r.category == category), None) or page.request_old_row(category)
    def counts(self):
        return tuple(self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                     for t in ("sales", "sale_trade_ins", "journal_entries"))

    def fill(self, page, value="600", qty=1, description="", category="battery"):
        row = self.old(page, category)
        row.qty.setText(str(qty))
        row.unit_value.setText(value)
        row.description.setText(description)
        return row
    def answer(self, choice):
        return mock.patch("morv.ui.pos_page.ask_forgotten_old_battery", return_value=choice)

    def test_real_question_buttons_return_all_three_choices(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton
        from morv.ui.modal import Modal
        from morv.ui.trade_in_dialog import ForgottenOldBatteryDialog

        for label, expected in (("نعم، تسجيل القديم", "register"),
                                ("لا يوجد قديم", "none"), ("إلغاء", "cancel")):
            with self.subTest(choice=expected):
                dialog = own_widget(self, ForgottenOldBatteryDialog())
                buttons = [b for b in dialog.findChildren(QPushButton) if b.text() == label]
                self.assertEqual(len(buttons), 1)
                QTimer.singleShot(0, buttons[0].click)
                with mock.patch.object(ForgottenOldBatteryDialog, "exec", Modal.exec):
                    dialog.exec()
                self.assertEqual(dialog.choice, expected)

    def test_row_is_a_table_row_right_under_the_battery_line_and_never_forced(self):
        page = self.page()
        container = page._rows_container
        self.assertEqual(page.old_rows, [])                                # a new battery never shows an empty row
        self.assertFalse(hasattr(page, "trade_in"))                        # no dialog and no separate card
        row = page.request_old_row("battery")
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[0]["widget"]) + 1)
        self.assertIs(row.parentWidget(), page._line_table)
        self.assertEqual(row.kind.currentText(), "استلام بطارية قديمة")
        self.assertTrue(row.is_empty())
        self.assertEqual(page._old_row_items(), [])
        page._add_row(self.acc, "accessory", "دعاسة أرضية")                 # a later line stays below the row
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[0]["widget"]) + 1)
        page._add_row(self.battery, "battery", "بطارية وهمية")             # the row follows the last battery
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[2]["widget"]) + 1)
    def test_question_comes_before_any_payment_or_tax_check_so_a_refusal_there_cannot_hide_it(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        page.split_btn.setChecked(True)                      # a split with no second method is refused by the payment check
        with self.answer("cancel") as asked:
            page.post()
        asked.assert_called_once()
        self.assertIsNone(page.posted)

    def test_row_follows_the_last_line_of_its_kind_and_stays_when_that_line_goes(self):
        page = self.page(battery=False)
        container = page._rows_container
        page._add_row(self.acc, "accessory", "دعاسة أرضية")
        row = page.request_old_row("battery")                              # no battery line yet: at the end of the table
        self.assertEqual(page.old_rows, [row])
        self.assertGreater(container.indexOf(row), container.indexOf(page._rows[0]["widget"]))
        page._add_row(self.battery, "battery", "بطارية وهمية", index=0)       # a battery inserted above the accessory
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[0]["widget"]) + 1)
        page._add_row(self.battery, "battery", "بطارية وهمية")
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[2]["widget"]) + 1)
        page._drop_row(page._rows[2])                                        # the later battery goes; the first remains
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[0]["widget"]) + 1)
        page._drop_row(page._rows[0])                                        # a received row is not tied to a sold line
        self.assertEqual(page.old_rows, [row])
        self.assertFalse(row.isHidden())
    def test_cashier_without_the_valuation_right_is_asked_but_never_gains_it_through_the_answer(self):
        from morv.ui.session import Session
        page = self.page(Session(self.con, self.cashier))
        page._rows[0]["price_edit"].setText("3000.00")
        page.pay1_received.setText("3000.00")
        before = self.counts()
        with self.answer("register") as asked:
            page.post()
        asked.assert_called_once()
        self.assertIsNone(page.posted)
        self.assertEqual(self.counts(), before)
        self.assertIn("تقييم القديم للمدير فقط", page.notice.text())
        self.assertEqual(page.old_rows, [])                                # no row to value in
        with self.answer("cancel"):
            page.post()
        self.assertIsNone(page.posted)
        with self.answer("none"):
            page.post()
        self.assertIsNotNone(page.posted, self.refused)
        self.assertEqual(self.counts()[1], 0)
    def test_no_row_can_be_added_by_a_user_who_may_not_value_old_goods(self):
        from morv.ui.session import Session
        page = self.page(Session(self.con, self.cashier))
        self.assertIsNone(page.add_old_row("battery"))
        self.assertIsNone(page.request_old_row())
        self.assertEqual(page.old_rows, [])
        self.assertIsNone(page.item_search.extra)
    def test_row_value_is_a_means_of_payment_not_an_item_or_discount(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        row = self.fill(page, "600", description="")
        self.assertEqual(page.total_minor(), 300000)
        self.assertEqual(page._line_discount_minor(), 0)
        self.assertEqual(row.total_label.text(), ltr("600.00"))
        self.assertEqual(page._old_value(), 60000)
        self.assertEqual((page.counters.items.text(), page.counters.pieces.text()),
                         (f"{ltr('1')} صنف", f"{ltr('1')} قطعة"))
        self.assertEqual(page._cash_due(), 240000)
    def test_count_is_independent_of_batteries_sold_and_counted_once(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        self.fill(page, "150", qty=3)
        self.assertEqual([(i.category, i.qty, i.value) for i in page._old_row_items()], [("battery", 3, 45000)])
        page.pay1_received.setText("3000.00")
        page.post()
        self.assertIsNotNone(page.posted, self.refused)
        self.assertEqual(self.con.execute("SELECT category, qty, value, description FROM sale_trade_ins").fetchall(),
                         [("battery", 3, 45000, "بطارية قديمة")])
        self.assertEqual(self.con.execute("SELECT total FROM sales").fetchone()[0], 300000)
        stock = self.con.execute("SELECT coalesce(sum(debit-credit),0) FROM journal_lines WHERE account_code='1420'"
                                 ).fetchone()[0]
        self.assertEqual(stock, 45000)
        self.assertEqual(page.old_rows, [])                                # a posted invoice leaves no received row

    def test_empty_row_posts_with_no_old_goods_or_stock_movement_after_the_no_old_answer(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        page.pay1_received.setText("3000.00")
        with self.answer("none") as asked:
            page.post()
        asked.assert_called_once()
        self.assertIsNotNone(page.posted, self.refused)
        self.assertEqual(self.counts()[1], 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_lines WHERE account_code='1420'"
                                          ).fetchone()[0], 0)

    def test_question_register_answer_stops_the_post_and_returns_to_the_row(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        before = self.counts()
        with self.answer("register"):
            page.post()
        self.assertIsNone(page.posted)
        self.assertEqual(self.counts(), before)
        self.assertEqual(len(page._rows), 1)
        self.assertEqual(len(page.old_rows), 1)                            # the answer lands in the table, not a dialog
        self.assertEqual(page.old_rows[0].category, "battery")
        with self.answer("register"):                                      # asked again: the waiting row is reused
            page.post()
        self.assertEqual(len(page.old_rows), 1)
    def test_question_cancel_answer_posts_nothing_and_keeps_the_draft(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        before = self.counts()
        with self.answer("cancel"):
            page.post()
        self.assertIsNone(page.posted)
        self.assertEqual(self.counts(), before)
        self.assertEqual(len(page._rows), 1)
        self.assertEqual(page._rows[0]["price_edit"].text(), "3000.00")

    def test_question_is_not_asked_when_old_battery_is_recorded_or_no_battery_is_sold(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        self.fill(page, "600")
        page.pay1_received.setText("2400.00")
        with self.answer("cancel") as asked:
            page.post()
        asked.assert_not_called()
        self.assertIsNotNone(page.posted, self.refused)
        other = self.page(battery=False)
        other._add_row(self.acc, "accessory", "دعاسة أرضية")
        other._rows[0]["price_edit"].setText("100.00")
        other.pay1_received.setText("100.00")
        with self.answer("cancel") as asked:
            other.post()
        asked.assert_not_called()
        self.assertIsNotNone(other.posted, self.refused)

    def test_question_is_not_asked_again_for_a_battery_received_through_a_row(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        row = page.request_old_row("battery")
        row.description.setText("قديمة من الصف")
        row.unit_value.setText("500")
        page.pay1_received.setText("2500.00")
        with self.answer("cancel") as asked:
            page.post()
        asked.assert_not_called()
        self.assertEqual(self.con.execute("SELECT count(*), sum(value) FROM sale_trade_ins").fetchone(), (1, 50000))
    def test_half_filled_row_is_refused_before_anything_is_written(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        self.old(page).description.setText("بطارية 65")
        before = self.counts()
        with self.answer("none") as asked:
            page.post()
        asked.assert_not_called()
        self.assertIsNone(page.posted)
        self.assertEqual(self.counts(), before)
        self.assertIn("قيمة القطعة", page.notice.text())

    def test_cashier_cannot_value_old_goods_above_the_cap(self):
        from morv.infra import old_goods, users
        from morv.ui.session import Session
        users.set_permission(self.con, self.admin, self.cashier.id, old_goods.PERMISSION, True, 50000)
        page = self.page(Session(self.con, self.cashier))
        self.assertEqual(page.old_rows, [])
        page._rows[0]["price_edit"].setText("3000.00")
        self.fill(page, "600")
        page.pay1_received.setText("2400.00")
        before = self.counts()
        page.post()
        self.assertIsNone(page.posted)
        self.assertEqual(self.counts(), before)
        self.assertTrue(any("حدك المسموح" in text for text in self.refused), self.refused)
        self.fill(page, "500")
        page.pay1_received.setText("2500.00")
        page.post()
        self.assertIsNotNone(page.posted, self.refused)
    def test_a_grant_after_the_screen_opened_applies_on_reopen_and_before_posting(self):
        from morv.infra import old_goods, users
        from morv.ui.session import Session
        page = self.page(Session(self.con, self.cashier))
        self.assertIsNone(page.add_old_row("battery"))
        self.assertIsNone(page.item_search.extra)
        users.set_permission(self.con, self.admin, self.cashier.id, old_goods.PERMISSION, True, 50000)
        page.refresh()                                                     # what re-opening the sale screen calls
        self.assertEqual(page.old_rows, [])                                # granted, yet a row exists only when asked for
        self.assertIsNotNone(page.item_search.extra)
        users.set_permission(self.con, self.admin, self.cashier.id, old_goods.PERMISSION, False, 0)
        page.refresh()
        self.assertIsNone(page.add_old_row("battery"))
        users.set_permission(self.con, self.admin, self.cashier.id, old_goods.PERMISSION, True, 50000)
        page._rows[0]["price_edit"].setText("3000.00")
        with self.answer("register") as asked:                             # no refresh: the post itself re-reads the right
            page.post()
        asked.assert_called_once()
        self.assertEqual(len(page.old_rows), 1)
        self.assertNotIn("للمدير فقط", page.notice.text())
    def test_a_revoke_after_the_screen_opened_refuses_the_post_and_keeps_the_draft(self):
        from morv.infra import old_goods, users
        from morv.ui.session import Session
        users.set_permission(self.con, self.admin, self.cashier.id, old_goods.PERMISSION, True, 50000)
        page = self.page(Session(self.con, self.cashier))
        page._rows[0]["price_edit"].setText("3000.00")
        row = self.fill(page, "400", description="بطارية 65")
        spare = page.add_old_row("tire")                                   # an empty row has nothing to keep
        page.pay1_received.setText("2600.00")
        users.set_permission(self.con, self.admin, self.cashier.id, old_goods.PERMISSION, False, 0)
        before = self.counts()
        page.post()
        self.assertIsNone(page.posted)
        self.assertEqual(self.counts(), before)
        self.assertTrue(any("صلاحية" in text for text in self.refused), self.refused)
        self.assertEqual(len(page._rows), 1)
        self.assertEqual(page.old_rows, [row])                             # the filled row stays to clear or re-submit
        self.assertNotIn(spare, page.old_rows)                             # the empty one went with the right
        self.assertEqual(row.unit_value.text(), "400")
        self.assertEqual(row.description.text(), "بطارية 65")
        self.assertFalse(row.isHidden())
        self.assertTrue(page.has_draft())
        users.set_permission(self.con, self.admin, self.cashier.id, old_goods.PERMISSION, True, 50000)
        page.post()
        self.assertIsNotNone(page.posted, self.refused)
    def test_old_entry_action_adds_a_row_of_any_kind_whatever_is_on_the_invoice(self):
        page = self.page()                                                 # a battery only: a tire can still be received
        self.assertEqual(page.item_search.extra[0], "قديم")
        page.item_search.extra[2]()
        row = page.old_rows[0]
        self.assertIs(row.parentWidget(), page._line_table)
        row.kind.setCurrentIndex(row.kind.findData("tire"))
        self.assertEqual(row.category, "tire")
        page.item_search.extra[2]()                                        # an empty row waiting is reused, never stacked
        self.assertEqual(page.old_rows, [row])
        row.unit_value.setText("100")
        page.item_search.extra[2]()
        self.assertEqual(len(page.old_rows), 2)
    def line_up(self, page, *widgets):
        """True when every widget's vertical centre lies within the first one's span (one visual line)."""
        from PySide6.QtCore import QPoint
        def span(w):
            top = w.mapTo(page, QPoint(0, 0)).y()
            return top, top + w.height()
        first = span(widgets[0])
        return all(first[0] <= (span(w)[0] + span(w)[1]) // 2 <= first[1] for w in widgets[1:])

    def test_old_goods_row_keeps_title_description_count_and_value_on_one_line_when_narrow(self):
        for width in (1040, 900):
            with self.subTest(width=width):
                page = self.page()
                page.resize(width, 760)
                page.show()
                row = page.request_old_row("battery")
                row.description.setText("بطارية قديمة 65 أمبير")
                self.app.processEvents()
                self.assertTrue(row.isVisible(), (row.isHidden(), page.isVisible()))
                self.assertTrue(row.description.isVisible(), (row.description.parentWidget(), row.description.isHidden()))
                self.assertTrue(self.line_up(page, row.qty, row.kind, row.description, row.unit_value, row.total_label))

    def test_old_tire_row_sits_under_the_last_tire_line_and_is_the_same_component(self):
        from morv.ui.trade_in_dialog import OldGoodsRow
        page = self.page(battery=False)
        container = page._rows_container
        page._add_row(self.tire, "tire", "إطار وهمي")
        page._add_row(self.acc, "accessory", "دعاسة أرضية")
        self.assertEqual(page.old_rows, [])
        row = page.request_old_row("tire")
        self.assertIsInstance(row, OldGoodsRow)
        self.assertEqual(row.kind.currentText(), "استلام إطار قديم")
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[0]["widget"]) + 1)
        battery = page.request_old_row("battery")                         # one component for both kinds, side by side
        self.assertIs(type(battery), type(row))
        page._add_row(self.battery, "battery", "بطارية وهمية")
        self.assertEqual(container.indexOf(battery), container.indexOf(page._rows[2]["widget"]) + 1)
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[0]["widget"]) + 1)
    def test_old_tire_is_a_payment_posted_as_a_tire_line_and_empty_means_no_stock_movement(self):
        page = self.page(battery=False)
        page._add_row(self.tire, "tire", "إطار وهمي")
        page._rows[0]["price_edit"].setText("1500.00")
        page.pay1_received.setText("1500.00")
        before = self.counts()
        with self.answer("cancel") as asked:                  # a tire never raises the forgotten-battery question
            page.post()
        asked.assert_not_called()
        self.assertIsNotNone(page.posted, self.refused)
        self.assertEqual(self.counts()[1], before[1])
        self.assertEqual(self.con.execute("SELECT count(*) FROM journal_lines WHERE account_code='1420'"
                                          ).fetchone()[0], 0)
        page._add_row(self.tire, "tire", "إطار وهمي")
        page._rows[0]["price_edit"].setText("1500.00")
        tire = self.fill(page, "100", qty=2, category="tire")
        self.assertEqual(tire.total_label.text(), ltr("200.00"))
        self.assertEqual(page._old_value(), 20000)
        self.assertEqual(page._line_discount_minor(), 0)
        self.assertEqual(page.total_minor(), 150000)
        page.pay1_received.setText("1300.00")
        page.post()
        self.assertIsNotNone(page.posted, self.refused)
        self.assertEqual(self.con.execute("SELECT category, qty, value, description FROM sale_trade_ins").fetchall(),
                         [("tire", 2, 20000, "إطار قديم")])
        self.assertEqual(self.con.execute("SELECT coalesce(sum(debit-credit),0) FROM journal_lines "
                                          "WHERE account_code='1420'").fetchone()[0], 20000)
        self.assertEqual(page.old_rows, [])

    def test_old_tire_and_old_battery_rows_post_together_with_a_half_filled_tire_refused(self):
        page = self.page()
        page._add_row(self.tire, "tire", "إطار وهمي")
        page._rows[0]["price_edit"].setText("3000.00")
        page._rows[1]["price_edit"].setText("1500.00")
        self.fill(page, "500")
        self.old(page, "tire").description.setText("إطار 205")
        before = self.counts()
        page.post()
        self.assertIsNone(page.posted)
        self.assertEqual(self.counts(), before)
        self.assertIn("قيمة القطعة", page.notice.text())
        self.old(page, "tire").unit_value.setText("300")
        page.pay1_received.setText("3700.00")
        page.post()
        self.assertIsNotNone(page.posted, self.refused)
        self.assertEqual(self.con.execute("SELECT category, value FROM sale_trade_ins ORDER BY line_no").fetchall(),
                         [("battery", 50000), ("tire", 30000)])

    def test_old_tire_row_follows_the_valuation_right_and_a_cashier_never_gets_one(self):
        from morv.ui.session import Session
        page = self.page(Session(self.con, self.cashier), battery=False)
        page._add_row(self.tire, "tire", "إطار وهمي")
        self.assertIsNone(page.add_old_row("tire"))
        self.assertEqual(page.old_rows, [])
        self.assertTrue(page.has_draft())
    def type_text(self, edit, text):
        edit.clear()
        edit.setFocus()
        for char in text:                                   # one insert per character, as typing or pasting does
            edit.insert(char)

    def test_a_typed_count_is_never_reshaped_and_an_invalid_one_refuses_the_post_keeping_the_draft(self):
        for typed in ("1.5", "-2", "+2", "2,5", "1_0", "٢٫٥", "abc", "0", "1001", ""):
            for kind in ("battery", "tire"):
                with self.subTest(typed=typed, kind=kind):
                    page = self.page(battery=False)
                    page._add_row(self.tire, "tire", "إطار وهمي")
                    page._add_row(self.battery, "battery", "بطارية وهمية")
                    page._rows[0]["price_edit"].setText("1500.00")
                    page._rows[1]["price_edit"].setText("3000.00")
                    row = self.old(page, kind)
                    row.unit_value.setText("100")
                    self.type_text(row.qty, typed)
                    self.assertEqual(row.qty.text(), typed)                       # what was typed is what is there
                    self.assertEqual(row.qty.property("invalid"), bool(typed) and typed not in ("0", "1001"))
                    before = self.counts()
                    with self.answer("none"):
                        page.post()
                    self.assertIsNone(page.posted)
                    self.assertEqual(self.counts(), before)
                    self.assertTrue(any(word in page.notice.text() for word in ("الكمية", "العدد")), page.notice.text())
                    self.assertEqual(row.unit_value.text(), "100")                # the draft is kept
                    self.assertEqual(len(page._rows), 2)

    def test_an_arabic_indic_count_is_read_through_the_central_parser(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        row = self.old(page)
        row.unit_value.setText("100")
        self.type_text(row.qty, "٣")
        self.assertEqual([(i.qty, i.value) for i in page._old_row_items()], [(3, 30000)])

    def test_the_old_goods_row_and_sell_dialog_refuse_a_decimal_count_too(self):
        from morv.core.old_goods import OldGoodsError
        from morv.infra import old_goods
        from morv.ui.trade_in_dialog import OldGoodsSellDialog
        page = self.page()
        row = page.request_old_row("battery")
        row.unit_value.setText("100")
        self.type_text(row.qty, "1.5")
        self.assertEqual(row.qty.text(), "1.5")
        with self.assertRaises(OldGoodsError):
            row.read()
        self.type_text(row.qty, "2")
        self.assertEqual(row.read().qty, 2)
        from morv.core.sales_rules import Payment
        from morv.infra import sales
        from morv.infra.sales import SaleLineIn
        from morv.core.old_goods import TradeIn
        sales.post_sale(self.con, self.admin, request_key="sale-key-og01", customer_id=None, sale_date="2026-11-10",
                        lines=[SaleLineIn(self.acc, 1, 10000)], payments=[Payment("cash", 6000, received=6000)],
                        trade_ins=[TradeIn("tire", "إطار قديم", 4, 4000)])
        sell = own_widget(self, OldGoodsSellDialog(self.session, old_goods.stock(self.con)[0]))
        sell.price.setText("15")
        self.type_text(sell.qty, "1.5")
        sell.save()
        self.assertIsNone(sell.posted)
        self.assertEqual(sell.qty.text(), "1.5")
        self.assertEqual(self.con.execute("SELECT count(*) FROM old_goods_sales").fetchone()[0], 0)

    def test_deleting_the_row_removes_the_old_goods_and_a_draft_with_old_goods_is_dirty(self):
        page = self.page()
        self.assertTrue(page.has_draft())
        page._drop_row(page._rows[0])
        self.assertFalse(page.has_draft())
        row = page.request_old_row("battery")
        self.assertFalse(page.has_draft())                                 # an empty row is not a draft
        row.unit_value.setText("10")
        self.assertTrue(page.has_draft())
        row.clear_btn.click()
        self.assertFalse(page.has_draft())
        self.assertEqual((page.old_rows, page._old_row_items()), ([], []))

    def test_credit_sale_does_not_ask_and_does_not_combine_with_old_goods(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        self.fill(page, "600")
        credit = page.pay1_method.findData("credit")
        with mock.patch("morv.ui.pos_page.ask", return_value=True):
            page.pay1_method.setCurrentIndex(credit)
        self.assertEqual(page.old_rows, [])                                # accepting the switch drops the old rows


if __name__ == "__main__":
    unittest.main()
