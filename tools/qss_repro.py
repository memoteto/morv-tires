"""Diagnostic: replay ubuntu shard 0 modules in order with a stylesheet census; never merge."""
import argparse
import gc
import json
import os
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import ci_shards  # noqa: E402


def selected_tests(index, count):
    discovered = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    tests = list(ci_shards.iter_tests(discovered))
    weights = json.loads(ci_shards.WEIGHTS.read_text(encoding="utf-8"))["weights"]["ubuntu-latest"]
    plan, _ = ci_shards.make_plan(tests, count, weights)
    return plan[index]


def modules_of(tests):
    seen = []
    for test in tests:
        name = type(test).__module__
        if name not in seen:
            seen.append(name)
    return seen


def install_census():
    import traceback

    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import qVersion
    from PySide6.QtWidgets import QApplication
    from morv.ui import theme
    original = theme.apply
    state = {"inside": False, "gc": False, "hits": []}
    print(f"VERSIONS python={sys.version.split()[0]} pyside={pyside_version} qt={qVersion()}", file=sys.stderr, flush=True)

    def on_gc(phase, info):
        state["gc"] = phase == "start"

    gc.callbacks.append(on_gc)

    def record(name, oid):
        if state["inside"]:
            stack = [f"{f.name}:{f.lineno}" for f in traceback.extract_stack(limit=7)[:-1]]
            state["hits"].append({"widget": name, "object": oid, "during_gc": state["gc"], "stack": stack})

    def watch(widget):
        name = f"{type(widget).__module__}.{type(widget).__name__}"
        oid = widget.objectName()
        widget.destroyed.connect(lambda *_a: record(name, oid))

    def control(app):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QWidget
        probe = QWidget()
        watch(probe)
        state["inside"], state["hits"] = True, []
        probe.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        state["inside"] = False
        print(f"CONTROL hook_records_deletion={len(state['hits']) == 1}", file=sys.stderr, flush=True)
        state["hits"] = []

    def apply(app, *args, **kwargs):
        if not state.get("controlled"):
            state["controlled"] = True
            control(app)
        widgets = QApplication.allWidgets()
        for widget in widgets:
            watch(widget)
        tops = [w for w in widgets if w.parent() is None]
        census = {"n": len(widgets), "tops": len(tops), "gc": gc.get_count(),
                  "top_classes": Counter(type(w).__name__ for w in tops).most_common(6)}
        print("QSS_CENSUS " + json.dumps(census), file=sys.stderr, flush=True)
        state["inside"], state["hits"] = True, []
        try:
            result = original(app, *args, **kwargs)
        finally:
            state["inside"] = False
        print("QSS_DONE " + json.dumps({"destroyed_inside": len(state["hits"]), "hits": state["hits"][:5]}),
              file=sys.stderr, flush=True)
        return result

    theme.apply = apply


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", type=int, default=0)
    parser.add_argument("--count", type=int, default=5)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--modules", default="", help="comma list of module indexes or lo:hi range")
    parser.add_argument("--census", action="store_true")
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    tests = selected_tests(args.index, args.count)
    order = modules_of(tests)
    if args.list:
        for i, m in enumerate(order):
            print(i, m, sum(1 for t in tests if type(t).__module__ == m))
        return
    if args.modules:
        keep = set()
        for part in args.modules.split(","):
            lo, _, hi = part.partition(":")
            keep.update(range(int(lo), int(hi or lo) + 1) if hi else [int(lo)])
        names = {order[i] for i in keep}
        tests = [t for t in tests if type(t).__module__ in names]
    if args.census:
        install_census()
    print(f"RUN {len(tests)} tests in {len(modules_of(tests))} modules", flush=True)
    ok = True
    for turn in range(args.repeat):
        print(f"TURN {turn + 1}", flush=True)
        result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(tests))
        ok = ok and result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)


if __name__ == "__main__":
    main()
