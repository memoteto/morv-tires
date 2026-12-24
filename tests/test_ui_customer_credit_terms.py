"""Customer card credit terms are locked for a cashier and quick add keeps the defaults."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.core import security
from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt
from tests.test_ui_pos_customer_lookup import PosFixture
from tests.test_ui_sales import _Fixture

DEFAULTS = (0, 0, "retail")


def terms(customer) -> tuple:
    return customer.credit_limit, customer.credit_days, customer.price_level


@require_qt()
class CustomerTermsDialogTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui import theme

        self.app = get_app()
        assert_no_widget_leaks(self)
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "terms-test.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "مدير تجريبي", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cash1", "كاشير", "Cash12345", "cashier")
        self.trusted = users.create_user(self.con, self.admin, "trusted", "موثوق", "Trusted12345", "cashier")
        for perm in security.PERMISSIONS:
            users.set_permission(self.con, self.admin, self.trusted.id, perm, True)

    def dialog(self, user, customer=None):
        from morv.ui.customers_page import CustomerDialog
        from morv.ui.session import Session

        return own_widget(self, CustomerDialog(Session(self.con, user), customer))

    def stored(self, **terms):
        from morv.infra import customers
        from morv.infra.customers import Customer

        days = terms.pop("credit_days", 0)
        made = customers.create(self.con, self.admin, Customer(None, "عميل وهمي", "01000000031", **terms))
        # Older data may exceed the engine ceiling, so the value is written directly
        self.con.execute("UPDATE customers SET credit_days=? WHERE id=?", (days, made.id))
        return customers.get(self.con, made.id)

    def test_the_three_fields_follow_the_manager_gate(self):
        for user, enabled in ((self.admin, True), (self.cashier, False), (self.trusted, False)):
            with self.subTest(user=user.username):
                dlg = self.dialog(user)
                self.assertEqual((dlg.limit.isEnabled(), dlg.days.isEnabled(), dlg.level.isEnabled()),
                                 (enabled,) * 3)
                dlg.close()

    def test_a_demoted_manager_with_a_stale_session_copy_gets_locked_fields(self):
        from morv.infra import users

        second = users.create_user(self.con, self.admin, "boss2", "مدير ثانٍ", "Boss123456", "manager")
        users.set_role(self.con, self.admin, second.id, "cashier")
        self.assertTrue(second.is_manager)
        dlg = self.dialog(second)
        self.assertEqual((dlg.limit.isEnabled(), dlg.days.isEnabled(), dlg.level.isEnabled()), (False,) * 3)
        dlg.close()

    def test_the_fields_stay_locked_when_editing_an_existing_customer(self):
        stored = self.stored(credit_limit=12550, credit_days=15, price_level="wholesale")
        for user, enabled in ((self.admin, True), (self.cashier, False)):
            with self.subTest(user=user.username):
                dlg = self.dialog(user, stored)
                self.assertEqual((dlg.limit.isEnabled(), dlg.days.isEnabled(), dlg.level.isEnabled()),
                                 (enabled,) * 3)
                self.assertEqual((dlg.limit.text(), dlg.days.value(), dlg.level.currentData()),
                                 ("125.50", 15, "wholesale"))
                dlg.close()

    def test_manager_sets_and_lowers_the_terms_through_the_dialog(self):
        from PySide6.QtWidgets import QDialog

        from morv.infra import customers

        dlg = self.dialog(self.admin)
        dlg.name.setText("عميل المدير")
        dlg.mobile.setText("01000000032")
        dlg.limit.setText("125.50")
        dlg.days.setValue(15)
        dlg.level.setCurrentIndex(dlg.level.findData("wholesale"))
        dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        saved = customers.get(self.con, dlg.saved.id)
        self.assertEqual(terms(saved), (12550, 15, "wholesale"))
        lower = self.dialog(self.admin, saved)
        lower.limit.setText("")
        lower.days.setValue(0)
        lower.level.setCurrentIndex(lower.level.findData("retail"))
        lower.save()
        self.assertEqual(lower.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(terms(customers.get(self.con, saved.id)), DEFAULTS)

    def test_cashier_save_keeps_the_stored_terms(self):
        from PySide6.QtWidgets import QDialog

        from morv.infra import customers

        # 400 days does not fit the 365-day box, so the box cannot be the source of the saved value
        stored = self.stored(credit_limit=12550, credit_days=400, price_level="wholesale")
        dlg = self.dialog(self.cashier, stored)
        dlg.address.setText("عنوان جديد")
        dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        after = customers.get(self.con, stored.id)
        self.assertEqual(after.address, "عنوان جديد")
        self.assertEqual(terms(after), (12550, 400, "wholesale"))

    def test_manager_editing_another_field_keeps_credit_days_above_the_box_default_range(self):
        from PySide6.QtWidgets import QDialog

        from morv.infra import customers, users

        stored = self.stored(credit_days=400)
        dlg = self.dialog(self.admin, stored)
        self.assertEqual(dlg.days.value(), 400)
        dlg.address.setText("عنوان جديد")
        dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(customers.get(self.con, stored.id).credit_days, 400)
        detail = [r for r in users.audit_rows(self.con, 1000) if r[3] == "customer.update"][0][6]
        self.assertNotIn("مدة السداد", detail)

    def test_cashier_creates_with_the_defaults_through_the_dialog(self):
        from PySide6.QtWidgets import QDialog

        from morv.infra import customers

        dlg = self.dialog(self.cashier)
        dlg.name.setText("عميل الكاشير")
        dlg.mobile.setText("01000000033")
        dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(terms(customers.get(self.con, dlg.saved.id)), DEFAULTS)

    def test_a_cashier_who_unlocks_the_boxes_still_saves_the_stored_terms(self):
        from PySide6.QtWidgets import QDialog

        from morv.infra import customers

        stored = self.stored(credit_limit=12550, credit_days=15, price_level="wholesale")
        dlg = self.dialog(self.cashier, stored)
        for box in (dlg.limit, dlg.days, dlg.level):
            box.setEnabled(True)
        dlg.limit.setText("99999.00")
        dlg.days.setValue(90)
        dlg.level.setCurrentIndex(dlg.level.findData("super"))
        dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(terms(customers.get(self.con, stored.id)), (12550, 15, "wholesale"))


@require_qt()
class PosQuickAddByCashierTest(PosFixture):
    def test_quick_add_creates_with_the_defaults(self):
        from morv.infra import customers, users
        from morv.ui.party_search import QuickCustomerDialog
        from morv.ui.session import Session

        cashier = users.create_user(self.con, self.session.user, "qa_cashier", "QA", "Qa12345678", "cashier")
        self.session = Session(self.con, cashier)
        p = self.page()
        p.customer.setText("01099998888")

        def save(dialog):
            dialog.name_edit.setText("عميل جديد")
            dialog.save()
            self.assertIsNotNone(dialog.created)
            return dialog.result()

        p.customer.search()
        action = next(b for b in p.customer.popup.buttons if "عميل جديد" in b.text())
        with patch.object(QuickCustomerDialog, "exec", save):
            action.click()
        self.assertEqual(terms(customers.get(self.con, p._customer[0])), DEFAULTS)
        self.assertEqual(p._customer[3], "retail")


@require_qt()
class QuoteQuickAddByCashierTest(_Fixture, unittest.TestCase):
    def test_quick_add_creates_with_the_defaults(self):
        from morv.infra import customers, users
        from morv.ui.party_search import QuickCustomerDialog
        from morv.ui.sale_quote_dialog import SaleQuoteDialog
        from morv.ui.session import Session

        cashier = users.create_user(self.con, self.admin, "qa_cashier", "QA", "Qa12345678", "cashier")
        dialog = self.destroy_on_cleanup(SaleQuoteDialog(Session(self.con, cashier)))
        dialog.customer.setText("01099998888")

        def register(form):
            form.name_edit.setText("عميل عرض جديد")
            form.save()
            self.assertIsNotNone(form.created)
            return form.result()

        with patch.object(QuickCustomerDialog, "exec", register):
            dialog.customer._new()
        self.assertEqual(dialog.customer.text(), "عميل عرض جديد")
        self.assertEqual(terms(customers.get(self.con, dialog._customer_id)), DEFAULTS)


if __name__ == "__main__":
    unittest.main()
