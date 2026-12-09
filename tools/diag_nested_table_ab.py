"""Compare late population of the existing read-only summary table; no product edits."""
import inspect
import json
import statistics
import time
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt, qVersion
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from morv.ui import summary_widgets, theme
from morv.ui.widgets import dispose
from tools.diag_nested_tables import digest, geometry, settle, summary


def candidate():
    original = inspect.getsource(summary_widgets.add_table)
    early = "    model.reset_rows(rows)\n"
    end = "    return table\n"
    assert original.count(early) == original.count(end) == 1
    namespace = dict(vars(summary_widgets))
    exec(compile(original.replace(early, "", 1).replace(end, early + end, 1),
                 "<diagnostic-late-population>", "exec"), namespace)
    return namespace["add_table"]


def snapshot(root, view):
    model = view.model()
    image = root.grab().toImage()
    return (geometry(view), digest(view),
            tuple(view.rowHeight(i) for i in range(model.rowCount())),
            tuple(view.horizontalHeader().sectionResizeMode(i).value
                  for i in range(model.columnCount())),
            view.verticalHeader().sectionResizeMode(0).value if model.rowCount() else None,
            image)


def measure(app, build, functions, count, verify):
    samples = [[], []]
    ref = None
    for index in (0, 1, 1, 0, 1, 0, 0, 1, 0, 1, 1, 0):
        with patch.object(summary_widgets, "add_table", functions[index]):
            start = time.perf_counter_ns()
            root, view = build()
            try:
                created = time.perf_counter_ns()
                root.show()
                settle(app, root, view)
                finished = time.perf_counter_ns()
                assert view.model().rowCount() == count
                samples[index].append(((created-start)/1e6, (finished-start)/1e6))
                if verify:
                    snaps = []
                    for width in (430, 680, 430):
                        root.resize(width, 650)
                        settle(app, root, view)
                        for bottom in (False, True, False):
                            bar = view.verticalScrollBar()
                            bar.setValue(bar.maximum() if bottom else 0)
                            settle(app, root, view)
                            snaps.append(snapshot(root, view))
                    if ref is None:
                        ref = snaps
                    else:
                        for pos, (old, new) in enumerate(zip(ref, snaps, strict=True)):
                            assert old[:-1] == new[:-1], ("geometry/data mismatch", count, pos)
                            assert old[-1] == new[-1], ("pixel mismatch", count, pos)
            finally:
                dispose(root, app)
    return {"samples": samples, "median_build_ms": [statistics.median(x[0] for x in a) for a in samples],
            "median_total_ms": [statistics.median(x[1] for x in a) for a in samples],
            "exact_visual_states_per_visit": 9 if verify else 0}


def adaptive(count):
    root = QWidget()
    root.resize(430, 650)
    view = summary_widgets.add_table(QVBoxLayout(root), ["القسط", "التاريخ", "المبلغ", "الأصل"],
        [(str(i), "2026-12-01 12:00", "1,500.00", "1,300.00") for i in range(count)])
    return root, view


def main():
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    theme.load_bundled_fonts()
    print("NESTED_AB_ENV " + qVersion(), flush=True)
    functions = (summary_widgets.add_table, candidate())
    reports = []
    target = Path("nested-table-ab-evidence.json")
    for dark in (False, True):
        theme.apply(app, dark=dark)
        for name, build, count in (
                ("multiline", lambda: summary(30, True), 30),
                ("multiline", lambda: summary(300, True), 300),
                ("multiline", lambda: summary(1000, True), 1000),
                ("schedule", lambda: summary(30, False), 30),
                ("schedule", lambda: summary(300, False), 300),
                ("schedule", lambda: summary(1000, False), 1000),
                ("adaptive-cards", lambda: adaptive(30), 30)):
            report = {"case": name, "rows": count, "dark": dark,
                      **measure(app, build, functions, count, True)}
            reports.append(report)
            target.write_text(json.dumps(reports, indent=2), encoding="utf-8")
            print("NESTED_AB " + json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
