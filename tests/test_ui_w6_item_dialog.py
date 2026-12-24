"""W6 item dialog central field layout regression."""
import unittest

from tests import test_ui_w6_customer_dialogs
from tests.qt_app import own_widget, require_qt


@require_qt()
class ItemCentralDialogTest(unittest.TestCase):
    setUp = test_ui_w6_customer_dialogs.CustomerCentralDialogTest.setUp

    def test_all_item_kinds_use_central_fields(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton

        from morv.infra import items, settings
        from morv.ui import theme
        from morv.ui.inventory_page import ItemDialog
        from morv.ui.widgets import Field

        settings.put(self.con, "tax.enabled", "1")
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for kind in items.KINDS:
                with self.subTest(dark=dark, kind=kind):
                    dlg = own_widget(self, ItemDialog(self.session, None))
                    dlg.show()
                    dlg.set_kind(kind)
                    QTest.qWait(100)
                    self.assertEqual(dlg.kind, kind)
                    controls = dict(dlg.widgets, tax_treatment=dlg.tax_treatment, tax_rate=dlg.tax_rate)
                    for key, editor in controls.items():
                        if isinstance(editor, QCheckBox):
                            self.assertTrue(editor.text(), key)         # the name sits beside the box
                            continue
                        wrapper = editor.parentWidget()
                        self.assertIsInstance(wrapper, Field, key)
                        label = wrapper.findChild(QLabel, "fieldLabel")
                        self.assertIsNotNone(label, key)
                        if editor.isVisibleTo(dlg):                     # hidden inputs have no geometry
                            self.assertLess(label.geometry().bottom(), editor.geometry().top(), key)
                    buttons = {b.text(): b for b in dlg.footer.findChildren(QPushButton)}
                    self.assertTrue(buttons["حفظ"].isVisible())
                    self.assertGreater(buttons["حفظ"].x(), buttons["إلغاء"].x())
                    self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width())
                    dlg.close()

    def complete_battery_card(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from morv.ui.inventory_page import ItemDialog
        from tests.qt_app import wait_until

        dlg = own_widget(self, ItemDialog(self.session, None))
        dlg.set_kind("battery")
        dlg.show()
        dlg.activateWindow()
        for key, text in (("brand", "Varta"), ("ah", "70"), ("cca", "640"), ("box", "L3"),
                          ("dims", "278x175x190"), ("price_retail", "4200")):
            dlg.widgets[key].setText(text)
        for key, text in (("volt", "12V"), ("tech", "EFB"), ("pol", "الموجب يمين")):
            dlg.widgets[key].setCurrentText(text)
        barcode = dlg.widgets["barcode"]
        barcode.setFocus()
        QTest.keyClicks(barcode, "6221234567890")
        QApplication.setActiveWindow(dlg)
        self.assertTrue(wait_until(dlg.isActiveWindow))
        return dlg

    def test_scanner_enter_in_the_barcode_field_keeps_a_complete_card_open_until_save(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog, QPushButton

        from morv.infra import items

        dlg = self.complete_battery_card()
        barcode = dlg.widgets["barcode"]
        barcode.setFocus()
        QTest.keyClick(barcode, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertIsNone(dlg.saved)
        self.assertTrue(dlg.isVisible())
        self.assertEqual(items.count(self.con), 0)
        self.assertEqual((barcode.text(), dlg.widgets["brand"].text(), dlg.widgets["price_retail"].text()),
                         ("6221234567890", "Varta", "4200"))
        next(b for b in dlg.footer.findChildren(QPushButton) if b.text() == "حفظ").click()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dlg.saved.barcode, "6221234567890")
        self.assertEqual(items.count(self.con), 1)

    def test_focused_kind_enter_selects_kind_without_saving(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        from morv.infra import items

        dlg = self.complete_battery_card()
        kind = dlg.kind_buttons["accessory"]
        kind.setFocus()
        self.assertTrue(kind.hasFocus())
        QTest.keyClick(kind, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(dlg.kind, "accessory")
        self.assertTrue(dlg.isVisible())
        self.assertIsNone(dlg.saved)
        self.assertEqual(items.count(self.con), 0)

    def test_focused_cancel_enter_does_not_save_complete_card(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog

        from morv.infra import items

        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            with self.subTest(key=key):
                dlg = self.complete_battery_card()
                dlg.cancel_btn.setFocus()
                self.assertTrue(dlg.cancel_btn.hasFocus())
                QTest.keyClick(dlg.cancel_btn, key)
                self.app.processEvents()
                self.assertEqual(dlg.result(), QDialog.DialogCode.Rejected)
                self.assertFalse(dlg.isVisible())
                self.assertIsNone(dlg.saved)
                self.assertEqual(items.count(self.con), 0)

    def test_barcode_keypad_enter_then_ctrl_s_saves_once(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog

        from morv.infra import items

        dlg = self.complete_battery_card()
        barcode = dlg.widgets["barcode"]
        barcode.setFocus()
        QTest.keyClick(barcode, Qt.Key.Key_Enter)
        self.app.processEvents()
        self.assertTrue(dlg.isVisible())
        self.assertIsNone(dlg.saved)
        self.assertEqual(items.count(self.con), 0)
        self.assertEqual(barcode.text(), "6221234567890")
        QTest.keyClick(barcode, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(items.count(self.con), 1)

    def test_custom_field_uses_central_size_and_fields(self):
        from PySide6.QtTest import QTest

        from morv.ui.inventory_page import CustomFieldDialog
        from morv.ui.tokens import LAYOUT
        from morv.ui.widgets import Field

        dlg = own_widget(self, CustomFieldDialog())
        dlg.show()
        self.assertEqual(dlg._preferred_width, LAYOUT["modal_small_width"])
        for editor in (dlg.name, dlg.type, dlg.opts):
            self.assertIsInstance(editor.parentWidget(), Field)
        self.assertTrue(dlg.options_field.isHidden())
        dlg.type.setCurrentIndex(dlg.type.findData("sel"))
        QTest.qWait(100)
        self.assertTrue(dlg.options_field.isVisible())
        dlg.name.setText("Test choices")
        dlg.opts.setText("one | two")
        dlg.go()
        self.assertEqual((dlg.label, dlg.ftype, dlg.options),
                         ("Test choices", "sel", ["one", "two"]))
