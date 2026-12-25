"""POS old-battery receipt row: placement, empty default, due amount, the forgotten-battery question, rights."""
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
        purchasing.post_invoice(self.con, self.admin, request_key="buy-key-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[purchasing.PurchaseLine(self.battery, 10, 200000),
                                       purchasing.PurchaseLine(self.acc, 10, 6000)])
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

    def counts(self):
        return tuple(self.con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                     for t in ("sales", "sale_trade_ins", "journal_entries"))

    def fill(self, page, value="600", qty=1, description=""):
        page.old_battery.qty.setValue(qty)
        page.old_battery.unit_value.setText(value)
        page.old_battery.description.setText(description)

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

    def test_row_is_a_table_row_right_under_the_battery_line_and_empty_by_default(self):
        page = self.page()
        container = page._rows_container
        row = page.old_battery
        self.assertFalse(row.isHidden())
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[0]["widget"]) + 1)
        self.assertIs(row.parentWidget(), page._line_table)
        self.assertEqual(row.title.text(), "استلام بطارية قديمة")
        self.assertTrue(row.is_empty())
        self.assertEqual(page.trade_in.all_items(), [])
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

    def test_row_is_offered_for_any_battery_line_in_any_order_and_follows_the_last_one(self):
        page = self.page(battery=False)
        container, row = page._rows_container, page.old_battery
        page._add_row(self.acc, "accessory", "دعاسة أرضية")
        self.assertTrue(row.isHidden())
        page._add_row(self.battery, "battery", "بطارية وهمية", index=0)       # a battery inserted above the accessory
        self.assertFalse(row.isHidden())
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[0]["widget"]) + 1)
        page._add_row(self.battery, "battery", "بطارية وهمية")
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[2]["widget"]) + 1)
        page._drop_row(page._rows[2])                                        # the later battery goes; the first remains
        self.assertFalse(row.isHidden())
        self.assertEqual(container.indexOf(row), container.indexOf(page._rows[0]["widget"]) + 1)
        page._drop_row(page._rows[0])
        self.assertTrue(row.isHidden())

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
        self.assertTrue(page.old_battery.isHidden())                       # no row to value in
        with self.answer("cancel"):
            page.post()
        self.assertIsNone(page.posted)
        with self.answer("none"):
            page.post()
        self.assertIsNotNone(page.posted, self.refused)
        self.assertEqual(self.counts()[1], 0)

    def test_row_is_absent_without_a_battery_and_for_a_user_who_may_not_value_old_goods(self):
        self.assertTrue(self.page(battery=False).old_battery.isHidden())
        from morv.ui.session import Session
        self.assertTrue(self.page(Session(self.con, self.cashier)).old_battery.isHidden())

    def test_row_value_is_a_means_of_payment_not_an_item_or_discount(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        self.fill(page, "600", description="")
        self.assertEqual(page.total_minor(), 300000)
        self.assertEqual(page._line_discount_minor(), 0)
        self.assertEqual(page.old_battery.total_label.text(), ltr("600.00"))
        self.assertEqual(page.trade_in.value(), 60000)
        self.assertEqual(page.count_chip.text(), f"{ltr('1')} سطر · {ltr('1')} قطعة")
        self.assertEqual(page._cash_due(), 240000)

    def test_count_is_independent_of_batteries_sold_and_counted_once(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        self.fill(page, "150", qty=3)
        self.assertEqual([(i.category, i.qty, i.value) for i in page.trade_in.all_items()], [("battery", 3, 45000)])
        page.pay1_received.setText("3000.00")
        page.post()
        self.assertIsNotNone(page.posted, self.refused)
        self.assertEqual(self.con.execute("SELECT category, qty, value, description FROM sale_trade_ins").fetchall(),
                         [("battery", 3, 45000, "بطارية قديمة")])
        self.assertEqual(self.con.execute("SELECT total FROM sales").fetchone()[0], 300000)
        stock = self.con.execute("SELECT coalesce(sum(debit-credit),0) FROM journal_lines WHERE account_code='1420'"
                                 ).fetchone()[0]
        self.assertEqual(stock, 45000)
        self.assertTrue(page.old_battery.is_empty())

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
        self.assertFalse(page.old_battery.isHidden())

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

    def test_question_is_not_asked_again_for_a_battery_received_through_the_dialog(self):
        from morv.core.old_goods import TradeIn
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        page.trade_in.items = [TradeIn("battery", "قديمة من النافذة", 1, 50000)]
        page.pay1_received.setText("2500.00")
        with self.answer("cancel") as asked:
            page.post()
        asked.assert_not_called()
        self.assertEqual(self.con.execute("SELECT count(*), sum(value) FROM sale_trade_ins").fetchone(), (1, 50000))

    def test_half_filled_row_is_refused_before_anything_is_written(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        page.old_battery.description.setText("بطارية 65")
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
        self.assertFalse(page.old_battery.isHidden())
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

    def test_clearing_the_row_removes_the_old_goods_and_a_draft_with_old_goods_is_dirty(self):
        page = self.page()
        self.assertTrue(page.has_draft())
        page._drop_row(page._rows[0])
        self.assertFalse(page.has_draft())
        page.old_battery.unit_value.setText("10")
        self.assertTrue(page.has_draft())
        page.old_battery.clear_btn.click()
        self.assertFalse(page.has_draft())
        self.assertEqual(page.trade_in.all_items(), [])

    def test_credit_sale_does_not_ask_and_does_not_combine_with_old_goods(self):
        page = self.page()
        page._rows[0]["price_edit"].setText("3000.00")
        self.fill(page, "600")
        credit = page.pay1_method.findData("credit")
        with mock.patch("morv.ui.pos_page.ask", return_value=True):
            page.pay1_method.setCurrentIndex(credit)
        self.assertTrue(page.old_battery.is_empty())


if __name__ == "__main__":
    unittest.main()
