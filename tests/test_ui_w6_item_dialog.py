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
