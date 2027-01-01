"""Verify WhatsApp settings drafts, preview isolation and permissions through the actual settings hub."""
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import get_app, own_widget, require_qt


@require_qt()
class WhatsAppSettingsTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.con = open_main_db(Path(tmp.name) / "wa-ui.db")
        self.addCleanup(self.con.close)
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.session = Session(self.con, self.admin)
        self.app = get_app()

    def page(self, session=None):
        from morv.ui.settings_page import SettingsPage

        page = own_widget(self, SettingsPage(session or self.session))
        page.resize(1074, 636)
        page.show()
        self.assertTrue(page.open_page("whatsapp"))
        for _ in range(8):
            self.app.processEvents()
        return page, page.destinations["whatsapp"]

    def test_drafts_switch_preview_and_save_without_touching_shop(self):
        from morv.infra import settings, whatsapp

        settings.put(self.con, "shop.whatsapp", "01000000099")
        page, tab = self.page()
        self.assertFalse(tab.enabled.isChecked())
        self.assertTrue(tab.preview.isReadOnly())
        self.assertEqual(tab.kind.currentData(), "sale")
        self.assertIn("S-2026-000001", tab.preview.toPlainText())
        tab.enabled.setChecked(True)
        tab.types["sale"].setChecked(True)
        tab.template.setPlainText("اختبار {رقم_الفاتورة}")
        tab.kind.setCurrentIndex(tab.kind.findData("supplier_statement"))
        tab.template.setPlainText("مراجعة {اسم_المورد}")
        self.assertIn("مورد تجريبي", tab.preview.toPlainText())
        page.show_hub()
        self.assertTrue(page.open_page("whatsapp"))
        tab.kind.setCurrentIndex(tab.kind.findData("sale"))
        self.assertEqual(tab.template.toPlainText(), "اختبار {رقم_الفاتورة}")
        self.assertIn("S-2026-000001", tab.preview.toPlainText())
        tab.offsets.setText("−٧، ٠، ٣")
        with patch.object(tab, "notify_success"):
            tab.save_btn.click()
        saved = whatsapp.load(self.con)
        self.assertTrue(saved.enabled)
        self.assertEqual(saved.enabled_types, ("sale",))
        self.assertEqual(saved.reminder_offsets, (-7, 0, 3))
        self.assertEqual(saved.templates["sale"], "اختبار {رقم_الفاتورة}")
        self.assertEqual(saved.templates["supplier_statement"], "مراجعة {اسم_المورد}")
        self.assertEqual(settings.get(self.con, "shop.whatsapp"), "01000000099")

    def test_invalid_template_in_inactive_tab_and_bad_offsets_are_not_saved(self):
        from morv.infra import whatsapp

        _, tab = self.page()
        original = whatsapp.load(self.con)
        tab.template.setPlainText("{المتبقي}")
        self.assertNotIn("المتبقي", [tab.variables.itemData(i) for i in range(tab.variables.count())])
        tab.kind.setCurrentIndex(tab.kind.findData("supplier_statement"))
        tab.save_btn.click()
        self.assertIn("فاتورة بيع", tab.notice.text())
        self.assertEqual(whatsapp.load(self.con), original)
        tab.kind.setCurrentIndex(tab.kind.findData("sale"))
        tab.template.setPlainText(original.templates["sale"])
        tab.offsets.setText("0,0")
        tab.save_btn.click()
        self.assertEqual(whatsapp.load(self.con), original)

    def test_stale_draft_and_revoked_permission_refuse_write(self):
        from morv.infra import users, whatsapp
        from morv.ui.session import Session

        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        users.set_permission(self.con, self.admin, cashier.id, "settings.edit", True)
        _, tab = self.page(Session(self.con, cashier))
        original = whatsapp.load(self.con)
        newer = replace(original, enabled=True)
        whatsapp.save(self.con, self.admin, newer, expected=original)
        tab.save_btn.click()
        self.assertIn("تغيرت", tab.notice.text())
        self.assertEqual(whatsapp.load(self.con), newer)
        with patch("morv.ui.whatsapp_settings.ask", return_value=True):
            tab.reload_btn.click()
        self.assertTrue(tab.enabled.isChecked())
        tab.enabled.setChecked(False)
        users.set_permission(self.con, self.admin, cashier.id, "settings.edit", False)
        tab.save_btn.click()
        self.assertEqual(whatsapp.load(self.con), newer)
        self.assertIn("صلاحية", tab.notice.text())

    def test_corrupt_config_does_not_prevent_opening_hub_or_overwrite_data(self):
        from morv.infra import settings

        settings.put(self.con, "whatsapp.config.v1", "{invalid")
        page, tab = self.page()
        self.assertFalse(tab.save_btn.isEnabled())
        self.assertFalse(tab.template.isEnabled())
        tab.save()
        self.assertEqual(settings.get(self.con, "whatsapp.config.v1"), "{invalid")
        page.show_hub()
        self.assertTrue(page.open_page("shop"))

    def test_reset_only_selected_draft_and_requires_explicit_save(self):
        from morv.core.whatsapp_policy import DEFAULT_TEMPLATES
        from morv.infra import whatsapp

        _, tab = self.page()
        original = whatsapp.load(self.con)
        tab.template.setPlainText("فاتورة مخصصة {رقم_الفاتورة}")
        tab.kind.setCurrentIndex(tab.kind.findData("supplier_statement"))
        tab.template.setPlainText("كشف مخصص {اسم_المورد}")
        with patch("morv.ui.whatsapp_settings.ask", return_value=False):
            tab.reset_btn.click()
        self.assertEqual(tab.template.toPlainText(), "كشف مخصص {اسم_المورد}")
        with patch("morv.ui.whatsapp_settings.ask", return_value=True):
            tab.reset_btn.click()
        self.assertEqual(tab.template.toPlainText(), DEFAULT_TEMPLATES["supplier_statement"])
        self.assertEqual(whatsapp.load(self.con), original)
        tab.kind.setCurrentIndex(tab.kind.findData("sale"))
        self.assertEqual(tab.template.toPlainText(), "فاتورة مخصصة {رقم_الفاتورة}")
        with patch.object(tab, "notify_success"):
            tab.save_btn.click()
        saved = whatsapp.load(self.con)
        self.assertEqual(saved.templates["sale"], "فاتورة مخصصة {رقم_الفاتورة}")
        self.assertEqual(saved.templates["supplier_statement"], DEFAULT_TEMPLATES["supplier_statement"])

    def test_reference_screen_keeps_both_editors_and_save_visible(self):
        from PySide6.QtCore import QPoint, QRect, Qt, QTimer
        from morv.ui import theme, tokens
        from morv.ui.adaptive_layout import AdaptiveFields
        from morv.ui.shell import MainWindow
        from morv.ui.whatsapp_labels import KINDS
        from tests.qt_app import wait_until
        from tools.ui_audit import _settle

        self.addCleanup(theme.apply, self.app)
        win = own_widget(self, MainWindow(self.session, self.app))
        win.health_timer.stop()
        win.setMinimumSize(1024, 640)
        win.resize(1366, 728)
        win.show()
        win.go_key("settings")
        win.set_font(theme.DEFAULT_FONT, theme.DEFAULT_SIZE)
        if win.collapsed:
            win.toggle_sidebar()
        page = win.pages["settings"]
        self.assertTrue(page.open_page("whatsapp"))
        tab = page.destinations["whatsapp"]
        area = tab.area
        selectors = tab.findChild(AdaptiveFields)

        def geometry_snapshot():
            pending = [type(timer.parent()).__name__ for timer in win.findChildren(QTimer)
                       if timer.isActive() and timer.isSingleShot() and timer.interval() == 0]
            return {
                "window": win.size().toTuple(),
                "viewport": area.viewport().size().toTuple(),
                "content": area.content.size().toTuple(),
                "editor_rects": [QRect(control.mapTo(area.viewport(), QPoint()), control.size()).getRect()
                                 for control in (tab.template, tab.preview)],
                "scroll_max": area.verticalScrollBar().maximum(),
                "card_columns": area.columns,
                "card_minima": [card.minimumSizeHint().toTuple() for card in area.cards],
                "card_sizes": [card.size().toTuple() for card in area.cards],
                "type_grid_minimum": tab.type_fields.grid.minimumSize().toTuple(),
                "type_grid_columns": tab.type_fields.columns,
                "type_grid_size": tab.type_fields.size().toTuple(),
                "type_checkbox_minima": {key: control.minimumSizeHint().toTuple()
                                          for key, control in tab.types.items()},
                "selector_columns": selectors.columns,
                "header_hosted": win._detail_host.isAncestorOf(page.header),
                "section_tabs_height": page.section_tabs.height(),
                "section_gap": page.body.spacing(),
                "pending_layout_timers": pending,
            }

        for dark in (False, True):
            if win.dark != dark:
                win.toggle_theme()
            self.app.processEvents()
            self.assertTrue(wait_until(lambda: area.columns == 2 and not area._timer.isActive()))
            before = geometry_snapshot()
            # The card timer alone does not cover nested fields, shell headers or posted layout requests.
            _settle(self.app)
            compact = geometry_snapshot()
            original_spacing = page.body.spacing()
            try:
                page.body.setSpacing(tokens.LAYOUT["pane_gap"])
                _settle(self.app)
                separated = geometry_snapshot()
            finally:
                page.body.setSpacing(original_spacing)
                _settle(self.app)
            after = geometry_snapshot()
            print(f"Settings section spacing dark={dark}: compact={compact}; separated={separated}; "
                  f"restored={after}", flush=True)
            print(f"WhatsApp reference geometry dark={dark}: before={before}; settled={after}", flush=True)
            with self.subTest(dark=dark):
                self.assertEqual((win.width(), win.height()), (1366, 728))
                self.assertEqual(area.columns, 2)
                self.assertEqual(after["pending_layout_timers"], [])
                self.assertEqual(area.verticalScrollBar().maximum(), 0)
                self.assertTrue(page.section_tabs.isVisible())
                self.assertEqual(after["section_gap"], 0)
                self.assertEqual(separated["section_gap"], tokens.LAYOUT["pane_gap"])
                self.assertEqual(after["section_tabs_height"], separated["section_tabs_height"])
                self.assertGreater(after["viewport"][1], separated["viewport"][1])
                self.assertGreaterEqual(separated["scroll_max"], after["scroll_max"])
                self.assertEqual(after["viewport"], compact["viewport"])
                self.assertFalse(area.horizontalScrollBar().isVisible())
                self.assertEqual(tuple(tab.types), tuple(KINDS))
                self.assertEqual(tab.type_fields.columns, 3)
                self.assertEqual(tab.type_fields.grid.horizontalSpacing(), tokens.LAYOUT["pane_gap"])
                self.assertEqual(tab.type_fields.grid.verticalSpacing(), tokens.LAYOUT["compact_card_spacing"])
                self.assertEqual(tab.type_fields.layoutDirection(), Qt.LayoutDirection.RightToLeft)
                rectangles = []
                for kind, control in tab.types.items():
                    self.assertEqual(control.text(), KINDS[kind])
                    self.assertTrue(control.isVisibleTo(tab))
                    self.assertTrue(control.isEnabled())
                    rect = QRect(control.mapTo(area.viewport(), QPoint()), control.size())
                    self.assertTrue(area.viewport().rect().contains(rect), (kind, rect))
                    self.assertGreaterEqual(control.width(), control.minimumSizeHint().width())
                    self.assertGreaterEqual(control.height(), control.minimumSizeHint().height())
                    self.assertFalse(any(rect.intersects(previous) for previous in rectangles), kind)
                    rectangles.append(rect)
                for control in (tab.template, tab.preview):
                    rect = QRect(control.mapTo(area.viewport(), QPoint()), control.size())
                    self.assertTrue(area.viewport().rect().contains(rect), str(rect))
                    self.assertGreaterEqual(control.height(), control.minimumHeight())
                    option = control.document().defaultTextOption()
                    self.assertEqual(option.textDirection(), Qt.LayoutDirection.RightToLeft)
                    self.assertTrue(option.alignment() & Qt.AlignmentFlag.AlignRight)
                self.assertTrue(tab.save_btn.isVisibleTo(tab))
                save = QRect(tab.save_btn.mapTo(tab, QPoint()), tab.save_btn.size())
                self.assertTrue(tab.rect().contains(save))
                self.assertGreater(save.top(), area.geometry().bottom())

    def test_adaptive_checkbox_spacing_preserves_defaults_and_reflow(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QCheckBox
        from morv.ui import tokens
        from morv.ui.adaptive_layout import AdaptiveFields
        from morv.ui.whatsapp_labels import KINDS
        from tools.ui_audit import _settle

        gap = tokens.LAYOUT["pane_gap"]
        compact = tokens.LAYOUT["compact_card_spacing"]
        for spacing in (None, compact):
            grid = own_widget(self, AdaptiveFields(
                [QCheckBox(label) for label in KINDS.values()], vertical_spacing=spacing))
            grid.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            grid.show()
            minimum = grid._field_minimum()
            for columns, width in ((2, 2 * minimum + gap + 20), (1, minimum + 20),
                                   (2, 2 * minimum + gap + 20)):
                with self.subTest(spacing=spacing, columns=columns):
                    grid.resize(width, grid.height())
                    _settle(self.app)
                    grid.resize(width, grid.minimumSizeHint().height())
                    _settle(self.app)
                    self.assertEqual(grid.columns, columns)
                    self.assertEqual(grid.grid.horizontalSpacing(), gap)
                    self.assertEqual(grid.grid.verticalSpacing(), gap if spacing is None else spacing)
                    self.assertEqual(grid.grid.count(), len(KINDS))
                    for i, control in enumerate(grid.fields):
                        index = grid.grid.indexOf(control)
                        self.assertEqual(grid.grid.getItemPosition(index)[:2], (i // columns, i % columns))
                        self.assertTrue(control.isVisibleTo(grid))
                        self.assertTrue(grid.rect().contains(control.geometry()))
                        self.assertGreaterEqual(control.width(), control.minimumSizeHint().width())
                        self.assertGreaterEqual(control.height(), control.minimumSizeHint().height())
            grid.hide()

    def test_message_type_grid_reflows_three_two_one_and_back(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QCheckBox
        from morv.ui import tokens
        from morv.ui.adaptive_layout import AdaptiveFields
        from morv.ui.whatsapp_labels import KINDS
        from tools.ui_audit import _settle

        grid = own_widget(self, AdaptiveFields(
            [QCheckBox(label) for label in KINDS.values()], minimum_width=0,
            max_columns=3, fit_individual_columns=True,
            vertical_spacing=tokens.LAYOUT["compact_card_spacing"]))
        grid.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        grid.show()
        gap = tokens.LAYOUT["pane_gap"]
        widths = [max(control.minimumWidth(), control.minimumSizeHint().width())
                  for control in grid.fields]

        def required(columns):
            return sum(max(widths[col::columns]) for col in range(columns)) + gap * (columns - 1)

        self.assertGreater(required(3), required(2))
        self.assertGreater(required(2), required(1))
        for columns, width in ((3, required(3)), (2, required(3) - 1),
                               (1, required(2) - 1), (3, required(3))):
            with self.subTest(columns=columns, width=width):
                grid.resize(width, grid.height())
                _settle(self.app)
                grid.resize(width, grid.minimumSizeHint().height())
                _settle(self.app)
                self.assertEqual(grid.columns, columns)
                self.assertEqual(grid.grid.count(), len(KINDS))
                self.assertEqual(grid.grid.horizontalSpacing(), gap)
                self.assertEqual(grid.grid.verticalSpacing(), tokens.LAYOUT["compact_card_spacing"])
                self.assertEqual(grid.layoutDirection(), Qt.LayoutDirection.RightToLeft)
                rectangles = []
                for i, control in enumerate(grid.fields):
                    index = grid.grid.indexOf(control)
                    self.assertEqual(grid.grid.getItemPosition(index)[:2], (i // columns, i % columns))
                    self.assertTrue(control.isVisibleTo(grid))
                    rect = control.geometry()
                    self.assertTrue(grid.rect().contains(rect))
                    self.assertGreaterEqual(control.width(), control.minimumSizeHint().width())
                    self.assertGreaterEqual(control.height(), control.minimumSizeHint().height())
                    self.assertFalse(any(rect.intersects(previous) for previous in rectangles))
                    rectangles.append(rect)
        grid.hide()
