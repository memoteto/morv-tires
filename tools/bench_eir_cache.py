"""Measure the persistent EIR cache: restart cost, disk size and effect on real sales and collections."""
import hashlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
END = "2026-12-05"


def child(*args) -> dict:
    out = subprocess.run([sys.executable, __file__, *args], capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


def seed(count: int) -> dict:
    from tools.bench_reports import seed_installments
    from tools.seed_fake import seed_activity
    from morv.infra import users
    from morv.infra.db.bootstrap import open_main_db
    con = open_main_db()
    admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
    seed_activity(con, admin, 50, count)
    seed_installments(con, count)
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()
    return {"contracts": count}


def report(use_cache: bool) -> dict:
    from morv.infra import eir_cache, reports
    from morv.infra.db.bootstrap import open_main_db
    from morv.infra.schedule_cache import SHARED
    if use_cache:
        eir_cache.enable()
    con = open_main_db()
    try:
        t0 = time.perf_counter()
        table = reports.installment_interest(con, END)
        first = time.perf_counter() - t0
        t0 = time.perf_counter()
        reports.installment_interest(con, END)
        second = time.perf_counter() - t0
        digest = hashlib.sha256(json.dumps([list(table.headers), [list(row) for row in table.rows]],
                                           default=str).encode()).hexdigest()
        return {"cache": use_cache, "rows": len(table.rows), "values_sha256": digest, "first_run_after_restart_s": round(first, 2),
                "second_run_s": round(second, 2), "persistent_hits": SHARED.hits, "misses": SHARED.misses}
    finally:
        con.close()


def prepare() -> dict:
    from morv.infra import eir_cache
    t0 = time.perf_counter()
    subprocess.run([sys.executable, str(ROOT / "run.py"), "--eir-prepare", "--once"], check=True, timeout=7200)
    return {"prepare_s": round(time.perf_counter() - t0, 1), "total_bytes": eir_cache.total_bytes(),
            "files": {p.name: p.stat().st_size for p in eir_cache.cache_dir().iterdir()}}


def impact(label: str, background: bool) -> dict:
    from morv.core.sales_rules import Payment
    from morv.infra import installments, sales, users
    from morv.infra.db.bootstrap import open_main_db
    from morv.infra.sales import SaleLineIn
    con = open_main_db()
    admin = users.get_user(con, 1)
    service = con.execute("INSERT INTO items (kind,code,name,name_norm,price_retail,price_wholesale,price_super) "
                          "VALUES ('service',?,'x','x',10000,10000,10000) RETURNING id", (f'EC-{label}',)).fetchone()[0]
    customer = con.execute("SELECT min(id) FROM customers").fetchone()[0]
    proc = None
    if background:
        (Path(os.environ["MORV_DATA_DIR"]) / "cache" / "eir.db").unlink(missing_ok=True)
        proc = subprocess.Popen([sys.executable, str(ROOT / "run.py"), "--eir-prepare", f"--parent={os.getpid()}"])
        time.sleep(2)
    sale_ms, collect_ms = [], []
    try:
        ids = [r[0] for r in con.execute("SELECT id FROM installment_contracts ORDER BY id DESC LIMIT 300")]
        for i in range(60):
            t0 = time.perf_counter()
            sales.post_sale(con, admin, request_key=f"ec-{label}-{i:05d}", customer_id=customer,
                            lines=[SaleLineIn(service, 1, 10000)], payments=[Payment("cash", 10000, received=10000)],
                            sale_date=END)
            sale_ms.append((time.perf_counter() - t0) * 1000)
            for cid in ids:
                t0 = time.perf_counter()
                try:
                    installments.collect_payment(con, admin, request_key=f"ec-p-{label}-{i:05d}-{cid}", contract_id=cid,
                                                 amount=100, method="cash", payment_date=END)
                except installments.ContractError:
                    continue
                collect_ms.append((time.perf_counter() - t0) * 1000)
                break
            time.sleep(0.05)
    finally:
        if proc is not None:
            proc.terminate()
            proc.wait()
        con.close()
    pct = lambda v: round(sorted(v)[int(len(v) * 0.95)], 1)
    return {"case": label, "sales": len(sale_ms), "sale_median_ms": round(statistics.median(sale_ms), 1),
            "sale_p95_ms": pct(sale_ms), "collections": len(collect_ms),
            "collect_median_ms": round(statistics.median(collect_ms), 1), "collect_p95_ms": pct(collect_ms)}


def main() -> int:
    cmd = sys.argv[1]
    if cmd in ("seed", "report", "prepare", "impact"):
        print(json.dumps({"seed": lambda: seed(int(sys.argv[2])), "report": lambda: report(sys.argv[2] == "cache"),
                          "prepare": prepare, "impact": lambda: impact(sys.argv[2], sys.argv[3] == "worker")}[cmd]()))
        return 0
    count = int(sys.argv[2])
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["MORV_DATA_DIR"] = tmp
        print(child("seed", str(count)))
        plain = child("report", "plain")
        print(plain)
        print(child("prepare"))
        cached = child("report", "cache")        # a new process: only the file survives the restart
        print(cached)
        print({"all_report_values_identical": plain["values_sha256"] == cached["values_sha256"]})
        print(child("impact", "idle", "none"))
        print(child("impact", "worker", "worker"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
