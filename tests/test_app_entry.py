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
BACKUP_PASSWORD = "Fake-Backup-Pass-2026"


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


def make_fake_shop(folder: Path, *, encrypted: bool = False) -> None:
    """A finished fake shop with one manager, so main() goes straight to the login screen."""
    from unittest import mock

    from morv.core import security
    from morv.infra import backup, settings, setup, shop, users
    from morv.infra.db.bootstrap import open_main_db

    with mock.patch.dict(os.environ, {"MORV_DATA_DIR": str(folder)}):
        con = open_main_db(folder / "morv_tires.db")
        try:
            admin = users.create_user(con, None, "admin", "مدير تجريبي", ADMIN_PASSWORD, "manager")
            shop.save(con, admin, shop.Shop(name="محل تجريبي", phone="01000000000"))
            settings.put(con, setup.COMPLETE_KEY, "2026-12-01 00:00:00")
            if encrypted:
                backup.setup_encryption(con, BACKUP_PASSWORD, security.new_recovery_key())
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

    logouts = {"logout_timeout": 1, "logout_cancel": 1, "logout_during_backup": 1, "double_logout": 1,
               "logout_close_fails": 1, "logout_worker_fails": 1, "login_build_fails": 1,
               "message_fails_too": 1, "failed_restore": 0, "restore_with_draft": 0,
               "restore_beside_copy": 0, "logout_beside_copy": 1}.get(scenario, 2)

    def say(kind, **data):
        print("EV " + json.dumps({"kind": kind, **data}), flush=True)

    def give_up(seconds, kind, unless=lambda: False):
        timer = threading.Timer(seconds, lambda: unless() or (say(kind), os._exit(7)))
        timer.daemon = True
        timer.start()

    def live(cls):
        gc.collect()
        return [o for o in gc.get_objects() if isinstance(o, cls) and isValid(o)]

    def failed_restore(window):
        from morv.ui import widgets

        started = []

        class Recorder:
            def __init__(self, *args, **kwargs):
                pass

            def start(self):
                started.append(1)

            def wait(self, msecs=0):
                return True

        widgets.info = lambda *args, **kwargs: say("message", title=str(args[1]))
        shell.BackupRunner = Recorder
        missing = os.path.join(os.environ["MORV_DATA_DIR"], "no-such-backup.mtb")
        window.session.on_restore(missing, BACKUP_PASSWORD)
        steps = {}
        for name, step in (("health", window.refresh_health), ("theme", window.toggle_theme),
                           ("sidebar", window.toggle_sidebar),
                           ("backup_light", window.open_backup_from_led)):
            try:
                step()
                steps[name] = "ok"
            except Exception as error:
                steps[name] = type(error).__name__
        give_up(10, "still_running")
        try:
            window.close()
            steps["close"] = "ok"
        except Exception as error:
            steps["close"] = type(error).__name__
        steps["closing_backup"] = bool(started)
        say("window", steps=steps)

    def restore_with_draft(window):
        from morv.ui import widgets

        asked = []

        class Recorder:
            def __init__(self, *args, **kwargs):
                pass

            def start(self):
                pass

            def wait(self, msecs=0):
                return True

        def decline_once(parent, **kwargs):
            asked.append(kwargs)
            say("asked", restore=bool(kwargs.get("restore")))
            return len(asked) > 1               # the restore question is declined, the closing one accepted

        widgets.info = lambda *args, **kwargs: say("message", title=str(args[1]))
        shell.BackupRunner = Recorder
        shell.confirm_discard_invoice = decline_once
        missing = os.path.join(os.environ["MORV_DATA_DIR"], "no-such-backup.mtb")
        window.session.on_restore(missing, BACKUP_PASSWORD)
        say("window", visible=window.isVisible(), connected=bool(window.session.con.execute("SELECT 1").fetchone()))
        give_up(10, "still_running")
        window.close()

    def copy_never_ends():
        """A copy that outlives every wait: the window and the login gate must both hold back."""
        from morv.infra import backup
        from morv.ui import widgets

        backup.background_running = lambda: True
        backup_job.stop_all_background = lambda limit: False
        backup.restore_file = lambda *args, **kwargs: say("swapped")
        widgets.info = lambda *args, **kwargs: say("message", title=str(args[1]))

    def restore_beside_copy(window):
        copy_never_ends()
        window.session.on_restore("unused.mtb", BACKUP_PASSWORD)
        say("window", visible=window.isVisible())
        give_up(10, "still_running")
        os._exit(0)

    def slow_closing_backup(window):
        waits = []

        class SlowRunner:
            def __init__(self, *args, **kwargs):
                pass

            def start(self):
                say("closing_backup")

            def wait(self, msecs=0):
                waits.append(1)
                if len(waits) == 1:
                    QTimer.singleShot(0, window.logout)     # a second press while this one closes
                return len(waits) >= 3

        shell.BackupRunner = SlowRunner

    def failing_closing_backup():
        class FailingRunner:
            def __init__(self, *args, **kwargs):
                pass

            def start(self):
                raise RuntimeError("disk error")

        shell.BackupRunner = FailingRunner
        give_up(15, "no_login_screen", unless=lambda: len(opened) >= 2)

    def signed_in(n):
        found = [w for w in QApplication.topLevelWidgets()
                 if isinstance(w, shell.MainWindow) and w.isVisible()]
        backing_up = []
        if found:
            backing_up = [r for r in found[0].findChildren(BackupRunner) if r.isRunning()]
        if not found or (scenario == "logout_during_backup" and n == 1 and not backing_up):
            QTimer.singleShot(50, lambda: signed_in(n))
        elif n <= logouts:
            if scenario == "double_logout":
                slow_closing_backup(found[0])
            elif scenario == "logout_close_fails":
                failing_closing_backup()
            elif scenario == "logout_timeout":
                from morv.ui import widgets
                widgets.info = lambda *args, **kwargs: say("message", title=str(args[1]))
                backup_job.CLOSING_LIMIT_SECONDS = 0.1
                backup_job.run_scheduled_alone = lambda *args, **kwargs: (time.sleep(30), [])[1]
                give_up(12, "still_running")
            elif scenario == "logout_worker_fails":
                def fail_copy(*args, **kwargs):
                    raise OSError("simulated write error")
                backup_job.run_scheduled_alone = fail_copy
            if scenario == "logout_beside_copy":
                copy_never_ends()
                give_up(20, "still_running")
            say("logout", n=n)
            found[0].session_panel.logout_button.click()
        elif scenario == "failed_restore":
            failed_restore(found[0])
        elif scenario == "restore_with_draft":
            restore_with_draft(found[0])
        elif scenario == "restore_beside_copy":
            restore_beside_copy(found[0])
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
        elif scenario in ("logout_cancel", "double_logout", "logout_close_fails", "logout_worker_fails") and n == 2:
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

    def break_second_window():
        from morv.ui import widgets

        real_init = shell.MainWindow.__init__
        builds = []

        def init(window, *args, **kwargs):
            builds.append(1)
            if len(builds) == 2:
                give_up(15, "still_running")    # a failed window must not leave a running program
                raise RuntimeError("window build failed")
            real_init(window, *args, **kwargs)

        shell.MainWindow.__init__ = init
        def info(*args, **kwargs):
            if scenario == "message_fails_too":
                raise RuntimeError("no message box")
            say("message", title=str(args[1]), text=str(args[2]), error=bool(kwargs.get("error")))

        widgets.info = info

    login.LoginDialog.exec = scripted_exec
    if scenario == "logout_beside_copy":
        from morv.app import main as app_main
        app_main.AUTO_COPIES_LIMIT = 0.5
    if scenario in ("login_build_fails", "message_fails_too"):
        break_second_window()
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

    def run_child(self, scenario, *, encrypted=False) -> ChildRun:
        folder = Path(tempfile.mkdtemp(prefix="morv_flow_"))
        self.addCleanup(shutil.rmtree, folder, True)
        make_fake_shop(folder, encrypted=encrypted)
        env = {**os.environ, "MORV_DATA_DIR": str(folder), "QT_QPA_PLATFORM": "offscreen",
               "PYTHONIOENCODING": "utf-8"}
        code = f"from tests.test_app_entry import drive_main; drive_main({scenario!r})"
        result = subprocess.run([sys.executable, "-B", "-u", "-X", "faulthandler", "-c", code],
                                cwd=ROOT, env=env, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=240)
        run = ChildRun(result)
        run.folder = folder
        return run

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

    def test_a_failed_restore_leaves_a_working_window_that_still_takes_the_closing_backup(self):
        run = self.run_child("failed_restore", encrypted=True)
        self.assertEqual(["login#1:accepted", "message", "window", "returned:0"], run.trace,
                         run.report())
        self.assertEqual("الاستعادة", run.event("message")["title"])
        self.assertEqual({"health": "ok", "theme": "ok", "sidebar": "ok", "backup_light": "ok",
                          "close": "ok", "closing_backup": True}, run.event("window")["steps"],
                         run.report())
        self.assertNotRegex(run.stderr, r"Traceback|Error calling Python override", run.report())

    def test_a_restore_declined_at_the_unposted_invoice_question_changes_nothing(self):
        run = self.run_child("restore_with_draft", encrypted=True)
        self.assertEqual(["login#1:accepted", "asked", "window", "asked", "returned:0"], run.trace, run.report())
        self.assertTrue(run.event("asked")["restore"], run.report())
        self.assertTrue(run.event("window")["visible"] and run.event("window")["connected"], run.report())

    def test_encrypted_logout_writes_a_restorable_copy_and_exits_cleanly(self):
        from unittest.mock import patch
        from morv.infra import backup
        from morv.infra.db.connection import open_db

        run = self.run_child("logout_cancel", encrypted=True)
        self.assertEqual(0, run.code, run.report())
        self.assertEqual(["login#1:accepted", "logout#1", "login#2:shown", "login#2:rejected",
                          "returned:0"], run.trace, run.report())
        self.assertNotRegex(run.stderr, r"Traceback|already deleted|Error calling Python override", run.report())
        with patch.dict(os.environ, {"MORV_DATA_DIR": str(run.folder)}):
            copies = [item.path for item in backup.list_backups() if item.kind == "daily"]
            self.assertEqual(1, len(copies), run.report())
            con = open_db(run.folder / "morv_tires.db")
            try:
                result = backup.restore_test(con, copies[0], secret=BACKUP_PASSWORD)
                self.assertTrue(result.ok, result.detail)
            finally:
                con.close()

    def assert_failed_copy(self, run):
        from morv.infra import backup, settings
        from morv.infra.db.connection import open_db

        self.assertEqual(0, run.code, run.report())
        self.assertNotRegex(run.stderr, r"SystemError|already deleted|Error calling Python override|Fatal Python",
                            run.report())
        con = open_db(run.folder / "morv_tires.db")
        try:
            self.assertTrue(settings.get(con, backup._CLOSING_FAILED_AT, ""), run.report())
        finally:
            con.close()

    def test_logout_timeout_does_not_open_a_session_beside_an_unfinished_copy(self):
        run = self.run_child("logout_timeout", encrypted=True)
        self.assert_failed_copy(run)
        self.assertEqual(["login#1:accepted", "logout#1", "message", "returned:0"], run.trace, run.report())
        self.assertEqual("نسخة احتياطية قيد الكتابة", run.event("message")["title"])

    def test_a_restore_swaps_nothing_while_a_copy_will_not_stop(self):
        run = self.run_child("restore_beside_copy", encrypted=True)
        self.assertEqual(["login#1:accepted", "message", "window"], run.trace, run.report())
        self.assertTrue(run.event("window")["visible"], run.report())

    def test_no_new_session_opens_beside_a_copy_that_will_not_stop(self):
        run = self.run_child("logout_beside_copy", encrypted=True)
        self.assertEqual(["login#1:accepted", "logout#1", "message", "returned:0"], run.trace, run.report())
        self.assertEqual("نسخة احتياطية قيد الكتابة", run.event("message")["title"])

    def test_logout_records_failure_inside_the_backup_thread_and_exits(self):
        run = self.run_child("logout_worker_fails", encrypted=True)
        self.assert_failed_copy(run)
        self.assertEqual(["login#1:accepted", "logout#1", "login#2:shown", "login#2:rejected",
                          "returned:0"], run.trace, run.report())

    def test_a_second_log_out_while_the_first_is_closing_the_window_is_ignored(self):
        run = self.run_child("double_logout", encrypted=True)
        self.assertEqual(0, run.code, run.report())
        self.assertEqual(["login#1:accepted", "logout#1", "closing_backup", "login#2:shown",
                          "login#2:rejected", "returned:0"], run.trace, run.report())
        self.assertNotRegex(run.stderr, r"Traceback|already deleted|Error calling Python override",
                            run.report())

    def test_a_log_out_whose_closing_backup_fails_still_returns_to_the_login_screen(self):
        # The native exit crash this guards against was intermittent, so one process proves little.
        for attempt in range(5):
            with self.subTest(attempt=attempt):
                run = self.run_child("logout_close_fails", encrypted=True)
                self.assert_failed_copy(run)
                self.assertEqual(["login#1:accepted", "logout#1", "login#2:shown", "login#2:rejected",
                                  "returned:0"], run.trace, run.report())
                self.assertIn("disk error", run.stderr, "the failure must stay visible in the log")

    def test_a_window_that_cannot_be_built_after_a_log_out_ends_the_program_with_a_message(self):
        run = self.run_child("login_build_fails")
        self.assertEqual(["login#1:accepted", "logout#1", "login#2:accepted", "message",
                          "returned:1"], run.trace, run.report())
        self.assertTrue(run.event("message")["error"], run.report())
        self.assertEqual(1, run.code, run.report())
        self.assertIn("window build failed", run.event("message")["text"], run.report())

    def test_the_program_still_ends_when_that_message_cannot_be_shown_either(self):
        run = self.run_child("message_fails_too")
        self.assertEqual(["login#1:accepted", "logout#1", "login#2:accepted", "returned:1"],
                         run.trace, run.report())
        self.assertEqual(1, run.code, run.report())


