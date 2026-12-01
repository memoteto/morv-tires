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
