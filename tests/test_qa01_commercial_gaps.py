"""QA-01: measure only the previously uncovered party and purchase volumes.

The commercial workload is explicit opt-in; the normal test suite runs a small
fixture to verify the harness. See #358, #359, #367, #418 and #424 for earlier
sales/contracts/recovery/UI evidence. This purchase-only workload is not the
integrated commercial acceptance scenario.
"""
import argparse
import hashlib
import json
import os
import platform
import sqlite3
import statistics
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from time import perf_counter, process_time
from unittest.mock import patch

from morv.infra import customers, inventory, items, ledger, purchasing, reports, settings, suppliers, users
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_reader
from tools.seed_fake import seed

SCALES = {"small": (120, 30, 40, 90), "commercial": (50_000, 10_000, 5_000, 30_000)}
DAY, END = "2026-01-01", "2026-11-30"


def emit(case, **values):
    print("QA01 " + json.dumps({"case": case, **values}, sort_keys=True, ensure_ascii=True), flush=True)


def timed(fn):
    start, cpu = perf_counter(), process_time()
    result = fn()
    return result, (perf_counter() - start) * 1000, (process_time() - cpu) * 1000


def summary(values):
    ordered = sorted(values)
    return {"median_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(ordered[(95 * len(ordered) + 99) // 100 - 1], 3),
            "max_ms": round(ordered[-1], 3), "samples": len(ordered)}


def digest(con):
    h = hashlib.sha256()
    for line in con.iterdump():
        h.update(line.encode("utf-8") + b"\n")
    return h.hexdigest()


def peak_rss_bytes():
    if platform.system() != "Linux":
        return None
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024


