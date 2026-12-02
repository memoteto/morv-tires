"""Compare pending and drained Qt widgets during the real application theme call."""
import argparse
import json
import unittest
from collections import Counter
from unittest.mock import patch

from PySide6 import __version__
from PySide6.QtCore import QEvent, QObject, qVersion
from PySide6.QtWidgets import QWidget
from shiboken6 import Shiboken

from morv.ui import theme
from tests.qt_app import get_app
from tools.qt273_lifecycle import CASES, drain, snapshot


class EventMonitor(QObject):
    def __init__(self, app, roots):
        super().__init__()
        self.stage = "setup"
        self.events = Counter()
        self.errors = []
        self.targets = {}
        for widget in app.allWidgets():
            if not Shiboken.isValid(widget):
                continue
            parent = widget
            while parent is not None:
                key = Shiboken.getCppPointer(parent)[0]
                if key in roots:
                    self.targets[Shiboken.getCppPointer(widget)[0]] = roots[key]["class"]
                    break
                parent = parent.parentWidget()
        app.installEventFilter(self)

    def eventFilter(self, watched, event):
        try:
            kind = event.type()
            if kind in (QEvent.Type.StyleChange, QEvent.Type.DeferredDelete,
                        QEvent.Type.FontChange, QEvent.Type.PaletteChange):
                if isinstance(watched, QWidget) and Shiboken.isValid(watched):
                    root = self.targets.get(Shiboken.getCppPointer(watched)[0])
                    if root is not None:
                        self.events[self.stage, root, kind.name] += 1
        except Exception as error:
            self.errors.append(type(error).__name__)
        return False

    def emit(self):
        print("EVENT_COUNTS", json.dumps([
            {"stage": stage, "root": root, "event": event, "count": count}
            for (stage, root, event), count in sorted(self.events.items())
        ]), flush=True)
        if self.errors:
            raise RuntimeError(f"Observer errors: {self.errors}")


def apply_observed(app, monitor, checkpoint):
    original = app.setStyleSheet
    calls = 0

    def sheet(value):
        nonlocal calls
        calls += 1
        checkpoint("BEFORE_STYLESHEET")
        monitor.stage = "stylesheet"
        try:
            return original(value)
        finally:
            monitor.stage = "theme_after_stylesheet"
            checkpoint("AFTER_STYLESHEET")

    monitor.stage = "theme_before_stylesheet"
    with patch.object(app, "setStyleSheet", side_effect=sheet):
        theme.apply(app, dark=True)
    assert calls == 1, "Unexpected number of stylesheet calls"


def calibrate(app):
    theme.apply(app, dark=False)
    widget = QWidget()
    widget.show()
    app.processEvents()
    roots = snapshot(app)
    assert len(roots) == 1
    monitor = EventMonitor(app, roots)
    try:
        apply_observed(app, monitor, lambda label: None)
        assert monitor.events["stylesheet", "QWidget", "StyleChange"] > 0
        monitor.stage = "drain"
        widget.deleteLater()
        assert Shiboken.isValid(widget)
        drain(app)
        assert not Shiboken.isValid(widget)
        assert monitor.events["drain", "QWidget", "DeferredDelete"] > 0
        monitor.emit()
        print("THEME_OBSERVER_CALIBRATED", flush=True)
    finally:
        app.removeEventFilter(monitor)


def compare(app, arm):
    theme.apply(app, dark=False)
    baseline = snapshot(app)
    assert not baseline, "Unexpected pre-existing top-level widgets"
    suite = unittest.defaultTestLoader.loadTestsFromName(CASES["installments_dialog"])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    assert result.testsRun == 1 and result.wasSuccessful() and not result.skipped
    roots = snapshot(app)
    print("ARM", arm, "INITIAL", json.dumps(list(roots.values())), flush=True)
    assert sorted(item["class"] for item in roots.values()) == [
        "InstallmentsPage", "InterestRecognitionDialog"
    ], "The measured initial condition was not reproduced"

    def checkpoint(label):
        current = snapshot(app)
        print(label, json.dumps({
            "remaining": [value for key, value in current.items() if key in roots],
            "total_top_levels": len(current),
        }), flush=True)

    monitor = EventMonitor(app, roots)
    try:
        print("TRACKED_WIDGET_COUNT", len(monitor.targets), flush=True)
        if arm == "drained":
            monitor.stage = "pre_theme_drain"
            drain(app)
            checkpoint("AFTER_PRE_THEME_DRAIN")
            assert not snapshot(app)
            monitor.targets.clear()
        checkpoint("BEFORE_THEME")
        apply_observed(app, monitor, checkpoint)
        checkpoint("AFTER_THEME")
        monitor.stage = "normal_process_events"
        app.processEvents()
        checkpoint("AFTER_PROCESS_EVENTS")
        monitor.stage = "final_drain"
        drain(app)
        checkpoint("AFTER_FINAL_DRAIN")
        monitor.emit()
        assert not snapshot(app), "Unexpected surviving top-level widgets"
    finally:
        app.removeEventFilter(monitor)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("arm", choices=["calibration", "pending", "drained"])
    args = parser.parse_args()
    app = get_app()
    print("VERSIONS", __version__, qVersion(), flush=True)
    assert __version__ == "6.12.0" and qVersion() == "6.12.0"
    if args.arm == "calibration":
        calibrate(app)
    else:
        compare(app, args.arm)


if __name__ == "__main__":
    main()
