"""W6 supplier form must inherit the central field layout."""
import unittest

from tests import test_ui_w6_customer_dialogs
from tests.qt_app import own_widget, require_qt


@require_qt()
class SupplierCentralDialogTest(unittest.TestCase):
    setUp = test_ui_w6_customer_dialogs.CustomerCentralDialogTest.setUp

    def test_supplier_uses_central_fields(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel

        from morv.ui import theme
        from morv.ui.suppliers_page import SupplierDialog
        from morv.ui.widgets import Field

        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, SupplierDialog(self.session, None))
                dlg.show()
                dlg.more.setChecked(True)
                dlg.vat_fields.status.setCurrentIndex(dlg.vat_fields.status.findData("registered"))
                QTest.qWait(100)
                for editor in (dlg.name, dlg.mobile, dlg.address, dlg.notes, dlg.contact,
                               dlg.phone2, dlg.days, dlg.limit, dlg.supplies, dlg.pay,
                               dlg.creg, dlg.tax, dlg.bank, dlg.vat_fields.status, dlg.vat_fields.prices):
                    wrapper = editor.parentWidget()
                    self.assertIsInstance(wrapper, Field)
                    label = wrapper.findChild(QLabel, "fieldLabel")
                    self.assertLess(label.geometry().bottom(), editor.geometry().top())
                self.assertTrue(dlg.footer.isVisible())
                self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
                dlg.close()

    def test_edit_preserves_all_supplier_data(self):
        from morv.infra import suppliers
        from morv.ui.suppliers_page import SupplierDialog

        record = suppliers.create(self.con, self.session.user, suppliers.Supplier(
            None, "مورد تجريبي", "01012345678", phone2="01123456789",
            contact_person="مندوب تجريبي", address="عنوان تجريبي", notes="ملاحظات تجريبية",
            payment_days=30, credit_limit=123456, commercial_reg="REG123",
            tax_id="123456789", bank_info="حساب تجريبي", vat_status="registered",
            vat_prices_inclusive=True))
        dlg = own_widget(self, SupplierDialog(self.session, record))
        self.assertTrue(dlg.more.isChecked())
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        self.assertEqual(suppliers.get(self.con, record.id), record)
