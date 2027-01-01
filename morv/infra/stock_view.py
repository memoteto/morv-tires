"""Read-only stock views: lots, movements and balance summary."""
from calendar import monthrange
from datetime import date, timedelta

from morv.core.money import to_latin
from morv.core.text import norm_ar
from morv.infra import item_kind_sql


def _like(q: str) -> tuple[str, str]:
    q = (q or "").strip()
    return f"%{norm_ar(q)}%", f"%{to_latin(q).upper().replace(' ', '')}%"


OLD_DOT_YEARS = 3


def old_dot_cutoff(today: date) -> int:
    year = today.year - OLD_DOT_YEARS
    anniversary = date(year, today.month, min(today.day, monthrange(year, today.month)[1]))
    # Wait until the whole manufacturing week has aged.
    sunday = anniversary - timedelta(days=anniversary.isoweekday() % 7)
    iso_year, week, _ = sunday.isocalendar()
    return (iso_year % 100) * 100 + week


def old_dot_condition(today: date):
    return ("i.kind = 'tire' AND l.qty_on_hand > 0 AND l.mfg_key IS NOT NULL AND l.mfg_key <= ?",
            old_dot_cutoff(today))


def lots(con, query: str = "", in_stock_only: bool = True, limit: int = 300, offset: int = 0,
         *, old_only: bool = False, today: date | None = None) -> list[tuple]:
    where, params = [], []
    if old_only:
        condition, cutoff = old_dot_condition(today or date.today())
        where.append(condition)
        params.append(cutoff)
    elif in_stock_only:
        where.append("l.qty_on_hand > 0")
    if (query or "").strip():
        name_like, lat = _like(query)
        where.append("(i.name_norm LIKE ? OR i.code LIKE ? OR l.dot LIKE ? OR l.ref_no LIKE ?)")
        params += [name_like, lat, lat, lat]
    sql = ("SELECT l.id, l.ref_no, i.name, i.code, l.dot, l.received_date, l.qty_received, l.qty_on_hand, "
           "l.purchase_unit_cost FROM stock_lots l JOIN items i ON i.id = l.item_id" +
           (" WHERE " + " AND ".join(where) if where else "") +
           " ORDER BY i.name_norm, l.mfg_key IS NULL, l.mfg_key, l.id LIMIT ? OFFSET ?")
    return con.execute(sql, (*params, limit, offset)).fetchall()


def lot_movements(con, lot_id: int) -> list[tuple]:
    return con.execute("SELECT kind, qty, at, picked_non_oldest, override_reason FROM stock_movements "
                       "WHERE lot_id = ? ORDER BY id", (lot_id,)).fetchall()


def summary(con, query: str = "", filter_key: str = "all", limit: int = 300, offset: int = 0) -> list[tuple]:
    where, params = [f"i.kind IN {item_kind_sql.in_list()}", "(i.active = 1 OR coalesce(l.q, 0) > 0)"], []
    if filter_key == "stock":
        where.append("coalesce(l.q, 0) > 0")
    elif filter_key == "low":
        where.append("i.active = 1 AND i.min_qty > 0 AND coalesce(l.q, 0) < i.min_qty")     # as the reorder report
    if (query or "").strip():
        name_like, lat = _like(query)
        where.append("(i.name_norm LIKE ? OR i.code LIKE ?)")
        params += [name_like, lat]
    sql = ("SELECT i.id, i.name, i.code, i.kind, coalesce(l.q, 0), coalesce(l.n, 0), coalesce(c.v, 0), i.min_qty "
           "FROM items i "
           "LEFT JOIN (SELECT item_id, sum(qty_on_hand) q, count(*) n FROM stock_lots WHERE qty_on_hand > 0 "
           "GROUP BY item_id) l ON l.item_id = i.id "
           "LEFT JOIN (SELECT item_id, sum(cost_remaining) v FROM cost_layers GROUP BY item_id) c ON c.item_id = i.id "
           "WHERE " + " AND ".join(where) + " ORDER BY i.name_norm LIMIT ? OFFSET ?")
    return con.execute(sql, (*params, limit, offset)).fetchall()


def totals(con) -> tuple[int, int]:
    q = con.execute("SELECT coalesce(sum(qty_on_hand), 0) FROM stock_lots").fetchone()[0]
    v = con.execute("SELECT coalesce(sum(cost_remaining), 0) FROM cost_layers").fetchone()[0]
    return q, v
