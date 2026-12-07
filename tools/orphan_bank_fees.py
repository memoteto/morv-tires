"""Read-only scan for bank-fee treasury movements that have no matching bank reconciliation."""
import sqlite3
import sys
from pathlib import Path

QUERY = (
    "SELECT m.id, m.number, m.movement_date, m.amount, m.request_key FROM treasury_movements m "
    "WHERE m.kind='expense' AND m.request_key LIKE '%-fee' AND m.debit_account='5260' "
    "AND NOT EXISTS (SELECT 1 FROM bank_reconciliations b WHERE b.request_key = substr(m.request_key, 1, length(m.request_key)-4)) "
    "ORDER BY m.id")


def orphans(path: str) -> list[tuple]:
    if Path(path).name == "tire_shop_live.db":
        raise SystemExit("refused: legacy database")
    con = sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)
    try:
        return con.execute(QUERY).fetchall()
    finally:
        con.close()


if __name__ == "__main__":
    for row in orphans(sys.argv[1]):
        print(*row, sep="\t")
