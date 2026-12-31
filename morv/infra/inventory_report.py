"""Read-only builders for reorder level, DOT ages, inventory turnover and stock adjustment variances."""
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import dot as dot_rules, item_kinds
from morv.infra import quantity_corrections, stock_asof
from morv.infra import item_kind_sql

BANDS = ("أقل من سنة", "سنة إلى أقل من سنتين", "سنتان إلى أقل من ثلاث سنوات", "ثلاث سنوات فأكثر", "غير محدد")
UNKNOWN = len(BANDS) - 1
COGS_ACCOUNTS = item_kinds.COGS_CODES
INVENTORY_ACCOUNT, ALLOWANCE_ACCOUNT = "1410", "1490"


def reorder_items(con: sqlite3.Connection, item_id: int | None = None) -> list[tuple]:
    """Use the sellable stock lots for both shortage reporting and purchase request entry."""
    condition = ("i.min_qty > 0 AND coalesce(l.q, 0) < i.min_qty" if item_id is None
                 else "i.id = ?")
    return con.execute(
        "SELECT i.id, i.code, i.name, coalesce(l.q, 0), i.min_qty, i.min_qty - coalesce(l.q, 0) FROM items i "
        "LEFT JOIN (SELECT item_id, sum(qty_on_hand) q FROM stock_lots GROUP BY item_id) l ON l.item_id = i.id "
        f"WHERE i.kind IN {item_kind_sql.in_list()} AND i.active = 1 AND " + condition +
        " ORDER BY 6 DESC, i.code", () if item_id is None else (item_id,)).fetchall()


def reorder_rows(con: sqlite3.Connection) -> list[tuple]:
    return [row[1:] for row in reorder_items(con)]


def net_sold(con: sqlite3.Connection, start: str, end: str) -> dict[int, int]:
    """Units sold by sale date plus corrections by their own date, minus returns (top-items report)."""
    net: dict[int, int] = {}
    for item_id, qty in con.execute(
            "SELECT sl.item_id, sum(sl.qty) FROM sale_lines sl JOIN sales s ON s.id = sl.sale_id "
            "WHERE s.sale_date BETWEEN ? AND ? GROUP BY sl.item_id", (start, end)):
        net[item_id] = qty
    if quantity_corrections.available(con):
        # Purchase corrections never enter sale stats; a decrease subtracts, a reversal undoes whichever it was.
        for item_id, qty in con.execute(
                "SELECT c.item_id, sum(CASE WHEN (c.kind = 'correction') = (c.direction = 'increase') "
                "THEN c.qty ELSE -c.qty END) FROM quantity_corrections c "
                "WHERE c.doc_type = 'sale' AND c.posting_date BETWEEN ? AND ? GROUP BY c.item_id",
                (start, end)):
            net[item_id] = net.get(item_id, 0) + qty
    for item_id, qty in con.execute(
            "SELECT sl.item_id, sum(rl.qty) FROM sale_return_lines rl JOIN sale_returns r ON r.id = rl.return_id "
            "JOIN sale_lines sl ON sl.id = rl.sale_line_id WHERE r.return_date BETWEEN ? AND ? "
            "GROUP BY sl.item_id", (start, end)):
        net[item_id] = net.get(item_id, 0) - qty
    return net


