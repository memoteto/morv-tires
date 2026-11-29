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
