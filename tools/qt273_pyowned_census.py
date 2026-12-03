"""Diagnostic for PR 273: census of Python-owned parentless widgets across the shard-0 prefix; never merge."""
import collections
import gc
import json
import os
import sys
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from shiboken6 import Shiboken

from tests.qt_app import get_app
from tools.ci_shards import ROOT, WEIGHTS, iter_tests, make_plan

TARGET = "tests.test_ui_shop_settings.ShopSettingsTest.test_geometry_and_fixed_save_at_reference_sizes"


def emit(label, value):
    print("\n" + label, json.dumps(value, ensure_ascii=False), flush=True)


def census():
    widgets = QApplication.allWidgets()
    rows = collections.Counter()
    for widget in widgets:
        if widget.parentWidget() is None and Shiboken.ownedByPython(widget):
            rows[f"{type(widget).__name__}|{'hidden' if widget.isHidden() else 'shown'}"] += 1
    total = len(widgets)
    del widgets
    return {"all": total, "py_owned_parentless": dict(rows)}


def main():
    discovered = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    weights = json.loads(WEIGHTS.read_text(encoding="utf-8"))["weights"]["ubuntu-latest"]
    plan, _ = make_plan(list(iter_tests(discovered)), 5, weights)
    ids = [test.id() for test in plan[0]]
    prefix = plan[0][:ids.index(TARGET) + 1]
    app = get_app()
    state = {"test": "", "in_sheet": False, "calls": 0, "gc_in_sheet": 0, "gc_total": 0, "last": None}
    original_sheet = app.setStyleSheet

    def on_gc(phase, info):
        if phase == "start":
            state["gc_total"] += 1
            if state["in_sheet"]:
                state["gc_in_sheet"] += 1
                emit("GC_IN_SHEET", {"test": state["test"], "generation": info["generation"]})

    def sheet(value):
        state["calls"] += 1
        if state["test"] == TARGET and state["calls_target"] == 0:
            emit("TARGET_FIRST_SHEET", census())
        if state["test"] == TARGET:
            state["calls_target"] += 1
        state["in_sheet"] = True
        try:
            return original_sheet(value)
        finally:
            state["in_sheet"] = False

    state["calls_target"] = 0

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            state["test"] = test.id()
            super().startTest(test)

        def stopTest(self, test):
            super().stopTest(test)
            if state["test"] != TARGET:
                now = census()["py_owned_parentless"]
                if now != state["last"]:
                    emit("PYOWNED_CHANGE", {"after": test.id(), "now": now})
                    state["last"] = now

    gc.callbacks.append(on_gc)
    try:
        with patch.object(app, "setStyleSheet", side_effect=sheet):
            result = unittest.TextTestRunner(verbosity=1, resultclass=Result).run(unittest.TestSuite(prefix))
        emit("SUMMARY", {"tests": result.testsRun, "ok": result.wasSuccessful(),
                         "sheet_calls": state["calls"], "gc_total": state["gc_total"],
                         "gc_in_sheet": state["gc_in_sheet"], "target_sheet_calls": state["calls_target"]})
    finally:
        gc.callbacks.remove(on_gc)
    sys.stdout.flush()
    os._exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
