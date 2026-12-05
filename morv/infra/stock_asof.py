"""Stock quantity and book cost per item, and open DOT lots, as of a past date from the posted events."""
from datetime import date

# The date each stock event hit the ledger (so a reversal counts on its own day), else the document date.
_EVENT_DATE = ("coalesce(je.entry_date, jr.entry_date, jp.entry_date, ja.entry_date, jo.entry_date, "
               "sr.return_date, pr.return_date, sa.adjust_date, ob.opening_date)")


def _joins(a: str) -> str:
    return (
        f"LEFT JOIN stock_issues si ON si.id = {a}.issue_id LEFT JOIN journal_entries je ON je.id = si.journal_entry_id "
        f"LEFT JOIN sale_return_lines rl ON rl.id = {a}.return_line_id LEFT JOIN sale_returns sr ON sr.id = rl.return_id "
        "LEFT JOIN journal_entries jr ON jr.id = sr.journal_entry_id "
        f"LEFT JOIN purchase_return_lines prl ON prl.id = {a}.purchase_return_line_id "
        "LEFT JOIN purchase_returns pr ON pr.id = prl.return_id LEFT JOIN journal_entries jp ON jp.id = pr.journal_entry_id "
        f"LEFT JOIN stock_adjustment_lines sal ON sal.id = {a}.adjustment_line_id "
        "LEFT JOIN stock_adjustments sa ON sa.id = sal.adjustment_id LEFT JOIN journal_entries ja ON ja.id = sa.journal_entry_id "
        f"LEFT JOIN opening_balance_lines obl ON obl.id = {a}.opening_line_id "
        "LEFT JOIN opening_balances ob ON ob.id = obl.opening_id LEFT JOIN journal_entries jo ON jo.id = obl.journal_entry_id")


def per_item(con, end: str) -> dict[int, tuple[int, int]]:
    """item_id -> (qty, cost): layers received by the date less allocations dated by then."""
    stock: dict[int, list[int]] = {}
    for item_id, qty, cost in con.execute(
            "SELECT item_id, sum(qty_received), sum(cost_total) FROM cost_layers WHERE received_date <= ? "
            "GROUP BY item_id", (end,)):
        stock[item_id] = [qty, cost]
    for item_id, qty, cost in con.execute(
            f"SELECT l.item_id, sum(a.qty), sum(a.cost) FROM cost_allocations a JOIN cost_layers l ON l.id = a.layer_id "
            f"{_joins('a')} WHERE {_EVENT_DATE} <= ? GROUP BY l.item_id", (end,)):
        if item_id in stock:
            stock[item_id][0] -= qty
            stock[item_id][1] -= cost
    return {i: (q, c) for i, (q, c) in stock.items() if q > 0}


def _held_lots(con, end: str) -> dict[int, int]:
    held: dict[int, int] = {}
    for lot_id, qty in con.execute(
            f"SELECT m.lot_id, sum(m.qty) FROM stock_movements m {_joins('m')} "
            f"WHERE coalesce({_EVENT_DATE}, (SELECT received_date FROM stock_lots WHERE id = m.lot_id)) <= ? "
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
