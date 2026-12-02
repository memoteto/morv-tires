"""Diagnostic: replay ubuntu shard 0 modules in order with a stylesheet census; never merge."""
import argparse
import gc
import json
import os
import sys
import unittest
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
    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import qVersion
    from PySide6.QtWidgets import QApplication
    from morv.ui import theme
    from qss_hook import DestroyHook
    original = theme.apply
    hook = DestroyHook()
    print(f"VERSIONS python={sys.version.split()[0]} pyside={pyside_version} qt={qVersion()}", file=sys.stderr, flush=True)

    def apply(app, *args, **kwargs):
        widgets = QApplication.allWidgets()
        for widget in widgets:
            hook.watch(widget)
        print("\nQSS_BEGIN " + json.dumps({"n": len(widgets), "gc": gc.get_count()}), file=sys.stderr, flush=True)
        del widgets  # a live list would pin wrappers and change the lifetimes being observed
        with hook.window():
            result = original(app, *args, **kwargs)
        print("QSS_END " + json.dumps({"destroyed_inside": len(hook.hits), "hits": hook.hits[:5]}),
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
