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

    def test_expanded_panels_reflow_without_losing_values(self):
        from PySide6.QtTest import QTest
        from morv.ui import theme
        from morv.ui.suppliers_page import SupplierDialog
        from morv.ui.tokens import LAYOUT

        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, SupplierDialog(self.session, None))
                dlg.show()
                dlg.setFixedWidth(LAYOUT["modal_large_width"])
                dlg.more.setChecked(True)
                dlg.contact.setText("مندوب")
                vat = dlg.vat_fields
                vat.status.setCurrentIndex(vat.status.findData("registered"))
                vat.prices.setCurrentIndex(vat.prices.findData(True))
                QTest.qWait(150)
                self.assertEqual(dlg._preferred_width, LAYOUT["modal_large_width"])

                def center(editor, dialog=dlg):
                    return editor.mapTo(dialog, editor.rect().center())

                self.assertGreater(center(dlg.name).x(), center(dlg.contact).x())
                self.assertLess(abs(center(dlg.name).y() - center(dlg.contact).y()), 80)
                self.assertGreater(center(vat.status).x(), center(vat.prices).x())
                self.assertLess(abs(center(vat.status).y() - center(vat.prices).y()), 30)
                self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
                if dlg.screen().availableGeometry().height() >= 768:
                    self.assertEqual(dlg.scroll.verticalScrollBar().maximum(), 0)
                self.assertTrue(dlg.footer.isVisibleTo(dlg))

                dlg.setFixedWidth(LAYOUT["modal_medium_width"])
                QTest.qWait(150)
                self.assertGreater(center(dlg.contact).y(), center(dlg.notes).y())
                self.assertTrue(dlg.contact.isVisibleTo(dlg))
                self.assertTrue(vat.prices.isVisibleTo(dlg))
                self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
                self.assertTrue(dlg.footer.isVisibleTo(dlg))
                dlg.more.setChecked(False)
                QTest.qWait(100)
                self.assertTrue(dlg.more_box.isHidden())
                dlg.more.setChecked(True)
                QTest.qWait(100)
                self.assertEqual(dlg.contact.text(), "مندوب")
                self.assertEqual(vat.values(), ("registered", True))
                dlg.close()

    def test_nondefault_supplier_choices_are_not_hidden_on_edit(self):
        from morv.infra import suppliers
        from morv.ui.suppliers_page import SupplierDialog

        record = suppliers.create(self.con, self.session.user, suppliers.Supplier(
            None, "مورد تجريبي", "01012345678", supplies="tires", pay_method="transfer"))
        dlg = own_widget(self, SupplierDialog(self.session, record))
        self.assertTrue(dlg.more.isChecked())
        dlg.save()
        self.assertEqual(suppliers.get(self.con, record.id), record)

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
