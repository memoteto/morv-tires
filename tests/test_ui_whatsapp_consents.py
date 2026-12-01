"""Exercise WhatsApp consent dialogs, record placement and live authorization with real SQLite."""
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class WhatsAppConsentDialogTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import customers, suppliers, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "consent-ui.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        self.customer = customers.create(self.con, self.admin, customers.Customer(
            None, "عميل تجريبي", "01000000011", "01100000011")).id
        self.supplier = suppliers.create(self.con, self.admin, suppliers.Supplier(
            None, "مورد تجريبي", "01000000011", "01100000011")).id
        self.session = Session(self.con, self.admin)
        self.app = get_app()

    def dialog(self, kind="customer", party_id=None, session=None):
        from morv.ui.whatsapp_consent_dialog import WhatsAppConsentDialog

        identity = self.customer if kind == "customer" else self.supplier
        dlg = own_widget(self, WhatsAppConsentDialog(session or self.session, kind, party_id or identity))
        dlg.show()
        self.app.processEvents()
        return dlg

    @staticmethod
    def select(dlg, phone="+201100000011", purpose="sale"):
        dlg.phone.setCurrentIndex(dlg.phone.findData(phone))
        dlg.purpose.setCurrentIndex(dlg.purpose.findData(purpose))

    def status(self, purpose="sale", phone="+201100000011", kind="customer"):
        from morv.infra import whatsapp_consents

        identity = self.customer if kind == "customer" else self.supplier
        return whatsapp_consents.status(self.con, self.admin, kind, identity, purpose, phone)

    def click(self, dlg, confirmed=True):
        with patch("morv.ui.whatsapp_consent_dialog.ask", return_value=confirmed) as ask:
            dlg.apply_btn.click()
        return ask

    def test_explicit_selection_confirmation_and_withdrawal(self):
        dlg = self.dialog()
        self.assertFalse(dlg.apply_btn.isEnabled())
        self.assertEqual(dlg.phone.count(), 3)
        self.assertEqual(dlg.purpose.count(), 4)
        dlg.phone.setCurrentIndex(dlg.phone.findData("+201100000011"))
        self.assertFalse(dlg.apply_btn.isEnabled())
        self.select(dlg)
        self.assertTrue(dlg.apply_btn.isEnabled())
        self.assertEqual(dlg.state.text(), "لم تسجل موافقة")
        self.click(dlg, False).assert_called_once()
        self.assertIsNone(self.status())
        confirm = self.click(dlg)
        self.assertIn("+201100000011", confirm.call_args.args[2])
        self.assertTrue(self.status().active)
        self.assertEqual(dlg.state.text(), "موافقة مسجلة")
        self.assertEqual(dlg.apply_btn.text(), "سحب الموافقة")
        self.assertIn("UTC", dlg.history.text())
        self.select(dlg, purpose="customer_statement")
        self.assertEqual(dlg.state.text(), "لم تسجل موافقة")
        self.assertIsNone(self.status("customer_statement"))
        self.select(dlg, phone="+201000000011")
        self.assertIsNone(self.status(phone="+201000000011"))
        self.select(dlg)
        self.click(dlg, False).assert_called_once()
        self.assertTrue(self.status().active)
        confirm = self.click(dlg)
        self.assertTrue(confirm.call_args.kwargs["danger"])
        self.assertFalse(self.status().active)
        self.assertEqual(dlg.state.text(), "موافقة مسحوبة أو ملغاة")
        self.assertIn("تاريخ الإلغاء", dlg.history.text())
        self.assertEqual(dlg.apply_btn.text(), "تسجيل الموافقة")

    def test_supplier_has_only_its_own_purpose(self):
        dlg = self.dialog("supplier")
        self.assertEqual(dlg.purpose.count(), 2)
        self.assertEqual(dlg.purpose.itemData(1), "supplier_statement")
        self.select(dlg, purpose="supplier_statement")
        self.click(dlg)
        self.assertTrue(self.status("supplier_statement", kind="supplier").active)
        self.assertIsNone(self.status())
        self.assertEqual(dlg.apply_btn.text(), "سحب الموافقة")

    def test_stale_recipient_and_consent_refuse_even_after_confirmation(self):
        from morv.infra import customers, whatsapp_consents

        dlg = self.dialog()
        self.select(dlg)
        c = customers.get(self.con, self.customer)
        with patch("morv.ui.whatsapp_consent_dialog.ask", side_effect=lambda *a, **kw: bool(
                customers.update(self.con, self.admin, replace(c, name="اسم مختلف")))):
            dlg.apply_btn.click()
        self.assertIn("تغيرت بيانات المستلم", dlg.notice.text())
        self.assertFalse(dlg.apply_btn.isEnabled())
        self.assertIsNone(self.status())
        dlg.reload_btn.click()
        self.select(dlg)
        self.assertEqual(dlg.recipient.text(), "اسم مختلف")
        whatsapp_consents.grant(self.con, self.admin, "customer", self.customer, "sale",
                                "+201100000011", confirmed=True, expected=None)
        self.click(dlg)
        self.assertIn("تغيرت الموافقة", dlg.notice.text())
        self.assertTrue(self.status().active)
        self.assertFalse(dlg.apply_btn.isEnabled())
        dlg.reload_btn.click()
        self.select(dlg)
        self.assertEqual(dlg.apply_btn.text(), "سحب الموافقة")
        customers.update(self.con, self.admin, replace(customers.get(self.con, self.customer),
                                                        mobile2="01100000033"))
        self.click(dlg)
        self.assertFalse(dlg.apply_btn.isEnabled())
        self.assertIn("تغيرت بيانات المستلم", dlg.notice.text())
        dlg.reload_btn.click()
        self.assertEqual(dlg.phone.findData("+201100000011"), -1)
        self.assertGreater(dlg.phone.findData("+201100000033"), 0)

    def test_revoked_permission_and_inactive_recipient_fail_closed(self):
        from morv.infra import customers, users
        from morv.ui.session import Session

        users.set_permission(self.con, self.admin, self.cashier.id, "customers.manage", True)
        dlg = self.dialog(session=Session(self.con, self.cashier))
        self.select(dlg)
        users.set_permission(self.con, self.admin, self.cashier.id, "customers.manage", False)
        self.click(dlg)
        self.assertIn("صلاحية", dlg.notice.text())
        self.assertFalse(dlg.apply_btn.isEnabled())
        self.assertIsNone(self.status())
        dlg.reload_btn.click()
        self.assertFalse(dlg.phone.isEnabled())
        self.assertEqual(dlg.phone.count(), 1)
        customers.set_active(self.con, self.admin, self.customer, False)
        inactive = self.dialog()
        self.assertFalse(inactive.apply_btn.isEnabled())
        self.assertFalse(inactive.phone.isEnabled())

    def test_only_saved_active_editable_records_expose_registered_action(self):
        from PySide6.QtWidgets import QPushButton
        from morv.infra import customers, suppliers, users
        from morv.ui.customers_page import CustomersPage
        from morv.ui.session import Session
        from morv.ui.suppliers_page import SuppliersPage

        for cls, module, kind, identity, infra in (
                (CustomersPage, "customers_page", "customer", self.customer, customers),
                (SuppliersPage, "suppliers_page", "supplier", self.supplier, suppliers)):
            with self.subTest(kind=kind):
                page = own_widget(self, cls(self.session))
                page.resize(1050, 650)
                page.show()
                page.show_preview_id(identity)
                self.app.processEvents()
                buttons = [b for b in page.preview_footer.findChildren(QPushButton)
                           if b.text() == "موافقات واتساب" and b.isVisibleTo(page)]
                self.assertEqual(len(buttons), 1)
                with patch(f"morv.ui.{module}.open_consent_dialog") as open_dialog:
                    buttons[0].click()
                open_dialog.assert_called_once_with(self.session, kind, identity, page)
                permission = "customers.manage" if kind == "customer" else "suppliers.manage"
                users.set_permission(self.con, self.admin, self.cashier.id, permission, False)
                denied = own_widget(self, cls(Session(self.con, self.cashier)))
                denied.show()
                denied.show_preview_id(identity)
                self.assertFalse(any(b.text() == "موافقات واتساب" and b.isVisibleTo(denied)
                                     for b in denied.preview_footer.findChildren(QPushButton)))
                infra.set_active(self.con, self.admin, identity, False)
                page.show_preview_id(identity)
                self.assertFalse(any(b.text() == "موافقات واتساب" and b.isVisibleTo(page)
                                     for b in page.preview_footer.findChildren(QPushButton)))

    def test_settled_modal_content_and_footer_fit_in_both_themes(self):
        from PySide6.QtCore import QPoint, QRect
        from morv.ui import theme
        from tools.ui_audit import _settle

        self.addCleanup(theme.apply, self.app)
        dlg = self.dialog()
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            self.select(dlg)
            _settle(self.app)
            with self.subTest(dark=dark):
                self.assertTrue(dlg.footer.isVisible())
                self.assertTrue(dlg.apply_btn.isVisible())
                self.assertTrue(dlg.screen().availableGeometry().contains(dlg.frameGeometry()))
                self.assertEqual(dlg.scroll.horizontalScrollBar().maximum(), 0)
                self.assertEqual(dlg.scroll.verticalScrollBar().maximum(), 0)
                bounds = dlg.scroll.viewport().rect()
                for control in (dlg.recipient, dlg.phone, dlg.purpose, dlg.state, dlg.reload_btn):
                    self.assertTrue(bounds.contains(QRect(control.mapTo(dlg.scroll.viewport(), QPoint()),
                                                         control.size())), control.objectName())
