"""Measure a read-only stock summary candidate on a fully migrated fake shop."""
import hashlib
import json
import os
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from morv.infra import inventory, purchasing, stock_view, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.purchasing import PurchaseLine
from tools.seed_fake import seed_activity


class Candidate:
    def __init__(self, con):
        self.con = con
        self.last = None

    def execute(self, sql, params):
        old_select = ("SELECT i.id, i.name, i.code, i.kind, coalesce(l.q, 0), "
                      "coalesce(l.n, 0), coalesce(c.v, 0), i.min_qty ")
        new_select = ("WITH page AS MATERIALIZED (SELECT i.id, i.name, i.code, i.kind, "
                      "coalesce(l.q, 0) q, coalesce(l.n, 0) n, i.min_qty, i.name_norm ")
        old_join = ("LEFT JOIN (SELECT item_id, sum(cost_remaining) v FROM cost_layers "
                    "GROUP BY item_id) c ON c.item_id = i.id ")
        tail = (") SELECT id, name, code, kind, q, n, coalesce((SELECT sum(cost_remaining) "
                "FROM cost_layers WHERE item_id=page.id AND qty_remaining>0), 0), min_qty "
                "FROM page ORDER BY name_norm")
        assert sql.startswith(old_select) and sql.count(old_join) == 1, sql
        rewritten = sql.replace(old_select, new_select, 1).replace(old_join, "", 1) + tail
        self.last = (sql, rewritten, params)
        return self.con.execute(rewritten, params)


def state(con):
    return hashlib.sha256("\n".join(con.iterdump()).encode()).hexdigest()


def benchmark(con, label):
    candidate = Candidate(con)
    counts = {table: con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
              for table in ("items", "stock_lots", "cost_layers", "journal_entries", "journal_lines")}
    before = state(con)
    assert not inventory.reconcile(con)
    con.execute("PRAGMA query_only=ON")
    cases = []
    try:
        for query in ("T01499", "T000", "T", "", "not-found"):
            for filter_key in ("all", "stock", "low", "unknown"):
                for limit, offset in ((1, 0), (300, 0), (300, 300), (300, 1800)):
                    args = (query, filter_key, limit, offset)
                    expected = stock_view.summary(con, *args)
                    actual = stock_view.summary(candidate, *args)
                    assert actual == expected, (label, args, actual[:3], expected[:3])
                    if limit == 300 and offset == 0 and filter_key in ("all", "low"):
                        timings = [[], []]
                        for trial in range(7):
                            for index in ((0, 1) if trial % 2 == 0 else (1, 0)):
                                start = time.perf_counter_ns()
                                rows = stock_view.summary((con, candidate)[index], *args)
                                timings[index].append((time.perf_counter_ns() - start) / 1e6)
                                assert rows == expected
                        old, new = map(statistics.median, timings)
                        cases.append({"query": query, "filter": filter_key, "rows": len(expected),
                                      "old_median_ms": old, "new_median_ms": new,
                                      "old_max_ms": max(timings[0]), "new_max_ms": max(timings[1])})
        stock_view.summary(candidate, "T01499")
        old, new, params = candidate.last
        plans = [con.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall() for sql in (old, new)]
        assert state(con) == before
        assert not inventory.reconcile(con)
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        report = {"label": label, "counts": counts, "exact_comparisons": 80,
                  "unchanged_database": True, "cases": cases, "plans": plans}
        print("STOCK_AB " + json.dumps(report, ensure_ascii=False), flush=True)
        return report
    finally:
        con.execute("PRAGMA query_only=OFF")


def main():
    print("STOCK_ENV " + sqlite3.sqlite_version, flush=True)
    with tempfile.TemporaryDirectory(prefix="morv-stock-ab-") as folder:
        os.environ["MORV_DATA_DIR"] = folder
        con = open_main_db(Path(folder) / "fake.db")
        try:
            by = users.create_user(con, None, "admin", "Fake manager", "Admin12345", "manager")
            ids = seed_activity(con, by, 1500, 0)
            # Equal normalized names, zero-stock and inactive records exercise paging and filtering.
            con.execute("UPDATE items SET name_norm='same name' WHERE id IN (?,?)", tuple(ids[:2]))
            con.execute("UPDATE items SET active=0 WHERE id=?", (ids[2],))
            inventory.issue(con, by, ids[3], 100000, source_type="t", source_id=1,
                            source_line_id=1, issue_date="2026-12-01")
            con.execute("UPDATE items SET min_qty=200000 WHERE id BETWEEN ? AND ?", (ids[0], ids[99]))
            reports = [benchmark(con, "initial")]
            evidence = Path("stock-summary-evidence.json")
            evidence.write_text(json.dumps(reports, indent=2), encoding="utf-8")
            con.execute("UPDATE items SET active=1 WHERE id=?", (ids[2],))
            supplier = con.execute("SELECT id FROM suppliers LIMIT 1").fetchone()[0]
            for round_no in range(7):
                for start in range(0, len(ids), 50):
                    lines = [PurchaseLine(item, 4, 100000 + round_no, "2124")
                             for item in ids[start:start + 50]]
                    purchasing.post_invoice(
                        con, by, request_key=f"stock-ab-{round_no:02d}-{start:05d}", supplier_id=supplier,
                        supplier_invoice_no=f"AB-{round_no}-{start}", invoice_date="2026-06-01", lines=lines)
                print(f"STOCK_SEED round={round_no + 1}", flush=True)
            con.execute("UPDATE items SET active=0 WHERE id=?", (ids[2],))
            reports.append(benchmark(con, "grown"))
            evidence.write_text(json.dumps(reports, indent=2), encoding="utf-8")
        finally:
            con.close()
            os.environ.pop("MORV_DATA_DIR", None)


if __name__ == "__main__":
    main()
