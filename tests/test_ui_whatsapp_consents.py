"""Exercise the simplified WhatsApp consent field inside the actual party forms."""
import unittest

from tests import test_ui_w6_customer_dialogs
from tests.qt_app import own_widget, require_qt


@require_qt()
class WhatsAppConsentCardTest(unittest.TestCase):
    setUp = test_ui_w6_customer_dialogs.CustomerCentralDialogTest.setUp

    def state(self, kind, identity):
        from morv.infra import whatsapp_consents

        return whatsapp_consents.card_state(self.con, self.session.user, kind, identity)

    def quick(self, kind, mobile, session=None):
        from morv.ui.party_search import QuickCustomerDialog
        from morv.ui.party_search import _NewSupplierDialog

        session = session or self.session
        dlg = (QuickCustomerDialog(session, mobile) if kind == "customer"
               else _NewSupplierDialog("Quick supplier", mobile, session))
        own_widget(self, dlg)
        dlg.name_edit.setText("Quick party")
        return dlg

    def test_quick_creation_requires_explicit_number_bound_consent(self):
        for kind, count in (("customer", 16), ("supplier", 11)):
            with self.subTest(kind=kind):
                dlg = self.quick(kind, "01000000011")
                self.assertFalse(dlg.wa.isChecked())
                dlg.save()
                self.assertIsNotNone(dlg.created, dlg.notice.text())
                self.assertFalse(self.state(kind, dlg.created.id).grants)

                dlg = self.quick(kind, "01000000022")
                dlg.wa.click()
                self.assertTrue(dlg.wa.isChecked())
                self.assertFalse(self.con.execute(
                    "SELECT 1 FROM whatsapp_consents WHERE " + kind + "_id IS NOT NULL"
                ).fetchone())
                dlg.save()
                self.assertIsNotNone(dlg.created, dlg.notice.text())
                state = self.state(kind, dlg.created.id)
                self.assertTrue(state.checked)
                self.assertEqual(len(state.grants), count)
                self.assertEqual({phone for _, phone, _ in state.grants}, {"+201000000022"})
                if kind == "supplier":
                    self.assertEqual({purpose for _, _, purpose in state.grants},
                                     {"supplier_statement", "supplier_rfq", "purchase_return", "purchase_request",
                                      "supplier_offer", "supplier_award", "supplier_payment", "supplier_operations",
                                      "purchase_invoice", "supplier_direct", "supplier_opening_balance"})

                dlg = self.quick(kind, "01000000033")
                dlg.wa.click()
                dlg.mobile_edit.setText("01000000044")
                self.assertFalse(dlg.wa.isChecked())
                dlg.save()
                self.assertIsNotNone(dlg.created, dlg.notice.text())
                self.assertFalse(self.state(kind, dlg.created.id).grants)

    def test_quick_cancel_duplicate_invalid_destination_and_permission_do_not_write(self):
        from morv.infra import users
        from morv.ui.session import Session

        for kind, permission in (("customer", "customers.manage"), ("supplier", "suppliers.manage")):
            with self.subTest(kind=kind):
                existing = self.quick(kind, "01000000011")
                existing.save()
                self.assertIsNotNone(existing.created, existing.notice.text())
                before = tuple(self.con.iterdump())
                dlg = self.quick(kind, "01000000022")
                dlg.wa.click()
                dlg.reject()
                self.assertEqual(tuple(self.con.iterdump()), before)
                for mobile in ("01000000011", "01300000022"):
                    refused = self.quick(kind, mobile)
                    refused.wa.click()
                    refused.save()
                    self.assertIsNone(refused.created)
                    self.assertTrue(refused.notice.text())
                    self.assertEqual(tuple(self.con.iterdump()), before)

                clerk = users.create_user(self.con, self.session.user, f"quick_{kind}",
                                          "Clerk", "Clerk12345", "cashier")
                users.set_permission(self.con, self.session.user, clerk.id, permission, True)
                denied = self.quick(kind, "01000000033", Session(self.con, clerk))
                denied.wa.click()
                users.set_permission(self.con, self.session.user, clerk.id, permission, False)
                before = tuple(self.con.iterdump())
                denied.save()
                self.assertIsNone(denied.created)
                self.assertEqual(tuple(self.con.iterdump()), before)

    def test_create_and_reopen_customer_or_supplier_with_one_checkbox(self):
        from morv.ui.customers_page import CustomerDialog
        from morv.ui.suppliers_page import SupplierDialog

        for cls, kind, alternate, count in (
                (CustomerDialog, "customer", "mobile2", 32),
                (SupplierDialog, "supplier", "phone2", 22)):
            with self.subTest(kind=kind):
                dlg = own_widget(self, cls(self.session, None))
                dlg.show()
                self.assertFalse(dlg.wa.isChecked())
                self.assertTrue(dlg.wa.isVisibleTo(dlg))
                dlg.name.setText("Test party")
                dlg.mobile.setText("01000000011")
                getattr(dlg, alternate).setText("01100000011")
                dlg.wa.click()
                self.assertTrue(dlg.wa.isChecked())
                self.assertEqual(self.con.execute("SELECT count(*) FROM whatsapp_consents WHERE "
                                                  f"{kind}_id IS NOT NULL").fetchone()[0], 0)
                dlg.save()
                self.assertIsNotNone(dlg.saved)
                state = self.state(kind, dlg.saved.id)
                self.assertTrue(state.checked)
                self.assertEqual(len(state.grants), count)
                edit = own_widget(self, cls(self.session, dlg.saved))
                edit.show()
                self.assertTrue(edit.wa.isChecked())
                edit.notes.setPlainText("Changed note")
                edit.save()
                self.assertEqual(self.state(kind, dlg.saved.id), state)
                withdraw = own_widget(self, cls(self.session, edit.saved))
                withdraw.show()
                withdraw.wa.click()
                withdraw.save()
                self.assertFalse(self.state(kind, dlg.saved.id).grants)

    def test_phone_edit_clears_checkbox_and_cancel_does_not_write(self):
        from morv.infra import customers
        from morv.ui.customers_page import CustomerDialog

        c = customers.create(self.con, self.session.user, customers.Customer(
            None, "Test customer", "01000000011"), whatsapp_consent=True)
        original = self.state("customer", c.id)
        dlg = own_widget(self, CustomerDialog(self.session, c))
        dlg.show()
        dlg.mobile.setText("01000000022")
        self.assertFalse(dlg.wa.isChecked())
        dlg.wa.click()
        dlg.reject()
        self.assertEqual(self.state("customer", c.id), original)
        edit = own_widget(self, CustomerDialog(self.session, c))
        edit.show()
        edit.mobile.setText("01000000022")
        edit.save()
        self.assertIsNotNone(edit.saved)
        self.assertFalse(self.state("customer", c.id).grants)
        self.assertFalse(edit.saved.whatsapp_ok)

    def test_existing_partial_consent_is_not_silently_expanded(self):
        from PySide6.QtCore import Qt

        from morv.infra import customers, whatsapp_consents
        from morv.ui.customers_page import CustomerDialog

        c = customers.create(self.con, self.session.user, customers.Customer(
            None, "Test customer", "01000000011", whatsapp_ok=True))
        self.assertFalse(self.state("customer", c.id).checked)
        whatsapp_consents.grant(self.con, self.session.user, "customer", c.id, "sale",
                                c.mobile, confirmed=True, expected=None)
        before = self.state("customer", c.id)
        dlg = own_widget(self, CustomerDialog(self.session, c))
        self.assertEqual(dlg.wa.checkState(), Qt.CheckState.PartiallyChecked)
        dlg.save()
        self.assertEqual(self.state("customer", c.id), before)

    def test_stale_card_and_live_permission_refuse_saves(self):
        from morv.infra import customers, users, whatsapp_consents
        from morv.ui.customers_page import CustomerDialog
        from morv.ui.session import Session

        c = customers.create(self.con, self.session.user, customers.Customer(
            None, "Test customer", "01000000011"))
        dlg = own_widget(self, CustomerDialog(self.session, c))
        dlg.wa.click()
        whatsapp_consents.grant(self.con, self.session.user, "customer", c.id, "sale",
                                c.mobile, confirmed=True, expected=None)
        dlg.save()
        self.assertIsNone(dlg.saved)
        self.assertIn("تغيرت", dlg.notice.text())
        cashier = users.create_user(self.con, self.session.user, "clerk", "Clerk", "Clerk12345", "cashier")
        users.set_permission(self.con, self.session.user, cashier.id, "customers.manage", True)
        denied = own_widget(self, CustomerDialog(Session(self.con, cashier), c))
        users.set_permission(self.con, self.session.user, cashier.id, "customers.manage", False)
        before = tuple(self.con.iterdump())
        denied.wa.click()
        denied.save()
        self.assertIsNone(denied.saved)
        self.assertEqual(tuple(self.con.iterdump()), before)

    def test_inactive_card_has_no_consent_action(self):
        from morv.infra import suppliers
        from morv.ui.suppliers_page import SupplierDialog, SuppliersPage
        from PySide6.QtWidgets import QPushButton

        s = suppliers.create(self.con, self.session.user, suppliers.Supplier(
            None, "Test supplier", "01000000011"), whatsapp_consent=True)
        suppliers.set_active(self.con, self.session.user, s.id, False)
        dlg = own_widget(self, SupplierDialog(self.session, suppliers.get(self.con, s.id)))
        self.assertFalse(dlg.wa.isEnabled())
        self.assertFalse(dlg.wa.isChecked())
        page = own_widget(self, SuppliersPage(self.session))
        page.show()
        page.show_preview_id(s.id)
        self.assertFalse(any(b.text() == "موافقات واتساب"
                             for b in page.preview_footer.findChildren(QPushButton)))

    def test_checkbox_is_visible_in_folded_and_expanded_card_in_both_themes(self):
        from PySide6.QtCore import QPoint, QRect

        from morv.ui import theme
        from morv.ui.customers_page import CustomerDialog
        from morv.ui.suppliers_page import SupplierDialog
        from tools.ui_audit import _settle

        for cls in (CustomerDialog, SupplierDialog):
            dlg = own_widget(self, cls(self.session, None))
            dlg.show()
            for dark in (False, True):
                theme.apply(self.app, dark=dark)
                for expanded in (False, True):
                    dlg.more.setChecked(expanded)
                    _settle(self.app)
                    with self.subTest(form=cls.__name__, dark=dark, expanded=expanded):
                        self.assertTrue(dlg.wa.isVisibleTo(dlg))
                        self.assertTrue(dlg.footer.isVisible())
                        self.assertTrue(dlg.screen().availableGeometry().contains(dlg.frameGeometry()))
                        self.assertEqual(dlg.scroll.horizontalScrollBar().maximum(), 0)
                        dlg.scroll.ensureWidgetVisible(dlg.wa)
                        _settle(self.app)
                        self.assertTrue(dlg.scroll.viewport().rect().contains(
                            QRect(dlg.wa.mapTo(dlg.scroll.viewport(), QPoint()), dlg.wa.size())))
            dlg.close()
