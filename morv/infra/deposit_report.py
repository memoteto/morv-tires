"""Customer deposit balances at a date, split by document kind and tied to ledger account 2340."""
import sqlite3
from dataclasses import dataclass

from morv.core.money import fmt

ACCOUNT = "2340"


@dataclass(frozen=True)
class Row:
    customer: str
    collected: int
    applied: int
    refunded: int
    reversed_effect: int       # reversing a deposit lowers the balance; reversing a refund or an application raises it

    @property
    def balance(self) -> int:
        return self.collected - self.applied - self.refunded + self.reversed_effect


@dataclass(frozen=True)
class Statement:
    end: str
    rows: tuple[Row, ...]
    ledger: int

    @property
    def total(self) -> int:
        return sum(r.balance for r in self.rows)

    @property
    def difference(self) -> int:
        return self.ledger - self.total


def build(con: sqlite3.Connection, end: str) -> Statement:
    rows = tuple(Row(name, *map(int, vals)) for name, *vals in con.execute(
        "SELECT c.name, "
        "coalesce(sum(CASE WHEN d.kind = 'deposit' THEN d.amount END), 0), "
        "coalesce(sum(CASE WHEN d.kind = 'apply' THEN d.amount END), 0), "
        "coalesce(sum(CASE WHEN d.kind = 'refund' THEN d.amount END), 0), "
        "coalesce(sum(CASE WHEN d.kind = 'reversal' THEN CASE o.kind WHEN 'deposit' THEN -d.amount ELSE d.amount END END), 0) "
        "FROM customer_deposits d JOIN customers c ON c.id = d.customer_id "
        "LEFT JOIN customer_deposits o ON o.id = d.reverses_id WHERE d.doc_date <= ? "
        "GROUP BY d.customer_id ORDER BY c.name, d.customer_id", (end,)))
    ledger = con.execute(
        "SELECT coalesce(sum(l.credit) - sum(l.debit), 0) FROM journal_lines l JOIN journal_entries e "
        "ON e.id = l.entry_id WHERE e.status = 'posted' AND e.entry_date <= ? AND l.account_code = ?",
        (end, ACCOUNT)).fetchone()[0]
    return Statement(end, rows, ledger)


def table_rows(s: Statement) -> list[tuple]:
    out = [("head", (f"تنبيه: رصيد {r.customer} سالب {fmt(abs(r.balance))}؛ راجع مستنداته", "", "", "", "", ""))
           for r in s.rows if r.balance < 0]
    out += [("line", (r.customer, r.collected, r.applied, r.refunded, r.reversed_effect, r.balance)) for r in s.rows]
    out.append(("grand", ("الإجمالي", sum(r.collected for r in s.rows), sum(r.applied for r in s.rows),
                          sum(r.refunded for r in s.rows), sum(r.reversed_effect for r in s.rows), s.total)))
    return out
