"""Measure fake-shop dashboard and search latency across source revisions on identical workloads."""
import argparse
import importlib.util
import json
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter


def measure(fn, runs):
    fn()
    samples = []
    for _ in range(runs):
        start = perf_counter()
        fn()
        samples.append((perf_counter() - start) * 1000)
    return {"median_ms": round(statistics.median(samples), 3),
            "p95_ms": round(sorted(samples)[(95 * runs + 99) // 100 - 1], 3)}


def run(n_items, n_sales, runs, seed_activity):
    from morv.infra import dashboard_view, users
    from morv.infra.db.bootstrap import open_main_db

    previous = os.environ.get("MORV_DATA_DIR")
    try:
        with tempfile.TemporaryDirectory(prefix="morv-ux-bench-") as tmp:
            os.environ["MORV_DATA_DIR"] = tmp
            con = open_main_db(Path(tmp) / "morv_tires.db")
            try:
                admin = users.create_user(con, None, "admin", "مدير وهمي", "Admin12345", "manager")
                seed_activity(con, admin, n_items, n_sales)
                day = "2026-11-30"
                view = dashboard_view.get(con, period="month", today=day, by=admin, include_alerts=False)
                out = {"items": n_items, "sales": n_sales, "repeats": runs, "as_of": day,
                       "sales_total": view.sales_total, "sales_count": view.sales_count,
                       "dashboard_month": measure(lambda: dashboard_view.get(
                           con, period="month", today=day, by=admin, include_alerts=False), runs)}
                if importlib.util.find_spec("morv.infra.global_search") is None:
                    out["global_search"] = "not implemented on this revision"
                else:
                    from morv.infra import global_search

                    code = "T00000"
                    if not global_search.search(con, admin, code):
                        raise AssertionError("The benchmark query did not match the seeded item")
                    out["global_search"] = measure(lambda: global_search.search(con, admin, code), runs)
                return out
            finally:
                con.close()
    finally:
        if previous is None:
            os.environ.pop("MORV_DATA_DIR", None)
        else:
            os.environ["MORV_DATA_DIR"] = previous


def main():
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=root, help="Clean source checkout to measure")
    parser.add_argument("--items", type=int, default=100)
    parser.add_argument("--sales", type=int, default=1000)
    parser.add_argument("--runs", type=int, default=20)
    args = parser.parse_args()
    if min(args.items, args.sales, args.runs) <= 0:
        parser.error("All sizes and repeat counts must be positive")
    source = args.source.resolve()
    if not (source / "morv" / "__init__.py").is_file():
        parser.error("Source must be a Morv Tires checkout")
    commit = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    if subprocess.check_output(["git", "-C", str(source), "status", "--porcelain"], text=True).strip():
        parser.error("Source checkout must be clean")
    sys.path.insert(0, str(root))
    from tools.seed_fake import seed_activity

    # The seed workload is identical; its function-local engine imports come from the chosen source.
    sys.path.insert(0, str(source))
    result = run(args.items, args.sales, args.runs, seed_activity)
    result["source_commit"] = commit
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
