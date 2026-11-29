"""W6 customer and vehicle dialog migration preserves the original business data."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt


@require_qt()
class CustomerCentralDialogTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui import theme
        from morv.ui.session import Session

        self.app = get_app()
        assert_no_widget_leaks(self)
        self.addCleanup(theme.apply, self.app)
        theme.apply(self.app)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "customer-test.db")
        self.addCleanup(self.con.close)
        admin = users.create_user(self.con, None, "admin", "مدير تجريبي", "Admin12345", "manager")
        self.session = Session(self.con, admin)

    def test_customer_collapsed_and_expanded_preserve_controls_and_footer(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel, QPushButton

        from morv.ui import theme
        from morv.ui.customers_page import CustomerDialog
        from morv.ui.tokens import LAYOUT
        from morv.ui.widgets import Field

        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                dlg = own_widget(self, CustomerDialog(self.session, None))
                dlg.show()
                QTest.qWait(80)
                self.assertEqual(dlg._preferred_width, LAYOUT["modal_medium_width"])
                self.assertFalse(dlg.more_box.isVisible())
                dlg.name.setText("عميل تجريبي")
                dlg.more.setChecked(True)
                QTest.qWait(100)
                self.assertTrue(dlg.more_box.isVisible())
                dlg.limit.setText("125.50")
                for control in (dlg.name, dlg.mobile, dlg.level, dlg.ctype, dlg.address, dlg.notes,
                                dlg.national_id, dlg.work, dlg.mobile2, dlg.limit, dlg.days, dlg.tax):
                    wrapper = control.parentWidget()
                    self.assertIsInstance(wrapper, Field)
                    label = wrapper.findChild(QLabel, "fieldLabel")
                    self.assertLess(label.geometry().bottom(), control.geometry().top())
                self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
                buttons = {b.text(): b for b in dlg.footer.findChildren(QPushButton)}
                self.assertTrue(buttons["حفظ"].isVisible())
                self.assertGreater(buttons["حفظ"].x(), buttons["إلغاء"].x())
                dlg.more.setChecked(False)
                dlg.more.setChecked(True)
                QTest.qWait(80)
                self.assertEqual(dlg.name.text(), "عميل تجريبي")
                self.assertEqual(dlg.limit.text(), "125.50")
                dlg.close()

    def test_invalid_limit_and_successful_create_and_edit(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog, QLabel

        from morv.infra import customers
        from morv.ui.customers_page import CustomerDialog

        dlg = own_widget(self, CustomerDialog(self.session, None))
        dlg.show()
        dlg.name.setText("عميل اختبار")
        dlg.mobile.setText("01000000020")
        dlg.more.setChecked(True)
        dlg.limit.setText("abc")
        dlg.save()
        QTest.qWait(80)
        error = dlg.limit_field.findChild(QLabel, "fieldError")
        self.assertIsNotNone(error)
        self.assertTrue(error.isVisible())
        self.assertEqual(customers.search(self.con, ""), [])
        dlg.limit.setText("125.50")
        self.assertFalse(error.isVisible())
        dlg.days.setValue(15)
        dlg.work.setText("عمل تجريبي")
        dlg.save()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        saved = customers.get(self.con, dlg.saved.id)
        self.assertEqual((saved.credit_limit, saved.credit_days, saved.work_place), (12550, 15, "عمل تجريبي"))
        edit = own_widget(self, CustomerDialog(self.session, saved))
        edit.show()
        self.assertTrue(edit.more.isChecked())
        self.assertEqual(edit.limit.text(), "125.50")
        edit.notes.setPlainText("ملاحظة تجريبية")
        edit.save()
        self.assertEqual(edit.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(customers.get(self.con, saved.id).notes, "ملاحظة تجريبية")

    def test_vehicle_validation_and_result(self):
        from PySide6.QtWidgets import QDialog

        from morv.ui.customers_page import VehicleDialog
        from morv.ui.tokens import LAYOUT

        dlg = own_widget(self, VehicleDialog())
        dlg.show()
        self.assertEqual(dlg._preferred_width, LAYOUT["modal_small_width"])
        dlg.go()
        self.assertIsNone(dlg.vehicle)
        dlg.make.setText("تويوتا")
        dlg.year.setText("abc")
        dlg.go()
        self.assertIsNone(dlg.vehicle)
        dlg.year.setText("2019")
        dlg.odo.setText("84,500")
        dlg.plate.setText("TEST-1")
        dlg.go()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual((dlg.vehicle.make, dlg.vehicle.year, dlg.vehicle.odometer, dlg.vehicle.plate),
                         ("تويوتا", 2019, 84500, "TEST-1"))
