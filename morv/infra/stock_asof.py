"""Stock quantity and book cost per item, and open DOT lots, as of a past date from the posted events."""
from datetime import date

# The date each stock event hit the ledger (so a reversal counts on its own day), else the document date.
# (link column on the allocation/movement row, tables joined, SQL joins, ledger-or-document date terms)
_PATHS = (
    ("issue_id", ("stock_issues",), "LEFT JOIN stock_issues si ON si.id = {a}.issue_id "
     "LEFT JOIN journal_entries je ON je.id = si.journal_entry_id", ("je.entry_date",)),
    ("return_line_id", ("sale_return_lines", "sale_returns"), "LEFT JOIN sale_return_lines rl ON rl.id = {a}.return_line_id "
     "LEFT JOIN sale_returns sr ON sr.id = rl.return_id LEFT JOIN journal_entries jr ON jr.id = sr.journal_entry_id",
     ("jr.entry_date",)),
    ("purchase_return_line_id", ("purchase_return_lines", "purchase_returns"),
     "LEFT JOIN purchase_return_lines prl ON prl.id = {a}.purchase_return_line_id "
     "LEFT JOIN purchase_returns pr ON pr.id = prl.return_id LEFT JOIN journal_entries jp ON jp.id = pr.journal_entry_id",
     ("jp.entry_date",)),
    ("adjustment_line_id", ("stock_adjustment_lines", "stock_adjustments"),
     "LEFT JOIN stock_adjustment_lines sal ON sal.id = {a}.adjustment_line_id "
     "LEFT JOIN stock_adjustments sa ON sa.id = sal.adjustment_id LEFT JOIN journal_entries ja ON ja.id = sa.journal_entry_id",
     ("ja.entry_date",)),
    ("opening_line_id", ("opening_balance_lines", "opening_balances"),
     "LEFT JOIN opening_balance_lines obl ON obl.id = {a}.opening_line_id "
     "LEFT JOIN opening_balances ob ON ob.id = obl.opening_id LEFT JOIN journal_entries jo ON jo.id = obl.journal_entry_id",
     ("jo.entry_date",)),
    # A correction's own posting_date, never a journal entry: a purchase correction posts no financial entry.
    ("correction_id", ("quantity_corrections",), "LEFT JOIN quantity_corrections qc ON qc.id = {a}.correction_id",
     ("qc.posting_date",)),
)
# The document dates are the fallback when an event has no ledger entry (a reversal counts on its own day).
_FALLBACK = {"return_line_id": "sr.return_date", "purchase_return_line_id": "pr.return_date",
             "adjustment_line_id": "sa.adjust_date", "opening_line_id": "ob.opening_date"}


def _paths(con, a: str) -> tuple[str, str]:
    """The joins and event-date expression for the stock paths this database's schema has."""
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    table = "cost_allocations" if a == "a" else "stock_movements"
    columns = {r[0] for r in con.execute("SELECT name FROM pragma_table_info(?)", (table,))}
    live = [p for p in _PATHS if set(p[1]) <= names and p[0] in columns]
    ledger_dates = [t for p in live for t in p[3]]
    fallbacks = [_FALLBACK[p[0]] for p in live if p[0] in _FALLBACK]
    return " ".join(p[2].format(a=a) for p in live), f"coalesce({', '.join(ledger_dates + fallbacks)})"


def per_item(con, end: str) -> dict[int, tuple[int, int]]:
    """item_id -> (qty, cost): layers received by the date less allocations dated by then."""
    joins, event_date = _paths(con, "a")
    stock: dict[int, list[int]] = {}
    for item_id, qty, cost in con.execute(
            "SELECT item_id, sum(qty_received), sum(cost_total) FROM cost_layers WHERE received_date <= ? "
            "GROUP BY item_id", (end,)):
        stock[item_id] = [qty, cost]
    for item_id, qty, cost in con.execute(
            f"SELECT l.item_id, sum(a.qty), sum(a.cost) FROM cost_allocations a JOIN cost_layers l ON l.id = a.layer_id "
            f"{joins} WHERE {event_date} <= ? GROUP BY l.item_id", (end,)):
        if item_id in stock:
            stock[item_id][0] -= qty
            stock[item_id][1] -= cost
    return {i: (q, c) for i, (q, c) in stock.items() if q > 0}


