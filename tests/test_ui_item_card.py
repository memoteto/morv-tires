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

        from morv.ui import item_form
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
                        optional = [k for k in shown if not fields[k].required
                                    and k not in (*item_form.PRICES, *item_form.IDENTITY)]
                        info = dict(kind=kind, size=dlg.size().toTuple(), content=dlg.scroll.widget().height(),
                                    view=dlg.scroll.viewport().height())
                        self.assertTrue(required, info)
                        if optional:
                            # The brand shares its row with its optional countries, so equal tops are allowed;
                            # an optional field never sits above a required one.
                            self.assertLessEqual(max(self.top(dlg, shown[k]) for k in required),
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

    def test_editors_keep_the_shared_theme_height_without_clipping(self):
        from PySide6.QtWidgets import QCheckBox

        from morv.infra import items, settings
        from morv.ui import theme

        settings.put(self.con, "tax.enabled", "1")
        for dark in (False, True):
            theme.apply(self.app, dark=dark)
            for kind in items.KINDS:
                dlg = self.card(kind, 1366, 768)
                dlg.fold_toggle.setChecked(True)
                dlg.tax_treatment.setCurrentIndex(dlg.tax_treatment.findData("special"))
                from tools.ui_audit import _settle

                _settle(self.app)
                editors = {**dlg.widgets, "tax_treatment": dlg.tax_treatment, "tax_rate": dlg.tax_rate}
                for key, editor in editors.items():
                    if isinstance(editor, QCheckBox):
                        continue
                    with self.subTest(dark=dark, kind=kind, key=key):
                        self.assertLessEqual(editor.minimumHeight(), editor.maximumHeight())
                        self.assertGreaterEqual(editor.height(), editor.minimumHeight())

    def test_unused_rows_show_existing_optional_fields_before_the_fold(self):
        from morv.infra import items, settings

        settings.put(self.con, "tax.enabled", "1")
        custom = items.add_custom_field(self.con, self.session.user, "service", "بيان إضافي", "text")
        for kind in ("accessory", "service"):
            dlg = self.card(kind, 1366, 768)
            self.assertTrue(dlg.widgets["notes"].isVisibleTo(dlg), kind)
            self.assertFalse(dlg.tax_treatment.isVisibleTo(dlg), kind)
            self.assertFalse(dlg.fold_toggle.isChecked(), kind)
            if kind == "service":
                self.assertTrue(dlg.widgets[custom].isVisibleTo(dlg))
                self.assertTrue({"brand", "min_qty", "origin", "brand_country"}.isdisjoint(dlg.widgets))
            dlg.widgets["notes"].setText("ملاحظة اختبار")
            dlg.fold_toggle.setChecked(True)
            dlg.fold_toggle.setChecked(False)
            self.assertEqual(dlg.widgets["notes"].text(), "ملاحظة اختبار")

    def test_no_empty_fold_when_all_enabled_fields_fit_and_tax_is_disabled(self):
        for kind in ("accessory", "service"):
            dlg = self.card(kind, 1366, 768)
            self.assertIsNone(dlg.fold_toggle, kind)
            self.assertTrue(all(w.isVisibleTo(dlg) for w in dlg.widgets.values()), kind)

    def test_extra_specs_fold_keep_values_and_open_for_saved_values(self):
        from morv.infra import items

        dlg = self.card("tire", 1366, 768)
        self.assertIsNotNone(dlg.fold_toggle)
        self.assertTrue(dlg.widgets["rf"].isVisibleTo(dlg), "a popular field is part of the main form")
        self.assertFalse(dlg.widgets["tread"].isVisibleTo(dlg))
        dlg.fold_toggle.setChecked(True)
        self.app.processEvents()
        self.assertTrue(dlg.widgets["tread"].isVisibleTo(dlg))
        dlg.widgets["rf"].setChecked(True)
        dlg.widgets["tread"].setText("8")
        dlg.fold_toggle.setChecked(False)
        self.assertEqual((dlg.widgets["rf"].isChecked(), dlg.widgets["tread"].text()), (True, "8"))
        item = items.create(self.con, self.session.user, items.Item(
            None, "tire", "TR-FOLD-1", "إطار مختبر", "", "Brand", "", 1000, 900, 800, 0, "", True,
            {"size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial", "tread": "8"}))
        edit = self.card("tire", 1366, 768, items.get(self.con, item.id))
        self.assertTrue(edit.fold_toggle.isChecked())
        self.assertEqual(edit.widgets["tread"].text(), "8")

    def test_examples_are_marked_and_never_saved_as_values(self):
        dlg = self.card("battery", 1366, 768)
        brand = dlg.widgets["brand"]
        self.assertTrue(brand.placeholderText().startswith("مثال:"))
        self.assertIn("Varta", brand.placeholderText())
        self.assertEqual(brand.text(), "")
        for key, value in (("volt", "12V"), ("tech", "EFB"), ("pol", "الموجب يمين")):
            dlg.widgets[key].setCurrentText(value)
        for key, value in (("ah", "70"), ("cca", "640"), ("box", "L3"), ("dims", "278×175×190")):
            dlg.widgets[key].setText(value)
        dlg.widgets["price_retail"].setText("4200")
        dlg.save()
        self.assertIn("الماركة", dlg.notice.text())
        self.assertIsNone(dlg.saved)
        self.assertEqual(brand.text(), "")

    def test_price_examples_follow_the_kind(self):
        from morv.ui import item_form

        for kind in ("battery", "accessory", "service"):
            retail = item_form.example(kind, "price_retail", "x")
            wholesale = item_form.example(kind, "price_wholesale", "x")
            if wholesale:
                self.assertLess(float(wholesale.replace(",", "")), float(retail.replace(",", "")), kind)
        self.assertEqual(item_form.example("service", "price_wholesale", "5,950.00"), "")

    def make_required(self, kind, *keys, custom=()):
        from morv.infra import items

        for key in keys:
            items.set_field(self.con, self.session.user, kind, key, required=True)
        for label, ftype in custom:
            key = items.add_custom_field(self.con, self.session.user, kind, label, ftype)
            items.set_field(self.con, self.session.user, kind, key, required=True)

    def test_required_fields_stay_visible_and_unclipped_when_settings_change(self):
        from morv.infra import items

        steps = (("rf",), ("tread", "tl"), ("xl", "pr", "season"), ())
        custom = ((), (), (), (("حقل نصي مخصص", "text"), ("خيار مخصص", "bool")))
        for step, extra in zip(steps, custom, strict=True):
            self.make_required("tire", *step, custom=extra)
            for width, height in SIZES:
                with self.subTest(step=step, extra=len(extra), size=(width, height)):
                    dlg = self.card("tire", width, height)
                    view = dlg.scroll.viewport()
                    required = [f.key for f in items.visible_fields(self.con, "tire") if f.required]
                    self.assertIn("rf", required)
                    for key in required:
                        editor = dlg.widgets[key]
                        self.assertTrue(editor.isVisibleTo(dlg), key)
                        left = editor.mapTo(view, editor.rect().topLeft()).x()
                        self.assertGreaterEqual(left, 0, key)
                        self.assertLessEqual(left + editor.width(), view.width(), key)
                    price = dlg.widgets["price_retail"]
                    right = price.mapTo(view, price.rect().topRight()).x()
                    self.assertLessEqual(right, view.width())
                    self.assertLessEqual(dlg.scroll.widget().width(), view.width())

    def test_required_checkboxes_sit_together_beside_their_text_and_wrap_only_when_needed(self):
        from PySide6.QtWidgets import QCheckBox

        self.make_required("tire", "xl", "rf", "tl", custom=[("خيار مخصص", "bool")])
        dlg = self.card("tire", 1366, 768)
        boxes = [dlg.widgets[k] for k in ("xl", "rf", "tl")] + [
            w for k, w in dlg.widgets.items() if k.startswith("custom_") and isinstance(w, QCheckBox)]
        self.assertEqual(len(boxes), 4)
        view = dlg.scroll.viewport()
        tops = {b.mapTo(view, b.rect().topLeft()).y() for b in boxes}
        self.assertEqual(len(tops), 1, "four checkboxes that fit one row must share it")
        ordered = sorted(boxes, key=lambda b: b.mapTo(view, b.rect().topLeft()).x())
        for left, right in zip(ordered, ordered[1:], strict=False):
            gap = right.mapTo(view, right.rect().topLeft()).x() - (left.mapTo(view, left.rect().topLeft()).x()
                                                                     + left.width())
            self.assertLessEqual(gap, 24)
        for box in boxes:
            self.assertLessEqual(box.width(), box.sizeHint().width() + 4)

    def test_packed_fields_use_each_measured_width_and_wrap_only_when_a_field_does_not_fit(self):
        from PySide6.QtWidgets import QCheckBox, QWidget

        from morv.ui.adaptive_layout import PackedFields

        boxes = [QCheckBox(text) for text in ("Run-Flat", "Tubeless", "XL", "Winter")]
        host = own_widget(self, QWidget())
        packed = PackedFields(boxes, compact=boxes)
        packed.setParent(host)
        need = sum(b.sizeHint().width() for b in boxes) + 3 * packed._gap
        host.resize(need + 40, 200)
        packed.setGeometry(0, 0, need + 40, 200)
        host.show()
        self.app.processEvents()
        packed._reflow()
        self.assertEqual(len(packed.placed_rows), 1)
        packed.setGeometry(0, 0, need - 5, 200)
        packed._reflow()
        self.assertEqual(len(packed.placed_rows), 2)
        for row in packed.placed_rows:
            self.assertLessEqual(sum(packed._need(w) for w in row) + packed._gap * (len(row) - 1), packed.width())

    def test_a_lone_required_checkbox_shares_its_row_with_other_fields(self):
        from morv.ui.adaptive_layout import PackedFields

        self.make_required("tire", "rf")
        dlg = self.card("tire", 1366, 768)
        rf = dlg.widgets["rf"]
        for region in dlg.findChildren(PackedFields):
            for row in region.placed_rows:
                if any(w is rf or w.isAncestorOf(rf) for w in row):
                    self.assertGreater(len(row), 1)
                    return
        self.fail("rf not placed")

    def test_accessory_brand_shares_a_row_with_the_name(self):
        from morv.ui.adaptive_layout import PackedFields

        dlg = self.card("accessory", 1366, 768)
        brand = dlg.widgets["brand"]
        for region in dlg.findChildren(PackedFields):
            for row in region.placed_rows:
                if any(w.isAncestorOf(brand) for w in row):
                    self.assertGreater(len(row), 1)
                    return
        self.fail("brand not placed")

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
        self.assertFalse(dlg.tax_treatment.isVisibleTo(dlg), "tax belongs to the folded extra data")
        dlg.fold_toggle.setChecked(True)
        self.app.processEvents()
        self.assertTrue(dlg.tax_treatment.isVisibleTo(dlg))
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

    def test_every_kind_opens_at_the_same_height_with_the_same_footer(self):
        from PySide6.QtWidgets import QPushButton

        from morv.infra import items

        for width, height in SIZES[1:]:
            seen = {}
            for kind in items.KINDS:
                dlg = self.card(kind, width, height)
                save = next(b for b in dlg.footer.findChildren(QPushButton) if b.text() == "حفظ")
                seen[kind] = (dlg.width(), dlg.height(), save.mapTo(dlg, save.rect().topLeft()).y())
                self.assertEqual(dlg.scroll.verticalScrollBar().maximum(), 0, (kind, seen[kind]))
            with self.subTest(size=(width, height)):
                self.assertEqual(len(set(seen.values())), 1, seen)

    def test_switching_kind_keeps_the_dialog_height_and_footer_position(self):
        dlg = self.card("tire", 1366, 768)
        first = (dlg.height(), dlg.footer.mapTo(dlg, dlg.footer.rect().topLeft()).y())
        for kind in ("battery", "accessory", "service", "tire"):
            dlg.set_kind(kind)
            self.app.processEvents()
            from tools.ui_audit import _settle

            _settle(self.app)
            self.assertEqual((dlg.height(), dlg.footer.mapTo(dlg, dlg.footer.rect().topLeft()).y()), first, kind)

    def test_popular_fields_are_shown_once_either_in_the_main_form_or_the_fold(self):
        from morv.infra import items
        from morv.ui import item_form

        for kind in items.KINDS:
            dlg = self.card(kind, 1366, 768)
            fold = dlg.fold_toggle.parentWidget() if dlg.fold_toggle else None
            plan = item_form.plan(items.visible_fields(self.con, kind), kind)
            for key in plan.popular:
                with self.subTest(kind=kind, key=key):
                    # Collapsed: a field is either visible in the main form or inside the hidden fold.
                    hidden = fold is not None and fold.isAncestorOf(dlg.widgets[key])
                    self.assertNotEqual(hidden, dlg.widgets[key].isVisibleTo(dlg))

    def test_extra_data_checkbox_is_collapsed_by_default_and_keeps_values(self):
        from PySide6.QtWidgets import QCheckBox

        dlg = self.card("tire", 1366, 768)
        self.assertIsInstance(dlg.fold_toggle, QCheckBox)
        self.assertEqual(dlg.fold_toggle.text(), "إظهار البيانات الإضافية")
        self.assertFalse(dlg.fold_toggle.isChecked())
        dlg.fold_toggle.setChecked(True)
        dlg.widgets["notes"].setText("ملاحظة")
        dlg.fold_toggle.setChecked(False)
        self.assertEqual(dlg.widgets["notes"].text(), "ملاحظة")

    def test_an_exceptional_tax_treatment_opens_the_extra_data_when_editing(self):
        from morv.infra import items, settings

        settings.put(self.con, "tax.enabled", "1")
        item = items.create(self.con, self.session.user, items.Item(
            None, "service", "EXC-1", "خدمة معفاة", price_retail=1000, tax_treatment="exempt"))
        dlg = self.card("service", 1366, 768, items.get(self.con, item.id))
        self.assertTrue(dlg.fold_toggle.isChecked())
        self.assertTrue(dlg.tax_treatment.isVisibleTo(dlg))
        plain = items.create(self.con, self.session.user, items.Item(None, "service", "EXC-2", "خدمة عادية",
                                                                    price_retail=1000))
        ordinary = self.card("service", 1366, 768, items.get(self.con, plain.id))
        self.assertFalse(ordinary.fold_toggle.isChecked())

    def test_editing_never_drops_values_of_fields_hidden_by_settings(self):
        from morv.infra import items

        key = items.add_custom_field(self.con, self.session.user, "service", "الوزن", "text")
        item = items.create(self.con, self.session.user, items.Item(
            None, "service", "KEEP-1", "خدمة", barcode="123456", price_retail=1000, price_wholesale=900,
            notes="ملاحظة", attrs={key: "خفيف"}))
        items.set_field(self.con, self.session.user, "service", key, show=False)
        items.set_field(self.con, self.session.user, "common", "price_wholesale", show=False)
        items.set_field(self.con, self.session.user, "common", "notes", show=False)
        dlg = self.card("service", 1366, 768, items.get(self.con, item.id))
        self.assertNotIn(key, dlg.widgets)
        dlg.widgets["name"].setText("خدمة بعد التعديل")
        dlg.save()
        self.assertIsNotNone(dlg.saved, dlg.notice.text())
        items.set_field(self.con, self.session.user, "service", key, show=True)
        saved = items.get(self.con, item.id)
        self.assertEqual((saved.price_wholesale, saved.notes, saved.attrs.get(key), saved.barcode),
                         (900, "ملاحظة", "خفيف", "123456"))


    def pick_brand(self, dlg, brand):
        dlg.widgets["brand"].setText(brand)
        dlg.widgets["brand"].textEdited.emit(brand)

    def test_a_listed_brand_fills_only_its_confirmed_country_and_never_the_manufacturing_country(self):
        for kind, brand, brand_country in (
                ("tire", "Triangle", "الصين"), ("tire", "ميشلان", "فرنسا"), ("tire", "Bridgestone", "اليابان"),
                ("tire", "Apollo", ""),               # not stated anywhere
                ("tire", "كندا", ""),                 # two brands share this Arabic name: not stated
                ("tire", "كندا (Kenda)", "تايوان"), ("tire", "Canada", ""), ("tire", "CEAT", ""),
                ("battery", "فارتا", "ألمانيا"), ("tire", "Michelin", "فرنسا")):
            with self.subTest(brand=brand):
                dlg = self.card(kind, 1366, 768)
                self.pick_brand(dlg, brand)
                self.assertEqual((dlg.widgets["brand_country"].text(), dlg.widgets["origin"].text()),
                                 (brand_country, ""))

    def test_a_brand_with_several_manufacturing_countries_offers_them_first_and_allows_any_text(self):
        dlg = self.card("tire", 1366, 768)
        self.pick_brand(dlg, "ميشلان")
        origin = dlg.widgets["origin"]
        model = origin.completer().model()
        first = [model.item(i).text() for i in range(6)]
        self.assertEqual(first, ["إسبانيا", "ألمانيا", "المجر", "إيطاليا", "بولندا", "تايلاند"])
        origin.setText("إيطاليا")
        origin.textEdited.emit("إيطاليا")
        origin.setText("بلد غير موجود في القائمة")
        self.assertEqual(dlg.widgets["origin"].text(), "بلد غير موجود في القائمة")

    def test_brand_search_is_instant_in_arabic_and_english_and_lists_the_kind_only(self):
        for kind, cases in (("battery", (("فار", "فارتا"), ("var", "فارتا"), ("varta", "فارتا"), ("Varta", "فارتا"),
                                         ("bosch", "بوش"), ("Bosch", "بوش"), ("بوش", "بوش"))),
                            ("tire", (("Michelin", "ميشلان"), ("mich", "ميشلان"), ("ميشل", "ميشلان"),
                                      ("Bridgestone", "بريدجستون"), ("كندا", "كندا (Kenda)"),
                                      ("Canada", "كندا (Canada)")))):
            completer = self.card(kind, 1366, 768).widgets["brand"].completer()
            for text, expected in cases:
                with self.subTest(kind=kind, text=text):
                    completer.setCompletionPrefix(text)
                    shown = [completer.completionModel().index(i, 0).data() for i in range(completer.completionCount())]
                    self.assertIn(expected, shown)
        completer = self.card("battery", 1366, 768).widgets["brand"].completer()
        completer.setCompletionPrefix("ميشلان")
        self.assertEqual(completer.completionCount(), 0)          # a tyre brand is not offered for a battery

    def test_changing_the_brand_replaces_only_the_country_the_dialog_filled(self):
        dlg = self.card("tire", 1366, 768)
        self.pick_brand(dlg, "Triangle")
        self.pick_brand(dlg, "بريدجستون")
        self.assertEqual(dlg.widgets["brand_country"].text(), "اليابان")
        dlg.widgets["brand_country"].setText("بلد كتبه المستخدم")
        dlg.widgets["brand_country"].textEdited.emit("بلد كتبه المستخدم")
        self.pick_brand(dlg, "Triangle")
        self.assertEqual(dlg.widgets["brand_country"].text(), "بلد كتبه المستخدم")
        self.assertEqual(dlg.widgets["origin"].text(), "")

    def test_opening_a_saved_item_never_changes_its_countries_and_a_new_brand_keeps_them(self):
        from morv.infra import items

        item = items.create(self.con, self.session.user, items.Item(
            None, "tire", "SAVED-1", "إطار", brand="ميشلان", price_retail=1000,
            attrs={"size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial", "origin": "إيطاليا"}))
        dlg = self.card("tire", 1366, 768, items.get(self.con, item.id))
        self.assertEqual((dlg.widgets["brand"].text(), dlg.widgets["origin"].text(),
                          dlg.widgets["brand_country"].text()), ("ميشلان", "إيطاليا", ""))
        self.pick_brand(dlg, "Triangle")                    # a saved value is not the dialog's to replace
        self.assertEqual(dlg.widgets["origin"].text(), "إيطاليا")
        self.assertEqual(dlg.widgets["brand_country"].text(), "الصين")      # an empty one may be filled
        dlg.save()
        self.assertIsNotNone(dlg.saved, dlg.notice.text())
        self.assertEqual(items.get(self.con, item.id).attrs["origin"], "إيطاليا")

    def test_a_new_brand_is_saved_with_the_item_and_offered_next_time(self):
        from morv.infra import items

        dlg = self.card("battery", 1366, 768)
        for key, value in (("volt", "12V"), ("tech", "EFB"), ("pol", "الموجب يمين")):
            dlg.widgets[key].setCurrentText(value)
        for key, value in (("ah", "70"), ("cca", "640"), ("box", "L3"), ("dims", "278×175×190"),
                           ("price_retail", "4200")):
            dlg.widgets[key].setText(value)
        self.pick_brand(dlg, "ماركة جديدة")
        dlg.widgets["brand_country"].setText("بلد جديد")
        dlg.save()
        self.assertIsNotNone(dlg.saved, dlg.notice.text())
        self.assertEqual(items.get(self.con, dlg.saved.id).brand, "ماركة جديدة")
        again = self.card("battery", 1366, 768)
        self.assertEqual(again.widgets["brand"].completer().model().item(0).text(), "ماركة جديدة")
        self.assertIn("بلد جديد", [again.widgets["origin"].completer().model().item(i).text()
                                   for i in range(again.widgets["origin"].completer().model().rowCount())])

    def test_a_saved_brand_brings_back_the_countries_saved_with_it(self):
        from morv.infra import items

        base = {"size": "205/55R16", "li": "91", "si": "V", "cat": "ملاكي", "cons": "Radial"}
        for n, origin in enumerate(("مصر", "مصر", "تركيا")):
            items.create(self.con, self.session.user, items.Item(
                None, "tire", f"OWN-{n}", f"إطار {n}", brand="ماركة المحل", price_retail=1000,
                attrs={**base, "origin": origin, "brand_country": "الأردن"}))
        dlg = self.card("tire", 1366, 768)
        self.pick_brand(dlg, "ماركة المحل")
        self.assertEqual((dlg.widgets["brand_country"].text(), dlg.widgets["origin"].text()), ("الأردن", ""))
        model = dlg.widgets["origin"].completer().model()
        self.assertEqual([model.item(i).text() for i in range(2)], ["مصر", "تركيا"])      # most used first

    def test_brand_and_its_countries_share_one_row_for_every_stock_kind(self):
        from morv.ui.adaptive_layout import PackedFields

        for kind in ("tire", "battery", "accessory"):
            for width, height in SIZES[1:]:
                with self.subTest(kind=kind, size=(width, height)):
                    dlg = self.card(kind, width, height)
                    keys = ("brand", "brand_country", "origin")
                    rows = [row for region in dlg.findChildren(PackedFields) for row in region.placed_rows
                            if any(w.isAncestorOf(dlg.widgets["brand"]) for w in row)]
                    self.assertEqual(len(rows), 1)
                    self.assertTrue(all(any(w.isAncestorOf(dlg.widgets[k]) for w in rows[0]) for k in keys))

    def test_required_countries_stay_in_the_main_form_for_every_kind_and_size(self):
        from morv.infra import items

        for key in ("brand_country", "origin"):
            items.set_field(self.con, self.session.user, "common", key, required=True)
        for kind in ("tire", "battery", "accessory"):
            for width, height in SIZES:
                with self.subTest(kind=kind, size=(width, height)):
                    dlg = self.card(kind, width, height)
                    for key in ("brand", "brand_country", "origin"):
                        self.assertTrue(dlg.widgets[key].isVisibleTo(dlg), key)
                    if dlg.fold_toggle is not None:
                        self.assertFalse(dlg.fold_toggle.isChecked())

    def test_a_region_is_shown_as_information_and_never_as_a_country_choice(self):
        dlg = self.card("battery", 1366, 768)
        hint = dlg.widgets["origin"].placeholderText()
        self.pick_brand(dlg, "فارتا")
        origin = dlg.widgets["origin"]
        self.assertIn("الاتحاد الأوروبي", origin.placeholderText())
        self.assertEqual(origin.text(), "")
        model = origin.completer().model()
        self.assertNotIn("الاتحاد الأوروبي", [model.item(i).text() for i in range(model.rowCount())])
        self.pick_brand(dlg, "بوش")
        self.assertEqual(origin.placeholderText(), hint)

    def test_accessory_keeps_its_notes_in_the_main_form(self):
        dlg = self.card("accessory", 1366, 768)
        self.assertTrue(dlg.widgets["notes"].isVisibleTo(dlg))

    def test_accessory_brand_search_has_no_countries_filled_and_service_has_no_brand(self):
        dlg = self.card("accessory", 1366, 768)
        self.pick_brand(dlg, "ميشلان")
        self.assertEqual((dlg.widgets["brand_country"].text(), dlg.widgets["origin"].text()), ("", ""))
        names = [dlg.widgets["brand"].completer().model().item(i).text()
                 for i in range(dlg.widgets["brand"].completer().model().rowCount())]
        self.assertIn("ميشلان", names)
        self.assertIn("فارتا", names)
        self.assertNotIn("brand", self.card("service", 1366, 768).widgets)

    def test_country_fields_follow_the_field_settings(self):
        from morv.infra import items

        items.set_field(self.con, self.session.user, "common", "brand_country", show=False)
        dlg = self.card("tire", 1366, 768)
        self.assertNotIn("brand_country", dlg.widgets)
        self.pick_brand(dlg, "Triangle")
        self.assertEqual(dlg.widgets["origin"].text(), "")

    def test_brand_and_country_fields_fit_every_kind_without_clipping(self):
        from morv.infra import items

        for width, height in SIZES:
            for kind in items.KINDS:
                with self.subTest(size=(width, height), kind=kind):
                    dlg = self.card(kind, width, height)
                    for key in ("brand", "brand_country", "origin"):
                        editor = dlg.widgets.get(key)
                        if editor is None or not editor.isVisibleTo(dlg):
                            continue
                        right = editor.mapTo(dlg.scroll.viewport(), editor.rect().bottomRight()).x()
                        self.assertLessEqual(right, dlg.scroll.viewport().width(), (key, kind))
                        self.assertGreater(editor.width(), 90, (key, kind))


if __name__ == "__main__":
    unittest.main()
