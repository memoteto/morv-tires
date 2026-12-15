"""Measure real notification refreshes on one disposable commercial-size fixture.

The existing report benchmark's installment schedules are synthetic. This measures
read latency and stability, not commercial accounting acceptance.
"""
import argparse
import hashlib
import json
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
from contextlib import closing
from functools import wraps
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter, process_time

ROOT = Path(__file__).resolve().parent.parent
SCALES = {
    "smoke": (100, 500, 100, 20, 300, 100, 20),
    "commercial": (5000, 100000, 30000, 10000, 50000, 10000, 1000),
}
TABLES = ("customers", "suppliers", "items", "sales", "purchase_invoices",
          "installment_contracts", "installment_rows", "journal_entries", "journal_lines",
          "cost_layers", "cost_allocations", "bank_reconciliations")


def commit(source):
    return subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()


def summary(values):
    ordered = sorted(values)
    return {"median_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(ordered[(95 * len(ordered) + 99) // 100 - 1], 3),
            "max_ms": round(ordered[-1], 3), "samples": len(ordered)}


def measure(source, database, user_id, today, repeats):
    # Each revision runs in its own interpreter with its own empty application cache.
    sys.path.insert(0, str(source))
    from morv.core import eir
    from morv.infra import (bank_reconciliation, business_alerts, cash_closing, installment_view,
                            interest_review, inventory_writedowns, period_lock, reports, stock_asof,
                            stock_view, suspended_balances, users)
    from morv.infra.db.connection import open_reader, read_snapshot

    sources = (
        (eir, "calculate"), (interest_review, "review"), (installment_view, "list_view"),
        (installment_view, "invoices_without_contract"), (cash_closing, "coverage"),
        (bank_reconciliation, "lock_checks"), (period_lock, "additional_blockers"),
        (stock_asof, "negative_history"), (inventory_writedowns, "revaluation_warnings"),
        (suspended_balances, "build"), (stock_view, "summary"),
        (reports, "credit_aging"), (reports, "supplier_aging"),
        (business_alerts, "_safe_alert"), (business_alerts, "_old_dot_alert"),
    )
    times = {}
    profiles = []

    def instrument(module, name):
        original = getattr(module, name, None)
        if original is None:  # the older revision may not have this source
            return
        key = f"{module.__name__.rsplit('.', 1)[-1]}.{name}"

        @wraps(original)
        def wrapped(*args, **kwargs):
            start = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                item = times.setdefault(key, {"calls": 0, "ms": 0.0})
                item["calls"] += 1
                item["ms"] += (perf_counter() - start) * 1000

        setattr(module, name, wrapped)

    for module, name in sources:
        instrument(module, name)

    cache = {}
    samples, cpu, expected = [], [], None
    for _ in range(repeats + 1):
        times.clear()
        start, cpu_start = perf_counter(), process_time()
        with closing(open_reader(database)) as con:
            with read_snapshot(con):
                actor = users.get_user(con, user_id)
                alerts = business_alerts.active(con, actor, today, cache=cache)
                assert con.execute("PRAGMA query_only").fetchone()[0] == 1
                assert con.total_changes == 0
        samples.append((perf_counter() - start) * 1000)
        cpu.append((process_time() - cpu_start) * 1000)
        profiles.append({key: dict(value) for key, value in times.items()})
        result = [(a.kind, a.tone, a.count, a.amount, a.detail, a.nav_key) for a in alerts]
        if expected is None:
            expected = result
        elif result != expected:
            raise AssertionError("Unchanged snapshot returned different alerts")
    source_profile = {}
    for key in sorted({key for profile in profiles for key in profile}):
        cold = profiles[0].get(key, {"calls": 0, "ms": 0.0})
        warm = [profile.get(key, {"calls": 0, "ms": 0.0}) for profile in profiles[1:]]
        source_profile[key] = {"cold_ms": round(cold["ms"], 3), "cold_calls": cold["calls"],
                               "warm_median_ms": round(statistics.median(v["ms"] for v in warm), 3),
                               "warm_calls": [v["calls"] for v in warm]}
    return {"source_commit": commit(source), "cold_ms": round(samples[0], 3),
            "cold_cpu_ms": round(cpu[0], 3), "warm": summary(samples[1:]),
            "warm_cpu": summary(cpu[1:]), "alerts": expected,
            "source_profile_inclusive": source_profile}


