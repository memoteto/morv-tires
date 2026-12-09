"""Temporary Windows diagnostic: trace SQLite contention without changing production code."""
import json
import sqlite3
import sys
import threading
import time
import traceback
from pathlib import Path
from unittest.mock import patch

from morv.infra import inventory, ledger
from tests.test_purchasing import ConcurrencyTest


def measure(test, number, test_body, hold_seconds=0):
    events = []
    lock = threading.Lock()
    start = time.monotonic_ns()
    original_connect = sqlite3.connect
    original_issue = inventory.issue_in_tx
    held = False

    def record(kind, **fields):
        with lock:
            events.append({"kind": kind, "thread": threading.current_thread().name,
                           "ms": round((time.monotonic_ns() - start) / 1e6, 3), **fields})

    class MeasuredConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            begin = time.monotonic_ns()
            label = sql.strip().split(None, 1)[0].upper()
            transaction = label in {"BEGIN", "COMMIT", "ROLLBACK"}
            error = None
            try:
                return super().execute(sql, parameters)
            except sqlite3.Error as exc:
                error = exc
                raise
            finally:
                duration = (time.monotonic_ns() - begin) / 1e6
                if transaction or sql.startswith(("PRAGMA busy_timeout=", "PRAGMA journal_mode=")) or duration >= 50 or error is not None:
                    record("sql", connection=id(self), statement=sql,
                           start_ms=round((begin - start) / 1e6, 3),
                           elapsed_ms=round(duration, 3),
                           error=repr(error) if error is not None else None,
                           sqlite_code=getattr(error, "sqlite_errorcode", None),
                           sqlite_name=getattr(error, "sqlite_errorname", None),
                           in_transaction=self.in_transaction)

    def measured_connect(*args, **kwargs):
        kwargs.setdefault("factory", MeasuredConnection)
        return original_connect(*args, **kwargs)

    def measured_issue(*args, **kwargs):
        nonlocal held
        record("issue_enter")
        if hold_seconds and not held:
            held = True
            record("control_hold_start", seconds=hold_seconds)
            time.sleep(hold_seconds)
            record("control_hold_end")
        try:
            result = original_issue(*args, **kwargs)
            record("issue_body_success", issue_id=result.issue_id, cost=result.cost_total)
            return result
        except Exception as exc:
            record("issue_body_error", error=repr(exc))
            raise
        finally:
            record("issue_leave")

    original_threads = test.run_threads

    def measured_threads(fn, n):
        def work(con, i):
            record("worker_enter", worker=i)
            try:
                result = fn(con, i)
                record("worker_success", worker=i)
                return result
            except Exception as exc:
                record("worker_error", worker=i, error=repr(exc),
                       sqlite_code=getattr(exc, "sqlite_errorcode", None),
                       sqlite_name=getattr(exc, "sqlite_errorname", None),
                       traceback=traceback.format_exc())
                raise
        return original_threads(work, n)

    error = None
    with patch.object(sqlite3, "connect", measured_connect), patch.object(
            inventory, "issue_in_tx", measured_issue), patch.object(
            test, "run_threads", measured_threads):
        try:
            test_body()
        except Exception:
            error = traceback.format_exc()
    con = test.con
    state = {
        "stock": inventory.on_hand(con, test.tire),
        "cost_of_sales": ledger.account_balance(con, "5110"),
        "source_rows": con.execute(
            "SELECT count(*), coalesce(sum(qty),0), coalesce(sum(cost_total),0) "
            "FROM stock_issues WHERE source_type='sale' AND source_id=5 AND source_line_id=1"
        ).fetchone(),
        "reconciliation": inventory.reconcile(con),
        "open_journals": ledger.open_entries(con),
        "integrity": con.execute("PRAGMA integrity_check").fetchall(),
        "foreign_keys": con.execute("PRAGMA foreign_key_check").fetchall(),
    }
    safe = (state["stock"] == 7 and state["cost_of_sales"] == 300000
            and tuple(state["source_rows"]) == (1, 3, 300000)
            and not state["reconciliation"] and not state["open_journals"]
            and state["integrity"] == [("ok",)] and not state["foreign_keys"])
    result = {"trial": number, "controlled_hold_seconds": hold_seconds,
              "original_test_passed": error is None, "original_test_error": error,
              "invariants_passed": safe, "state": state, "events": events}
    print("SQLITE_DIAG " + json.dumps(result, ensure_ascii=False, default=str), flush=True)
    return result


def trial(number, hold_seconds=0):
    test = ConcurrencyTest("test_same_source_line_issues_once_under_concurrency")
    test.setUp()
    try:
        return measure(test, number, test.test_same_source_line_issues_once_under_concurrency, hold_seconds)
    finally:
        test.tearDown()


def replay_shard():
    # Keep normal unittest discovery, fixtures, ordering, and the original test assertions.
    from tools import ci_shards

    original = ConcurrencyTest.test_same_source_line_issues_once_under_concurrency

    def measured_test(test):
        result = measure(test, "original-shard-0", lambda: original(test))
        Path("sqlite-contention-evidence.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        test.assertTrue(result["invariants_passed"], result["state"])
        test.assertTrue(result["original_test_passed"], result["original_test_error"])

    sys.argv = ["ci_shards.py", "run", "--platform", "windows-latest", "--count", "10",
                "--index", "0", "--report", "shard-report.json"]
    with patch.object(ConcurrencyTest, "test_same_source_line_issues_once_under_concurrency", measured_test):
        ci_shards.main()


def main():
    print(f"SQLITE_DIAG_ENV python={sys.version} sqlite={sqlite3.sqlite_version}", flush=True)
    results = [trial(i) for i in range(1, 17)]
    results.append(trial(17, hold_seconds=3.6))
    report = {"natural_trials": 16,
              "natural_failures": sum(not r["original_test_passed"] for r in results[:-1]),
              "all_invariants_passed": all(r["invariants_passed"] for r in results),
              "trials": results}
    Path("sqlite-contention-evidence.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("SQLITE_DIAG_SUMMARY " + json.dumps({
        k: v for k, v in report.items() if k != "trials"
    }), flush=True)
    # A controlled failure is evidence, not a release test success.
    return 0 if report["all_invariants_passed"] and not report["natural_failures"] else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--shard"]:
        replay_shard()
    else:
        raise SystemExit(main())