def _negative_days(con, item_id: int | None = None, taking: tuple[str, int] | None = None) -> list[tuple[int, str, int]]:
    """(item, date, running quantity) for every event date on which an item's quantity is below zero.

    taking is a (day, quantity) of the one item about to leave, counted as if it already had.
    """
    joins, event_date = _paths(con, "a")
    # The item filter sits inside both branches so one item never scans the whole shop's history.
    own_layer, own_alloc = ("WHERE item_id = ?", "WHERE l.item_id = ?") if item_id is not None else ("", "")
    ids = (item_id, item_id) if item_id is not None else ()
    planned = "UNION ALL SELECT ?, ?, ? " if taking else ""
    return con.execute(
        "WITH ev AS (SELECT item_id, d, sum(q) q FROM ("
        f"SELECT item_id, received_date AS d, qty_received AS q FROM cost_layers {own_layer} "
        f"UNION ALL SELECT l.item_id, {event_date} AS d, -a.qty FROM cost_allocations a "
        f"JOIN cost_layers l ON l.id = a.layer_id {joins} {own_alloc} {planned}) WHERE d IS NOT NULL "
        "GROUP BY item_id, d), run AS (SELECT item_id, d, sum(q) OVER (PARTITION BY item_id ORDER BY d) r FROM ev) "
        "SELECT item_id, d, r FROM run WHERE r < 0 ORDER BY item_id, d", ids + ((item_id, taking[0], -taking[1]) if taking else ())).fetchall()


def first_shortfall(con, item_id: int, from_day: str, taking: int = 0) -> tuple[str, int] | None:
    """First date on/after from_day where the running quantity, less `taking` from that day, is negative."""
    planned = (from_day, taking) if taking else None
    return next(((d, r) for _i, d, r in _negative_days(con, item_id, planned) if d >= from_day), None)


def free_on(con, item_id: int, day: str, *, lots: bool = False) -> dict[int, int]:
    """Open layer (or lot) id -> most that may leave it that day: held then, not used up afterwards."""
    if lots:
        joins, event_date = _paths(con, "m")
        rows = con.execute(
            f"SELECT m.lot_id, coalesce({event_date}, t.received_date) AS d, sum(m.qty) FROM stock_movements m "
            f"JOIN stock_lots t ON t.id = m.lot_id {joins} WHERE m.item_id = ? AND t.qty_on_hand > 0 "
            "GROUP BY m.lot_id, d ORDER BY m.lot_id, d", (item_id,))
    else:
        joins, event_date = _paths(con, "a")
        # An allocation without any date still left the layer, so it counts from the beginning.
        rows = con.execute(
            "SELECT id, d, sum(q) FROM (SELECT id, received_date AS d, qty_received AS q FROM cost_layers "
            "WHERE item_id = ? AND qty_remaining > 0 "
            f"UNION ALL SELECT a.layer_id, coalesce({event_date}, ''), -a.qty FROM cost_allocations a "
            f"JOIN cost_layers l ON l.id = a.layer_id {joins} WHERE l.item_id = ? AND l.qty_remaining > 0) "
            "GROUP BY id, d ORDER BY id, d", (item_id, item_id))
    held: dict[int, int] = {}
    free: dict[int, int] = {}
    for key, d, qty in rows:
        held[key] = held.get(key, 0) + qty
        free[key] = held[key] if d <= day else min(free.get(key, 0), held[key])
    return {key: max(0, qty) for key, qty in free.items()}


def purchase_layer_touched(con, purchase_line_id: int, layer_id: int) -> bool:
    """Any posted dependency on the financial layer or physical lot, except its own quantity fixes."""
    own = "q.path='purchase_layer' AND q.purchase_line_id=?"
    if con.execute("SELECT 1 FROM cost_allocations a LEFT JOIN quantity_corrections q ON q.id=a.correction_id "
                   f"WHERE a.layer_id=? AND NOT coalesce({own}, 0) LIMIT 1",
                   (layer_id, purchase_line_id)).fetchone():
        return True
    return bool(con.execute(
        "SELECT 1 FROM stock_movements m JOIN stock_lots t ON t.id=m.lot_id "
        "LEFT JOIN quantity_corrections q ON q.id=m.correction_id "
        f"WHERE t.purchase_line_id=? AND m.kind<>'receipt' AND NOT coalesce({own}, 0) LIMIT 1",
        (purchase_line_id, purchase_line_id)).fetchone())


def latest_layer_movement(con, layer_id: int) -> str | None:
    joins, event_date = _paths(con, "a")
    return con.execute(f"SELECT max({event_date}) FROM cost_allocations a {joins} WHERE a.layer_id=?",
                       (layer_id,)).fetchone()[0]


def latest_lot_movement(con, lot_id: int) -> str | None:
    joins, event_date = _paths(con, "m")
    return con.execute(f"SELECT max({event_date}) FROM stock_movements m {joins} WHERE m.lot_id=?",
                       (lot_id,)).fetchone()[0]


def negative_history(con, through: str | None = None) -> list[tuple[int, str, int]]:
    """Per item, the first date its quantity went below zero (on or before `through`), and the shortfall."""
    first: dict[int, tuple[int, str, int]] = {}
    for row in _negative_days(con):
        first.setdefault(row[0], row)
    return [row for row in first.values() if through is None or row[1] <= through]


