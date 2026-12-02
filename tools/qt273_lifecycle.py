"""Measure top-level Qt widget survival at unittest cleanup boundaries."""
import argparse
import json
import unittest

from PySide6 import __version__
from PySide6.QtCore import QEvent, qVersion
from PySide6.QtWidgets import QWidget
from shiboken6 import Shiboken

from tests.qt_app import get_app

CASES = {
    "installments_list": "tests.test_ui_installments.InstallmentsUiTest.test_list_counts_invoices_waiting_for_a_contract",
    "installments_dialog": "tests.test_ui_installments.InstallmentsUiTest.test_dialog_previews_and_the_button_exists_without_posting",
    "sales_control": "tests.test_ui_sales.SalesUiTest.test_page_builds_and_counts_zero_sales",
}


def snapshot(app):
    result = {}
    for widget in app.topLevelWidgets():
        if Shiboken.isValid(widget):
            identity = Shiboken.getCppPointer(widget)[0]
            result[identity] = {
                "class": type(widget).__name__,
                "object_name": widget.objectName(),
                "python_owned": Shiboken.ownedByPython(widget),
                "visible": widget.isVisible(),
            }
    return result


def report(label, before, after):
    new = [value for key, value in after.items() if key not in before]
    print(label, json.dumps({"total": len(after), "new": new}, ensure_ascii=False), flush=True)


def drain(app):
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def calibrate(app):
    from morv.ui.widgets import dispose

    baseline = snapshot(app)
    widget = QWidget()
    widget.setObjectName("lifetimePositive")
    key = Shiboken.getCppPointer(widget)[0]
    assert key not in baseline and key in snapshot(app)
    assert Shiboken.isValid(widget) and Shiboken.ownedByPython(widget)
    widget.deleteLater()
    assert Shiboken.isValid(widget) and key in snapshot(app)
    drain(app)
    assert not Shiboken.isValid(widget) and key not in snapshot(app)
    control = QWidget()
    control.setObjectName("lifetimeNegative")
    key = Shiboken.getCppPointer(control)[0]
    dispose(control, app)
    assert not Shiboken.isValid(control) and key not in snapshot(app)
    print("LIFETIME_CALIBRATED pending=1 drained=0 explicit_dispose=0", flush=True)


def measure(app, case):
    baseline = snapshot(app)
    boundary = {}

    class ObservedResult(unittest.TextTestResult):
        def stopTest(self, test):
            super().stopTest(test)
            boundary.update(snapshot(app))

    suite = unittest.defaultTestLoader.loadTestsFromName(CASES[case])
    if suite.countTestCases() != 1:
        raise RuntimeError("Expected exactly one existing test")
    result = unittest.TextTestRunner(verbosity=2, resultclass=ObservedResult).run(suite)
    after = snapshot(app)
    print("CASE", case, "test_success", result.wasSuccessful(), "baseline", len(baseline), flush=True)
    report("AFTER_CLEANUPS", baseline, boundary)
    report("AFTER_SUITE", baseline, after)
    drain(app)
    drained = snapshot(app)
    report("AFTER_DEFERRED_DELETE", baseline, drained)
    print("DISAPPEARED_ON_DRAIN", json.dumps([
        value for key, value in after.items() if key not in baseline and key not in drained
    ], ensure_ascii=False), flush=True)
    if result.testsRun != 1 or result.skipped or not result.wasSuccessful():
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=["calibration", *CASES])
    args = parser.parse_args()
    app = get_app()
    print("VERSIONS", __version__, qVersion(), flush=True)
    if __version__ != "6.12.0" or qVersion() != "6.12.0":
        raise RuntimeError("Qt version mismatch")
    if args.case == "calibration":
        calibrate(app)
    else:
        measure(app, args.case)


if __name__ == "__main__":
    main()