def _band(weeks: int | None) -> int:
    if weeks is None:
        return UNKNOWN
    return min(weeks // 52, 3)


def dot_lots(con: sqlite3.Connection, end: str) -> list[tuple]:
    """Tire lots holding stock on the date as (band, code, name, lot ref, dot, age weeks, qty)."""
    on = date.fromisoformat(end)
    if stock_asof.is_current(end):
        held = dict(con.execute("SELECT id, qty_on_hand FROM stock_lots WHERE qty_on_hand > 0"))
    else:
        held = stock_asof.held_lots(con, end)
    out = []
    for lot_id, ref, dot, code, name in con.execute(
            "SELECT l.id, l.ref_no, l.dot, i.code, i.name FROM stock_lots l JOIN items i ON i.id = l.item_id "
            "WHERE i.kind = 'tire' ORDER BY i.code, l.id"):
        if lot_id in held:
            weeks = dot_rules.age_weeks(dot, on) if dot else None
            out.append((_band(weeks), code, name, ref, dot or "", weeks, held[lot_id]))
    return out


def _balance(con, code: str, start: str | None, end: str, before: bool = False) -> int:
    """Debit minus credit of posted entries in the range; before=True takes entries strictly before `end`."""
    sql = ("SELECT coalesce(sum(l.debit) - sum(l.credit), 0) FROM journal_lines l JOIN journal_entries e "
           "ON e.id = l.entry_id WHERE e.status = 'posted' AND l.account_code = ? ")
    if start is None:
        return con.execute(sql + ("AND e.entry_date < ?" if before else "AND e.entry_date <= ?"), (code, end)).fetchone()[0]
    return con.execute(sql + "AND e.entry_date BETWEEN ? AND ?", (code, start, end)).fetchone()[0]


@dataclass(frozen=True)
class Turnover:
    opening: int
    closing: int
    cogs: dict
    ledger_gross: int
    layers_closing: int
    days: int

    @property
    def net_cogs(self) -> int:
        return sum(self.cogs.values())

    @property
    def average(self) -> int:
        return (self.opening + self.closing + 1) // 2

    @property
    def ratio_hundredths(self) -> int | None:
        """Turns in the period times 100, None when the average or the net cost cannot support one."""
        if self.average <= 0 or self.net_cogs < 0:
            return None
        return (self.net_cogs * 100 + self.average // 2) // self.average

    @property
    def days_in_stock(self) -> int | None:
        """Average days held: period days times average value over net cost; None when no cost was released."""
        if self.average <= 0 or self.net_cogs <= 0:
            return None
        return (self.days * self.average + self.net_cogs // 2) // self.net_cogs


def turnover(con: sqlite3.Connection, start: str, end: str) -> Turnover:
    """Net cost of sales (5110, 5120, 5170) over average merchandise value net of the 1490 allowance."""
    def net_value(day: str, before: bool) -> int:
        return _balance(con, INVENTORY_ACCOUNT, None, day, before) + _balance(con, ALLOWANCE_ACCOUNT, None, day, before)

    first = con.execute("SELECT min(entry_date) FROM journal_entries WHERE status = 'posted'").fetchone()[0]
    began = first if first and start < first <= end else start      # earlier days held no stock to turn over
    days = (date.fromisoformat(end) - date.fromisoformat(began)).days + 1
    cogs = {code: _balance(con, code, start, end) for code in COGS_ACCOUNTS}
    layers = sum(cost for _qty, cost in stock_asof.per_item(con, end).values())
    gross = _balance(con, INVENTORY_ACCOUNT, None, end)
    return Turnover(net_value(start, True), net_value(end, False), cogs, gross, layers, days)


def variance_rows(con: sqlite3.Connection, start: str, end: str) -> list[tuple]:
    """Inventory count adjustment lines, excluding defective repair gains, which post under another source.

    Reversal lines already carry the opposite direction, so no sign is flipped here.
    """
    return con.execute(
        "SELECT a.number, a.adjust_date, a.kind, r.number, i.code, i.name, l.direction, l.qty, l.value, a.reason, "
        "coalesce(u.display_name, '') FROM stock_adjustments a JOIN journal_entries e ON e.id = a.journal_entry_id "
        "JOIN stock_adjustment_lines l ON l.adjustment_id = a.id JOIN items i ON i.id = l.item_id "
        "LEFT JOIN stock_adjustments r ON r.id = a.reverses_id LEFT JOIN users u ON u.id = a.user_id "
        "WHERE e.source_type = 'stock_adjustment' AND a.adjust_date BETWEEN ? AND ? ORDER BY a.adjust_date, a.id, l.line_no",
        (start, end)).fetchall()


def variance_ledger(con: sqlite3.Connection, start: str, end: str) -> tuple[int, int]:
    """Net 1410 movement and released 1490 allowance of count adjustment entries in the range."""
    def net(account: str) -> int:
        return con.execute(
            "SELECT coalesce(sum(l.debit) - sum(l.credit), 0) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id "
            "WHERE e.status = 'posted' AND e.source_type = 'stock_adjustment' AND l.account_code = ? "
            "AND e.entry_date BETWEEN ? AND ?", (account, start, end)).fetchone()[0]
    return net(INVENTORY_ACCOUNT), net(ALLOWANCE_ACCOUNT)