def _held_lots(con, end: str) -> dict[int, int]:
    held: dict[int, int] = {}
    joins, event_date = _paths(con, "m")
    for lot_id, qty in con.execute(
            f"SELECT m.lot_id, sum(m.qty) FROM stock_movements m {joins} "
            f"WHERE coalesce({event_date}, (SELECT received_date FROM stock_lots WHERE id = m.lot_id)) <= ? "
            "GROUP BY m.lot_id", (end,)):
        if qty > 0:
            held[lot_id] = qty
    return held


def held_lots(con, end: str) -> dict[int, int]:
    """Lot id -> physical quantity still held on the date, rebuilt from the recorded movements."""
    return _held_lots(con, end)


def lot_facts(con, end: str) -> tuple[dict[int, str], dict[int, str]]:
    """Oldest DOT and first receipt date per item over lots still holding stock on the date."""
    held = _held_lots(con, end)
    oldest: dict[int, tuple[int, str]] = {}
    first: dict[int, str] = {}
    for lot_id, item_id, dot, key, received in con.execute(
            "SELECT id, item_id, dot, mfg_key, received_date FROM stock_lots ORDER BY mfg_key IS NULL, mfg_key, id"):
        if lot_id not in held:
            continue
        if key is not None and item_id not in oldest:
            oldest[item_id] = (key, dot)
        first[item_id] = min(first.get(item_id, received), received)
    return {i: d for i, (_k, d) in oldest.items()}, first


def live_oldest_dot(con) -> dict[int, str]:
    """Oldest DOT per item among lots holding stock now, straight from the lots table."""
    oldest: dict[int, str] = {}
    for item_id, dot in con.execute("SELECT item_id, dot FROM stock_lots WHERE qty_on_hand > 0 AND mfg_key IS NOT NULL "
                                    "ORDER BY mfg_key, id"):
        oldest.setdefault(item_id, dot)
    return oldest


def is_current(end: str) -> bool:
    return end >= date.today().isoformat()


class Flow:
    """Stock events of a window for every item, read in one pass: dated events and sellable demand."""

    def __init__(self):
        self.opening: dict[int, int] = {}                     # item -> quantity held before the window
        self.events: dict[int, list[tuple[str, int]]] = {}    # item -> (event date, signed qty) inside the window
        self.sold: dict[int, int] = {}                        # item -> units that left sellable stock through sales
        self.returned: dict[int, int] = {}                    # item -> units a sale return put back as sellable
        self.first_seen: dict[int, str] = {}                  # item -> date of its first stock movement ever
        self.demand: dict[int, dict[str, int]] = {}           # item -> day -> sellable units consumed that day, net

    def sound_net(self, item_id: int) -> int:
        """Sellable units consumed by customers: sales out of sellable stock less sound returns, never below 0.

        Defective sales never move sellable stock, a defective return never re-enters it, and adjustments,
        write-offs and supplier returns are not customer demand.
        """
        return max(0, self.sold.get(item_id, 0) - self.returned.get(item_id, 0))


def flow(con, start: str, end: str) -> Flow:
    """One batch read of the dated stock movements up to `end`, split at `start`; no per-item queries."""
    joins, event_date = _paths(con, "m")
    out = Flow()
    for item_id, day, kind, source, qty in con.execute(
            f"SELECT m.item_id, coalesce({event_date}, (SELECT received_date FROM stock_lots WHERE id = m.lot_id)) d, "
            f"m.kind, si.source_type, sum(m.qty) FROM stock_movements m {joins} "
            "GROUP BY m.item_id, d, m.kind, si.source_type HAVING d <= ?", (end,)):
        if item_id not in out.first_seen or day < out.first_seen[item_id]:
            out.first_seen[item_id] = day
        if day < start:
            out.opening[item_id] = out.opening.get(item_id, 0) + qty
            continue
        out.events.setdefault(item_id, []).append((day, qty))
        if kind == "issue" and source == "sale":
            out.sold[item_id] = out.sold.get(item_id, 0) - qty
            out.demand.setdefault(item_id, {})[day] = out.demand.get(item_id, {}).get(day, 0) - qty
        elif kind == "return":
            out.returned[item_id] = out.returned.get(item_id, 0) + qty
            out.demand.setdefault(item_id, {})[day] = out.demand.get(item_id, {}).get(day, 0) - qty
    _add_corrected_demand(con, start, end, out)
    return out


def _add_corrected_demand(con, start: str, end: str, out: Flow) -> None:
    """Units a sale correction added are customer demand on the correction's date; no stock moves for them."""
    from morv.infra import quantity_corrections
    if not quantity_corrections.available(con):
        return
    for item_id, day, qty in con.execute(
            "SELECT item_id, posting_date, sum(CASE WHEN (kind = 'correction') = (direction = 'increase') "
            "THEN qty ELSE -qty END) FROM quantity_corrections "
            "WHERE doc_type = 'sale' AND posting_date BETWEEN ? AND ? GROUP BY item_id, posting_date",
            (start, end)):
        out.sold[item_id] = out.sold.get(item_id, 0) + qty
        out.demand.setdefault(item_id, {})[day] = out.demand.get(item_id, {}).get(day, 0) + qty