class CommercialGapsTest(unittest.TestCase):
    def integrity(self, con, expected):
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(ledger.incomplete_entries(con), [])
        self.assertEqual(ledger.open_entries(con), [])
        self.assertEqual(inventory.reconcile(con), [])
        self.assertEqual(inventory.book_value(con), expected)
        self.assertEqual(ledger.account_balance(con, "1410"), expected)
        self.assertEqual(ledger.account_balance(con, "2110"), -expected)

    def run_scale(self, scale):
        n_customers, n_suppliers, n_items, n_purchases = SCALES[scale]
        repeats = 20 if scale == "commercial" else 3
        emit("start", scale=scale, customers=n_customers, suppliers=n_suppliers, items=n_items,
             purchases=n_purchases, python=sys.version.split()[0], sqlite=sqlite3.sqlite_version,
             platform=platform.platform(), cpu_count=os.cpu_count(), peak_rss_bytes=peak_rss_bytes())
        with tempfile.TemporaryDirectory(prefix="morv-qa01-gaps-") as tmp:
            with patch.dict(os.environ, {"MORV_DATA_DIR": tmp}):
                path = Path(tmp) / "qa01.db"
                with closing(open_main_db(path)) as con:
                    admin = users.create_user(con, None, "qa01_admin", "Diagnostic admin", "Admin12345", "manager")
                    self.assertEqual(settings.get(con, "tax.enabled", "0"), "0")
                    self.assertEqual(con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0], 0)
                    _, elapsed, cpu = timed(lambda: seed(con, admin, n_customers, n_items, n_suppliers))
                    self.assertEqual((customers.count(con), suppliers.count(con), items.count(con)),
                                     (n_customers, n_suppliers, n_items))
                    emit("parties_seeded", elapsed_ms=round(elapsed, 3), cpu_ms=round(cpu, 3))
                    expected = self.post_purchases(con, admin, n_purchases)
                    self.integrity(con, expected)
                    before = digest(con)
                    self.read_workload(con, path, admin, repeats, n_customers, n_suppliers, n_purchases, expected)
                    self.assertEqual(digest(con), before)
                    self.integrity(con, expected)
                    emit("complete", scale=scale, purchase_count=n_purchases, expected_piasters=expected,
                         data_unchanged=True, integrity="ok", foreign_keys=0,
                         database_bytes=con.execute("PRAGMA page_count").fetchone()[0]
                         * con.execute("PRAGMA page_size").fetchone()[0],
                         peak_rss_bytes=peak_rss_bytes())

    def post_purchases(self, con, admin, count):
        stock = con.execute("SELECT id,kind FROM items WHERE kind IN ('tire','battery') ORDER BY id").fetchall()
        parties = [r[0] for r in con.execute("SELECT id FROM suppliers ORDER BY id")]
        self.assertTrue(stock)
        self.assertTrue(parties)
        elapsed, cpu_times, expected, quantity = [], [], 0, 0
        timed_count = min(20, count)
        start = perf_counter()
        # Bulk fixture only; timed transactions use the normal FULL durability.
        con.execute("PRAGMA synchronous=OFF")
        try:
            for i in range(count):
                if i == count - timed_count:
                    con.execute("PRAGMA synchronous=FULL")
                    self.assertEqual(con.execute("PRAGMA synchronous").fetchone()[0], 2)
                    emit("durable_posting_start", seeded=i, elapsed_ms=round((perf_counter()-start)*1000, 3))
                item, kind = stock[i % len(stock)]
                qty, unit = 1 + i % 4, 100_000 + (i % 41) * 500
                line = purchasing.PurchaseLine(item, qty, unit, ("2324" if i % 2 else "2425") if kind == "tire" else None)
                doc, ms, cpu = timed(lambda i=i, line=line: purchasing.post_invoice(
                    con, admin, request_key=f"qa01-buy-{i:08d}", supplier_id=parties[i % len(parties)],
                    supplier_invoice_no=f"QA01-{i:08d}", invoice_date=DAY, lines=[line]))
                self.assertFalse(doc.replayed)
                self.assertEqual(doc.total, qty * unit)
                expected += qty * unit
                quantity += qty
                if i >= count - timed_count:
                    elapsed.append(ms)
                    cpu_times.append(cpu)
                if (i + 1) % 1000 == 0:
                    emit("purchase_seed_progress", posted=i+1, target=count)
        finally:
            con.execute("PRAGMA synchronous=FULL")
        self.assertEqual(con.execute("SELECT count(*),sum(total) FROM purchase_invoices").fetchone(),
                         (count, expected))
        self.assertEqual(con.execute("SELECT count(*),sum(qty_on_hand) FROM stock_lots").fetchone(),
                         (count, quantity))
        self.assertEqual(con.execute("SELECT count(*),sum(qty_remaining),sum(cost_remaining) FROM cost_layers").fetchone(),
                         (count, quantity, expected))
        emit("purchase_posting", durability="FULL", elapsed=summary(elapsed), cpu=summary(cpu_times))
        return expected

    def read_workload(self, con, path, admin, repeats, nc, ns, np, expected):
        cid, mobile, name = con.execute("SELECT id,mobile,name FROM customers ORDER BY id DESC LIMIT 1").fetchone()
        sid, supplier_mobile, supplier_name = con.execute(
            "SELECT id,mobile,name FROM suppliers ORDER BY id DESC LIMIT 1").fetchone()
        cases = (
            ("customer_mobile", lambda c: customers.search(c, mobile), 300),
            ("customer_name", lambda c: customers.search(c, name), 300),
            ("customer_deep_page", lambda c: customers.search(c, offset=max(0, nc-100), limit=100), 100),
            ("supplier_mobile", lambda c: suppliers.search(c, supplier_mobile), 300),
            ("supplier_name", lambda c: suppliers.search(c, supplier_name), 300),
            ("supplier_deep_page", lambda c: suppliers.search(c, offset=max(0, ns-100), limit=100), 100),
            ("purchases_report", lambda c: reports.build_for(c, admin, "purchases", DAY, END), None),
            ("supplier_performance", lambda c: reports.build_for(c, admin, "supplier_performance", DAY, END), None),
            ("supplier_aging", lambda c: reports.build_for(c, admin, "supplier_aging", DAY, END), None),
        )
        for key, fn, budget in cases:
            with closing(open_reader(path)) as reader:
                self.assertEqual(reader.execute("PRAGMA query_only").fetchone()[0], 1)
                first, first_ms, _ = timed(lambda fn=fn: fn(reader))
                rows = first.rows if hasattr(first, "rows") else first
                self.assertTrue(rows, key)
                if key == "customer_mobile":
                    self.assertTrue(any(r[0] == cid for r in rows))
                elif key == "supplier_mobile":
                    self.assertTrue(any(r[0] == sid for r in rows))
                elif key == "customer_deep_page":
                    self.assertEqual(len(rows), min(100, nc))
                elif key == "supplier_deep_page":
                    self.assertEqual(len(rows), min(100, ns))
                elif key == "purchases_report":
                    self.assertEqual(rows[-1][1][3], expected)
                elif key == "supplier_performance":
                    self.assertEqual((int(rows[-1][1][1]), rows[-1][1][2]), (np, expected))
                elif key == "supplier_aging":
                    self.assertEqual(rows[-1][1][-1], expected)
                wall, cpu = [], []
                for _ in range(repeats):
                    value, ms, cpu_ms = timed(lambda fn=fn: fn(reader))
                    self.assertEqual(value, first, key)
                    wall.append(ms)
                    cpu.append(cpu_ms)
                result = summary(wall)
                emit("read", operation=key, first_on_reopened_connection_ms=round(first_ms, 3),
                     elapsed=result, cpu=summary(cpu), rows=len(rows), peak_rss_bytes=peak_rss_bytes(),
                     existing_median_reference_ms=budget,
                     within_reference=None if budget is None else result["median_ms"] < budget)

    def test_small(self):
        self.run_scale("small")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=tuple(SCALES), required=True)
    CommercialGapsTest().run_scale(parser.parse_args().scale)
