"""Benchmark report builders on fake data: median and P95 timings with SQL time split from Python."""
import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

START, END = "2026-01-01", "2026-12-31"
SCENARIOS = {
    "sales_profit": lambda r, c: r.sales_profit(c, START, END),
    "top_items": lambda r, c: r.top_items(c, START, END),
    "daily_sales": lambda r, c: r.daily_sales(c, START, END),
    "stock_valuation": lambda r, c: r.stock_valuation(c, END),
    "slow_moving": lambda r, c: r.slow_moving(c, END, "30"),
    "slow_moving_past": lambda r, c: r.slow_moving(c, "2026-11-30", "30"),
    "stock_valuation_past": lambda r, c: r.stock_valuation(c, "2026-11-30"),
    "returns": lambda r, c: r.returns(c, START, END),
    "journal": lambda r, c: r.journal(c, START, END),
    "cash_flow": lambda r, c: r.cash_flow(c, START, END),
    "cash_flow_month": lambda r, c: r.cash_flow(c, "2026-06-01", "2026-06-30"),
    "balance_sheet": lambda r, c: r.balance_sheet(c, END),
    "balance_sheet_past": lambda r, c: r.balance_sheet(c, "2026-06-30"),
}


class _Clock:
    def __init__(self):
        self.sql = 0.0


class _Cursor:
    """Counts the time spent stepping a cursor, since rows are produced lazily."""

    def __init__(self, cursor, clock):
        self._c, self._k = cursor, clock

    def _timed(self, fn, *args):
        t = time.perf_counter()
        try:
            return fn(*args)
        finally:
            self._k.sql += time.perf_counter() - t

    def __iter__(self):
        it = iter(self._c)
        while True:
            t = time.perf_counter()
            try:
                row = next(it)
            except StopIteration:
                self._k.sql += time.perf_counter() - t
                return
            self._k.sql += time.perf_counter() - t
            yield row

    def fetchone(self):
        return self._timed(self._c.fetchone)

    def fetchall(self):
        return self._timed(self._c.fetchall)

    def __getattr__(self, name):
        return getattr(self._c, name)


class _Timed:
    """Connection proxy that accumulates SQL execution time into a clock."""

    def __init__(self, con, clock):
        self._con, self._k = con, clock

    def execute(self, *args):
        t = time.perf_counter()
        cur = self._con.execute(*args)
        self._k.sql += time.perf_counter() - t
        return _Cursor(cur, self._k)

    def __getattr__(self, name):
        return getattr(self._con, name)


def p95(values):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]


def measure(con, name, repeat):
    from morv.infra import reports
    totals, sqls, rows = [], [], 0
    for _ in range(repeat):
        clock = _Clock()
        t = time.perf_counter()
        rows = len(SCENARIOS[name](reports, _Timed(con, clock)).rows)
        totals.append((time.perf_counter() - t) * 1000)
        sqls.append(clock.sql * 1000)
    return {"rows": rows, "total_median_ms": round(statistics.median(totals), 1), "total_p95_ms": round(p95(totals), 1),
            "sql_median_ms": round(statistics.median(sqls), 1)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--items", type=int, default=1000)
    ap.add_argument("--sales", type=int, default=10000)
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--only", nargs="*", default=list(SCENARIOS))
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    from tools.seed_fake import seed_activity
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["MORV_DATA_DIR"] = tmp
        from morv.infra import users
        from morv.infra.db.bootstrap import open_main_db
        con = open_main_db(Path(tmp) / "bench.db")
        try:
            admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
            seed_activity(con, admin, args.items, args.sales)
            result = {"items": args.items, "sales": args.sales, "repeat": args.repeat,
                      "reports": {n: measure(con, n, args.repeat) for n in args.only}}
        finally:
            con.close()
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
