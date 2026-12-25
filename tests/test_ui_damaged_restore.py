"""The restore dialog shown before login for a damaged shop database, and the start-up that shows it."""
import json
import os
import subprocess
import sys
from pathlib import Path

from morv.infra import backup, keystore
from tests.qt_app import get_app, own_widget, require_qt
from tests.test_backup_crypto import PW
from tests.test_restore_damaged_database import DamagedRestoreBase

ROOT = Path(__file__).resolve().parent.parent

CHILD = """
import json, os, sys, threading
from PySide6.QtWidgets import QDialog
from morv.app import main as app_main
from morv.ui import damaged_restore

scenario, secret = sys.argv[1], sys.argv[2]
launched, seen = [], []
app_main._relaunch = lambda: launched.append(1)
threading.Timer(100, lambda: os._exit(9)).start()


def scripted(dialog):
    seen.append(dialog.model.rowCount())
    if scenario == "restore":
        dialog.secret.edit.setText(secret)
        dialog.restore_btn.click()
        return QDialog.DialogCode.Accepted if dialog.kept else QDialog.DialogCode.Rejected
    return QDialog.DialogCode.Rejected


damaged_restore.DamagedRestoreDialog.exec = scripted
code = app_main.main(["morv"])
print("EV " + json.dumps({"code": code, "relaunched": len(launched), "shown": len(seen), "rows": seen}), flush=True)
os._exit(code)
"""


@require_qt()
class DamagedRestoreDialogTest(DamagedRestoreBase):
    def setUp(self):
        super().setUp()
        self.app = get_app()
        self.damage_header()

    def dialog(self):
        from morv.ui.damaged_restore import DamagedRestoreDialog
        return own_widget(self, DamagedRestoreDialog(self.live, "تالف"))

    def test_it_lists_the_copies_and_preselects_the_newest(self):
        dlg = self.dialog()
        self.assertEqual(1, dlg.model.rowCount())
        self.assertEqual(self.source, dlg.selected_path())
        from morv.core.text import ltr
        from morv.infra import vault
        created = vault.read_header(self.source)["created_at"]
        self.assertIn(ltr(self.source.name), dlg.chosen.text(), "the file name keeps its direction")
        self.assertIn(ltr(created), dlg.chosen.text(), "so does the date")

    def test_a_wrong_secret_is_explained_and_nothing_changes(self):
        before = self.snapshot()
        dlg = self.dialog()
        dlg.secret.edit.setText("Wrong-Password-1")
        dlg.restore_btn.click()
        self.assertIsNone(dlg.kept)
        self.assertIn("لم يتغيّر شيء", dlg.notice.text())
        self.assertEqual(before, self.snapshot())
        self.assertIsNotNone(backup.database_damage(self.live))

    def test_an_empty_secret_for_an_encrypted_copy_is_asked_for_before_anything_runs(self):
        dlg = self.dialog()
        dlg.restore_btn.click()
        self.assertIn("اكتب كلمة مرور", dlg.notice.text())
        self.assertEqual([], list((self.dir / "backups").glob("damaged_*")))

    def test_the_right_secret_restores_and_keeps_the_damaged_file(self):
        damaged = self.live.read_bytes()
        dlg = self.dialog()
        dlg.secret.edit.setText(PW)
        dlg.restore_btn.click()
        self.assertEqual(damaged, dlg.kept.read_bytes())
        self.assertEqual(["Fake Before"], self.customers())
        self.assertEqual("", dlg.secret.text(), "the secret is not kept")

    def test_only_encrypted_copies_are_listed_and_a_plain_one_is_refused_in_plain_words(self):
        from morv.infra import vault
        plain = self.dir / "backups" / "morv_tires_20261224_090000_000001_manual.db"
        vault.open_vault(self.source, plain, secret=PW)
        dlg = self.dialog()
        self.assertTrue(all(b.encrypted for b in dlg.model.items))
        self.assertNotIn(plain, [b.path for b in dlg.model.items])
        dlg.picked = plain
        before = self.snapshot()
        dlg.secret.edit.setText(PW)
        dlg.restore_btn.click()
        self.assertIn("المشفّرة", dlg.notice.text())
        self.assertIsNone(dlg.kept)
        self.assertEqual(before, self.snapshot())

    def test_an_unmatched_identity_shows_a_warning_and_needs_a_second_explicit_click(self):
        keystore.forget_dek()
        dlg = self.dialog()
        dlg.secret.edit.setText(PW)
        before = self.snapshot()
        dlg.restore_btn.click()
        self.assertFalse(dlg.identity_warning.isHidden())
        self.assertIn("تعذّر التأكد", dlg.identity_warning.text())
        self.assertEqual(dlg.CONFIRM_TEXT, dlg.restore_btn.text())
        self.assertIsNone(dlg.kept)
        self.assertEqual(before, self.snapshot())
        dlg.restore_btn.click()
        self.assertIsNotNone(dlg.kept)
        self.assertEqual(["Fake Before"], self.customers())

    def test_changing_the_secret_or_the_copy_withdraws_the_confirmation(self):
        keystore.forget_dek()
        dlg = self.dialog()
        dlg.secret.edit.setText(PW)
        dlg.restore_btn.click()
        dlg.secret.edit.setText(PW + "x")
        self.assertTrue(dlg.identity_warning.isHidden())
        self.assertEqual(dlg.RESTORE_TEXT, dlg.restore_btn.text())
        dlg.secret.edit.setText(PW)
        dlg.restore_btn.click()
        self.assertEqual(dlg.CONFIRM_TEXT, dlg.restore_btn.text())

    def test_a_wrong_secret_never_reaches_the_identity_warning(self):
        keystore.forget_dek()
        dlg = self.dialog()
        dlg.secret.edit.setText("Wrong-Pass-123")
        before = self.snapshot()
        dlg.restore_btn.click()
        self.assertTrue(dlg.identity_warning.isHidden())
        self.assertEqual(dlg.RESTORE_TEXT, dlg.restore_btn.text())
        self.assertIsNone(dlg.kept)
        self.assertEqual(before, self.snapshot())

    def test_a_matched_identity_shows_no_warning_and_restores_in_one_click(self):
        dlg = self.dialog()
        dlg.secret.edit.setText(PW)
        dlg.restore_btn.click()
        self.assertTrue(dlg.identity_warning.isHidden())
        self.assertIsNotNone(dlg.kept)

    def test_a_copy_picked_from_a_file_is_used_instead_of_the_list(self):
        dlg = self.dialog()
        other = self.dir / "from-flash.mtb"
        other.write_bytes(self.source.read_bytes())
        dlg.picked = other
        self.assertEqual(other, dlg.selected_path())


