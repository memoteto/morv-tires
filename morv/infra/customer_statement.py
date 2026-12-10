"""Customer statement read from the 1310 ledger account: opening balance, movements, closing."""
import sqlite3
from dataclasses import dataclass

from morv.infra import ledger

CUSTOMER_ACCOUNT = "1310"
TEXTS = {"sale": "فاتورة بيع آجلة", "sale_return": "مرتجع بيع", "customer_receipt": "سند قبض", "customer_deposit": "تسوية عربون على الدين",
         "opening_balance": "رصيد افتتاحي", "receipt_reversal": "عكس سند قبض",
         "opening_reversal": "عكس رصيد افتتاحي"}

_MOVES_TEMPLATE = (
    "SELECT e.entry_date, l.debit, l.credit, CASE "
    "WHEN cr.kind='reversal' THEN 'receipt_reversal' "
    "WHEN ob.kind='reversal' THEN 'opening_reversal' ELSE e.source_type END, e.source_id, "
    "coalesce(s.number, r.number, cr.number, cd.number, ob.number, e.source_type || '#' || e.source_id), "
    "coalesce(s.customer_id, rs.customer_id, cr.customer_id, cd.customer_id, ol.customer_id) AS party_id "
    "{source}"
    "LEFT JOIN sales s ON e.source_type = 'sale' AND s.id = e.source_id "
    "LEFT JOIN sale_returns r ON e.source_type = 'sale_return' AND r.id = e.source_id "
    "LEFT JOIN sales rs ON rs.id = r.sale_id "
    "LEFT JOIN customer_receipts cr ON e.source_type = 'customer_receipt' AND cr.id = e.source_id "
    "LEFT JOIN customer_deposits cd ON e.source_type = 'customer_deposit' AND cd.id = e.source_id "
    "LEFT JOIN opening_balance_lines ol ON e.source_type = 'opening_balance' AND ol.id = e.source_id "
    "LEFT JOIN opening_balances ob ON ob.id = ol.opening_id "
    f"WHERE l.account_code = '{CUSTOMER_ACCOUNT}' AND e.status = 'posted'")
_ORDER = " ORDER BY e.entry_date, e.id, l.line_no"
_ALL_LINES = "FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
_MOVES_BASE = _MOVES_TEMPLATE.format(source=_ALL_LINES)
_MOVES = _MOVES_BASE + _ORDER
# Starts from one customer's documents so cost does not grow with other customers' history.
_OWNED_BY_ONE = (
    "FROM (SELECT e2.id FROM sales s2 CROSS JOIN journal_entries e2 "
    "ON e2.source_type = 'sale' AND e2.source_id = s2.id WHERE s2.customer_id = ? "
    "UNION ALL SELECT e2.id FROM sales s2 CROSS JOIN sale_returns r2 ON r2.sale_id = s2.id CROSS JOIN journal_entries e2 "
    "ON e2.source_type = 'sale_return' AND e2.source_id = r2.id WHERE s2.customer_id = ? "
    "UNION ALL SELECT e2.id FROM customer_receipts c2 CROSS JOIN journal_entries e2 "
    "ON e2.source_type = 'customer_receipt' AND e2.source_id = c2.id WHERE c2.customer_id = ? "
    "UNION ALL SELECT e2.id FROM customer_deposits d2 CROSS JOIN journal_entries e2 "
    "ON e2.source_type = 'customer_deposit' AND e2.source_id = d2.id WHERE d2.customer_id = ? "
    "UNION ALL SELECT e2.id FROM opening_balance_lines o2 CROSS JOIN journal_entries e2 "
    "ON e2.source_type = 'opening_balance' AND e2.source_id = o2.id WHERE o2.customer_id = ?) m "
    "CROSS JOIN journal_entries e ON e.id = m.id CROSS JOIN journal_lines l ON l.entry_id = e.id ")
_MOVES_OF_ONE = _MOVES_TEMPLATE.format(source=_OWNED_BY_ONE)


@dataclass(frozen=True)
class StatementRow:
    date: str
    doc: str
    text: str
    debit: int
    credit: int
    balance: int


@dataclass(frozen=True)
class Statement:
    customer_id: int
    customer_name: str
    mobile: str
    date_from: str
    date_to: str
    opening: int
    debit_total: int
    credit_total: int
    closing: int
    rows: tuple


def statement(con: sqlite3.Connection, customer_id: int, date_from: str = "", date_to: str = "") -> Statement:
    head = con.execute("SELECT name, coalesce(mobile, '') FROM customers WHERE id=?", (customer_id,)).fetchone()
    if not head:
        raise LookupError("العميل غير موجود")
    date_from = ledger.valid_date(date_from, "تاريخ البداية") if date_from else ""
    date_to = ledger.valid_date(date_to, "تاريخ النهاية") if date_to else ""
    if date_from and date_to and date_from > date_to:
        raise ledger.LedgerError("تاريخ البداية بعد تاريخ النهاية")
    amounts = summarize(con.execute(_MOVES), customer_id, date_from, date_to, TEXTS)
    return Statement(customer_id, head[0], head[1], date_from, date_to, *amounts)


def daily_debt_movements(con: sqlite3.Connection, customer_id: int):
    return con.execute(
        f"SELECT entry_date, sum(debit-credit) FROM ({_MOVES_OF_ONE}) WHERE party_id=? "
        "GROUP BY entry_date ORDER BY entry_date", (customer_id,) * 6)


def summarize(moves, party_id, date_from, date_to, texts, *, sign=1):
    """Positive balance is on the party account's normal side."""
    opening = closing = balance = debit = credit = 0
    rows = []
    for day, dr, cr, source_type, _source_id, doc, owner in moves:
        if owner != party_id:
            continue
        balance += sign * (dr - cr)
        if date_from and day < date_from:
            opening = closing = balance
            continue
        if date_to and day > date_to:
            continue                                  # later movements leave the closing balance alone
        debit += dr
        credit += cr
        closing = balance
        rows.append(StatementRow(day, doc, texts.get(source_type, source_type), dr, cr, balance))
    return opening, debit, credit, closing, tuple(rows)


def unassigned(con: sqlite3.Connection) -> list[tuple]:
    """Ledger movements on the customers account that belong to no customer: a mapping gap, never normal."""
    return [r for r in con.execute(_MOVES) if r[6] is None]
