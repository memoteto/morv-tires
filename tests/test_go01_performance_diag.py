"""Measure real posting, reporting and backup latency on isolated, populated shop databases."""
import argparse
import hashlib
import json
import os
import platform
import sqlite3
import statistics
import sys
import tempfile
import tracemalloc
import unittest
from contextlib import closing
from pathlib import Path
from time import perf_counter

from morv.core import security
from morv.core.sales_rules import Payment
from morv.infra import (backup, business_alerts, dashboard_view, global_search, installments,
                        inventory, ledger, purchasing, reports, sales, users)
from morv.infra.db.bootstrap import open_main_db
from morv.infra.db.connection import open_reader
from tests.test_backup_crypto import PW
from tools.seed_fake import seed_activity

START, END = "2026-01-01", "2026-11-30"
SCALES = {"small": (100, 1000, 100), "medium": (1000, 10000, 1000), "large": (10000, 100000, 10000)}


def _emit(case, **values):
    print("GO01_PERF " + json.dumps({"case": case, **values}, ensure_ascii=True, sort_keys=True), flush=True)


def _timed(fn):
    t = perf_counter()
    value = fn()
    return value, (perf_counter() - t) * 1000


def _summary(samples):
    ordered = sorted(samples)
    return dict(samples=len(samples), median_ms=round(statistics.median(samples), 3),
                p95_ms=round(ordered[(95 * len(samples) + 99) // 100 - 1], 3),
                max_ms=round(ordered[-1], 3))


def _digest(con):
    h = hashlib.sha256()
    for line in con.iterdump():
        h.update(line.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


class PerformanceDiagnostic(unittest.TestCase):
    def _integrity(self, con):
        self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(ledger.unbalanced_entries(con), [])
        self.assertEqual(ledger.incomplete_entries(con), [])
        self.assertEqual(ledger.open_entries(con), [])
        self.assertEqual(inventory.reconcile(con), [])
        self.assertEqual(inventory.book_value(con), ledger.account_balance(con, "1410"))

    def _scale(self, name):
        n_items, n_sales, n_contracts = SCALES[name]
        previous = os.environ.get("MORV_DATA_DIR")
        _emit("start", scale=name, python=sys.version.split()[0], sqlite=sqlite3.sqlite_version,
              platform=platform.system(), machine=platform.machine(), cpu_count=os.cpu_count(),
              processor=platform.processor(), items=n_items, cash_sales=n_sales, contracts=n_contracts)
        try:
            with tempfile.TemporaryDirectory(prefix="morv-go01-perf-") as tmp:
                os.environ["MORV_DATA_DIR"] = tmp
                path = Path(tmp) / "bench.db"
                with closing(open_main_db(path)) as con:
                    self._workload(con, path, name, n_items, n_sales, n_contracts)
        finally:
            if previous is None:
                os.environ.pop("MORV_DATA_DIR", None)
            else:
                os.environ["MORV_DATA_DIR"] = previous

    def _workload(self, con, path, name, n_items, n_sales, n_contracts):
        admin = users.create_user(con, None, "admin", "Diagnostic admin", "Admin12345", "manager")
        ids, seed_ms = _timed(lambda: seed_activity(con, admin, n_items, n_sales))
        supplier = con.execute("SELECT min(id) FROM suppliers").fetchone()[0]
        service = con.execute(
            "INSERT INTO items(kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
            "VALUES('service','GO01-SERVICE','Service','service',1200000,1200000,1200000) RETURNING id"
        ).fetchone()[0]
        customers = [con.execute(
            "INSERT INTO customers(name,name_norm,mobile,credit_limit) VALUES(?,?,?,0) RETURNING id",
            (f"Diagnostic customer {i}", f"diagnostic customer {i}", f"010{i:08d}")).fetchone()[0]
            for i in range(min(50, n_contracts))]
        contracts = []
        t = perf_counter()
        for i in range(n_contracts):
            sale = sales.post_sale(con, admin, request_key=f"go01-ic-sale-{i:08d}",
                                  customer_id=customers[i % len(customers)], sale_date="2026-11-01",
                                  lines=[sales.SaleLineIn(service, 1, 1200000)],
                                  payments=[Payment("installment", 1200000)])
            doc = installments.post_contract(con, admin, request_key=f"go01-contract-{i:08d}", sale_id=sale.id,
                                             down=200000, rate_bp=1500, months=10, first_due="2026-11-13",
                                             national_id="29001011201234", down_method="transfer",
                                             contract_date="2026-11-01")
            contracts.append(doc.id)
            if i % 2 == 0:
                installments.collect_payment(con, admin, request_key=f"go01-seed-pay-{i:08d}",
                                              contract_id=doc.id, amount=115000, method="transfer",
                                              payment_date="2026-11-20")
        _emit("seed", scale=name, cash_seed_ms=round(seed_ms, 1),
              contract_seed_ms=round((perf_counter()-t)*1000, 1), contracts=len(contracts),
              cash_sales=n_sales, installment_sales=n_contracts)
        self.assertEqual(con.execute("PRAGMA synchronous").fetchone()[0], 2)
        self.assertEqual(con.execute("SELECT count(*) FROM sales").fetchone()[0], n_sales+n_contracts)
        self.assertEqual(con.execute("SELECT count(*) FROM installment_rows").fetchone()[0], n_contracts*10)
        self.assertEqual(ledger.account_balance(con, "1320"), n_contracts*1150000-((n_contracts+1)//2)*115000)
        initial_qty = inventory.on_hand(con, ids[0])
        initial_stock = ledger.account_balance(con, "1410")
        initial_card = ledger.account_balance(con, "1220")
        initial_payable = ledger.account_balance(con, "2110")
        times = {"sale": [], "purchase": [], "installment_collection": []}
        for i in range(20):
            doc, ms = _timed(lambda i=i: sales.post_sale(
                con, admin, request_key=f"go01-timed-sale-{i:04d}", customer_id=None, sale_date=END,
                lines=[sales.SaleLineIn(ids[0], 1, 150000)],
                payments=[Payment("card", 150000, reference="GO01")]))
            self.assertEqual(doc.total, 150000)
            times["sale"].append(ms)
            doc, ms = _timed(lambda i=i: purchasing.post_invoice(
                con, admin, request_key=f"go01-timed-buy-{i:04d}", supplier_id=supplier,
                supplier_invoice_no=f"GO01-B-{i:04d}", invoice_date=END,
                lines=[purchasing.PurchaseLine(ids[0], 2, 100000, "2324")]))
            self.assertEqual(doc.total, 200000)
            times["purchase"].append(ms)
            doc, ms = _timed(lambda i=i: installments.collect_payment(
                con, admin, request_key=f"go01-timed-collect-{i:04d}", contract_id=contracts[i],
                amount=115000, method="transfer", payment_date="2026-11-21"))
            self.assertEqual(doc.amount, 115000)
            times["installment_collection"].append(ms)
        self.assertEqual(inventory.on_hand(con, ids[0]), initial_qty+20)
        self.assertEqual(ledger.account_balance(con, "1410"), initial_stock+2000000)
        self.assertEqual(ledger.account_balance(con, "1220"), initial_card+3000000)
        self.assertEqual(ledger.account_balance(con, "2110"), initial_payable-4000000)
        self.assertEqual(ledger.account_balance(con, "1320"),
                         n_contracts*1150000-((n_contracts+1)//2+20)*115000)
        _emit("posting", scale=name, synchronous="FULL", **{k: _summary(v) for k, v in times.items()})
        self._integrity(con)
        before = _digest(con)
        readers = {
            "dashboard_month": lambda c: dashboard_view.get(c, period="month", today=END, by=admin,
                                                            include_alerts=False),
            "notifications": lambda c: business_alerts.active(c, admin, today=END, cache={}),
            "global_search": lambda c: global_search.search(c, admin, "T00000"),
            "sales_profit": lambda c: reports.build_for(c, admin, "sales_profit", START, END, "item"),
            "stock_valuation": lambda c: reports.build_for(c, admin, "stock_valuation", START, END),
            "trial": lambda c: reports.build_for(c, admin, "trial", START, END),
            "journal_screen": lambda c: reports.build_for(c, admin, "journal", START, END),
            "installment_expected": lambda c: reports.build_for(c, admin, "installment_expected", START, END),
            "installment_aging": lambda c: reports.build_for(c, admin, "aging", START, END),
        }
        for key, fn in readers.items():
            with closing(open_reader(path)) as reader:
                first, first_ms = _timed(lambda fn=fn: fn(reader))
                samples = []
                for _ in range(20):
                    value, ms = _timed(lambda fn=fn: fn(reader))
                    self.assertEqual(value, first)
                    samples.append(ms)
                if key == "global_search":
                    self.assertTrue(first)
                elif key == "dashboard_month":
                    total, count = con.execute("SELECT sum(total),count(*) FROM sales "
                                               "WHERE sale_date BETWEEN '2026-11-01' AND ?", (END,)).fetchone()
                    self.assertEqual((first.sales_total, first.sales_count), (total, count))
                elif key == "stock_valuation":
                    self.assertEqual(first.rows[-1][1][3], ledger.account_balance(con, "1410"))
                elif key == "trial":
                    self.assertEqual(first.rows[-1][1][-2], first.rows[-1][1][-1])
                elif key == "installment_aging":
                    self.assertEqual(first.rows[-1][1][-1], ledger.account_balance(con, "1320"))
                elif key == "sales_profit":
                    self.assertEqual(first.rows[-1][1][3], con.execute("SELECT sum(total) FROM sales").fetchone()[0])
                rows = len(first.rows) if hasattr(first, "rows") else len(first) if isinstance(first, tuple) else None
                _emit("read", scale=name, operation=key, first_ms=round(first_ms, 3), rows=rows,
                      **_summary(samples))
        target = path.parent / "journal.csv"
        with closing(open_reader(path)) as reader:
            _, export_ms = _timed(lambda: reports.journal_csv_for(reader, admin, START, END, str(target)))
            self.assertGreater(target.stat().st_size, 0)
            tracemalloc.start()
            try:
                reports.journal_csv_for(reader, admin, START, END, str(target))
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        self.assertEqual(_digest(con), before)
        _emit("journal_export", scale=name, elapsed_ms=round(export_ms, 3), csv_bytes=target.stat().st_size,
              python_peak_bytes_separate_run=peak, reports_left_data_unchanged=True)
        backup.setup_encryption(con, PW, security.new_recovery_key())
        before = _digest(con)
        saved, backup_ms = _timed(lambda: backup.create_backup(con, "manual"))
        self.assertTrue(saved.ok)
        restored = path.parent / "restored.db"
        _, restore_ms = _timed(lambda: backup.restore_file(restored, saved.path, secret=PW))
        with closing(open_main_db(restored)) as copy:
            self.assertEqual(_digest(copy), before)
            self._integrity(copy)
        _emit("backup_restore", scale=name, backup_ms=round(backup_ms, 3), restore_ms=round(restore_ms, 3),
              backup_bytes=saved.size_bytes, logical_db_bytes=con.execute("PRAGMA page_count").fetchone()[0]*
              con.execute("PRAGMA page_size").fetchone()[0], full_logical_digest_equal=True)

    def test_small(self):
        self._scale("small")

    def test_medium(self):
        self._scale("medium")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=tuple(SCALES), required=True)
    PerformanceDiagnostic()._scale(parser.parse_args().scale)