@require_qt()
class ShellCase(unittest.TestCase):
    """A fake shop on disk with one manager, an encrypted-backup setup and a session on it."""

    def setUp(self):
        from unittest import mock

        from morv.core import security
        from morv.infra import backup, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        from tests.qt_app import assert_no_widget_leaks, get_app

        self.app = get_app()
        assert_no_widget_leaks(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.db = Path(tmp.name) / "window-test.db"
        self.con = open_main_db(self.db)
        self.addCleanup(self.con.close)
        admin = users.create_user(self.con, None, "admin", "مدير تجريبي", ADMIN_PASSWORD, "manager")
        backup.setup_encryption(self.con, BACKUP_PASSWORD, security.new_recovery_key())
        self.session = Session(self.con, admin)


class WindowConnectionTest(ShellCase):
    """After a failed restore the session gets a new connection; the open window must follow it."""

    def test_the_window_uses_the_connection_the_session_holds_now(self):
        from unittest import mock

        from morv.infra.db.bootstrap import open_main_db
        from morv.ui import shell
        from tests.qt_app import own_widget

        win = own_widget(self, shell.MainWindow(self.session, self.app))
        win.health_timer.stop()
        self.con.close()        # what main.do_restore does when a restore fails: a new connection
        self.session.con = open_main_db(self.db)
        self.addCleanup(self.session.con.close)
        for name in ("refresh_health", "toggle_theme", "toggle_sidebar"):
            with self.subTest(name):
                getattr(win, name)()
        with self.subTest("backup light"), mock.patch.object(win, "open_backup") as opened:
            win.open_backup_from_led()
            opened.assert_called_once()
        with self.subTest("closing backup"), mock.patch.object(shell, "BackupRunner") as runner:
            runner.return_value.wait.return_value = True
            win.close()
            runner.return_value.start.assert_called_once()


class DamagedFontSizeTest(ShellCase):
    """A damaged ui.font_size must not stop the main window or the appearance page from opening."""

    DAMAGED = ("big", "", "14.5", "0", "-3", "20")

    def test_the_main_window_opens_with_the_default_size_and_the_stored_value_stays(self):
        from morv.infra import settings
        from morv.ui import shell, theme
        from tests.qt_app import own_widget

        for stored in ("big", "", "14.5", "0"):
            with self.subTest(stored):
                settings.put(self.con, "ui.font_size", stored)
                win = own_widget(self, shell.MainWindow(self.session, self.app))
                win.health_timer.stop()
                self.assertEqual(theme.DEFAULT_SIZE, win.colors["fs"])
                self.assertEqual(stored, settings.get(self.con, "ui.font_size", "unset"))

    def test_the_appearance_page_opens_on_the_default_size_and_the_stored_value_stays(self):
        from morv.infra import settings
        from morv.ui import theme
        from morv.ui.settings_page import AppearanceTab
        from tests.qt_app import own_widget

        for stored in self.DAMAGED:
            with self.subTest(stored):
                settings.put(self.con, "ui.font_size", stored)
                tab = own_widget(self, AppearanceTab(self.session))
                self.assertEqual(theme.DEFAULT_SIZE, tab.size.currentData())
                self.assertEqual(stored, settings.get(self.con, "ui.font_size", "unset"))

    def test_an_offered_stored_size_is_still_used(self):
        from morv.infra import settings
        from morv.ui import shell, theme
        from morv.ui.settings_page import AppearanceTab
        from tests.qt_app import own_widget

        for size in theme.FONT_SIZES:
            self.assertEqual(size, theme.saved_font_size(str(size)))
        self.assertEqual(15, theme.saved_font_size(" 15 "))
        settings.put(self.con, "ui.font_size", "17")
        self.assertEqual(17, own_widget(self, AppearanceTab(self.session)).size.currentData())
        win = own_widget(self, shell.MainWindow(self.session, self.app))
        win.health_timer.stop()
        self.assertEqual(17, win.colors["fs"])


@require_qt()
class PreUpgradeBackupFailureTest(unittest.TestCase):
    """The safety copy before a data upgrade can fail: the owner must be told, not left stuck."""

    def setUp(self):
        import sqlite3
        from unittest import mock

        from morv.infra import instance_lock
        from morv.infra.db import migrator
        from morv.infra.db.connection import open_db

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"MORV_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(instance_lock.release_all)
        self.db = Path(tmp.name) / "morv_tires.db"
        con = open_db(self.db, create=True)
        self.previous_schema = len(migrator.load_migrations()) - 1
        migrator.migrate(con, migrator.load_migrations()[:-1])      # the previous release's data
        con.close()
        raw = sqlite3.connect(self.db)      # foreign keys are off here: a row pointing at no user
        raw.execute("INSERT INTO user_permissions (user_id, perm, allowed) VALUES (999, 'ghost.perm', 1)")
        raw.commit()
        raw.close()

    def test_it_tells_the_owner_why_and_leaves_the_data_as_it_was(self):
        import sqlite3
        from unittest import mock

        from morv.app.main import main
        from morv.infra.db import migrator
        from morv.ui import widgets

        with mock.patch.object(widgets, "info") as shown:
            self.assertEqual(1, main(["morv"]))
        shown.assert_called_once()
        said = " ".join(str(a) for a in shown.call_args.args)
        self.assertTrue(shown.call_args.kwargs["error"])
        self.assertIn("user_permissions", said)
        self.assertIn("لم يتغيّر شيء", said)
        self.assertIn("الدعم الفني", said)
        con = sqlite3.connect(self.db)
        self.addCleanup(con.close)
        self.assertEqual(self.previous_schema, migrator.current_version(con))
