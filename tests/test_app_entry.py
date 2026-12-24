"""A shipped build must create no administrator of its own, whatever switch it is given."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.qt_app import require_qt

ROOT = Path(__file__).resolve().parent.parent
ADMIN_PASSWORD = "Admin12345"


class EntryArgumentsTest(unittest.TestCase):
    def test_the_old_test_switch_is_refused_before_anything_is_opened(self):
        from morv.app.main import main
        self.assertEqual(2, main(["morv", "--smoke"]))

    def test_the_refusal_survives_a_build_that_has_no_streams(self):
        import sys
        from morv.app.main import main
        saved = sys.stderr
        sys.stderr = None                 # what PyInstaller leaves a windowed build
        try:
            self.assertEqual(2, main(["morv", "--smoke"]))
        finally:
            sys.stderr = saved

    def test_any_unknown_switch_is_refused_rather_than_ignored(self):
        from morv.app.main import main
        for switch in ("--demo", "--reset", "-x"):
            self.assertEqual(2, main(["morv", switch]), switch)

    def test_no_fixed_credential_is_left_anywhere_in_the_program(self):
        leaks = []
        for path in (ROOT / "morv").rglob("*.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if line.lstrip().startswith("#"):       # a comment saying why it was removed is not a leak
                    continue
                for secret in ("Smoke12345", "Smoke-Backup", "--smoke"):
                    if secret in line:
                        leaks.append(f"{path.relative_to(ROOT)}:{number} {secret}")
        self.assertEqual([], leaks, "a built copy would ship with these")



class RestoreAdmissionTest(unittest.TestCase):
    def test_restore_admission_checks_the_actual_license_and_reports_refusal(self):
        from unittest.mock import Mock
        from morv.app.main import _restore_allowed
        from morv.infra.license_gate import LicenseGate
        from tests import test_license_state
        from tests.test_licensing import DAY, START

        clock = test_license_state.LicenseStateTest()
        clock.setUp()
        self.addCleanup(clock.doCleanups)
        gate = LicenseGate(clock.store)
        gate.activate(clock.token(days=1))
        warn = Mock()
        self.assertTrue(_restore_allowed(None, warn))
        self.assertTrue(_restore_allowed(gate, warn))
        warn.assert_not_called()
        clock.wall = START + DAY
        clock.tick = DAY * 1_000_000_000
        self.assertFalse(_restore_allowed(gate, warn))
        warn.assert_called_once()
        self.assertIn("الترخيص", warn.call_args.args[0])


if __name__ == "__main__":
    unittest.main()


@require_qt()
class ScheduledBackupThreadTest(unittest.TestCase):
    def test_the_worker_is_handed_a_name_and_never_a_connection(self):
        import inspect
        from morv.ui.backup_runner import BackupRunner
        parameters = inspect.signature(BackupRunner.__init__).parameters
        self.assertEqual(["self", "username", "parent", "license_gate"], list(parameters),
                         "a sqlite connection must not cross a thread boundary")
        self.assertEqual(parameters["license_gate"].kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertIsNone(parameters["license_gate"].default)

    def test_the_job_opens_and_closes_a_connection_of_its_own(self):
        import inspect
        from morv.infra import backup_job
        source = inspect.getsource(backup_job.run_scheduled_alone)
        self.assertIn("open_db", source)
        self.assertIn("con.close()", source)


@require_qt()
class OlderProgramNewerDataTest(unittest.TestCase):
    """Rolling back to an older build must not open data it cannot understand."""

    def setUp(self):
        import os
        import shutil
        import sqlite3
        import tempfile
        from morv.infra.db.bootstrap import open_main_db
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["MORV_DATA_DIR"] = str(self.tmp)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(os.environ.pop, "MORV_DATA_DIR", None)
        con = open_main_db()
        con.close()
        con = sqlite3.connect(self.tmp / "morv_tires.db")
        con.execute("INSERT INTO schema_migrations (version, name, checksum, applied_at) "
                    "VALUES (9999, 'from_a_newer_build', 'x', '2030-01-01 00:00:00')")
        con.commit()
        con.close()

    def test_it_explains_itself_instead_of_crashing_with_no_window(self):
        from unittest import mock
        from morv.app.main import main
        from morv.ui import widgets
        with mock.patch.object(widgets, "info") as shown:
            self.assertEqual(1, main(["morv"]))
        shown.assert_called_once()
        said = " ".join(str(a) for a in shown.call_args.args)
        self.assertIn("9999", said)
        self.assertIn("نسخة احتياطية", said)


def make_fake_shop(folder: Path) -> None:
    """A finished fake shop with one manager, so main() goes straight to the login screen."""
    from unittest import mock

    from morv.infra import settings, setup, shop, users
    from morv.infra.db.bootstrap import open_main_db

    with mock.patch.dict(os.environ, {"MORV_DATA_DIR": str(folder)}):
        con = open_main_db(folder / "morv_tires.db")
        try:
            admin = users.create_user(con, None, "admin", "مدير تجريبي", ADMIN_PASSWORD, "manager")
            shop.save(con, admin, shop.Shop(name="محل تجريبي", phone="01000000000"))
            settings.put(con, setup.COMPLETE_KEY, "2026-12-01 00:00:00")
        finally:
            con.close()


def drive_main(scenario: str) -> None:
    """Child process: run the real main() with its login screen scripted on the real event loop."""
    import gc
    import threading
    import time

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog
    from shiboken6 import isValid

    from morv.app.main import main
    from morv.infra import backup_job, eir_worker
    from morv.ui import alert_feed, login, shell
    from morv.ui.backup_runner import BackupRunner

    logouts = 1 if scenario in ("logout_cancel", "logout_during_backup") else 2

    def say(kind, **data):
        print("EV " + json.dumps({"kind": kind, **data}), flush=True)

    def give_up(seconds, kind):
        timer = threading.Timer(seconds, lambda: (say(kind), os._exit(7)))
        timer.daemon = True
        timer.start()

    def live(cls):
        gc.collect()
        return [o for o in gc.get_objects() if isinstance(o, cls) and isValid(o)]

    def signed_in(n):
        found = [w for w in QApplication.topLevelWidgets()
                 if isinstance(w, shell.MainWindow) and w.isVisible()]
        backing_up = [r for r in found[0].findChildren(BackupRunner) if r.isRunning()] if found else []
        if not found or (scenario == "logout_during_backup" and n == 1 and not backing_up):
            QTimer.singleShot(50, lambda: signed_in(n))
        elif n <= logouts:
            say("logout", n=n)
            found[0].session_panel.logout_button.click()
        else:
            feeds = live(alert_feed.AlertFeed)
            say("settled", windows=len(live(shell.MainWindow)), feeds=len(feeds),
                timers=sum(feed.timer.isActive() for feed in feeds))
            give_up(10, "still_running")        # closing the last window must end the program
            found[0].close()

    opened = []
    real_exec = login.LoginDialog.exec

    def scripted_exec(dialog):
        opened.append(1)
        n = len(opened)
        if scenario == "startup_close":
            QTimer.singleShot(300, dialog.close)
        elif scenario == "startup_escape":
            QTimer.singleShot(300, lambda: QTest.keyClick(dialog, Qt.Key.Key_Escape))
        elif scenario == "logout_cancel" and n == 2:
            QTimer.singleShot(300, lambda: (say("shown", n=n, visible=dialog.isVisible()),
                                            dialog.close()))
        else:
            QTimer.singleShot(200, lambda: (dialog.password.setText(ADMIN_PASSWORD),
                                            dialog.login_btn.click()))
        result = real_exec(dialog)
        accepted = result == QDialog.DialogCode.Accepted
        say("login", n=n, accepted=accepted)
        if accepted:
            QTimer.singleShot(0, lambda: signed_in(n))
        else:
            give_up(10, "still_running")        # a cancelled login must let main() return
        return result

    login.LoginDialog.exec = scripted_exec
    eir_worker.Preparer.start = lambda self: None       # no helper process in a test
    if scenario == "logout_during_backup":
        backup_job.run_scheduled_alone = lambda *args, **kwargs: (time.sleep(2.5), ["slow"])[1]
    give_up(120, "watchdog")
    code = main(["morv"])
    say("returned", code=code)
    sys.exit(code)


class ChildRun:
    """What a scripted child process printed, and how it ended."""

    def __init__(self, result):
        self.code = result.returncode
        self.stderr = result.stderr
        self.events = [json.loads(line[3:]) for line in result.stdout.splitlines()
                       if line.startswith("EV ")]

    @property
    def trace(self):
        steps = []
        for event in self.events:
            kind = event["kind"]
            if kind == "login":
                outcome = "accepted" if event["accepted"] else "rejected"
                steps.append(f"login#{event['n']}:{outcome}")
            elif kind == "logout":
                steps.append(f"logout#{event['n']}")
            elif kind == "shown":
                steps.append(f"login#{event['n']}:{'shown' if event['visible'] else 'not-shown'}")
            else:
                steps.append(f"returned:{event['code']}" if kind == "returned" else kind)
        return steps

    def event(self, kind):
        return next(e for e in self.events if e["kind"] == kind)

    def report(self):
        return f"exit {self.code}, trace {self.trace}\n{self.stderr[-1500:]}"


@require_qt()
class RealMainFlowTest(unittest.TestCase):
    """The real main() in a child process: scripted login, real event loop, fake shop only."""

    def run_child(self, scenario) -> ChildRun:
        folder = Path(tempfile.mkdtemp(prefix="morv_flow_"))
        self.addCleanup(shutil.rmtree, folder, True)
        make_fake_shop(folder)
        env = {**os.environ, "MORV_DATA_DIR": str(folder), "QT_QPA_PLATFORM": "offscreen",
               "PYTHONIOENCODING": "utf-8"}
        code = f"from tests.test_app_entry import drive_main; drive_main({scenario!r})"
        result = subprocess.run([sys.executable, "-B", "-u", "-X", "faulthandler", "-c", code],
                                cwd=ROOT, env=env, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=240)
        return ChildRun(result)

    def test_closing_or_escaping_the_login_window_at_start_up_ends_the_program(self):
        for how in ("close", "escape"):
            with self.subTest(how):
                run = self.run_child(f"startup_{how}")
                self.assertEqual(["login#1:rejected", "returned:0"], run.trace, run.report())
                self.assertEqual(0, run.code, run.report())

    def test_logging_out_returns_to_the_login_screen_and_closing_still_ends_the_program(self):
        run = self.run_child("logout")
        self.assertEqual(["login#1:accepted", "logout#1", "login#2:accepted", "logout#2",
                          "login#3:accepted", "settled", "returned:0"], run.trace, run.report())
        self.assertEqual(0, run.code, run.report())

    def test_cancelling_the_login_screen_after_a_log_out_ends_the_program(self):
        run = self.run_child("logout_cancel")
        self.assertEqual(["login#1:accepted", "logout#1", "login#2:shown", "login#2:rejected",
                          "returned:0"], run.trace, run.report())
        self.assertEqual(0, run.code, run.report())

    def test_every_log_out_releases_its_window_and_alert_feed(self):
        run = self.run_child("logout")
        settled = run.event("settled")
        counts = {key: settled[key] for key in ("windows", "feeds", "timers")}
        self.assertEqual({"windows": 1, "feeds": 1, "timers": 1}, counts, run.report())
        self.assertNotRegex(run.stderr, r"Traceback|already deleted|Error calling Python override",
                            run.report())

    def test_logging_out_while_the_scheduled_backup_runs_waits_for_it(self):
        run = self.run_child("logout_during_backup")
        self.assertEqual(["login#1:accepted", "logout#1", "login#2:accepted", "settled",
                          "returned:0"], run.trace, run.report())
        self.assertEqual(0, run.code, run.report())
        self.assertNotIn("Destroyed while thread", run.stderr)
