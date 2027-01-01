"""Regression tests for the fixed list-preview header and action footer."""
import unittest

from tests.qt_app import get_app, require_qt


@require_qt()
class PreviewLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from morv.ui import theme

        app = get_app()
        font, palette = app.font(), app.palette()
        direction, stylesheet = app.layoutDirection(), app.styleSheet()

        def restore_theme():
            app.setLayoutDirection(direction)
            app.setFont(font)
            app.setPalette(palette)
            app.setStyleSheet(stylesheet)

        cls.addClassCleanup(restore_theme)
        theme.apply(app, False, theme.DEFAULT_FONT, theme.DEFAULT_SIZE)

    def setUp(self):
        from unittest.mock import patch

        from PySide6.QtWidgets import QPushButton
        from morv.ui import placement
        from morv.ui.listpage import ListPage

        class SamplePage(ListPage):
            columns = [("السجل", lambda r: r[1])]

            def fetch(self, con, query, filter_key, offset):
                return [(1, "الأول"), (2, "الثاني"), (3, "بلا أزرار")]

            def build_preview(self, row_id):
                self.heading(f"عنوان {row_id}", f"وصف {row_id}")
                for i in range(50 if row_id == 1 else 2):
                    self.kv(f"بيان {i}", f"قيمة {i}")
                self.kv("التكلفة", "1,500.00")
                self.kv("الملاحظات", "هذا شرح عربي طويل يمكن تقسيمه بين الأسطر عند ضيق المكان")
                self.kv("حد الآجل", "لا يسمح بالآجل")
                self.kv("تذكيرات واتساب", "لم يوافق")
                self.kv("فواتير الشراء", "1 فاتورة · 100,000.00 جنيه")
                if row_id == 3:
                    return
                main = QPushButton(f"أساسي {row_id}")
                main.clicked.connect(lambda: self.action_hits.append(row_id))
                self.actions(main)
                if row_id == 1:
                    secondary = QPushButton("ثانوي")
                    secondary.setEnabled(False)
                    self.actions(secondary)

            def open_dialog(self, row_id):
                pass

        # This synthetic page measures layout, not section ownership. Register its
        # host only for this test; the existing action-specific validation doubles
        # and all rendered geometry/callback assertions remain unchanged.
        host = (SamplePage.__module__.rsplit(".", 1)[-1], SamplePage.__name__)
        registration = patch.dict(placement.LIST_HOSTS, {host: "sales"})
        registration.start()
        self.addCleanup(registration.stop)
        self.app = get_app()
        self.page = SamplePage(None)
        self.page.action_hits = []
        self.page.resize(1040, 520)
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        from PySide6.QtCore import QEvent
        self.page.close()
        self.page.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_header_and_footer_are_outside_scroll(self):
        from PySide6.QtWidgets import QLabel
        self.page.show_preview_id(1)
        self.app.processEvents()
        self.assertEqual(self.page.preview_title.text(), "عنوان 1")
        self.assertEqual(self.page.preview_subtitle.text(), "وصف 1")
        self.assertIs(self.page.preview_title.parentWidget(), self.page.preview)
        self.assertIs(self.page.preview_footer.parentWidget(), self.page.preview)
        self.assertFalse(any(lbl.text() == "عنوان 1" for lbl in
                             self.page.preview_body.findChildren(QLabel)))
        self.assertEqual(self.page.preview_footer_layout.count(), 2)
        self.assertTrue(self.page.preview_footer.isVisibleTo(self.page))
        self.assertGreater(self.page.preview_scroll.verticalScrollBar().maximum(), 0)
        self.assertLess(self.page.preview_scroll.geometry().bottom(),
                        self.page.preview_footer.geometry().top())

    def test_changing_record_replaces_actions_and_resets_scroll(self):
        from PySide6.QtWidgets import QPushButton
        self.page.show_preview_id(1)
        self.app.processEvents()
        scrollbar = self.page.preview_scroll.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self.assertGreater(scrollbar.value(), 0)

        self.page.show_preview_id(2)
        self.app.processEvents()
        self.assertEqual(scrollbar.value(), 0)
        self.assertEqual(self.page.preview_title.text(), "عنوان 2")
        self.assertEqual(self.page.preview_subtitle.text(), "وصف 2")
        self.assertEqual(self.page.preview_footer_layout.count(), 1)
        buttons = self.page.preview_footer_layout.itemAt(0).widget().findChildren(QPushButton)
        self.assertEqual([button.text() for button in buttons], ["أساسي 2"])
        buttons[0].click()
        self.assertEqual(self.page.action_hits, [2])

    def test_no_actions_hides_footer_and_close_works(self):
        self.page.show_preview_id(1)
        self.page.show_preview_id(3)
        self.app.processEvents()
        self.assertFalse(self.page.preview_footer.isVisibleTo(self.page))
        self.assertEqual(self.page.preview_footer_layout.count(), 0)
        self.page.preview_close.click()
        self.assertIsNone(self.page.current_id)
        self.assertFalse(self.page.preview.isVisibleTo(self.page))


    def test_preview_uses_split_and_compact_modes(self):
        from morv.ui.tokens import LAYOUT
        self.page.resize(1280, 520)
        self.page.show_preview_id(1)
        self.app.processEvents()
        self.assertTrue(self.page.list_panel.isVisibleTo(self.page))
        self.assertGreaterEqual(self.page.list_panel.width(), LAYOUT["list_min"])
        self.assertGreaterEqual(self.page.preview.width(), LAYOUT["preview_min"])
        self.page.resize(880, 520)
        self.app.processEvents()
        self.assertFalse(self.page.list_panel.isVisibleTo(self.page))
        self.assertGreater(self.page.preview.width(), 700)
        self.page.hide_preview()
        self.app.processEvents()
        self.assertTrue(self.page.list_panel.isVisibleTo(self.page))
        self.assertFalse(self.page.preview.isVisibleTo(self.page))
        self.page.resize(1280, 520)
        self.page.show_preview_id(2)
        self.app.processEvents()
        self.assertTrue(self.page.list_panel.isVisibleTo(self.page))

    def test_wider_preview_keeps_list_usable_and_scroll_gutter(self):
        from morv.ui.tokens import LAYOUT
        self.page.resize(1280, 600)
        self.page.show_preview_id(1)
        self.app.processEvents()
        self.assertGreaterEqual(self.page.preview.width(), 500)
        self.assertLessEqual(self.page.preview.width(), LAYOUT["preview_max"])
        self.assertGreaterEqual(self.page.list_panel.width(), LAYOUT["list_min"])
        margins = self.page.preview_layout.contentsMargins()
        self.assertEqual(margins.left(), LAYOUT["preview_scroll_gutter"])
        self.assertEqual(margins.right(), LAYOUT["preview_scroll_end_gap"])
        self.assertGreater(margins.left(), margins.right())
        self.assertGreater(self.page.preview_scroll.verticalScrollBar().maximum(), 0)

    def test_values_wrap_only_when_they_are_text(self):
        from PySide6.QtWidgets import QLabel
        from morv.ui.tokens import LAYOUT
        self.page.show_preview_id(1)
        self.app.processEvents()
        labels = self.page.preview_body.findChildren(QLabel)
        numeric = next(w for w in labels if w.text().endswith("1,500.00"))
        prose = next(w for w in labels if w.text().endswith("عند ضيق المكان"))
        key = next(w for w in labels if w.text() == "التكلفة")
        self.assertFalse(numeric.wordWrap())
        self.assertTrue(prose.wordWrap())
        self.assertEqual(key.maximumWidth(), LAYOUT["field_label_max"])

    def test_field_labels_keep_their_column_under_value_pressure(self):
        from PySide6.QtWidgets import QLabel
        from morv.ui.tokens import LAYOUT
        self.page.resize(1120, 520)
        self.page.show_preview_id(2)
        self.app.processEvents()
        self.assertGreaterEqual(self.page.preview.width(), LAYOUT["preview_min"])
        labels = self.page.preview_body.findChildren(QLabel)
        for title in ("حد الآجل", "تذكيرات واتساب", "فواتير الشراء"):
            key = next(w for w in labels if w.text() == title)
            self.assertEqual(key.width(), LAYOUT["field_label_max"])
            self.assertEqual(key.minimumWidth(), LAYOUT["field_label_max"])
            self.assertEqual(key.maximumWidth(), LAYOUT["field_label_max"])
            self.assertLessEqual(key.fontMetrics().horizontalAdvance(title), key.width())

    def test_compact_record_actions_preserve_callbacks_and_fit_both_themes(self):
        from unittest.mock import patch

        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui import theme
        from tests.qt_app import wait_until
        from tools.record_action_checks import check_compact_footer, record_actions, record_buttons

        self.addCleanup(theme.apply, self.app)
        hits = []
        disabled = ("sale.print", "غير متاح", lambda: hits.append("denied"), "fa6-print", False)
        primary = ("sale.preview", "معاينة", lambda: hits.append("primary"), "fa6-eye")
        secondary = ("sale.return.create", "إجراء إضافي", lambda: hits.append("secondary"), "fa6-pen")
        with patch("morv.ui.listpage.placement.validate_list_action"):
            for dark in (False, True):
                theme.apply(self.app, dark=dark)
                for width in (1100, 1366):
                    self.page.resize(width, 650)
                    self.page.show_preview_id(3)
                    self.page.record_feature_actions([disabled, primary, secondary], compact=True, spaced_icons=True)
                    self.assertTrue(wait_until(lambda: all(b.isVisible() for b in record_buttons(self.page))))
                    for _ in range(5):
                        self.app.processEvents()
                    first, more = check_compact_footer(self.page)
                    self.assertEqual([first.text(), more.text()], ["معاينة", "المزيد"])
                    actions = record_actions(self.page)
                    self.assertEqual(set(actions), {"معاينة", "غير متاح", "إجراء إضافي"})
                    self.assertFalse(actions["غير متاح"].isEnabled())
                    self.assertTrue(actions["إجراء إضافي"].isEnabled())
                    print("compact footer:", dark, width, first.geometry().getRect(), more.geometry().getRect(),
                          flush=True)
                    QTest.mouseClick(first, Qt.MouseButton.LeftButton)
                    menu = more.menu()
                    menu.popup(more.mapToGlobal(more.rect().bottomLeft()))
                    self.assertTrue(wait_until(menu.isVisible))
                    try:
                        target = menu.actionGeometry(actions["إجراء إضافي"]).center()
                        self.assertIs(menu.actionAt(target), actions["إجراء إضافي"])
                        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=target)
                    finally:
                        menu.hide()
                    self.assertEqual(hits[-2:], ["primary", "secondary"])
                    self.page.hide_preview()
                self.page.show_preview_id(3)
                self.page.record_feature_actions([primary], compact=True)
                self.assertEqual([b.text() for b in record_buttons(self.page)], ["معاينة"])
                self.page.hide_preview()
                self.page.show_preview_id(3)
                self.page.record_feature_actions([disabled], compact=True)
                self.assertEqual(record_buttons(self.page), [])
                self.assertTrue(self.page.preview_footer.isHidden())
                self.page.hide_preview()
        self.assertEqual(hits, ["primary", "secondary"] * 4)

    def test_two_record_actions_remain_direct_and_keep_semantic_style(self):
        from unittest.mock import patch

        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from morv.ui import theme
        from tools.record_action_checks import check_compact_footer, record_actions, record_buttons
        from tools.ui_audit import _settle

        self.addCleanup(theme.apply, self.app)
        hits = []
        primary = ("inventory.item.edit", "تعديل", lambda: hits.append("edit"), "edit")
        toggle = ("inventory.item.toggle", "إيقاف", lambda: hits.append("toggle"), "fa6-lock")
        with patch("morv.ui.listpage.placement.validate_list_action"):
            for dark in (False, True):
                theme.apply(self.app, dark=dark)
                for width in (1100, 1366):
                    self.page.resize(width, 650)
                    self.page.show_preview_id(3)
                    self.page.record_feature_actions([primary, toggle], compact=True, spaced_icons=True)
                    _settle(self.app)
                    edit, stop = check_compact_footer(self.page)
                    self.assertEqual([edit.text(), stop.text()], ["تعديل", "إيقاف"])
                    self.assertEqual([edit.objectName(), stop.objectName()], ["primary", "danger"])
                    self.assertIsNone(edit.menu())
                    self.assertIsNone(stop.menu())
                    self.assertEqual(set(record_actions(self.page)), {"تعديل", "إيقاف"})
                    QTest.mouseClick(edit, Qt.MouseButton.LeftButton)
                    QTest.mouseClick(stop, Qt.MouseButton.LeftButton)
                    self.assertEqual(hits[-2:], ["edit", "toggle"])
                    print("direct record actions:", dark, width, edit.geometry().getRect(),
                          stop.geometry().getRect(), flush=True)
                    self.page.hide_preview()
                self.page.show_preview_id(3)
                self.page.record_feature_actions([primary, (*toggle, False)], compact=True)
                _settle(self.app)
                edit, stop = record_buttons(self.page)
                self.assertIsNone(stop.menu())
                self.assertFalse(stop.isEnabled())
                QTest.mouseClick(stop, Qt.MouseButton.LeftButton)
                self.page.hide_preview()
        self.assertEqual(hits, ["edit", "toggle"] * 4)

    def test_compact_record_icon_padding_is_scoped_and_secondary_icons_survive(self):
        from unittest.mock import patch

        from morv.ui.widgets import icon_button, menu_button, primary_button, space_button_icon
        from tools.record_action_checks import record_buttons

        primary = ("sale.preview", "معاينة", lambda: None, "fa6-eye")
        secondary = ("sale.print", "طباعة", lambda: None, True, "fa6-print")
        legacy = ("sale.return.create", "مرتجع", lambda: None, True)
        baseline = primary_button("معاينة", "fa6-eye").iconSize()
        secondary_size = icon_button("طباعة", "fa6-print").iconSize()
        more_size = menu_button("المزيد", [], "fa6-chevron-left").iconSize()
        old = icon_button("طباعة", "fa6-print")
        space_button_icon(old)
        self.assertEqual(old.iconSize().width(), secondary_size.width() + 8)

        with patch("morv.ui.listpage.placement.validate_list_action"):
            self.page.show_preview_id(3)
            self.page.record_feature_actions([primary], more=("المزيد", "fa6-chevron-left", [secondary]),
                                             compact=True, spaced_icons=True)
            first, direct = record_buttons(self.page)
            self.assertIsNone(direct.menu())
            self.assertFalse(direct.icon().isNull())
            for button, size in ((first, baseline), (direct, secondary_size)):
                self.assertEqual(button.iconSize().width(), size.width() + 4)
                self.assertEqual(button.iconSize().height(), size.height())
            self.page.hide_preview()

            self.page.show_preview_id(3)
            self.page.record_feature_actions([primary], more=("المزيد", "fa6-chevron-left", [secondary, legacy]),
                                             compact=True, spaced_icons=True)
            first, more = record_buttons(self.page)
            self.assertEqual(more.iconSize().width(), more_size.width() + 4)
            self.assertEqual(more.iconSize().height(), more_size.height())
            actions = {action.text(): action for action in more.menu().actions()}
            self.assertFalse(actions["طباعة"].icon().isNull())
            self.assertFalse(actions["مرتجع"].icon().isNull())
            self.assertTrue(all(a.isIconVisibleInMenu() for a in actions.values()))
            self.page.hide_preview()

    def test_compact_menu_and_direct_button_rendered_icon_gap_rtl(self):
        """Measure ink-to-ink distances from actual Qt rendering, not iconSize()."""
        from unittest.mock import patch

        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QColor
        from morv.ui import icons, theme, tokens
        from morv.ui.widgets import menu_button
        from tests.qt_app import wait_until
        from tools.record_action_checks import record_buttons

        # A diagnostic tint isolates icon ink from the real theme's text,
        # using the same SVG and sizing path as the production icon.
        original_icon = icons.icon

        def diagnostic_icon(name, color, size=20):
            return original_icon(name, "#E000B0" if name == "fa6-print" else color, size)

        def ink_gap(widget, rect, color):
            pixmap = widget.grab()
            image, dpr = pixmap.toImage(), pixmap.devicePixelRatio()
            ink_icon, ink_text = [], []
            text_color = QColor(color)
            for x in range(round(rect.left() * dpr), round((rect.right() + 1) * dpr)):
                for y in range(round((rect.top() + 3) * dpr), round((rect.bottom() - 2) * dpr)):
                    p = image.pixelColor(x, y)
                    r, g, b = p.red(), p.green(), p.blue()
                    if r - g > 80 and b - g > 60:
                        ink_icon.append(x)
                    elif max(abs(r - text_color.red()), abs(g - text_color.green()),
                             abs(b - text_color.blue())) <= 25:
                        ink_text.append(x)
            self.assertTrue(ink_icon and ink_text, "both icon and text must be visibly rendered")
            self.assertGreater(min(ink_icon), max(ink_text), "RTL icon must be right of the text")
            return (min(ink_icon) - max(ink_text) - 1) / dpr

        def menu_gap(menu, color):
            menu.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            menu.popup(QPoint(100, 100))
            self.assertTrue(wait_until(menu.isVisible))
            try:
                menu.setActiveAction(None)
                self.app.processEvents()
                menu.setActiveAction(None)
                return ink_gap(menu, menu.actionGeometry(menu.actions()[0]), color)
            finally:
                menu.hide()

        self.addCleanup(theme.apply, self.app)
        self.page.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        primary = ("sale.preview", "معاينة", lambda: None, "fa6-eye")
        secondary = ("sale.print", "طباعة المستند", lambda: None, "fa6-print")
        third = ("sale.return.create", "مرتجع", lambda: None, "fa6-boxes-stacked")
        with patch("morv.ui.listpage.placement.validate_list_action"), patch.object(
                icons, "icon", side_effect=diagnostic_icon):
            for dark in (False, True):
                theme.apply(self.app, dark=dark)
                color = (tokens.DARK if dark else tokens.LIGHT)["text"]
                self.page.show_preview_id(3)
                self.page.record_feature_actions([primary, secondary], compact=True, spaced_icons=True)
                self.app.processEvents()
                direct = record_buttons(self.page)[1]
                direct_gap = ink_gap(direct, direct.rect(), color)
                self.assertGreaterEqual(direct_gap, 2)
                self.assertLessEqual(direct_gap, 16)
                self.page.hide_preview()

                self.page.show_preview_id(3)
                self.page.record_feature_actions([primary, secondary, third], compact=True, spaced_icons=True)
                menu = record_buttons(self.page)[1].menu()
                gap = menu_gap(menu, color)
                old = menu_button("قديم", [("طباعة المستند", lambda: None, True),
                                            ("مرتجع", lambda: None, True)])
                try:
                    old.menu().actions()[0].setIcon(original_icon("fa6-print", "#E000B0", 18))
                    old.menu().actions()[1].setIcon(original_icon("fa6-boxes-stacked", tokens.ICON_MUTED, 18))
                    old_gap = menu_gap(old.menu(), color)
                finally:
                    old.deleteLater()
                print("MORV compact icon ink gaps:", "dark" if dark else "light",
                      "direct", direct_gap, "menu", gap, "legacy menu", old_gap, flush=True)
                self.assertGreaterEqual(gap, 2)
                self.assertLessEqual(gap, 14)
                self.assertGreaterEqual(old_gap - gap, 10)
                self.page.hide_preview()

    def test_filters_reflow_without_losing_buttons(self):
        from PySide6.QtWidgets import QPushButton
        for i in range(5):
            self.page.filter_buttons[f"extra-{i}"] = QPushButton(f"اختيار طويل {i}")
        self.page.resize(700, 520)
        self.page._update_responsive_layout()
        self.app.processEvents()
        self.assertTrue(self.page._filter_layout_state[0])
        self.assertTrue(all(self.page.tools_layout.indexOf(b) >= 0
                            for b in self.page.filter_buttons.values()))


if __name__ == "__main__":
    unittest.main()
