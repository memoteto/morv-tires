"""Measure the unrecognised-interest report cold and warm on synthetic contracts, with memory."""
import argparse
import os
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

END = "2026-12-05"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--contracts", type=int, default=1000)
    ap.add_argument("--recognised", type=int, default=0, help="contracts whose ended months are really recognised")
    ap.add_argument("--warm", type=int, default=3)
    args = ap.parse_args()
    from tools.bench_reports import seed_installments
    from tools.seed_fake import seed_activity
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["MORV_DATA_DIR"] = tmp
        from morv.infra import interest_recognition, interest_review, reports, users
        from morv.infra.db.bootstrap import open_main_db
        from morv.infra.schedule_cache import SHARED
        con = open_main_db(Path(tmp) / "bench.db")
        try:
            admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
            seed_activity(con, admin, 50, args.contracts)
            seed_installments(con, args.contracts)
            for cid, start in con.execute("SELECT id, contract_date FROM installment_contracts ORDER BY id LIMIT ?",
                                          (args.recognised,)).fetchall():
                for period in interest_review._periods(start, END):
                    if interest_review.month_end(period).isoformat() >= END:
                        break
                    try:
                        interest_recognition.recognise_month(con, admin, contract_id=cid, period=period,
                                                             entry_date=interest_review.month_end(period).isoformat())
                    except interest_recognition.RecognitionError:
                        break                       # the engine refuses this synthetic contract; leave the rest to the review
            SHARED.clear()
            t0 = time.perf_counter()
            reports.installment_interest(con, END)
            cold = time.perf_counter() - t0
            warm = []
            for _ in range(args.warm):
                t0 = time.perf_counter()
                table = reports.installment_interest(con, END)
                warm.append(time.perf_counter() - t0)
            print({"contracts": args.contracts, "recognised": args.recognised, "rows": len(table.rows), "cold_s": round(cold, 1),
                   "warm_median_s": round(statistics.median(warm), 2), "memo_entries": len(SHARED),
                   "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)})
        finally:
            con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
