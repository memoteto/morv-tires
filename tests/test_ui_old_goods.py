"""Old goods UI: valuation dialog, invoice control, stock tab with partial sale, and the return choice."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class OldGoodsUiTest(unittest.TestCase):
    def setUp(self):
        from morv.core.sales_rules import Payment
        from morv.infra import items, old_goods, purchasing, sales, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.sales import SaleLineIn
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        acc = items.create(self.con, self.admin, items.Item(
            None, "accessory", "AC-001", "دعاسة أرضية", brand="Generic", price_retail=10000,
            price_wholesale=9000, price_super=8000)).id
        purchasing.post_invoice(self.con, self.admin, request_key="buy-key-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[purchasing.PurchaseLine(acc, 20, 6000)])
        from morv.core.old_goods import TradeIn
        self.sale = sales.post_sale(
            self.con, self.admin, request_key="sale-key-0001", customer_id=None, sale_date="2026-11-10",
            lines=[SaleLineIn(acc, 1, 10000)], payments=[Payment("cash", 6000, received=6000)],
            trade_ins=[TradeIn("tire", "إطار قديم", 4, 4000)])
        self.old_goods = old_goods

    def test_valuation_dialog_returns_items_and_refuses_a_value_that_leaves_nothing_due(self):
        from morv.ui.trade_in_dialog import TradeInDialog
        dlg = TradeInDialog(10000, [])
        own_widget(self, dlg)
        row = dlg._rows[0]
        row["description"].setText("بطارية 65")
        row["value"].setText("20")
        dlg.save()
        self.assertEqual([(i.category, i.qty, i.value) for i in dlg.items], [("battery", 1, 2000)])
        bad = TradeInDialog(10000, [])
        own_widget(self, bad)
        bad._rows[0]["description"].setText("قديم")
        bad._rows[0]["value"].setText("100")
        bad.save()
        self.assertEqual(bad.items, [])

    def test_a_recorded_valuation_can_be_cancelled_without_touching_the_invoice(self):
        from morv.core.old_goods import TradeIn
        from morv.ui.trade_in_dialog import TradeInDialog
        dlg = TradeInDialog(10000, [TradeIn("battery", "قديمة", 1, 2000)])
        own_widget(self, dlg)
        dlg.drop_all()
        self.assertEqual(dlg.items, [])
        self.assertEqual(dlg.result(), dlg.DialogCode.Accepted)

    def test_invoice_control_states_value_and_amount_due_without_touching_the_total(self):
        from morv.core.old_goods import TradeIn
        from morv.ui.trade_in_dialog import TradeInControl
        control = TradeInControl(lambda: 10000)
        own_widget(self, control)
        control.items = [TradeIn("battery", "قديمة", 1, 2000)]
        control.refresh()
        self.assertFalse(control.isHidden())
        self.assertIn("80", control.value_label.text())
        control.clear()
        self.assertTrue(control.isHidden())

    def test_stock_tab_lists_the_line_and_sells_part_of_the_quantity(self):
        from morv.ui.old_goods_page import OldGoodsPage
        from morv.ui.trade_in_dialog import OldGoodsSellDialog
        page = OldGoodsPage(self.session)
        own_widget(self, page)
        rows = self.old_goods.rows(self.con)
        self.assertEqual([(r[1], r[3], r[4]) for r in rows], [("إطار قديم", 4, 4000)])
        dlg = OldGoodsSellDialog(self.session, self.old_goods.stock(self.con)[0])
        own_widget(self, dlg)
        dlg.qty.setText("1")
        dlg.price.setText("15")
        dlg.save()
        self.assertEqual(dlg.posted.cost_total, 1000)
        left = self.old_goods.stock(self.con)[0]
        self.assertEqual((left.qty, left.value), (3, 3000))

    def test_old_goods_row_search_entry_counts_and_automatic_cash_amount(self):
        from unittest import mock
        from morv.core.old_goods import TradeIn
        from morv.ui.pos_page import PosPage
        page = PosPage(self.session)
        own_widget(self, page)
        item_id = self.con.execute("SELECT id FROM items").fetchone()[0]
        page._add_row(item_id, "accessory", "دعاسة أرضية")
        self.assertTrue(page.trade_in.isHidden())
        page.item_search.setText("قديم")
        page.item_search.search()
        self.assertGreaterEqual(page.item_search.popup._result_count, 1)
        with mock.patch.object(page.trade_in, "open_dialog") as opened:
            page.item_search.popup._layout.itemAt(0).widget().click()
        opened.assert_called_once()
        self.assertEqual(page.item_search.text(), "")
        page.pay1_received.setText("100.00")
        page._refresh_change()
        page.trade_in.items = [TradeIn("tire", "إطار قديم", 3, 2000)]
        page.trade_in.refresh()
        page._on_trade_in_changed()
        self.assertFalse(page.trade_in.isHidden())
        self.assertEqual(page.pay1_received.text(), "80.00")
        self.assertIn("1", page.counters.pieces.text())
        self.assertNotIn("3 قطعة", page.counters.pieces.text())
        self.assertEqual(len(page._rows), 1)
        with mock.patch("morv.ui.trade_in_dialog.ask", return_value=True):
            page.trade_in.remove()
        self.assertTrue(page.trade_in.isHidden())

    def test_pos_offers_the_old_goods_entry_only_to_a_user_who_may_value_them(self):
        from morv.infra import users
        from morv.ui.pos_page import PosPage
        from morv.ui.session import Session
        cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")

        def offered(session):
            page = PosPage(session)
            own_widget(self, page)
            page.item_search.setText("قديم")
            page.item_search.search()
            return page.item_search.popup._result_count
        self.assertTrue(users.has_permission(self.con, cashier, self.old_goods.PERMISSION))
        self.assertEqual(offered(Session(self.con, cashier)), 0)
        self.assertGreaterEqual(offered(self.session), 1)
        users.set_permission(self.con, self.admin, cashier.id, self.old_goods.PERMISSION, True, 150000)
        self.assertGreaterEqual(offered(Session(self.con, cashier)), 1)

    def test_declining_credit_keeps_split_amounts_and_old_goods_and_accepting_clears_them(self):
        from unittest import mock
        from morv.core.old_goods import TradeIn
        from morv.ui.pos_page import PosPage
        page = PosPage(self.session)
        own_widget(self, page)
        page.trade_in.items = [TradeIn("tire", "إطار قديم", 1, 1000)]
        page.split_btn.setChecked(True)
        page.pay1_amount.setText("20.00")
        page.pay2_amount.setText("30.00")
        page.pay2_ref.setText("REF-1")
        credit = page.pay2_method.findData("credit")
        before = page.pay2_method.currentIndex()
        with mock.patch("morv.ui.pos_page.ask", return_value=False):
            page.pay2_method.setCurrentIndex(credit)
        self.assertEqual((page.pay1_amount.text(), page.pay2_amount.text(), page.pay2_ref.text()),
                         ("20.00", "30.00", "REF-1"))
        self.assertEqual((len(page.trade_in.items), page.pay2_method.currentIndex()), (1, before))
        with mock.patch("morv.ui.pos_page.ask", return_value=True):
            page.pay2_method.setCurrentIndex(credit)
        self.assertEqual(page.trade_in.items, [])

    def test_return_dialog_offers_the_choice_only_for_an_invoice_with_old_goods(self):
        from morv.infra import sale_view
        from morv.ui.sale_return_dialog import SaleReturnDialog
        sale = sale_view.get_sale(self.con, self.sale.id)
        dlg = SaleReturnDialog(self.session, sale, sale_view.returnable_lines(self.con, self.sale.id), ["cash"])
        own_widget(self, dlg)
        self.assertIsNotNone(dlg.old_goods)
        self.assertEqual(dlg.old_goods.count(), 2)
