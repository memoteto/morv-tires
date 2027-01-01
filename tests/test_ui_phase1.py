"""Offscreen phase 1 screens: setup wizard, login, settings, backup notice."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import assert_no_widget_leaks, get_app, own_widget, require_qt

PW_LOGIN = "Admin12345"
PW_BACKUP = "Morv-Backup-2026"
LONG_LOGIN = "OwnerLogin2026xx"   # 16 characters, to test that the backup password may not equal the login one


@require_qt()
class _Base(unittest.TestCase):
    def setUp(self):
        from morv.infra.db.bootstrap import open_main_db
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        old_dir = os.environ.get("MORV_DATA_DIR")
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        if old_dir is None:
            self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        else:
            self.addCleanup(os.environ.__setitem__, "MORV_DATA_DIR", old_dir)
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(self.con.close)
        self.app = get_app()
        assert_no_widget_leaks(self)

    def make_admin(self):
        from morv.core import security
        from morv.infra import backup, shop, users
        self.admin = users.create_user(self.con, None, "admin", "المدير", PW_LOGIN, "manager")
        shop.save(self.con, self.admin, shop.Shop(name="مورف للإطارات", phone="01000000000"))
        self.rk = security.new_recovery_key()
        backup.setup_encryption(self.con, PW_BACKUP, self.rk)
        return self.admin

    def session(self, user=None):
        from morv.ui.session import Session
        return Session(self.con, user or self.admin)


class WizardTest(_Base):
    def test_new_shop_full_flow(self):
        from morv.infra import backup, users
        from morv.ui.setup_wizard import SetupWizard
        w = own_widget(self, SetupWizard(self.con))
        self.assertEqual(w.order[w.index], "choice")
        w.next()
        self.assertEqual(w.order[w.index], "shop")
        w.next()                                   # incomplete
        self.assertIn("اسم المحل", w.notice.text())
        w.shop_name.setText("مورف للإطارات")
        w.shop_phone.setText("٠١٠٠٠٠٠٠٠٠٠")         # Arabic digits are accepted
        w.next()
        self.assertEqual(w.order[w.index], "admin")
        w.admin_name.setText("صاحب المحل")
        w.admin_pw.setText(LONG_LOGIN)
        w.admin_pw2.setText("different1")
        w.next()
        self.assertIn("غير متطابقتين", w.notice.text())
        w.admin_pw2.setText(LONG_LOGIN)
        w.next()
        self.assertEqual(w.order[w.index], "backup")
        w.bk_pw.setText("short1")
        w.bk_pw2.setText("short1")
        w.next()
        self.assertIn("12", w.notice.text())
        w.bk_pw.setText(LONG_LOGIN)                # the login password is refused here, and is long enough to pass the length check
        w.bk_pw2.setText(LONG_LOGIN)
        w.next()
        self.assertIn("مختلفة", w.notice.text())
        w.bk_pw.setText(PW_BACKUP)
        w.bk_pw2.setText(PW_BACKUP)
        w.next()
        self.assertEqual(w.order[w.index], "key")
        self.assertEqual(w.key_box.text(), w.recovery_key)
        w.key_confirm.setText("ABCD-EFGH")
        w.next()
        self.assertTrue(w.notice.text())
        w.key_confirm.setText(w.recovery_key.lower().replace("-", " "))
        w.next()
        self.assertEqual(w.order[w.index], "review")
        self.assertIn("مورف للإطارات", w.review.text())
        w.next()                                   # finish
        self.assertEqual(w.result_kind, "new")
        self.assertEqual(users.count_users(self.con), 1)
        self.assertTrue(backup.is_encryption_ready(self.con))
        self.assertEqual(len(backup.list_backups()), 1)
        self.assertEqual(users.login(self.con, "admin", LONG_LOGIN).role, "manager")

    def test_restore_branch_validates_secret(self):
        from morv.infra import backup, vault
        from morv.ui.setup_wizard import SetupWizard
        self.make_admin()
        src = backup.create_backup(self.con, "manual").path
        from morv.ui.widgets import dispose
        other = Path(tempfile.mkdtemp())
        con2 = None
        w = None
        try:
            os.environ["MORV_DATA_DIR"] = str(other)
            from morv.infra.db.bootstrap import open_main_db
            con2 = open_main_db(other / "morv_tires.db")
            w = SetupWizard(con2)
            w._pick_mode("restore")
            self.assertEqual(w.order, ["choice", "restore"])
            w.next()
            w.next()
            self.assertIn("اختر ملف", w.notice.text())
            w.set_restore_file(str(src))
            self.assertIn("نسخة من", w.restore_info.text())
            w.restore_pw.setText("wrong-secret-11")
            w.next()
            self.assertIn("غير صحيح", w.notice.text())
            w.restore_pw.setText(self.rk)
            w.next()
            self.assertEqual(w.result_kind, "restore")
            self.assertEqual(w.restore_path, str(src))
            restore_path, restore_secret = w.restore_path, w.restore_secret
            dispose(w, self.app)
            w = None
            con2.close()
            con2 = None
            # the real swap, as the app does it
            backup.restore_file(other / "morv_tires.db", restore_path, secret=restore_secret)
            con2 = open_main_db(other / "morv_tires.db")
            from morv.infra import users
            self.assertEqual(users.login(con2, "admin", PW_LOGIN).display_name, "المدير")
        finally:
            if w is not None:
                dispose(w, self.app)
            if con2 is not None:
                con2.close()
            os.environ["MORV_DATA_DIR"] = str(self.tmp)
            shutil.rmtree(other, ignore_errors=True)
        del vault


class LoginTest(_Base):
    def test_login_dialog(self):
        from morv.infra import users
        from morv.ui.login import LoginDialog
        self.make_admin()
        k = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        users.set_active(self.con, self.admin, k.id, False)
        d = own_widget(self, LoginDialog(self.con))
        self.assertEqual(d.combo.count(), 1)
        self.assertIn("المدير", d.combo.itemText(0))
        d.password.setText("wrong")
        d.try_login()
        self.assertIn("غير صحيحة", d.notice.text())
        self.assertIsNone(d.user)
        d.password.setText(PW_LOGIN)
        d.try_login()
        self.assertEqual(d.user.username, "admin")


    def test_compact_login_keeps_the_form_and_visible_errors_in_both_themes(self):
        from unittest.mock import patch

        from PySide6.QtWidgets import QLabel
        from morv import VERSION
        from morv.infra import shop
        from morv.ui import theme
        from morv.ui.login import LoginDialog
        from tests.qt_app import wait_until

        self.make_admin()
        shop.save(self.con, self.admin, shop.Shop(name="مورف للإطارات والبطاريات", phone="01000000000"))
        theme.load_bundled_fonts()
        self.addCleanup(theme.apply, self.app)
        for dark in (False, True):
            with self.subTest(dark=dark):
                theme.apply(self.app, dark=dark)
                with patch("morv.infra.backup.health") as health:
                    dlg = own_widget(self, LoginDialog(self.con))
                    health.assert_not_called()
                dlg.show()
                self.assertTrue(wait_until(dlg.login_btn.isVisible))
                labels = [w.text() for w in dlg.findChildren(QLabel)]
                self.assertIn("مورف للإطارات والبطاريات", labels)
                self.assertNotIn("اختر المستخدم وأدخل كلمة المرور", labels)
                self.assertFalse(any("النسخ الاحتياطي" in t or f"v{VERSION}" in t for t in labels))
                self.assertEqual(dlg.width(), 440)
                self.assertLessEqual(dlg.height(), 360)
                self.assertLessEqual(dlg.height() - dlg.login_btn.geometry().bottom() - 1, 34)
                self.assertTrue(dlg.notice.isHidden())
                self.assertTrue(dlg.combo.isVisible() and dlg.password.isVisible() and dlg.login_btn.isEnabled())
                print(f"login dark={dark}: {dlg.width()}x{dlg.height()}", flush=True)
                dlg.password.setText("wrong")
                dlg.try_login()
                self.assertTrue(wait_until(lambda dlg=dlg: dlg.notice.isVisible()
                                           and dlg.rect().contains(dlg.login_btn.geometry())))
                self.assertIn("غير صحيحة", dlg.notice.text())
                self.assertIsNone(dlg.user)
                self.assertEqual(dlg.password.text(), "")
                self.assertEqual(dlg.width(), 440)
                self.assertTrue(dlg.rect().contains(dlg.notice.geometry()))
                self.assertGreater(dlg.login_btn.geometry().top(), dlg.notice.geometry().bottom())
                self.assertTrue(dlg.login_btn.isEnabled())
                print(f"login error dark={dark}: {dlg.width()}x{dlg.height()}", flush=True)
                dlg.password.setText(PW_LOGIN)
                dlg.try_login()
                self.assertEqual(dlg.user.id, self.admin.id)


def _ancestors(widget):
    while widget is not None:
        yield widget
        widget = widget.parentWidget()


class SettingsTest(_Base):
    def test_tabs_by_permission(self):
        from morv.infra import users
        from morv.ui.settings_page import SettingsPage
        self.make_admin()
        k = users.create_user(self.con, self.admin, "karim", "كريم", "Karim12345", "cashier")
        admin_page = own_widget(self, SettingsPage(self.session()))
        self.assertEqual(set(admin_page.destinations), {
            "shop", "printing", "whatsapp", "email", "internal_recipient", "item_fields", "partners", "opening", "tax", "sales_options",
            "users", "audit", "backup", "appearance", "shortcuts",
        })
        self.assertIsNone(admin_page.fields_tab)
        self.assertTrue(admin_page.open_page("item_fields"))
        self.assertIsNotNone(admin_page.fields_tab)
        p = own_widget(self, SettingsPage(self.session(k)))
        self.assertEqual(set(p.destinations), {"appearance", "shortcuts", "backup"})
        self.assertIsNone(p.shop_tab)                     # never sees shop data at all
        self.assertFalse(p.open_page("shop"))
        self.assertIsNone(p.printing_tab)
        self.assertFalse(p.open_page("printing"))
        self.assertFalse(p.open_page("whatsapp"))
        self.assertFalse(p.open_page("email"))
        users.set_permission(self.con, self.admin, k.id, "email.settings", True)
        granted = own_widget(self, SettingsPage(self.session(k)))
        self.assertNotIn("email", granted.destinations)
        self.assertNotIn("internal_recipient", granted.destinations)
        self.assertFalse(granted.open_page("internal_recipient"))
        self.assertFalse(granted.open_page("email"))
        self.assertTrue(p.open_page("backup"))
        self.assertFalse(p.backup_tab.restore_btn.isVisibleTo(p))
        self.assertFalse(p.backup_tab.pw_btn.isVisibleTo(p))      # the backup password is for a manager only
        self.assertFalse(p.backup_tab.usb_dir.isEnabled())
        self.assertTrue(p.backup_tab.backup_btn.isEnabled())

    def test_users_tab_grouped_permissions_and_current_discount_display(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel, QSpinBox
        from morv.ui import tokens
        from morv.core import security
        from morv.infra import users
        from morv.ui.settings_page import SettingsPage
        self.make_admin()
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        users.set_permission(self.con, self.admin, cashier.id, "sales.discount", True, 5)
        page = own_widget(self, SettingsPage(self.session()))
        self.assertTrue(page.open_page("users"))
        tab = page.users_tab
        before = users.audit_rows(self.con)
        self.assertEqual(set(tab.checks), set(security.PERMISSIONS))
        self.assertEqual(len(tab.permission_grid.cards), 4)
        self.assertTrue(tab.title.alignment() & Qt.AlignmentFlag.AlignRight)
        for box in tab.permission_grid.cards:
            self.assertEqual(box.layout().spacing(), tokens.LAYOUT["compact_card_spacing"])
        for key, check in tab.checks.items():
            self.assertEqual(check.text(), security.PERMISSIONS[key])
            self.assertEqual(sum(card.isAncestorOf(check) for card in tab.permission_grid.cards), 1)
        labels = [label.text() for label in tab.findChildren(QLabel)]
        self.assertFalse(any("كل عملية حساسة" in label for label in labels))
        self.assertFalse(any("المدير يملكها" in label for label in labels))
        tab.reload(self.admin.id)
        self.assertEqual(tab.discount_cap.text(), "غير محدود")
        self.assertEqual(tab.discount_cap.buttonSymbols(), QSpinBox.ButtonSymbols.NoButtons)
        self.assertFalse(tab.discount_cap.isEnabled())
        self.assertTrue(all(check.isChecked() and not check.isEnabled() for check in tab.checks.values()))
        tab.reload(cashier.id)
        self.assertEqual(tab.discount_cap.specialValueText(), "")
        self.assertEqual(tab.discount_cap.value(), 5)
        self.assertEqual(tab.discount_cap.buttonSymbols(), QSpinBox.ButtonSymbols.UpDownArrows)
        self.assertTrue(tab.discount_cap.isEnabled())
        self.assertTrue(tab.checks["sales.discount"].isChecked())
        self.assertEqual(users.audit_rows(self.con), before)

    def test_permissions_scroll_so_the_action_buttons_stay_visible(self):
        from PySide6.QtWidgets import QScrollArea
        from morv.ui.settings_page import SettingsPage
        self.make_admin()
        page = own_widget(self, SettingsPage(self.session()))
        self.assertTrue(page.open_page("users"))
        tab = page.users_tab
        box = next(iter(tab.checks.values())).parentWidget()
        self.assertTrue(any(isinstance(w, QScrollArea) for w in _ancestors(box)))
        self.assertFalse(any(isinstance(w, QScrollArea) for w in _ancestors(tab.pw_btn)))

    def test_users_tab_actions(self):
        from morv.infra import users
        from morv.ui.settings_page import NewUserDialog, SettingsPage
        self.make_admin()
        page = own_widget(self, SettingsPage(self.session()))
        self.assertTrue(page.open_page("users"))
        tab = page.users_tab
        dlg = own_widget(self, NewUserDialog(self.session()))
        dlg.name.setText("كريم")
        dlg.username.setText("karim")
        dlg.password.setText("Karim12345")
        dlg.save()
        self.assertIsNotNone(dlg.created)
        tab.reload(dlg.created.id)
        self.assertEqual(tab.current.username, "karim")
        tab.checks["backup.restore"].setChecked(True)
        # A new account holds a temporary password, so only its saved grants are visible until it changes it
        self.assertIn("backup.restore", users.configured_permissions(self.con, dlg.created))
        permission = tab.checks["whatsapp.communicate"]
        self.assertFalse(permission.isChecked())
        before = users.configured_permissions(self.con, dlg.created)
        permission.setChecked(True)
        self.assertEqual(users.configured_permissions(self.con, dlg.created), before | {"whatsapp.communicate"})
        permission.setChecked(False)
        self.assertEqual(users.configured_permissions(self.con, dlg.created), before)
        tab.reload(self.admin.id)
        self.assertTrue(permission.isChecked())
        self.assertFalse(permission.isEnabled())
        tab.role.setCurrentIndex(1)               # turning the last manager into a cashier
        self.assertIn("مدير واحد", tab.notice.text())
        self.assertEqual(users.get_user(self.con, self.admin.id).role, "manager")

    def test_backup_tab(self):
        from morv.ui.settings_page import SettingsPage
        self.make_admin()
        page = own_widget(self, SettingsPage(self.session()))
        self.assertTrue(page.open_page("backup"))
        tab = page.backup_tab
        self.assertEqual(tab.model.rowCount(), 0)
        tab.backup_now()
        self.assertEqual(tab.model.rowCount(), 1)
        self.assertIn("تمت النسخة", tab.notice.text())
        # selectRow on a hidden RTL table picks a padding-width column and fails; select through the model
        from PySide6.QtCore import QItemSelectionModel
        flags = QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows
        tab.view.selectionModel().setCurrentIndex(tab.model.index(0, 0), flags)
        tab.test_selected()
        self.assertIn("نجح", tab.notice.text())
        self.assertNotEqual(tab.stat_test[1].text(), "لم يُجرَ بعد")

    def test_existing_backup_tab_refuses_usb_save_after_self_demotion(self):
        from unittest.mock import patch
        from morv.infra import settings, users
        from morv.ui.settings_page import BackupTab
        self.make_admin()
        users.create_user(self.con, self.admin, "boss2", "Second manager", "Boss12345", "manager")
        tab = own_widget(self, BackupTab(self.session()))
        self.assertTrue(tab.usb_dir.isEnabled())
        before = settings.get(self.con, "backup.usb_dir")
        users.set_role(self.con, self.admin, self.admin.id, "cashier")
        self.assertFalse(users.is_active_manager(self.con, self.admin))
        audit_before = users.audit_rows(self.con)
        tab.usb_dir.setText(str(self.tmp / "fake-usb"))
        with patch("morv.ui.settings_page.backup.same_drive_as_data", return_value=False):
            tab.save_usb()
        self.assertEqual(settings.get(self.con, "backup.usb_dir"), before)
        self.assertEqual(users.audit_rows(self.con), audit_before)

    def test_existing_backup_tab_refuses_key_actions_after_demotion(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QDialog
        from morv.infra import users
        from morv.ui.settings_page import BackupTab
        self.make_admin()
        second = users.create_user(self.con, self.admin, "boss2", "Second manager", "Boss12345", "manager")
        tab = own_widget(self, BackupTab(self.session()))
        users.set_role(self.con, second, self.admin.id, "cashier")
        audit_before = users.audit_rows(self.con)
        for action, target in ((tab.change_password, "change_backup_password"),
                               (tab.new_recovery_key, "regenerate_recovery_key")):
            with (
                self.subTest(action=target),
                patch("morv.ui.settings_page.SecretDialog") as dialog,
                patch("morv.ui.settings_page.ShowKeyDialog"),
                patch("morv.ui.settings_page.backup." + target) as operation,
            ):
                dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
                dialog.return_value.secret = PW_BACKUP
                dialog.return_value.new_secret = "FakeNewSecret2026"
                action()
                operation.assert_not_called()
        self.assertEqual(users.audit_rows(self.con), audit_before)

    def _fail_audit(self, action):
        """Make the audit line of one action fail, as a full disk would."""
        self.con.execute(
            "CREATE TEMP TRIGGER fail_audit BEFORE INSERT ON audit_log "
            f"WHEN NEW.action = '{action}' BEGIN SELECT RAISE(ABORT, 'simulated audit failure'); END")

    def _run_key_action(self, action, *, secret=PW_BACKUP, new_secret=""):
        """Run one key action with its dialog answered; returns the mock of the key dialog."""
        import sqlite3
        from unittest.mock import patch
        from PySide6.QtWidgets import QDialog
        with (
            patch("morv.ui.settings_page.SecretDialog") as dialog,
            patch("morv.ui.settings_page.ShowKeyDialog") as shown,
        ):
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.secret = secret
            dialog.return_value.new_secret = new_secret
            try:
                action()
            except sqlite3.Error:
                pass   # the screen does not report storage errors yet (a3-4); the stored state is the point
        return shown

    def test_a_failed_audit_line_leaves_the_recovery_key_unchanged(self):
        import json
        from morv.infra import settings, users, vault
        from morv.ui.settings_page import BackupTab
        self.make_admin()
        tab = own_widget(self, BackupTab(self.session()))
        before, audit_before = settings.get(self.con, "backup.keyring"), users.audit_rows(self.con)
        self._fail_audit("backup.recovery_key")
        shown = self._run_key_action(tab.new_recovery_key)
        shown.assert_not_called()
        self.assertEqual(settings.get(self.con, "backup.keyring"), before)
        vault.unlock(json.loads(settings.get(self.con, "backup.keyring")), self.rk)   # the printed key still works
        self.assertEqual(users.audit_rows(self.con), audit_before)

    def test_a_failed_audit_line_leaves_the_backup_password_unchanged(self):
        import json
        from morv.infra import settings, users, vault
        from morv.ui.settings_page import BackupTab
        self.make_admin()
        tab = own_widget(self, BackupTab(self.session()))
        before, audit_before = settings.get(self.con, "backup.keyring"), users.audit_rows(self.con)
        self._fail_audit("backup.password")
        self._run_key_action(tab.change_password, new_secret="FakeNewSecret2026")
        self.assertEqual(settings.get(self.con, "backup.keyring"), before)
        ring = json.loads(settings.get(self.con, "backup.keyring"))
        vault.unlock(ring, PW_BACKUP)
        with self.assertRaises(vault.VaultError):
            vault.unlock(ring, "FakeNewSecret2026")
        self.assertEqual(users.audit_rows(self.con), audit_before)

    def test_a_failed_audit_line_leaves_the_keyring_unlinked(self):
        import json
        from morv.infra import settings, users
        from morv.ui.settings_page import BackupTab
        self.make_admin()
        ring = json.loads(settings.get(self.con, "backup.keyring"))
        ring.pop("fp")   # an old keyring without its fingerprint: relinking is what adds it
        settings.put(self.con, "backup.keyring", json.dumps(ring))
        tab = own_widget(self, BackupTab(self.session()))
        before, audit_before = settings.get(self.con, "backup.keyring"), users.audit_rows(self.con)
        self._fail_audit("backup.relink")
        self._run_key_action(tab.relink)
        self.assertEqual(settings.get(self.con, "backup.keyring"), before)
        self.assertEqual(users.audit_rows(self.con), audit_before)

    def test_a_failed_audit_line_leaves_the_usb_folder_unchanged(self):
        import sqlite3
        from unittest.mock import patch
        from morv.infra import settings, users
        from morv.ui.settings_page import BackupTab
        self.make_admin()
        tab = own_widget(self, BackupTab(self.session()))
        audit_before = users.audit_rows(self.con)
        self._fail_audit("settings.usb")
        tab.usb_dir.setText(str(self.tmp / "fake-usb"))
        with patch("morv.ui.settings_page.backup.same_drive_as_data", return_value=False):
            try:
                tab.save_usb()
            except sqlite3.Error:
                pass
        self.assertEqual(settings.get(self.con, "backup.usb_dir", ""), "")
        self.assertEqual(users.audit_rows(self.con), audit_before)

    def test_backup_key_actions_each_write_their_audit_line(self):
        import json
        from unittest.mock import patch
        from morv.infra import settings, vault
        from morv.ui.settings_page import BackupTab
        self.make_admin()
        tab = own_widget(self, BackupTab(self.session()))

        def lines(action):
            return self.con.execute("SELECT username, detail FROM audit_log WHERE action=?", (action,)).fetchall()

        def ring():
            return json.loads(settings.get(self.con, "backup.keyring"))

        self._run_key_action(tab.change_password, new_secret="FakeNewSecret2026")
        vault.unlock(ring(), "FakeNewSecret2026")
        self.assertEqual(lines("backup.password"), [("admin", None)])
        shown = self._run_key_action(tab.new_recovery_key, secret="FakeNewSecret2026")
        new_key = shown.call_args.args[0]
        vault.unlock(ring(), new_key)
        with self.assertRaises(vault.VaultError):
            vault.unlock(ring(), self.rk)
        self.assertEqual(lines("backup.recovery_key"), [("admin", None)])
        self._run_key_action(tab.relink, secret="FakeNewSecret2026")
        self.assertEqual(lines("backup.relink"), [("admin", None)])
        folder = str(self.tmp / "fake-usb")
        tab.usb_dir.setText(folder)
        with patch("morv.ui.settings_page.backup.same_drive_as_data", return_value=False):
            tab.save_usb()
        self.assertEqual(settings.get(self.con, "backup.usb_dir"), folder)
        self.assertEqual(lines("settings.usb"), [("admin", folder)])

    def test_existing_backup_tab_refuses_revoked_restore(self):
        from datetime import datetime
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from PySide6.QtWidgets import QDialog
        from morv.infra import users
        from morv.ui.settings_page import BackupTab
        self.make_admin()
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        users.set_permission(self.con, self.admin, cashier.id, "backup.restore", True)
        session = self.session(cashier)
        session.on_restore = Mock()
        tab = own_widget(self, BackupTab(session))
        fake = SimpleNamespace(path=self.tmp / "never-restore.morvbak", at=datetime.now())
        users.set_permission(self.con, self.admin, cashier.id, "backup.restore", False)
        self.assertFalse(session.can("backup.restore"))
        audit_before = users.audit_rows(self.con)
        with patch.object(tab, "_selected", return_value=fake), patch(
            "morv.ui.settings_page.RestoreConfirmDialog"
        ) as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.secret = None
            tab.restore_selected()
        session.on_restore.assert_not_called()
        self.assertEqual(users.audit_rows(self.con), audit_before)

    def test_backup_restore_rechecks_permission_after_confirmation(self):
        from datetime import datetime
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from PySide6.QtWidgets import QDialog
        from morv.infra import users
        from morv.ui.settings_page import BackupTab
        self.make_admin()
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        users.set_permission(self.con, self.admin, cashier.id, "backup.restore", True)
        session = self.session(cashier)
        session.on_restore = Mock()
        tab = own_widget(self, BackupTab(session))
        fake = SimpleNamespace(path=self.tmp / "never-restore.morvbak", at=datetime.now())

        def confirm_and_revoke():
            users.set_permission(self.con, self.admin, cashier.id, "backup.restore", False)
            return QDialog.DialogCode.Accepted

        with patch.object(tab, "_selected", return_value=fake), patch(
            "morv.ui.settings_page.RestoreConfirmDialog"
        ) as dialog:
            dialog.return_value.secret = None
            dialog.return_value.exec.side_effect = confirm_and_revoke
            tab.restore_selected()
        self.assertFalse(session.can("backup.restore"))
        session.on_restore.assert_not_called()

    def test_backup_restore_keeps_delegated_permission(self):
        from datetime import datetime
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from PySide6.QtWidgets import QDialog
        from morv.infra import users
        from morv.ui.settings_page import BackupTab
        self.make_admin()
        cashier = users.create_user(self.con, self.admin, "cashier", "Cashier", "Cash12345", "cashier")
        users.set_permission(self.con, self.admin, cashier.id, "backup.restore", True)
        session = self.session(cashier)
        session.on_restore = Mock()
        tab = own_widget(self, BackupTab(session))
        fake = SimpleNamespace(path=self.tmp / "never-restore.morvbak", at=datetime.now())
        with patch.object(tab, "_selected", return_value=fake), patch(
            "morv.ui.settings_page.RestoreConfirmDialog"
        ) as dialog:
            dialog.return_value.secret = None
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            tab.restore_selected()
        session.on_restore.assert_called_once_with(str(fake.path), None)

    def test_shop_tab_save(self):
        from morv.infra import shop
        from morv.ui.settings_page import SettingsPage
        self.make_admin()
        page = own_widget(self, SettingsPage(self.session()))
        self.assertTrue(page.open_page("shop"))
        tab = page.shop_tab
        tab.phone.setText("123")
        tab.save()
        self.assertIn("الهاتف", tab.notice.text())
        tab.phone.setText("01111111111")
        tab.address.setText("0")
        tab.save()
        self.assertIn("العنوان", tab.notice.text())
        tab.address.setText("")
        tab.save()
        self.assertEqual(shop.load(self.con).phone, "01111111111")


class AppearanceTest(_Base):
    def test_font_applies_and_persists(self):
        from morv.infra import settings
        from morv.ui import theme
        from morv.ui.shell import MainWindow
        self.make_admin()
        self.assertIn("IBM Plex Sans Arabic", theme.available_fonts())
        self.assertIn("Cairo", theme.available_fonts())
        w = own_widget(self, MainWindow(self.session(), self.app))
        w.health_timer.stop()
        w.set_font("Cairo", 16)
        self.assertEqual(self.app.font().pixelSize(), 16)
        self.assertEqual(self.app.font().family(), "Cairo")
        self.assertEqual(settings.get(self.con, "ui.font_size"), "16")
        w2 = own_widget(self, MainWindow(self.session(), self.app))
        w2.health_timer.stop()
        self.assertEqual(self.app.font().family(), "Cairo")
        w.set_font(theme.DEFAULT_FONT, theme.DEFAULT_SIZE)


class ShellHealthTest(_Base):
    def test_pill_and_open_backup(self):
        from morv.infra import backup
        from morv.ui.shell import MainWindow
        self.make_admin()
        w = own_widget(self, MainWindow(self.session(), self.app))
        w.health_timer.stop()
        self.assertEqual(w.backup_led.level, "danger")
        backup.run_scheduled(self.con)
        w.refresh_health()
        # A local copy alone leaves the shop one disk failure away from losing everything
        self.assertEqual(w.backup_led.level, "warn")
        self.assertIn("خارج الجهاز", w.backup_led.toolTip())
        w.open_backup()
        self.assertEqual(w.title.text(), "الإعدادات")
        page = w.pages["settings"]
        self.assertEqual(page.current_key, "backup")
        self.assertIs(page.stack.currentWidget(), page.backup_tab)


if __name__ == "__main__":
    unittest.main()


@require_qt()
class LoginEnterTest(_Base):
    def setUp(self):
        super().setUp()
        from morv.ui.login import LoginDialog
        self.make_admin()
        self.dialog = own_widget(self, LoginDialog(self.con))
        self.dialog.show()
        self.dialog.activateWindow()
        self.app.processEvents()

    def failed_attempts(self):
        return self.con.execute("SELECT count(*) FROM audit_log WHERE action='login.failed'").fetchone()[0]

    def type_and_press_enter(self, password):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        edit = self.dialog.password.edit
        edit.setFocus()
        edit.clear()
        QTest.keyClicks(edit, password)
        QTest.keyClick(edit, Qt.Key.Key_Return)
        self.app.processEvents()

    def test_one_enter_with_a_wrong_password_is_one_failed_attempt(self):
        for _ in range(2):
            before = self.failed_attempts()
            self.type_and_press_enter("wrongpass1")
            self.assertEqual(self.failed_attempts() - before, 1)
        self.assertIn("غير صحيحة", self.dialog.notice.text())

    def test_the_account_is_locked_on_the_fifth_wrong_enter_not_the_third(self):
        for _ in range(4):
            self.type_and_press_enter("wrongpass1")
        self.assertIn("غير صحيحة", self.dialog.notice.text())
        self.type_and_press_enter("wrongpass1")
        self.assertIn("تم إيقاف الدخول", self.dialog.notice.text())

    def test_enter_with_the_right_password_logs_in_once(self):
        self.type_and_press_enter(PW_LOGIN)
        self.assertEqual(self.dialog.user.username, "admin")
        self.assertEqual(self.failed_attempts(), 0)
