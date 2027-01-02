"""Read-only scan for unreversed bank-fee expenses lacking a matching reconciliation."""
import sys
from pathlib import Path

QUERY = (
    "SELECT m.id, m.number, m.movement_date, m.amount, m.request_key FROM treasury_movements m "
    "WHERE m.kind='expense' AND m.debit_account='5260' AND m.request_key LIKE '%-fee' "
    "AND NOT EXISTS (SELECT 1 FROM treasury_movements r WHERE r.reverses_id=m.id) "
    "AND NOT EXISTS (SELECT 1 FROM bank_reconciliations b WHERE b.kind='reconciliation' "
    "AND b.request_key=substr(m.request_key, 1, length(m.request_key)-4) "
    "AND b.account_code=m.credit_account AND b.statement_date=m.movement_date) "
    "ORDER BY m.id")


def orphans(path: str) -> list[tuple]:
    if Path(path).name == "tire_shop_live.db":
        raise SystemExit("refused: legacy database")
    from morv.infra.db.connection import inspection
    with inspection(Path(path)) as con:
        return con.execute(QUERY).fetchall()


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    for row in orphans(sys.argv[1]):
        print(*row, sep="\t")
