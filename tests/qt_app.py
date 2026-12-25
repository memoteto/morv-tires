"""Offscreen Qt setup for the UI tests."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication  # noqa: F401 - the import itself is the check
    HAS_QT = True
except ImportError:
    HAS_QT = False


def require_qt():
    if HAS_QT or os.environ.get("MORV_REQUIRE_QT") == "1":
        return lambda cls: cls
    return unittest.skip("PySide6 غير مثبتة على هذا الجهاز")


def assert_no_widget_leaks(test):
    """Observe this test's widget lifetime without deleting or flushing anything."""
    from shiboken6 import getCppPointer, isValid
    app = get_app()
    before = {getCppPointer(w)[0] for w in app.allWidgets() if isValid(w)}

    def check():
        remaining = [f"{type(w).__name__}({w.objectName()})" for w in app.allWidgets()
                     if isValid(w) and getCppPointer(w)[0] not in before]
        test.assertEqual(remaining, [], "widgets survived their owning test")

    test.addCleanup(check)


def own_widget(test, widget):
    """Register explicit disposal immediately, after registering database cleanup."""
    from shiboken6 import isValid
    from morv.ui.widgets import dispose

    def destroy():
        if isValid(widget):
            dispose(widget, get_app())
        test.assertFalse(isValid(widget))

    test.addCleanup(destroy)
    return widget


def wait_until(condition, timeout_ms: int = 5000, poll_ms: int = 10) -> bool:
    """Run a real event loop until the condition holds; QTest.qWait can end before due timers are delivered."""
    from PySide6.QtCore import QEventLoop, QTimer

    if condition():
        return True
    loop = QEventLoop()
    poll, limit = QTimer(), QTimer()
    limit.setSingleShot(True)
    poll.timeout.connect(lambda: loop.quit() if condition() else None)
    limit.timeout.connect(loop.quit)
    poll.start(poll_ms)
    limit.start(timeout_ms)
    loop.exec()
    poll.stop()
    limit.stop()
    return bool(condition())


_app = None


def _shutdown():
    if _app is not None:
        _app.closeAllWindows()
        _app.processEvents()
        _app.sendPostedEvents(None, 0)
        _app.processEvents()


def get_app():
    global _app
    from PySide6.QtWidgets import QApplication as App
    if _app is None:
        _app = App.instance() or App([])
        from morv.ui import workers
        workers.SYNC = True
        from morv.ui.guidance_dialog import GuidanceDialog

        def refuse_to_block(self, *_args):
            raise AssertionError(f"a test opened the real blocking guidance dialog: {self.guidance.headline}")

        # A real exec() would hang offscreen CI; tests that show it must record it with capture_refusals.
        GuidanceDialog.exec = refuse_to_block
        from morv.ui.trade_in_dialog import ForgottenOldBatteryDialog

        def refuse_unanswered_old_battery(self, *_args):
            raise AssertionError("a test opened the old-battery question without an explicit response")

        ForgottenOldBatteryDialog.exec = refuse_unanswered_old_battery
        import atexit
        atexit.register(_shutdown)
    return _app


def capture_refusals(case) -> list:
    """Replace the blocking guidance dialog with a recorder so tests read what it was asked to show."""
    from unittest import mock
    shown: list = []
    for target in ("morv.ui.guidance_dialog.show_guidance", "morv.ui.pos_page.show_guidance"):
        patcher = mock.patch(target, side_effect=lambda parent, g: shown.append(g) or False)
        patcher.start()
        case.addCleanup(patcher.stop)
    return shown


def refusal_text(page, shown: list) -> str:
    return "\n".join([page.notice.text(), *(g.text() for g in shown)])
