"""Window lifecycle guards: natural exit, repeated open/close, theme churn and idle quiet."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.qt_app import get_app, require_qt

ROOT = Path(__file__).resolve().parent.parent

EXIT_SCRIPT = """
import os, sys
sys.path.insert(0, os.getcwd())
from tests.qt_app import get_app
from pathlib import Path
app = get_app()
from morv.infra import users
from morv.infra.db.bootstrap import open_main_db
from morv.ui.session import Session
from morv.ui.shell import NAV, MainWindow
from morv.ui.widgets import dispose
con = open_main_db(Path(sys.argv[1]) / "m.db")
user = users.create_user(con, None, "admin", "x", "Admin12345", "manager")
w = MainWindow(Session(con, user), app)
w.health_timer.stop()
w.show()
for key, *_ in NAV:
    w.go_key(key)
    app.processEvents()
w.toggle_theme()
w.toggle_theme()
dispose(w, app)
con.close()
"""


@require_qt()
class WindowLifecycleTest(unittest.TestCase):
    def setUp(self):
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        from morv.ui.session import Session
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.enterContext(patch.dict(os.environ, {"MORV_DATA_DIR": str(self.tmp)}))
        self.con = open_main_db(self.tmp / "morv_tires.db")
        self.addCleanup(self.con.close)        # registered first, so it runs after the window is disposed
        self.user = users.create_user(self.con, None, "admin", "المدير", "Admin12345", "manager")
        self.session = Session(self.con, self.user)
        self.app = get_app()

    def open_window(self):
        from morv.ui.shell import MainWindow
        from morv.ui.widgets import dispose
        w = MainWindow(self.session, self.app)
        w.health_timer.stop()
        w.show()
        self.app.processEvents()
        return w, lambda: dispose(w, self.app)

    def alive_widgets(self):
        from shiboken6 import isValid
        return sum(1 for w in self.app.allWidgets() if isValid(w))

    def widget_names(self):
        from shiboken6 import isValid
        return sorted(f"{type(w).__name__}({w.objectName()})" for w in self.app.allWidgets() if isValid(w))

    def visit_every_page(self, w):
        from morv.ui.shell import NAV
        for key, *_ in NAV:
            w.go_key(key)
            self.app.processEvents()

    def test_the_process_exits_naturally_after_a_full_session(self):
        # No os._exit here: the suite runners use it, which hides crashes in interpreter and Qt teardown.
        env = dict(os.environ, MORV_DATA_DIR=str(self.tmp / "sub"))
        r = subprocess.run([sys.executable, "-X", "faulthandler", "-c", EXIT_SCRIPT, str(self.tmp)],
                           cwd=ROOT, env=env, capture_output=True, text=True, timeout=240)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("Fatal", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_opening_and_closing_the_main_window_repeatedly_leaks_no_widgets(self):
        counts, names = [], []
        for _ in range(3):
            w, close = self.open_window()
            self.visit_every_page(w)
            close()
            counts.append(self.alive_widgets())
            names.append(self.widget_names())
        for earlier, later in zip(names, names[1:], strict=False):
            grown = list(later)
            for name in earlier:
                if name in grown:
                    grown.remove(name)
            self.assertEqual(grown, [], f"widgets survived a closed window: {grown}; counts {counts}")

    def test_changing_the_theme_repeatedly_keeps_widgets_and_stylesheet_stable(self):
        w, close = self.open_window()
        self.addCleanup(close)
        self.visit_every_page(w)
        w.toggle_theme()
        w.toggle_theme()
        base_widgets, base_sheet = self.alive_widgets(), len(self.app.styleSheet())
        for _ in range(10):
            w.toggle_theme()
            self.app.processEvents()
        self.assertEqual(self.alive_widgets(), base_widgets)
        self.assertEqual(len(self.app.styleSheet()), base_sheet)

    def test_an_idle_window_does_no_layout_work_and_little_cpu(self):
        from PySide6.QtCore import QEvent, QObject
        w, close = self.open_window()
        self.addCleanup(close)
        self.visit_every_page(w)
        for _ in range(5):
            self.app.processEvents()
            time.sleep(0.02)

        class Counter(QObject):
            layout_requests = 0

            def eventFilter(self, watched, event):
                if event.type() == QEvent.Type.LayoutRequest:
                    self.layout_requests += 1
                return False

        counter = Counter()
        self.app.installEventFilter(counter)
        self.addCleanup(self.app.removeEventFilter, counter)
        cpu, end = time.process_time(), time.monotonic() + 0.5
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        cpu = time.process_time() - cpu
        self.assertLessEqual(counter.layout_requests, 20, "an idle window keeps requesting layouts")
        self.assertLess(cpu, 0.4, f"{cpu:.2f}s of CPU in 0.5s of idle time")


if __name__ == "__main__":
    unittest.main()
