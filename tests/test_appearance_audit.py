"""Logo and appearance changes leave an audit line in the same transaction, without files or paths."""
import errno
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from morv.infra import paths, settings, shop, users
from morv.infra.db.bootstrap import open_main_db
from tests.qt_app import get_app, require_qt


class _Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.dir)
        self.con = open_main_db(self.dir / "m.db")
        self.admin = users.create_user(self.con, None, "admin", "Admin", "Admin12345", "manager")
        self.private = self.dir / "private-folder" / "my-secret-logo.png"
        self.private.parent.mkdir()
        self.private.write_bytes(b"LOGO-BYTES-ONE")

    def tearDown(self):
        self.con.close()
        os.environ.pop("MORV_DATA_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def lines(self, action):
        return [r[0] for r in self.con.execute("SELECT detail FROM audit_log WHERE action=? ORDER BY id", (action,))]

    def fail_audit(self, action):
        self.con.execute("CREATE TEMP TRIGGER fail_audit BEFORE INSERT ON audit_log "
                         f"WHEN NEW.action = '{action}' BEGIN SELECT RAISE(ABORT, 'simulated audit failure'); END")

    def logo(self):
        return paths.data_dir() / shop.LOGO_FILE

    def leftovers(self):
        return sorted(p.name for p in paths.data_dir().iterdir() if "logo" in p.name and p != self.logo())


class LogoAuditTest(_Base):
    def test_saving_and_removing_the_logo_are_audited_without_the_file_or_its_path(self):
        shop.save_logo(self.con, self.admin, self.private)
        self.assertEqual(self.logo().read_bytes(), b"LOGO-BYTES-ONE")
        self.assertEqual(self.lines("shop.logo"), ["تغيير الشعار"])
        shop.remove_logo(self.con, self.admin)
        self.assertFalse(self.logo().exists())
        self.assertEqual(self.lines("shop.logo"), ["تغيير الشعار", "إزالة الشعار"])
        stored = " ".join(str(v) for row in self.con.execute("SELECT * FROM audit_log WHERE action='shop.logo'")
                          for v in row)
        for private in ("my-secret-logo", "private-folder", "LOGO-BYTES"):
            self.assertNotIn(private, stored)
        self.assertEqual(self.leftovers(), [])

    def test_removing_when_there_is_no_logo_writes_nothing(self):
        shop.remove_logo(self.con, self.admin)
        self.assertEqual(self.lines("shop.logo"), [])

    def test_a_failed_audit_line_keeps_the_old_logo_and_leaves_no_temp_file(self):
        shop.save_logo(self.con, self.admin, self.private)
        self.private.write_bytes(b"LOGO-BYTES-TWO")
        self.fail_audit("shop.logo")
        with self.assertRaises(sqlite3.Error):
            shop.save_logo(self.con, self.admin, self.private)
        self.assertEqual(self.logo().read_bytes(), b"LOGO-BYTES-ONE")
        with self.assertRaises(sqlite3.Error):
            shop.remove_logo(self.con, self.admin)
        self.assertEqual(self.logo().read_bytes(), b"LOGO-BYTES-ONE")
        self.assertEqual(self.lines("shop.logo"), ["تغيير الشعار"])
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_copy_writes_no_audit_line(self):
        with self.assertRaises(OSError):
            shop.save_logo(self.con, self.admin, self.dir / "missing.png")
        self.assertEqual(self.lines("shop.logo"), [])
        self.assertEqual(self.leftovers(), [])

    def test_a_user_without_the_settings_right_changes_nothing(self):
        clerk = users.create_user(self.con, self.admin, "clerk", "Clerk", "Clerk12345", "cashier")
        with self.assertRaises(shop.ShopError):
            shop.save_logo(self.con, clerk, self.private)
        self.assertFalse(self.logo().exists())
        shop.save_logo(self.con, self.admin, self.private)
        with self.assertRaises(shop.ShopError):
            shop.remove_logo(self.con, clerk)
        self.assertTrue(self.logo().exists())
        self.assertEqual(self.lines("shop.logo"), ["تغيير الشعار"])


class _CommitFails:
    """A connection whose COMMIT fails once the work inside the transaction is done."""

    def __init__(self, con):
        self._con = con

    def __getattr__(self, name):
        return getattr(self._con, name)

    def execute(self, sql, *args):
        if sql == "COMMIT":
            raise sqlite3.OperationalError("simulated commit failure")
        return self._con.execute(sql, *args)


class LogoSwapFailureTest(_Base):
    def fail_replace(self, name):
        real = Path.replace

        def replace(path, target):
            if path.name == name:
                raise PermissionError(errno.EACCES, "The process cannot access the file")
            return real(path, target)

        return patch.object(Path, "replace", replace)

    def test_a_failed_swap_of_the_new_logo_records_no_audit_line_and_keeps_the_old_file(self):
        shop.save_logo(self.con, self.admin, self.private)
        self.private.write_bytes(b"LOGO-BYTES-TWO")
        with self.fail_replace(shop.LOGO_FILE + ".new"), self.assertRaises(OSError):
            shop.save_logo(self.con, self.admin, self.private)
        self.assertEqual(self.logo().read_bytes(), b"LOGO-BYTES-ONE")
        self.assertEqual(self.lines("shop.logo"), ["تغيير الشعار"])
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_swap_of_the_first_logo_records_no_audit_line(self):
        with self.fail_replace(shop.LOGO_FILE + ".new"), self.assertRaises(OSError):
            shop.save_logo(self.con, self.admin, self.private)
        self.assertFalse(self.logo().exists())
        self.assertEqual(self.lines("shop.logo"), [])
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_commit_puts_the_old_logo_back_and_records_nothing(self):
        shop.save_logo(self.con, self.admin, self.private)
        self.private.write_bytes(b"LOGO-BYTES-TWO")
        with self.assertRaises(sqlite3.OperationalError):
            shop.save_logo(_CommitFails(self.con), self.admin, self.private)
        self.assertEqual(self.logo().read_bytes(), b"LOGO-BYTES-ONE")
        self.assertEqual(self.lines("shop.logo"), ["تغيير الشعار"])
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_commit_of_the_first_logo_leaves_no_logo(self):
        with self.assertRaises(sqlite3.OperationalError):
            shop.save_logo(_CommitFails(self.con), self.admin, self.private)
        self.assertFalse(self.logo().exists())
        self.assertEqual(self.lines("shop.logo"), [])
        self.assertEqual(self.leftovers(), [])

    def test_a_logo_that_is_saved_replaces_the_old_one_and_leaves_nothing_behind(self):
        shop.save_logo(self.con, self.admin, self.private)
        self.private.write_bytes(b"LOGO-BYTES-TWO")
        shop.save_logo(self.con, self.admin, self.private)
        self.assertEqual(self.logo().read_bytes(), b"LOGO-BYTES-TWO")
        self.assertEqual(self.lines("shop.logo"), ["تغيير الشعار", "تغيير الشعار"])
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_removal_records_no_audit_line_and_keeps_the_logo(self):
        shop.save_logo(self.con, self.admin, self.private)
        with self.fail_replace(shop.LOGO_FILE), self.assertRaises(OSError):
            shop.remove_logo(self.con, self.admin)
        self.assertEqual(self.logo().read_bytes(), b"LOGO-BYTES-ONE")
        self.assertEqual(self.lines("shop.logo"), ["تغيير الشعار"])
        self.assertEqual(self.leftovers(), [])

    def test_a_failed_commit_of_a_removal_puts_the_logo_back(self):
        shop.save_logo(self.con, self.admin, self.private)
        with self.assertRaises(sqlite3.OperationalError):
            shop.remove_logo(_CommitFails(self.con), self.admin)
        self.assertEqual(self.logo().read_bytes(), b"LOGO-BYTES-ONE")
        self.assertEqual(self.lines("shop.logo"), ["تغيير الشعار"])
        self.assertEqual(self.leftovers(), [])


class PreferenceAuditTest(_Base):
    def test_a_changed_preference_is_audited_with_old_and_new_value_only(self):
        settings.put_preference(self.con, "ui.theme", "dark", by=self.admin)
        settings.put_preference(self.con, "ui.theme", "light", by=self.admin)
        settings.put_preference(self.con, "ui.font_size", "14", by=self.admin)
        self.assertEqual(self.lines("ui.preference"), ["ui.theme - → dark", "ui.theme dark → light",
                                                       "ui.font_size - → 14"])

    def test_an_unchanged_preference_writes_nothing(self):
        settings.put_preference(self.con, "ui.theme", "dark", by=self.admin)
        settings.put_preference(self.con, "ui.theme", "dark", by=self.admin)
        self.assertEqual(self.lines("ui.preference"), ["ui.theme - → dark"])

    def test_without_a_user_the_preference_is_saved_unaudited(self):
        settings.put_preference(self.con, "ui.theme", "dark")
        self.assertEqual(settings.get(self.con, "ui.theme"), "dark")
        self.assertEqual(self.lines("ui.preference"), [])

    def test_a_failed_audit_line_rolls_the_preference_back(self):
        self.fail_audit("ui.preference")
        with self.assertRaises(sqlite3.Error):
            settings.put_preference(self.con, "ui.theme", "dark", by=self.admin)
        self.assertEqual(settings.get(self.con, "ui.theme", "light"), "light")
        self.assertFalse(self.con.in_transaction)

    def test_an_unknown_key_is_still_refused(self):
        with self.assertRaises(ValueError):
            settings.put_preference(self.con, "tax.enabled", "0", by=self.admin)


@require_qt()
class ShellPreferenceAuditTest(_Base):
    def test_toggling_theme_and_sidebar_in_the_window_is_audited(self):
        from morv.ui.session import Session
        from morv.ui.shell import MainWindow
        from morv.ui.widgets import dispose
        app = get_app()
        win = MainWindow(Session(self.con, self.admin), app)
        self.addCleanup(dispose, win, app)
        with patch.object(win, "_refresh_icons"):
            win.toggle_theme()
            win.toggle_theme()
            win.toggle_sidebar()
        details = self.lines("ui.preference")
        self.assertEqual([d.split()[0] for d in details], ["ui.theme", "ui.theme", "ui.sidebar_collapsed"])
        self.assertEqual(sum("admin" in d for d in details), 0)
