"""Diagnostic only: replay the exact failed Windows test prefix or its last test.

No production edits, GC suppression, retries, or changes to test expectations.
Instrumentation itself can affect timing; a passing run is not a causal result.
"""
import argparse
from collections import Counter
import faulthandler
import gc
import hashlib
import json
import os
import sys
import unittest
from pathlib import Path

from tools.ci_shards import WEIGHTS, iter_tests, make_plan

TARGET = "tests.test_ui_settings_hub.SettingsHubTest.test_header_reflows_on_resize_sidebar_and_font_without_losing_focus"
PREFIX_COUNT = 213
PREFIX_HASH = "0dff50ee62ef347350bda0c511ef254b05dd01a37524e69df5c751f63119368f"


def emit(marker, **fields):
    print("\nSQ338_" + marker + " " + json.dumps(fields, sort_keys=True), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("prefix", "isolated"), required=True)
    args = parser.parse_args()
    faulthandler.enable()
    from PySide6.QtCore import qVersion
    from PySide6.QtWidgets import QApplication
    from shiboken6 import getCppPointer, isValid, ownedByPython
    from morv.ui.control_feedback import ButtonHighlight, ControlFeedback

    root = Path(__file__).resolve().parent.parent
    tests = list(iter_tests(unittest.defaultTestLoader.discover(str(root / "tests"), top_level_dir=str(root))))
    weights = json.loads(WEIGHTS.read_text(encoding="utf-8"))["weights"]["windows-latest"]
    plan, _ = make_plan(tests, 10, weights)
    shard = plan[8]
    target_index = next(i for i, test in enumerate(shard) if test.id() == TARGET)
    prefix = shard[:target_index + 1]
    digest = hashlib.sha256("\n".join(test.id() for test in prefix).encode()).hexdigest()
    if len(prefix) != PREFIX_COUNT or digest != PREFIX_HASH:
        raise RuntimeError(f"Historical prefix mismatch: {len(prefix)} {digest}")
    selected = prefix if args.mode == "prefix" else prefix[-1:]
    emit("PLAN", mode=args.mode, count=len(selected), prefix_hash=digest, qt=qVersion(),
         image=os.environ.get("ImageVersion"), source=os.environ.get("GITHUB_SHA"))
    current = None
    depth = 0
    filter_depth = 0
    gc_in_style = 0
    gc_total = 0
    sheets = 0
    target_sheets = 0
    created_in_style = 0
    events = Counter()
    previous = {}
    origins = {}
    peak = 0
    phase1_leaks = []

    original_sheet = QApplication.setStyleSheet
    original_filter = ControlFeedback.eventFilter
    original_highlight = ButtonHighlight.__init__
    original_cleanup = unittest.TestCase._callCleanup

    def gc_callback(phase, info):
        nonlocal gc_in_style, gc_total
        if phase != "start":
            return
        gc_total += 1
        if depth:
            gc_in_style += 1
            emit("GC_IN_STYLE", test=current, generation=info["generation"],
                 sheet_depth=depth, filter_depth=filter_depth)

    def stylesheet(app, value):
        nonlocal depth, sheets, target_sheets
        depth += 1
        sheets += 1
        target = current == TARGET
        if target:
            target_sheets += 1
            emit("STYLE_BEGIN", call=target_sheets, depth=depth)
        try:
            return original_sheet(app, value)
        finally:
            if target:
                emit("STYLE_END", call=target_sheets, depth=depth, events=dict(events))
                events.clear()
            depth -= 1

    def event_filter(self, watched, event):
        nonlocal filter_depth
        if not depth:
            return original_filter(self, watched, event)
        filter_depth += 1
        try:
            if current == TARGET:
                events[str(int(event.type()))] += 1
            return original_filter(self, watched, event)
        finally:
            filter_depth -= 1

    def highlight(self, button, controller):
        nonlocal created_in_style
        if depth:
            created_in_style += 1
            emit("HIGHLIGHT_CREATED_IN_STYLE", test=current, filter_depth=filter_depth)
        original_highlight(self, button, controller)

    def cleanup(test, function, *a, **kw):
        target = test.id() == TARGET
        name = getattr(function, "__qualname__", type(function).__name__)
        if target:
            emit("CLEANUP_BEGIN", function=name)
        try:
            return original_cleanup(test, function, *a, **kw)
        finally:
            if target:
                emit("CLEANUP_END", function=name)

    def census(test_id, phase):
        # Store scalar identities and metadata only; never retain QWidget wrappers or flush events.
        # Pointer reuse between censuses can obscure lifetime; origins are diagnostic candidates.
        nonlocal previous, peak
        app = QApplication.instance()
        now = {}
        if app is not None:
            for widget in app.allWidgets():
                if isValid(widget):
                    key = getCppPointer(widget)[0]
                    parent = widget.parentWidget()
                    now[key] = (type(widget).__name__, parent is None, widget.isVisible(),
                                ownedByPython(widget))
        added = now.keys() - previous.keys()
        removed = previous.keys() - now.keys()
        for key in removed:
            origins.pop(key, None)
        for key in added:
            origins[key] = test_id
        peak = max(peak, len(now))
        if added or removed or test_id == TARGET:
            by_type = Counter(now[key][0] for key in added)
            roots = Counter(now[key][0] for key in now if now[key][1])
            emit("CENSUS", test=test_id, phase=phase, total=len(now),
                 added=len(added), removed=len(removed),
                 added_types=dict(by_type.most_common(12)), roots=dict(roots.most_common(12)))
        if phase == "after" and test_id.startswith("tests.test_ui_phase1.") and added:
            phase1_leaks.append((test_id, len(added)))
            emit("PHASE1_LEAK", test=test_id, count=len(added))
        if test_id == TARGET:
            survivors = Counter(origins[key] for key in now if origins.get(key) != TARGET)
            roots = Counter((origins.get(key, "unknown"), now[key][0], now[key][2], now[key][3])
                            for key in now if now[key][1])
            emit("TARGET_CENSUS", phase=phase, total=len(now),
                 previous_origins=survivors.most_common(20),
                 root_origins=[(list(k), v) for k, v in roots.most_common(30)])
        previous = now

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            nonlocal current
            current = test.id()
            faulthandler.dump_traceback_later(120, repeat=False)
            super().startTest(test)
            if current.startswith("tests.test_ui_phase1."):
                census(current, "before")
            if current == TARGET:
                census(current, "before")
                emit("TARGET_BEGIN", gc_counts=gc.get_count())

        def stopTest(self, test):
            nonlocal current
            super().stopTest(test)
            faulthandler.cancel_dump_traceback_later()
            census(current, "after")
            if current == TARGET:
                emit("TARGET_END")
            current = None

    QApplication.setStyleSheet = stylesheet
    ControlFeedback.eventFilter = event_filter
    ButtonHighlight.__init__ = highlight
    unittest.TestCase._callCleanup = cleanup
    gc.callbacks.append(gc_callback)
    try:
        result = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(unittest.TestSuite(selected))
        success = (result.wasSuccessful() and result.testsRun == len(selected)
                   and not result.skipped and target_sheets > 0)
        emit("SUMMARY", mode=args.mode, tests=result.testsRun, expected=len(selected), success=success,
             sheets=sheets, target_sheets=target_sheets, gc_total=gc_total,
             gc_in_style=gc_in_style, created_in_style=created_in_style, peak_widgets=peak,
             phase1_leaking_tests=len(phase1_leaks), phase1_new_widgets=sum(n for _, n in phase1_leaks))
        # Same observational invariant on both arms. A leak is a failing diagnostic.
        success = success and not phase1_leaks
    finally:
        faulthandler.cancel_dump_traceback_later()
        gc.callbacks.remove(gc_callback)
        QApplication.setStyleSheet = original_sheet
        ControlFeedback.eventFilter = original_filter
        ButtonHighlight.__init__ = original_highlight
        unittest.TestCase._callCleanup = original_cleanup
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0 if success else 1)


if __name__ == "__main__":
    main()