@require_qt()
class DamagedStartupTest(DamagedRestoreBase):
    def start(self, scenario, secret=""):
        env = dict(os.environ, MORV_DATA_DIR=str(self.dir), QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
        done = subprocess.run([sys.executable, "-B", "-c", CHILD, scenario, secret], cwd=ROOT, env=env,
                              capture_output=True, encoding="utf-8", errors="replace", timeout=120)
        events = [json.loads(line[3:]) for line in done.stdout.splitlines() if line.startswith("EV ")]
        self.assertTrue(events, done.stderr[-1500:])
        return events[0]

    def test_a_damaged_file_shows_the_restore_before_any_login_and_starts_again_after_it(self):
        for damage in (self.damage_header, self.damage_page):
            with self.subTest(damage=damage.__name__):
                damage()
                event = self.start("restore", PW)
                self.assertEqual({"code": 0, "relaunched": 1, "shown": 1, "rows": [1]}, event)
                self.assertEqual(["Fake Before"], self.customers())
                self.assertIsNone(backup.database_damage(self.live))
                for p in (self.dir / "backups").glob("damaged_*"):
                    p.unlink()
                if damage is self.damage_header:
                    from morv.infra import vault
                    vault.open_vault(self.source, self.live, secret=PW)

    def test_closing_the_dialog_ends_the_program_and_leaves_the_damaged_file_alone(self):
        self.damage_header()
        before = self.snapshot()
        event = self.start("close")
        self.assertEqual({"code": 1, "relaunched": 0, "shown": 1, "rows": [1]}, event)
        self.assertEqual(before, self.snapshot())

    def test_a_whole_database_never_shows_the_dialog(self):
        self.assertIsNone(backup.database_damage(self.live))
        done = subprocess.run(
            [sys.executable, "-B", "-c", "from morv.infra import backup; import sys; "
             "sys.exit(0 if backup.database_damage(sys.argv[1]) is None else 3)", str(self.live)],
            cwd=ROOT, capture_output=True, timeout=60)
        self.assertEqual(0, done.returncode)
        self.assertEqual(self.device_key, keystore.load_dek())


UNREADABLE_CHILD = """
import json, os, sys, threading
from morv.app import main as app_main
from morv.ui import widgets

said = []
widgets.info = lambda *a, **k: said.append(str(a[2]))
threading.Timer(100, lambda: os._exit(9)).start()
code = app_main.main(["morv"])
print("EV " + json.dumps({"code": code, "said": said}, ensure_ascii=False), flush=True)
os._exit(code)
"""


@require_qt()
class UnreadableIntentStartupTest(DamagedRestoreBase):
    def test_a_marker_that_cannot_be_read_ends_start_up_with_a_message_and_opens_nothing(self):
        backup._intent_path(self.live).write_text("{broken", encoding="utf-8")
        before = self.snapshot()
        env = dict(os.environ, MORV_DATA_DIR=str(self.dir), QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
        done = subprocess.run([sys.executable, "-B", "-c", UNREADABLE_CHILD], cwd=ROOT, env=env,
                              capture_output=True, encoding="utf-8", errors="replace", timeout=120)
        event = json.loads(next(line[3:] for line in done.stdout.splitlines() if line.startswith("EV ")))
        self.assertEqual(1, event["code"])
        self.assertIn("لم تُفتح القاعدة", event["said"][0])
        self.assertEqual(before, self.snapshot(), "the database was not opened, so nothing was created or changed")
