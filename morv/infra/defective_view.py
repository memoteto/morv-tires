"""Read-only views over defective stock: rows, totals, origin, limits and the disposal history."""
from morv.core import defective
from morv.core.money import to_latin
from morv.core.text import norm_ar
from morv.infra import inventory_defective

STATUS_TEXT = {"pending": "بانتظار الفحص", "cosmetic": "عيب تجميلي", "safety": "عيب سلامة"}
KIND_TEXT = {"classify": "تصنيف", "impair": "تخفيض قيمة", "recover": "استرداد قيمة", "sell": "بيع",
             "supplier_return": "إرجاع لمورد", "repair": "إصلاح", "scrap_loss": "شطب", "reversal": "عكس"}
FILTERS = ("all", "pending", "cosmetic", "safety")


def _like(q: str) -> tuple[str, str]:
    q = (q or "").strip()
    return f"%{norm_ar(q)}%", f"%{to_latin(q).upper().replace(' ', '')}%"


def rows(con, query: str = "", status: str = "all", limit: int = 300, offset: int = 0) -> list[tuple]:
    """(segment, item, code, dot, qty left, carried left, status, received, origin reference)."""
    where, params = ["s.qty_remaining > 0"], []
    if status in FILTERS[1:]:
        where.append("s.status = ?")
        params.append(status)
    if (query or "").strip():
        name_like, lat = _like(query)
        where.append("(i.name_norm LIKE ? OR i.code LIKE ? OR l.dot LIKE ? OR r.number LIKE ?)")
        params += [name_like, lat, lat, lat]
    sql = ("SELECT s.id, i.name, i.code, l.dot, s.qty_remaining, s.carried_remaining, s.status, s.received_date, "
           "r.number FROM defective_stock s JOIN items i ON i.id = s.item_id "
           "LEFT JOIN stock_lots l ON l.id = s.lot_id "
           "JOIN sale_return_lines rl ON rl.id = s.return_line_id JOIN sale_returns r ON r.id = rl.return_id "
           "WHERE " + " AND ".join(where) + " ORDER BY i.name_norm, s.id LIMIT ? OFFSET ?")
    return con.execute(sql, (*params, limit, offset)).fetchall()


def totals(con) -> dict:
    """Quantities and carried value over all open segments, not just the loaded page."""
    out = {"qty": 0, "value": 0, "pending": 0, "cosmetic": 0, "safety": 0}
    for status, qty, value in con.execute("SELECT status, sum(qty_remaining), sum(carried_remaining) "
                                          "FROM defective_stock GROUP BY status"):
        out[status] = qty
        out["qty"] += qty
        out["value"] += value
    return out


def origin(con, segment_id: int) -> dict:
    """Facts about one segment that the dialogs show: item, supplier of its layer, history and limits."""
    row = con.execute(
        "SELECT s.id, s.item_id, i.name, i.code, l.dot, s.status, s.qty_in, s.qty_remaining, s.hist_in, s.base_in, "
        "s.carried_remaining, s.received_date, r.number, p.supplier_id, sup.name, pl.id "
        "FROM defective_stock s JOIN items i ON i.id = s.item_id LEFT JOIN stock_lots l ON l.id = s.lot_id "
        "JOIN sale_return_lines rl ON rl.id = s.return_line_id JOIN sale_returns r ON r.id = rl.return_id "
        "JOIN cost_layers c ON c.id = s.layer_id LEFT JOIN purchase_lines pl ON pl.id = c.purchase_line_id "
        "LEFT JOIN purchase_invoices p ON p.id = pl.invoice_id LEFT JOIN suppliers sup ON sup.id = p.supplier_id "
        "WHERE s.id = ?", (segment_id,)).fetchone()
    keys = ("id", "item_id", "item", "code", "dot", "status", "qty_in", "qty_left", "hist_in", "base_in", "carried",
            "received", "reference", "supplier_id", "supplier", "purchase_line_id")
    data = dict(zip(keys, row, strict=True))
    done = data["qty_in"] - data["qty_left"]
    data["impairable"], data["recoverable"] = defective.limits(
        data["base_in"], data["qty_in"], inventory_defective.events(con, segment_id), done)
    return data


def history(con, query: str = "", limit: int = 300) -> list[tuple]:
    """(id, number, date, kind, qty, ledger amount, reference, reversed?, is reversal?, entry id)."""
    where, params = [], []
    if (query or "").strip():
        where.append("(d.number LIKE ? OR d.reference LIKE ? OR d.reason LIKE ?)")
        params += [f"%{query.strip()}%"] * 3
    sql = ("SELECT d.id, d.number, d.disposal_date, d.kind, coalesce((SELECT sum(qty) FROM defective_disposal_lines "
           "WHERE disposal_id = d.id), 0), d.ledger_amount, d.reference, "
           "EXISTS (SELECT 1 FROM defective_disposals x WHERE x.reverses_id = d.id), d.reverses_id IS NOT NULL, "
           "d.entry_id FROM defective_disposals d" + (" WHERE " + " AND ".join(where) if where else "") +
           " ORDER BY d.id DESC LIMIT ?")
    return con.execute(sql, (*params, limit)).fetchall()


def disposal_lines(con, disposal_id: int) -> list[tuple]:
    """(item, dot, qty, carried value) of the units a disposal touched."""
    return con.execute(
        "SELECT i.name, coalesce(l.dot, ''), x.qty, x.carried FROM defective_disposal_lines x "
        "JOIN defective_stock s ON s.id = x.segment_id JOIN items i ON i.id = s.item_id "
        "LEFT JOIN stock_lots l ON l.id = s.lot_id WHERE x.disposal_id = ? ORDER BY x.id", (disposal_id,)).fetchall()
