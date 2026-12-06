"""Profile actual report SQL on a reusable, isolated synthetic database."""
import argparse
import re
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path
from time import perf_counter

from morv.infra import business_alerts, dashboard_view, reports, users
from morv.infra.db.bootstrap import open_main_db
from tests import test_go01_performance_diag as perf
from tests.test_go01_performance_diag import (
    END, SCALES, START, _digest, _summary, _timed,
)


class SeedOnly:
    def _integrity(self, con):
        perf.PerformanceDiagnostic()._integrity(con)
        raise SeedComplete

    _workload = perf.PerformanceDiagnostic._workload
    def assertEqual(self, first, second):
        unittest.TestCase().assertEqual(first, second)


class SeedComplete(Exception):
    pass


def _emit(case, **values):
    print("GO01_SQL " + json.dumps(dict(case=case, **values), ensure_ascii=True), flush=True)


def _prepare(folder, scale):
    folder.mkdir(mode=0o700, parents=False, exist_ok=False)
    os.environ["MORV_DATA_DIR"] = str(folder)
    path = folder / "bench.db"
    with closing(open_main_db(path)) as con:
        try:
            SeedOnly()._workload(con, path, scale, *SCALES[scale])
        except SeedComplete:
            pass
        else:
            raise AssertionError("Missing seed completion boundary")
        fingerprint = _digest(con)
    (folder / "synthetic.json").write_text(
        json.dumps(dict(scale=scale, digest=fingerprint)), encoding="utf-8")
    return path


def _reader(path):
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    con.execute("PRAGMA busy_timeout=3000")
    return con


def _measure(con, name, fn, repeats):
    baseline, first = _timed(fn)
    samples = []
    for _ in range(repeats):
        value, elapsed = _timed(fn)
        if value != baseline:
            raise AssertionError(name + ": inconsistent result")
        samples.append(elapsed)
    statements = []
    con.set_trace_callback(statements.append)
    try:
        if fn() != baseline:
            raise AssertionError(name + ": traced result differs")
    finally:
        con.set_trace_callback(None)
    _emit("operation", operation=name, first_ms=first, **_summary(samples),
          statements=len(statements),
          result_sha256=hashlib.sha256(repr(baseline).encode()).hexdigest())
    counts = Counter()
    representatives = {}
    for sql in statements:
        if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
            continue
        shape = re.sub(r"\x27(?:\x27\x27|[^\x27])*\x27|\b\d+\b", "?", sql)
        counts[shape] += 1
        representatives.setdefault(shape, sql)
    for shape, sql in representatives.items():
        plan = list(con.execute("EXPLAIN QUERY PLAN " + sql))
        # Count VM instructions approximately without changing the query plan.
        ticks = [0]

        def progress(ticks=ticks):
            ticks[0] += 1
            return 0

        start = perf_counter()
        count = sum(1 for _ in con.execute(sql))
        elapsed = (perf_counter() - start) * 1000
        con.set_progress_handler(progress, 1000)
        try:
            if sum(1 for _ in con.execute(sql)) != count:
                raise AssertionError("Query replay row count differs")
        finally:
            con.set_progress_handler(None, 0)
        _emit("query", operation=name, sql=sql, plan=plan, rows=count,
              full_replay_ms=round(elapsed, 3), vm_steps_lower_bound=ticks[0]*1000,
              occurrences=counts[shape])
    return baseline


def _run(folder, scale, repeats):
    marker = folder / "synthetic.json"
    if not marker.is_file():
        raise ValueError("Missing synthetic fixture marker")
    meta = json.loads(marker.read_text(encoding="utf-8"))
    if meta["scale"] != scale:
        raise ValueError("Fixture scale mismatch")
    path = folder / "bench.db"
    os.environ["MORV_DATA_DIR"] = str(folder)
    with closing(_reader(path)) as con:
        before = _digest(con)
        if before != meta["digest"]:
            raise AssertionError("Synthetic fixture digest mismatch")
        admin, = users.list_users(con)
        if admin.username != "admin" or admin.display_name != "Diagnostic admin":
            raise AssertionError("Unexpected fixture identity")
        current = date.today().isoformat()
        if current <= END:
            raise AssertionError("Historical cutoff must precede today")
        cache = {}
        operations = {
            "stock_historical": lambda: reports.build_for(con, admin, "stock_valuation", START, END),
            "stock_current": lambda: reports.build_for(con, admin, "stock_valuation", START, current),
            "journal_screen": lambda: reports.build_for(con, admin, "journal", START, END),
            "dashboard": lambda: dashboard_view.get(con, period="month", today=END, by=admin,
                                                    include_alerts=False),
            "alerts_empty_cache": lambda: business_alerts.active(con, admin, today=END, cache={}),
            "alerts_reused_cache": lambda: business_alerts.active(con, admin, today=END, cache=cache),
            "sales_profit": lambda: reports.build_for(con, admin, "sales_profit", START, END, "item"),
            "trial": lambda: reports.build_for(con, admin, "trial", START, END),
        }
        results = {}
        for name, fn in operations.items():
            results[name] = _measure(con, name, fn, repeats)
        if results["alerts_empty_cache"] != results["alerts_reused_cache"]:
            raise AssertionError("Alert cache changed the result")
        if [row[1][:-1] for row in results["stock_historical"].rows] != [
                row[1][:-1] for row in results["stock_current"].rows]:
            raise AssertionError("Fixture stock rows differ")
        perf.PerformanceDiagnostic()._integrity(con)
        if _digest(con) != before:
            raise AssertionError("Read-only measurement changed data")
        _emit("verified", scale=scale, digest=before, unchanged=True, sqlite=sqlite3.sqlite_version)


class SqlProfileTest(unittest.TestCase):
    def test_small(self):
        previous = os.environ.get("MORV_DATA_DIR")
        try:
            with tempfile.TemporaryDirectory(prefix="morv-go01-sql-") as tmp:
                folder = Path(tmp) / "fixture"
                _prepare(folder, "small")
                _run(folder, "small", 3)
        finally:
            if previous is None:
                os.environ.pop("MORV_DATA_DIR", None)
            else:
                os.environ["MORV_DATA_DIR"] = previous


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=tuple(SCALES), required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats must be positive")
    folder = args.fixture.resolve()
    if not folder.exists():
        _prepare(folder, args.scale)
    _run(folder, args.scale, args.repeats)
