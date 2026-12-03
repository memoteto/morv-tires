"""Starts Morv Tires on a throwaway fake database: login admin / Admin12345, 3,500 in the cash box."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def prepare(data_dir: Path) -> None:
    """Fill an empty data directory with fake users, stock and cash; refuses a directory with data."""
    os.environ["MORV_DATA_DIR"] = str(data_dir)
    from morv.infra import ledger, purchasing, settings, setup, users
    from morv.infra.db.bootstrap import open_main_db
    from morv.infra.db.connection import transaction
    from morv.infra.purchasing import PurchaseLine
    con = open_main_db()
    try:
        if users.count_users(con):
            raise SystemExit("The directory already holds users; this tool only seeds an empty one")
        admin = users.create_user(con, None, "admin", "المدير", "Admin12345", "manager")
        settings.put(con, setup.COMPLETE_KEY, "1")
        supplier = con.execute("INSERT INTO suppliers (name, name_norm, mobile) VALUES "
                               "('مورد وهمي','مورد وهمي','01000000001') RETURNING id").fetchone()[0]
        for kind, code, name, qty in (("battery", "BT-TRY", "بطارية تجريبية 70 أمبير", 2),
                                      ("tire", "TR-TRY", "إطار تجريبي 205/60R16", 4)):
            item = con.execute(
                "INSERT INTO items (kind, code, name, name_norm, price_retail, price_wholesale, price_super) "
                "VALUES (?,?,?,?,200000,190000,180000) RETURNING id", (kind, code, name, name)).fetchone()[0]
            purchasing.post_invoice(con, admin, request_key=f"try-buy-{code}", supplier_id=supplier,
                                    supplier_invoice_no=f"TRY-{code}", invoice_date="2026-11-01",
                                    lines=[PurchaseLine(item, qty, 120000, "2424" if kind == "tire" else None)])
        with transaction(con):
            ledger.post_entry(con, admin, "2026-11-01", "sale", 9001, "رصيد افتتاحي وهمي",
                              [("1110", 350_000, 0), ("4110", 0, 350_000)])
    finally:
        con.close()


def main() -> int:
    data_dir = Path(tempfile.mkdtemp(prefix="morv-try-"))
    prepare(data_dir)
    print(f"Fake data in {data_dir}; login admin / Admin12345. Delete the folder when done.", flush=True)
    from morv.app.main import main as run_app
    return run_app([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