def seed_database(path, scale):
    sys.path.insert(0, str(ROOT))
    from morv.core.sales_rules import Payment
    from morv.infra import bank_reconciliation, ledger, sales, treasury, users
    from morv.infra.db.bootstrap import open_main_db
    from morv.infra.db.connection import transaction
    from morv.infra.sales import SaleLineIn
    from tools.bench_reports import seed_installments, seed_purchases
    from tools.seed_fake import seed_activity

    n_items, n_sales, n_purchases, n_contracts, n_customers, n_suppliers, n_credit = SCALES[scale]
    with closing(open_main_db(path)) as con:
        actor = users.create_user(con, None, "bench_alerts", "مدير اختبار", "Admin12345", "manager")
        print("seed stock and cash sales", flush=True)
        seed_activity(con, actor, n_items, n_sales - n_credit - 2)
        print("seed purchase invoices", flush=True)
        initial_purchases = con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0]
        seed_purchases(con, actor, n_purchases - initial_purchases)
        print("seed existing synthetic installment fixture", flush=True)
        seed_installments(con, n_contracts)
        print("seed party dimensions and actual credit/pending sales", flush=True)
        con.execute("PRAGMA synchronous=OFF")
        try:
            with transaction(con):
                existing_customers = con.execute("SELECT count(*) FROM customers").fetchone()[0]
                existing_suppliers = con.execute("SELECT count(*) FROM suppliers").fetchone()[0]
                con.executemany(
                    "INSERT INTO customers (name,name_norm,mobile,credit_limit,credit_days) VALUES (?,?,?,5000000,20)",
                    ((f"عميل قياس {i}", f"عميل قياس {i}", f"015{i:08d}")
                     for i in range(n_customers - existing_customers)))
                con.executemany(
                    "INSERT INTO suppliers (name,name_norm,mobile,payment_days) VALUES (?,?,?,20)",
                    ((f"مورد قياس إضافي {i}", f"مورد قياس إضافي {i}", f"016{i:08d}")
                     for i in range(n_suppliers - existing_suppliers)))
                con.execute("UPDATE suppliers SET payment_days=20")
                service = con.execute(
                    "INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                    "VALUES ('service','BENCH-ALERT-SVC','خدمة قياس','خدمة قياس',100000,100000,100000) RETURNING id"
                ).fetchone()[0]
            day = (date.today() - timedelta(days=70)).isoformat()
            parties = con.execute("SELECT id FROM customers ORDER BY id DESC LIMIT ?", (n_credit + 2,)).fetchall()
            for i, (cid,) in enumerate(parties):
                method = "credit" if i < n_credit else "installment"
                sales.post_sale(con, actor, request_key=f"bench-alert-sale-{i:07d}", customer_id=cid,
                                lines=[SaleLineIn(service, 1, 100000)], payments=[Payment(method, 100000)],
                                sale_date=day)
            for account in ("1210", "1230"):
                treasury.post_movement(con, actor, request_key=f"bench-alert-bank-{account}", kind="transfer",
                                       amount=10000, memo="مطابقة اختبار", money_account="1110",
                                       other_account=account, movement_date=day, confirmed=True)
            book = bank_reconciliation.program_balance(con, "1210", day)
            bank_reconciliation.reconcile(con, actor, request_key="bench-alert-difference", account="1210",
                                          statement_date=day, statement_balance=book-1000,
                                          expected_program=book, memo="فرق اختبار")
        finally:
            con.execute("PRAGMA synchronous=FULL")
        counts = {table: con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in TABLES}
        required = {"customers": n_customers, "suppliers": n_suppliers, "items": n_items,
                    "sales": n_sales, "purchase_invoices": n_purchases, "installment_contracts": n_contracts}
        if any(counts[k] < v for k, v in required.items()):
            raise AssertionError((counts, required))
        if ledger.unbalanced_entries(con) or con.execute("PRAGMA foreign_key_check").fetchall():
            raise AssertionError("Benchmark fixture failed basic journal or foreign-key checks")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return actor.id, counts


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(scale, baseline, repeats):
    with tempfile.TemporaryDirectory(prefix="morv-alert-bench-") as folder:
        folder = Path(folder)
        database = folder / "benchmark.db"
        os.environ["MORV_DATA_DIR"] = str(folder)
        user_id, counts = seed_database(database, scale)
        before = digest(database)
        today = date.today().isoformat()
        out = {"scale": scale, "counts": counts, "as_of": today, "platform": platform.platform(),
               "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
               "fixture": "Existing synthetic installment fixture; latency only, not accounting acceptance"}
        for name, source in (("baseline", baseline), ("candidate", ROOT)):
            cache_dir = folder / name
            cache_dir.mkdir()
            env = dict(os.environ, MORV_DATA_DIR=str(cache_dir))
            print(f"measure {name}: {commit(source)}", flush=True)
            raw = subprocess.check_output(
                [sys.executable, str(Path(__file__).resolve()), "--measure", "--source", str(source),
                 "--database", str(database), "--user-id", str(user_id), "--today", today,
                 "--repeats", str(repeats)], env=env, text=True, encoding="utf-8")
            out[name] = json.loads(raw)
        if digest(database) != before:
            raise AssertionError("Benchmark readers modified the database")
        kinds = {a[0] for a in out["candidate"]["alerts"]}
        if not {"pending_contract", "bank_review", "period_lock", "credit_due", "supplier_due"} <= kinds:
            raise AssertionError(("Missing candidate scenarios", kinds))
        # Existing alert values must not change as a side effect of performance work.
        # Period lock tone/detail and new kinds are intentional feature changes vs main.
        base_alerts = {a[0]: a for a in out["baseline"]["alerts"]}
        new_alerts = {a[0]: a for a in out["candidate"]["alerts"]}
        for kind in base_alerts.keys() - {"period_lock"}:
            if base_alerts[kind] != new_alerts.get(kind):
                raise AssertionError(("Unexpected change in existing alert", kind))
        out["warm_median_delta_ms"] = round(out["candidate"]["warm"]["median_ms"]
                                            - out["baseline"]["warm"]["median_ms"], 3)
        out["database_unchanged"] = True
        return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=SCALES, default="smoke")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--measure", action="store_true")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--database", type=Path)
    parser.add_argument("--user-id", type=int)
    parser.add_argument("--today")
    args = parser.parse_args()
    if args.repeats < 2:
        parser.error("At least two warm samples are required")
    if args.measure:
        if not all((args.source, args.database, args.user_id, args.today)):
            parser.error("Measurement requires source, database, user and date")
        result = measure(args.source.resolve(), args.database, args.user_id, args.today, args.repeats)
    else:
        if not args.baseline or not (args.baseline / "morv").is_dir():
            parser.error("A checked-out baseline source is required")
        result = run(args.scale, args.baseline.resolve(), args.repeats)
    output = json.dumps(result, ensure_ascii=True, indent=2)
    if args.out:
        args.out.write_text(output + "\n", encoding="utf-8")
    print(output, flush=True)


if __name__ == "__main__":
    main()
