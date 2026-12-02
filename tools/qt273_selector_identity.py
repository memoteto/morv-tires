"""Track actual inactive selector destruction through the recorded target test."""
import gc
import json
import os
import sys
import unittest
from unittest.mock import patch

from PySide6 import __version__
from PySide6.QtCore import qVersion
from shiboken6 import Shiboken

from tests.qt_app import get_app
from tests.test_ui_installments import InstallmentsUiTest
from tools.ci_shards import ROOT, WEIGHTS, iter_tests, make_plan
from tools.qt273_lifetime_sequence import EXPECTED, TARGET


def main():
    assert __version__ == qVersion() == "6.12.0"
    discovered = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    weights = json.loads(WEIGHTS.read_text(encoding="utf-8"))["weights"]["ubuntu-latest"]
    plan, _ = make_plan(list(iter_tests(discovered)), 5, weights)
    ids = [test.id() for test in plan[0]]
    start, end = ids.index(EXPECTED[0]), ids.index(TARGET)
    assert ids[start:end + 1] == EXPECTED + [TARGET]
    app = get_app()
    assert not app.topLevelWidgets()
    records = {}
    current_test = ""
    stage = "between_tests"
    gc_depth = 0
    sheet_count = 0
    gc_during_target_sheet = 0
    started = []
    original_open = InstallmentsUiTest.opened_form
    original_sheet = app.setStyleSheet

    def emit(label, value):
        print(label, json.dumps(value), flush=True)

    def live():
        return sorted(label for label, item in records.items() if not item["destroyed"])

    def on_gc(phase, info):
        nonlocal gc_depth, gc_during_target_sheet
        if phase == "start":
            gc_depth += 1
            if current_test == TARGET and stage == "stylesheet":
                gc_during_target_sheet += 1
                emit("GC_IN_TARGET_STYLESHEET", {"call": sheet_count, "generation": info["generation"]})
        elif phase == "stop":
            gc_depth -= 1

    def destroyed(label):
        records[label]["destroyed"] = True
        emit("SELECTOR_DESTROYED", {"id": label, "test": current_test,
                                    "stage": stage, "gc_active": gc_depth > 0})

    def opened(test):
        page, form = original_open(test)
        combo = form.tax_collection
        if combo.parentWidget() is None:
            assert Shiboken.ownedByPython(combo) and combo.isWindow() and combo.isHidden()
            label = f"selector_{len(records) + 1}"
            records[label] = {"destroyed": False, "test": test.id()}
            combo.destroyed.connect(lambda *_, identity=label: destroyed(identity))
            emit("SELECTOR_CREATED", {"id": label, "test": test.id()})
        return page, form

    def sheet(value):
        nonlocal stage, sheet_count
        if current_test != TARGET:
            return original_sheet(value)
        previous = stage
        sheet_count += 1
        stage = "stylesheet"
        emit("TARGET_SHEET_ENTER", {"call": sheet_count, "live": live()})
        try:
            return original_sheet(value)
        finally:
            stage = previous
            emit("TARGET_SHEET_EXIT", {"call": sheet_count, "live": live()})

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            nonlocal current_test, stage
            current_test = test.id()
            stage = "test"
            started.append(current_test)
            if current_test == TARGET:
                emit("TARGET_ENTRY", {"live": live(), "created": len(records)})
            super().startTest(test)

        def stopTest(self, test):
            nonlocal stage
            super().stopTest(test)
            stage = "between_tests"
            emit("BOUNDARY_IDENTITY", {"test": test.id(), "live": live()})

    gc.callbacks.append(on_gc)
    try:
        with patch.object(InstallmentsUiTest, "opened_form", opened), \
                patch.object(app, "setStyleSheet", side_effect=sheet):
            result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(
                unittest.TestSuite(plan[0][start:end + 1])
            )
        assert records and sheet_count > 0
        emit("BEFORE_FINAL_GC", {"live": live(), "target_sheet_calls": sheet_count,
                                 "gc_in_target_sheet": gc_during_target_sheet})
        stage = "explicit_gc_after_target"
        gc.collect()
        emit("AFTER_FINAL_GC", {"live": live(), "created": len(records)})
    finally:
        gc.callbacks.remove(on_gc)
    success = result.wasSuccessful() and not result.skipped and started == EXPECTED + [TARGET]
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0 if success else 1)


if __name__ == "__main__":
    main()
