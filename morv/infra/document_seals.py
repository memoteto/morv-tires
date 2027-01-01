"""Declare and seal financial document shapes inside the posting transaction."""
import sqlite3
from pathlib import Path


def _enabled(con: sqlite3.Connection) -> bool:
    # Historical migration fixtures deliberately post against a pre-0066 schema.
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                       "AND name='financial_document_shapes'").fetchone() is not None


def prepare(con: sqlite3.Connection, kind: str, document_id: int, lines: int, payments: int = 0) -> None:
    if not con.in_transaction:
        raise RuntimeError("Financial document construction requires an open transaction")
    if not _enabled(con):
        return
    if con.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise RuntimeError("Financial document construction requires foreign keys")
    con.execute("INSERT INTO financial_document_shapes(kind,document_id,line_count,payment_count) "
                "VALUES (?,?,?,?)", (kind, document_id, lines, payments))


def seal(con: sqlite3.Connection, kind: str, document_id: int) -> None:
    if not con.in_transaction:
        raise RuntimeError("Financial document sealing requires an open transaction")
    if not _enabled(con):
        return
    cur = con.execute("UPDATE financial_document_shapes SET sealed=1 WHERE kind=? AND document_id=? AND sealed=0",
                      (kind, document_id))
    if cur.rowcount != 1:
        raise sqlite3.IntegrityError("مستند مالي بلا سجل إنشاء مفتوح")


def historical_anomalies(con: sqlite3.Connection) -> list[tuple]:
    """Same invariant query used by migration 0066; old-goods value counts toward a sale's payments."""
    path = Path(__file__).parent / "db" / "migrations" / "0066_financial_document_seals.sql"
    query = path.read_text(encoding="utf-8").split("-- audit-query-begin\n", 1)[1].split("-- audit-query-end", 1)[0]
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sale_trade_ins'").fetchone():
        paid = "(SELECT sum(amount) FROM sale_payments WHERE sale_id=p.id)=p.total"
        if paid not in query:
            raise RuntimeError("audit query changed; update the old-goods adjustment")
        query = query.replace(paid, "(SELECT sum(amount) FROM sale_payments WHERE sale_id=p.id)"
                              "+coalesce((SELECT sum(value) FROM sale_trade_ins WHERE sale_id=p.id),0)=p.total")
    return con.execute("SELECT kind,document_id,line_count,payment_count FROM (" + query + ") WHERE valid=0").fetchall()
