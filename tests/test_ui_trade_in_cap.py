"""The permissions screen edits the old-goods valuation cap through the existing sales.trade_in right."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt

PERM = "sales.trade_in"


@require_qt()
class TradeInCapScreenTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        from morv.ui.settings_page import UsersTab
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        self.con = open_main_db(self.tmp / "u.db")
        self.addCleanup(self.con.close)
        self.app = get_app()
        assert_no_widget_leaks(self)
        self.admin = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
        self.tab = own_widget(self, UsersTab(Session(self.con, self.admin)))
        self.tab.reload(self.cashier.id)

    def cap(self):
        from morv.infra import users
        return users.configured_permission_limit(self.con, self.cashier, PERM)

    def stored(self):
        return self.con.execute("SELECT limit_value FROM user_permissions WHERE user_id=? AND perm=?",
                                (self.cashier.id, PERM)).fetchone()[0]

    def type_cap(self, text):
        self.tab.trade_in_cap.setText(text)
        self.tab.trade_in_cap.editingFinished.emit()

    def test_the_default_is_zero_and_a_manager_shows_no_cap(self):
        self.assertEqual(self.tab.trade_in_cap.text(), "")
        self.assertTrue(self.tab.trade_in_cap.isEnabled())
        self.tab.reload(self.admin.id)
        self.assertEqual(self.tab.trade_in_cap.text(), "غير محدود")
        self.assertFalse(self.tab.trade_in_cap.isEnabled())

    def test_typing_a_cap_saves_it_in_piasters_and_audits_the_change(self):
        from morv.infra import users
        self.type_cap("1,500")
        self.assertEqual(self.cap(), 150000)
        self.assertEqual(users.permission_limit(self.con, self.cashier, PERM), 150000)
        detail = self.con.execute("SELECT detail FROM audit_log WHERE action='user.permission' "
                                  "ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertEqual(detail, f"{PERM}=1 · الحد 0 → 150000")
        self.tab.reload(self.cashier.id)
        self.assertEqual(self.tab.trade_in_cap.text(), "1,500.00")

    def test_toggling_the_right_keeps_a_chosen_cap(self):
        """Switching the right off and on again must not silently reset the cap to zero."""
        self.type_cap("1500")
        self.tab.checks[PERM].setChecked(False)
        self.assertEqual(self.stored(), 150000)             # kept on the row while the right is off
        from morv.infra import users
        self.assertEqual(users.permission_limit(self.con, self.cashier, PERM), 0)   # the effective cap is zero
        self.tab.checks[PERM].setChecked(True)
        self.assertEqual(self.cap(), 150000)
        self.tab.checks["sales.post"].setChecked(False)         # another right never touches the cap
        self.assertEqual(self.cap(), 150000)

    def test_a_disabled_right_shows_its_stored_cap_greyed_and_re_enabling_restores_it(self):
        self.type_cap("1500")
        self.tab.discount_cap.setValue(7)
        self.tab.checks[PERM].setChecked(False)
        self.assertFalse(self.tab.trade_in_cap.isEnabled())
        self.tab.reload(self.cashier.id)                      # reopen the screen with the right off
        self.assertEqual(self.tab.trade_in_cap.text(), "1,500.00")
        self.assertFalse(self.tab.trade_in_cap.isEnabled())
        self.assertFalse(self.tab.checks[PERM].isChecked())
        self.tab.checks[PERM].setChecked(True)
        self.assertTrue(self.tab.trade_in_cap.isEnabled())
        self.assertEqual(self.cap(), 150000)
        details = [r[0] for r in self.con.execute(
            "SELECT detail FROM audit_log WHERE action='user.permission' AND detail LIKE ? ORDER BY id",
            (f"{PERM}=%",))]
        self.assertEqual(details, [f"{PERM}=1 · الحد 0 → 150000", f"{PERM}=0", f"{PERM}=1"])
        self.tab.checks["sales.discount"].setChecked(False)
        self.tab.reload(self.cashier.id)
        self.assertEqual((self.tab.discount_cap.value(), self.tab.discount_cap.isEnabled()), (7, False))

    def test_a_cashier_with_the_right_off_and_a_stored_cap_cannot_value_old_goods(self):
        from morv.core.old_goods import TradeIn
        from morv.core.sales_rules import Payment
        from morv.infra import items, purchasing, sales, users
        from morv.infra.purchasing import PurchaseLine
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        item = items.create(self.con, self.admin, items.Item(
            None, "accessory", "AC-001", "دعاسة أرضية", brand="Generic", price_retail=1000000,
            price_wholesale=900000, price_super=800000)).id
        purchasing.post_invoice(self.con, self.admin, request_key="buy-key-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(item, 5, 600000)])
        self.type_cap("1000")
        self.tab.checks[PERM].setChecked(False)
        self.assertEqual(self.stored(), 100000)
        self.assertEqual(users.permission_limit(self.con, self.cashier, PERM), 0)
        with self.assertRaises(sales.SaleError):
            sales.post_sale(
                self.con, self.cashier, request_key="off-000000001", customer_id=None, sale_date="2026-11-10",
                lines=[sales.SaleLineIn(item, 1, 1000000)], payments=[Payment("cash", 990000, received=990000)],
                trade_ins=[TradeIn("battery", "بطارية وهمية", 1, 10000)])

    def test_toggling_the_discount_right_keeps_the_trade_in_cap_and_the_reverse(self):
        self.tab.discount_cap.setValue(7)
        self.type_cap("200")
        self.tab.checks["sales.discount"].setChecked(False)
        self.tab.checks["sales.discount"].setChecked(True)
        self.assertEqual((self.cap(), self.tab.discount_cap.value()), (20000, 7))

    def test_a_bad_amount_is_refused_with_a_notice_and_nothing_is_saved(self):
        self.type_cap("1500")
        for bad in ("abc", "-5", "1.234"):
            self.type_cap(bad)
            self.assertTrue(self.tab.notice.text(), bad)
            self.assertEqual(self.cap(), 150000, bad)
            self.assertEqual(self.tab.trade_in_cap.text(), "1,500.00", bad)

    def test_clearing_the_field_returns_to_zero_which_means_manager_only(self):
        self.type_cap("1500")
        self.type_cap("")
        self.assertEqual(self.cap() or 0, 0)

    def test_a_user_without_the_right_to_manage_users_cannot_edit(self):
        from morv.ui.session import Session
        from morv.ui.settings_page import UsersTab
        tab = own_widget(self, UsersTab(Session(self.con, self.cashier)))
        tab.reload(self.cashier.id)
        self.assertFalse(tab.trade_in_cap.isEnabled())

    def test_the_engine_still_refuses_a_cashier_above_the_cap_set_from_the_screen(self):
        from morv.core.old_goods import TradeIn
        from morv.core.sales_rules import Payment
        from morv.infra import items, purchasing, sales
        from morv.infra.purchasing import PurchaseLine
        self.con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES ('مورد وهمي','مورد وهمي','01000000001')")
        sup = self.con.execute("SELECT id FROM suppliers").fetchone()[0]
        item = items.create(self.con, self.admin, items.Item(
            None, "accessory", "AC-001", "دعاسة أرضية", brand="Generic", price_retail=1000000,
            price_wholesale=900000, price_super=800000)).id
        purchasing.post_invoice(self.con, self.admin, request_key="buy-key-0001", supplier_id=sup,
                                supplier_invoice_no="S-1", invoice_date="2026-11-01",
                                lines=[PurchaseLine(item, 5, 600000)])
        self.type_cap("1000")

        def sell(key, value):
            return sales.post_sale(
                self.con, self.cashier, request_key=key, customer_id=None, sale_date="2026-11-10",
                lines=[sales.SaleLineIn(item, 1, 1000000)], payments=[Payment("cash", 1000000 - value,
                                                                              received=1000000 - value)],
                trade_ins=[TradeIn("battery", "بطارية وهمية", 1, value)])
        sell("cap-ok-000001", 100000)
        with self.assertRaises(sales.SaleError):
            sell("cap-no-000001", 100001)
