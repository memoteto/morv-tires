"""Measure SQLite writer contention with synthetic stock and posted ledger invariants."""
import json
import sqlite3
import threading
import time
import traceback

from morv.infra import inventory, ledger
from morv.infra.db.connection import open_db, transaction
from tests import test_purchasing as fixtures


class SqliteContentionDiagnostic(fixtures.Base):
    def worker(self, index, gate, source, results, ready=None):
        started = time.monotonic_ns()
        record = {"worker": index, "phase": "open", "events": []}
        con = None
        error = None
        phase_start = started
        awaiting_first = False

        def elapsed():
            return (time.monotonic_ns() - started) // 1000

        def trace(sql):
            nonlocal awaiting_first
            verb = sql.strip().split(None, 1)[0].upper()
            if verb in ("BEGIN", "COMMIT", "ROLLBACK"):
                record["events"].append((verb, elapsed()))
                awaiting_first = verb == "BEGIN"
            elif awaiting_first:
                record["events"].append(("first_statement_after_begin", elapsed()))
                awaiting_first = False
            record["last_verb"] = verb

        try:
            con = open_db(self.path)
            record["open_us"] = elapsed()
            record["busy_timeout_ms"] = con.execute("PRAGMA busy_timeout").fetchone()[0]
            con.set_trace_callback(trace)
            record["phase"] = "gate"
            if ready is not None:
                ready.set()
            gate()
            record["phase"] = "issue"
            phase_start = time.monotonic_ns()
            inventory.issue(con, self.admin, self.tire, 3, source_type="sale",
                            source_id=source, source_line_id=1)
            record["phase"] = "posted"
        except Exception as exc:  # noqa: BLE001 - preserve exact type and traceback for diagnosis
            error = exc
            record["error_type"] = type(exc).__name__
            record["error"] = str(exc)
            record["sqlite_errorcode"] = getattr(exc, "sqlite_errorcode", None)
            record["sqlite_errorname"] = getattr(exc, "sqlite_errorname", None)
            if not isinstance(exc, inventory.StockError):
                record["traceback"] = traceback.format_exc()
        finally:
            record["phase_elapsed_us"] = (time.monotonic_ns() - phase_start) // 1000
            record["elapsed_us"] = elapsed()
            if con is not None:
                record["in_transaction"] = con.in_transaction
                con.close()
            if ready is not None:
                ready.set()
            results.append((record, error))

    def report(self, label, results):
        print("FQA11_SQLITE " + json.dumps({"scenario": label, "sqlite": sqlite3.sqlite_version,
                                           "workers": [record for record, _ in results]},
                                          ensure_ascii=True), flush=True)
        self.assertTrue(all(not record.get("in_transaction", False) for record, _ in results))

    def reconcile(self, qty, cost, issues):
        self.assertEqual(inventory.on_hand(self.con, self.tire), qty)
        self.assertEqual(inventory.book_value(self.con, self.tire), qty * 100_000)
        self.assertEqual(ledger.account_balance(self.con, "5110"), cost)
        self.assertEqual(ledger.account_balance(self.con, "1410"), qty * 100_000)
        self.assertEqual(self.con.execute("SELECT count(*) FROM stock_issues").fetchone()[0], issues)
        self.assertEqual(ledger.unbalanced_entries(self.con), [])
        self.assertEqual(ledger.incomplete_entries(self.con), [])
        self.assertEqual(ledger.open_entries(self.con), [])
        self.assertReconciled()
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertFalse(self.con.in_transaction)

    def test_repeated_same_source_line_contention(self):
        for round_no in range(1, 9):
            self.buy(self.tire, 10, 100_000, "2024")
            barrier = threading.Barrier(4)
            results = []
            threads = [threading.Thread(target=self.worker,
                                        args=(i, lambda gate=barrier: gate.wait(timeout=10), round_no, results))
                       for i in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
            self.report(f"race-{round_no}", results)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual(len(results), 4)
            errors = [error for _, error in results if error is not None]
            self.assertEqual(len(errors), 3, errors)
            self.reconcile(round_no * 7, round_no * 300_000, round_no)
            self.assertTrue(all(isinstance(error, inventory.StockError) for error in errors), errors)

    def test_writer_timeout_rollback_and_safe_retry(self):
        self.buy(self.tire, 10, 100_000, "2024")
        before = tuple(self.con.iterdump())
        ready, start = threading.Event(), threading.Event()
        results = []

        def gate():
            if not start.wait(timeout=15):
                raise RuntimeError("Diagnostic writer was not started")

        thread = threading.Thread(target=self.worker, args=(0, gate, 99, results, ready))
        thread.start()
        try:
            self.assertTrue(ready.wait(timeout=15))
            with self.assertRaisesRegex(RuntimeError, "Deliberate rollback"), transaction(self.con):
                inventory.issue_in_tx(self.con, self.admin, self.tire, 3, source_type="sale",
                                      source_id=99, source_line_id=1)
                start.set()
                thread.join(timeout=15)
                self.assertFalse(thread.is_alive())
                self.report("held-writer", results)
                self.assertEqual(len(results), 1)
                record, error = results[0]
                self.assertIsInstance(error, sqlite3.OperationalError)
                self.assertEqual(record["sqlite_errorcode"], sqlite3.SQLITE_BUSY)
                self.assertEqual(record["phase"], "issue")
                raise RuntimeError("Deliberate rollback")
        finally:
            start.set()
            thread.join(timeout=15)
        self.assertEqual(tuple(self.con.iterdump()), before)
        self.reconcile(10, 0, 0)
        inventory.issue(self.con, self.admin, self.tire, 3, source_type="sale",
                        source_id=99, source_line_id=1)
        self.reconcile(7, 300_000, 1)
        after = tuple(self.con.iterdump())
        with self.assertRaises(inventory.StockError):
            inventory.issue(self.con, self.admin, self.tire, 3, source_type="sale",
                            source_id=99, source_line_id=1)
        self.assertEqual(tuple(self.con.iterdump()), after)
