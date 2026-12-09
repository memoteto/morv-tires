"""Verify audit windows are destroyed before Qt interpreter shutdown."""
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from tests.qt_app import require_qt


@require_qt()
class AuditShutdownTest(unittest.TestCase):
    def test_audit_releases_both_themes_before_process_shutdown(self):
        script = textwrap.dedent("""
            import os
            import tempfile
            from pathlib import Path

            with tempfile.TemporaryDirectory() as folder:
                os.environ["MORV_DATA_DIR"] = folder

                from PySide6.QtWidgets import QApplication, QTableView
                from shiboken6 import isValid

                from morv.infra import users
                from morv.infra.db.bootstrap import open_main_db
                from morv.ui import theme, workers
                from morv.ui.session import Session
                from morv.ui.shell import MainWindow, NAV
                from tools.ui_audit import _close_audit_window, _settle

                app = QApplication([])
                theme.load_bundled_fonts()
                con = open_main_db(Path(folder) / "audit.db")
                user = users.create_user(
                    con, None, "admin", "Test", "Admin12345", "manager"
                )
                session = Session(con, user)
                roots, tables = [], []

                for dark in (False, True):
                    win = MainWindow(session, app)
                    win.health_timer.stop()
                    if win.dark != dark:
                        win.toggle_theme()
                    win.show()
                    _settle(app)
                    for key, *_ in NAV:
                        win.go_key(key)
                        _settle(app)

                    roots.append(win)
                    current_tables = win.findChildren(QTableView)
                    assert current_tables, "navigation did not build any tables"
                    tables.extend(current_tables)

                    _close_audit_window(win, app)
                    assert not isValid(win), "audit window survived closure"
                    assert not any(map(isValid, current_tables)), "audit tables survived closure"
                    assert not workers._LIVE, "audit readers survived closure"

                assert not any(map(isValid, roots)), "audit roots survived"
                assert not any(map(isValid, tables)), "audit tables survived"
                assert not app.allWidgets(), "audit widgets survived"
                con.close()
                print("AUDIT_SHUTDOWN_COMPLETE", flush=True)
        """)
        result = subprocess.run(
            [sys.executable, "-B", "-u", "-X", "faulthandler", "-c", script],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, encoding="utf-8", errors="replace", timeout=240,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("AUDIT_SHUTDOWN_COMPLETE", result.stdout)
        self.assertNotRegex(
            result.stderr,
            r"Exception ignored|Traceback \(most recent call last\)|already deleted|Error calling Python override",
        )
