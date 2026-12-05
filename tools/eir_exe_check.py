"""CI helper for the built EXE: seed contracts, then verify the helper filled the cache."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def seed(count: int) -> int:
    from morv.infra import users
    from morv.infra.db.bootstrap import open_main_db
    from tools.bench_reports import seed_installments
    from tools.seed_fake import seed_activity
    con = open_main_db()
    admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
    seed_activity(con, admin, 20, count)
    seed_installments(con, count)
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()
    return 0


def verify() -> int:
    from morv.core import eir
    from morv.infra import eir_cache
    from morv.infra.db.bootstrap import open_main_db
    con = open_main_db()
    store = eir_cache.Store()
    contracts = con.execute("SELECT id, financed, contract_date FROM installment_contracts").fetchall()
    for cid, financed, start in contracts:
        rows = con.execute("SELECT due_date, amount FROM installment_rows WHERE contract_id=? ORDER BY no", (cid,)).fetchall()
        if store.get((financed, start, tuple(rows))) != eir.calculate(financed, start, rows):
            print(f"contract {cid}: missing or different")
            return 1
    print(f"{len(contracts)} contracts verified; cache bytes {eir_cache.total_bytes()}")
    return 0


if __name__ == "__main__":
    sys.exit(seed(int(sys.argv[2])) if sys.argv[1] == "seed" else verify())
