"""Item card: required fields first, folded extras, compact geometry for all four kinds."""
import unittest
from unittest.mock import Mock

from tests import test_ui_w6_customer_dialogs
from tests.qt_app import own_widget, require_qt

SIZES = ((1024, 640), (1366, 768), (1920, 1080))


@require_qt()
class ItemCardTest(unittest.TestCase):
    setUp = test_ui_w6_customer_dialogs.CustomerCentralDialogTest.setUp

    def card(self, kind, width, height, item=None):
        from PySide6.QtCore import QRect

        from morv.ui.inventory_page import ItemDialog
        from tools.ui_audit import _settle

        screen = Mock()
        screen.availableGeometry.return_value = QRect(0, 0, width, height)
        dlg = own_widget(self, ItemDialog(self.session, item))
        dlg.set_kind(kind)
        dlg.show()
        dlg._apply_screen_limits(screen)
        _settle(self.app)
        return dlg

    def top(self, dlg, widget) -> int:
        return widget.mapTo(dlg.scroll.viewport(), widget.rect().topLeft()).y()

    def test_required_fields_open_the_form_and_fit_without_scrolling(self):
        from PySide6.QtWidgets import QCheckBox

        from morv.core import item_form
        from morv.infra import items
        from morv.ui import theme

        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for width, height in SIZES:
                for kind in items.KINDS:
                    with self.subTest(dark=dark, size=(width, height), kind=kind):
                        dlg = self.card(kind, width, height)
                        fields = {f.key: f for f in items.visible_fields(self.con, kind)}
                        shown = {k: w for k, w in dlg.widgets.items() if w.isVisibleTo(dlg)}
                        required = [k for k in shown if fields[k].required]
                        optional = [k for k in shown if not fields[k].required and k not in item_form.PRICES]
                        info = dict(kind=kind, size=dlg.size().toTuple(), content=dlg.scroll.widget().height(),
                                    view=dlg.scroll.viewport().height())
                        self.assertTrue(required, info)
                        if optional:
                            self.assertLess(max(self.top(dlg, shown[k]) for k in required),
                                            min(self.top(dlg, shown[k]) for k in optional), info)
                        for key in required:
                            editor = shown[key]
                            bottom = self.top(dlg, editor) + editor.height()
                            self.assertLessEqual(bottom, dlg.scroll.viewport().height(), (key, info))
                        self.assertLessEqual(dlg.scroll.widget().width(), dlg.scroll.viewport().width(), info)
                        self.assertLessEqual(dlg.width(), width - 40)
                        self.assertLessEqual(dlg.height(), height - 60)
                        if height >= 768:
                            self.assertEqual(dlg.scroll.verticalScrollBar().maximum(), 0, info)
                        checks = [w for w in dlg.widgets.values() if isinstance(w, QCheckBox)]
                        for box in checks:
                            self.assertTrue(box.text(), info)

    def test_extra_specs_fold_keep_values_and_open_for_saved_values(self):
        from morv.infra import items

        dlg = self.card("tire", 1366, 768)
        self.assertIsNotNone(dlg.fold_toggle)
        self.assertTrue(dlg.widgets["rf"].isHidden() or not dlg.widgets["rf"].isVisibleTo(dlg))
        dlg.fold_toggle.setChecked(True)
        self.app.processEvents()
        self.assertTrue(dlg.widgets["rf"].isVisibleTo(dlg))
        dlg.widgets["rf"].setChecked(True)
        dlg.widgets["tread"].setText("8")
        dlg.fold_toggle.setChecked(False)
        self.assertEqual((dlg.widgets["rf"].isChecked(), dlg.widgets["tread"].text()), (True, "8"))
        item = items.create(self.con, self.session.user, items.Item(
            None, "tire", "TR-FOLD-1", "إطار مختبر", "", "Brand", "", 1000, 900, 800, 0, "", True,
            {"size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial", "rf": "1"}))
        edit = self.card("tire", 1366, 768, items.get(self.con, item.id))
        self.assertTrue(edit.fold_toggle.isChecked())
        self.assertTrue(edit.widgets["rf"].isChecked())

    def test_examples_are_marked_and_never_saved_as_values(self):
        dlg = self.card("battery", 1366, 768)
        brand = dlg.widgets["brand"]
        self.assertTrue(brand.placeholderText().startswith("مثال:"))
        self.assertIn("Varta", brand.placeholderText())
        self.assertEqual(brand.text(), "")
        dlg.widgets["price_retail"].setText("4200")
        dlg.save()
        self.assertIn("الماركة", dlg.notice.text())
        self.assertIsNone(dlg.saved)

    def test_accessory_has_no_tyre_or_battery_fields_and_saves_and_edits(self):
        from morv.infra import items

        dlg = self.card("accessory", 1366, 768)
        self.assertTrue({"size", "li", "ah", "volt", "dot"}.isdisjoint(dlg.widgets))
        dlg.widgets["brand"].setText("Bosch")
        dlg.widgets["price_retail"].setText("350")
        dlg.save()
        self.assertIsNotNone(dlg.saved)
        saved = items.get(self.con, dlg.saved.id)
        self.assertEqual((saved.kind, saved.brand, saved.price_retail), ("accessory", "Bosch", 35000))
        edit = self.card("accessory", 1366, 768, saved)
        edit.widgets["name"].setText("ممسحة مختبرة")
        edit.save()
        self.assertEqual(items.get(self.con, saved.id).name, "ممسحة مختبرة")

    def test_special_tax_rate_field_appears_only_when_chosen(self):
        from morv.infra import items, settings

        settings.put(self.con, "tax.enabled", "1")
        dlg = self.card("tire", 1366, 768)
        self.assertFalse(dlg.tax_rate.isVisibleTo(dlg))
        dlg.tax_treatment.setCurrentIndex(dlg.tax_treatment.findData("special"))
        self.app.processEvents()
        self.assertTrue(dlg.tax_rate.isVisibleTo(dlg))
        dlg.widgets["brand"].setText("Test")
        for key, value in (("size", "205/55R16"), ("li", "91")):
            dlg.widgets[key].setText(value)
        dlg.widgets["si"].setCurrentText("V")
        dlg.widgets["cat"].setCurrentText("ملاكي")
        dlg.widgets["cons"].setCurrentText("Radial")
        dlg.widgets["price_retail"].setText("100")
        dlg.save()
        self.assertIn("النسبة الخاصة", dlg.notice.text())
        dlg.tax_rate.setText("5")
        dlg.save()
        saved = items.get(self.con, dlg.saved.id)
        self.assertEqual((saved.tax_treatment, saved.tax_rate), ("standard", 500))


if __name__ == "__main__":
    unittest.main()
