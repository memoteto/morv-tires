"""Old goods taken from customers: receiving, separate stock, and later resale."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import old_goods as rules
from morv.core.old_goods import OldGoodsError, TradeIn
from morv.core.text import norm_ar
from morv.infra import ledger, tax_settings
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission
from morv.core.sales_rules import PAYMENT_ACCOUNT

PERMISSION = "sales.trade_in"


@dataclass(frozen=True)
class StockRow:
    id: int
    sale_number: str
    sale_date: str
    category: str
    description: str
    qty: int
    value: int


@dataclass(frozen=True)
class PostedOldGoodsReversal:
    id: int
    number: str
    sale_id: int
    total: int
    replayed: bool


@dataclass(frozen=True)
class PostedOldGoodsSale:
    id: int
    number: str
    total: int
    cost_total: int
    replayed: bool


def enabled(con: sqlite3.Connection) -> bool:
    """False on historical fixtures built before the old-goods migration."""
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sale_trade_ins'").fetchone() is not None


def can_use(con, by) -> bool:
    return by is not None and has_permission(con, by, PERMISSION)


def require_permission(con, by) -> None:
    if by is None or not has_permission(con, by, PERMISSION):
        raise OldGoodsError("لا تملك صلاحية استلام القديم وتقييمه وبيعه")


def record_in_tx(con: sqlite3.Connection, by, sale_id: int, number: str, items: list[TradeIn]) -> None:
    """Insert the received lines inside the invoice transaction and audit the valuation."""
    for no, it in enumerate(items, start=1):
        con.execute("INSERT INTO sale_trade_ins (sale_id, line_no, category, description, qty, value) "
                    "VALUES (?,?,?,?,?,?)", (sale_id, no, it.category, it.description.strip(), it.qty, it.value))
        audit(con, by, "sale.trade_in", "sale", sale_id,
              f"{number} · {rules.CATEGORIES[it.category]} · {it.description.strip()} · {it.qty} · {it.value}")


def stock(con: sqlite3.Connection, category: str | None = None) -> list[StockRow]:
    """Held items with their remaining quantity and value; handed-back invoices are excluded."""
    rows = con.execute(
        "SELECT t.id, s.number, s.sale_date, t.category, t.description, t.qty - coalesce(sum(l.qty), 0), "
        "t.value - coalesce(sum(l.cost), 0) FROM sale_trade_ins t JOIN sales s ON s.id = t.sale_id "
        "LEFT JOIN live_old_goods_sale_lines l ON l.trade_in_id = t.id "
        "WHERE NOT EXISTS (SELECT 1 FROM sale_return_trade_ins r WHERE r.sale_id = t.sale_id AND r.handling = 'item') "
        + ("AND t.category = ? " if category else "") +
        "GROUP BY t.id HAVING t.qty - coalesce(sum(l.qty), 0) > 0 ORDER BY s.sale_date, t.id",
        (category,) if category else ()).fetchall()
    return [StockRow(*r) for r in rows]


def any_sold(con: sqlite3.Connection, sale_id: int) -> bool:
    return con.execute("SELECT 1 FROM live_old_goods_sale_lines l JOIN sale_trade_ins t ON t.id = l.trade_in_id "
                       "WHERE t.sale_id = ?", (sale_id,)).fetchone() is not None


def stock_value(con: sqlite3.Connection) -> int:
    return sum(r.value for r in stock(con))


def _hash(day, method, reference, lines, inclusive) -> str:
    body = [day, method, reference, sorted(lines), inclusive]
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()


def _latest_reversal_day(con, trade_in_id: int) -> str | None:
    """Date of the newest reversed resale of one received line; None if never reversed."""
    return con.execute("SELECT max(v.reversal_date) FROM old_goods_sale_reversals v JOIN old_goods_sale_lines l "
                       "ON l.sale_id = v.sale_id WHERE l.trade_in_id=?", (trade_in_id,)).fetchone()[0]


def sell(con: sqlite3.Connection, by, *, request_key: str, lines: list[tuple[int, int, int]], method: str,
         sale_date: str | None = None, reference: str | None = None, notes: str | None = None,
         prices_tax_inclusive: bool = True) -> PostedOldGoodsSale:
    """Sell held old goods; lines are (trade_in_id, qty, price); cost follows the recorded value."""
    require_permission(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise OldGoodsError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    if not lines or len({i for i, _, _ in lines}) != len(lines):
        raise OldGoodsError("اختر قديمًا واحدًا على الأقل دون تكرار")
    if method not in rules.SALE_METHODS:
        raise OldGoodsError("وسيلة القبض غير صحيحة")
    try:
        day = ledger.valid_date(sale_date or date.today().isoformat(), "تاريخ البيع")
    except ledger.LedgerError as e:
        raise OldGoodsError(str(e)) from e
    ref = (reference or "").strip() or None
    if method != "cash" and not ref:
        raise OldGoodsError("رقم المرجع مطلوب لهذه الوسيلة")
    with transaction(con):
        require_permission(con, by)
        h = _hash(day, method, ref, [list(x) for x in lines], bool(prices_tax_inclusive))
        old = con.execute("SELECT id, number, total, cost_total, payload_hash FROM old_goods_sales "
                          "WHERE request_key=?", (key,)).fetchone()
        if old:
            if old[4] != h:
                raise OldGoodsError("مفتاح الطلب سبق استخدامه لبيع بمحتوى مختلف")
            return PostedOldGoodsSale(old[0], old[1], old[2], old[3], True)
        held = {r.id: r for r in stock(con)}
        original = {r[0]: r[1:] for r in con.execute(
            "SELECT t.id, t.qty, t.value, coalesce((SELECT sum(qty) FROM live_old_goods_sale_lines WHERE trade_in_id=t.id), 0) "
            "FROM sale_trade_ins t")}
        cost = price = 0
        costs = []
        for item_id, q, p in lines:
            if item_id not in held:
                raise OldGoodsError("قديم غير متاح في المخزون (بِيع أو رُدّ للعميل)")
            if day < held[item_id].sale_date:
                raise OldGoodsError("تاريخ البيع قبل تاريخ استلام القديم")
            undone = _latest_reversal_day(con, item_id)
            if undone is not None and day < undone:
                raise OldGoodsError(f"تاريخ البيع يسبق تاريخ عكس بيع سابق لهذا القديم ({undone})")
            if type(q) is not int or q <= 0 or q > held[item_id].qty:
                raise OldGoodsError("العدد المباع أكبر من المتاح من هذا القديم")
            if type(p) is not int or p <= 0:
                raise OldGoodsError("سعر البيع عدد صحيح موجب بالقرش")
            total_qty, value, sold = original[item_id]
            # Cumulative split keeps the unit costs of one received line adding up to its recorded value.
            c = value * (sold + q) // total_qty - value * sold // total_qty
            if q == held[item_id].qty:  # the last units take what is left, so a resale after a reversal ends at zero
                c = held[item_id].value
            costs.append(c)
            cost += c
            price += p
        cfg = tax_settings.load(con)
        net, vat, gross = rules.sale_amounts(price, cfg.rate_bp, cfg.enabled, bool(prices_tax_inclusive))
        below = net < cost
        if below and not has_permission(con, by, "sales.below_cost"):
            raise OldGoodsError("السعر أقل من تكلفة القديم ولا تملك صلاحية ذلك")
        sale_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM old_goods_sales").fetchone()[0]
        number = f"OG-{sale_id:06d}"
        entry = [(PAYMENT_ACCOUNT[method], gross, 0), (rules.REVENUE_ACCOUNT, 0, net)]
        if cost:
            entry += [(rules.COST_ACCOUNT, cost, 0), (rules.STOCK_ACCOUNT, 0, cost)]
        if vat:
            entry.append(("2350", 0, vat))
        try:
            entry_id = ledger.post_entry(con, by, day, "old_goods_sale", sale_id, f"بيع قديم {number}", entry)
        except ledger.LedgerError as e:
            raise OldGoodsError(str(e)) from e
        con.execute("INSERT INTO old_goods_sales (id, number, request_key, payload_hash, sale_date, method, "
                    "reference, net_total, tax_total, total, cost_total, notes, journal_entry_id, user_id) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sale_id, number, key, h, day, method, ref, net, vat, gross, cost,
                     (notes or "").strip() or None, entry_id, by.id))
        for (item_id, q, p), c in zip(lines, costs, strict=True):
            con.execute("INSERT INTO old_goods_sale_lines (sale_id, trade_in_id, qty, price, cost) VALUES (?,?,?,?,?)",
                        (sale_id, item_id, q, p, c))
        audit(con, by, "old_goods.sale", "old_goods_sale", sale_id,
              f"{number} · {gross} · تكلفة {cost}" + (" · بأقل من التكلفة" if below else ""))
    return PostedOldGoodsSale(sale_id, number, gross, cost, False)


def rows(con: sqlite3.Connection, query: str = "", category: str | None = None, limit: int = 300,
         offset: int = 0) -> list[tuple]:
    """(id, description, category, qty left, value left, invoice number, received date) for the stock tab."""
    text = norm_ar(query)
    found = [(r.id, r.description, r.category, r.qty, r.value, r.sale_number, r.sale_date)
             for r in stock(con, category if category in rules.CATEGORIES else None)
             if not text or text in norm_ar(r.description) or text in norm_ar(r.sale_number)]
    return found[offset:offset + limit]


def totals(con: sqlite3.Connection) -> dict:
    held = stock(con)
    return {"qty": sum(r.qty for r in held), "value": sum(r.value for r in held),
            **{c: sum(r.qty for r in held if r.category == c) for c in rules.CATEGORIES}}


def return_choice(con: sqlite3.Connection, sale_id: int) -> tuple[int, bool] | None:
    """(received value, may the old item itself go back) for an invoice that took old goods; else None."""
    if not enabled(con):
        return None
    value = con.execute("SELECT sum(value) FROM sale_trade_ins WHERE sale_id=?", (sale_id,)).fetchone()[0]
    if not value:
        return None
    earlier = con.execute("SELECT 1 FROM sale_returns WHERE sale_id=?", (sale_id,)).fetchone() is not None
    return value, not earlier and not any_sold(con, sale_id)


def return_share(con: sqlite3.Connection, sale_id: int, return_total: int) -> int:
    """Old-goods value attributable to one return; cumulative so all returns add up to the received value."""
    if not enabled(con):
        return 0
    received = con.execute("SELECT coalesce(sum(value), 0) FROM sale_trade_ins WHERE sale_id=?", (sale_id,)).fetchone()[0]
    if not received:
        return 0
    sale_total, earlier = con.execute(
        "SELECT s.total, coalesce((SELECT sum(total) FROM sale_returns WHERE sale_id = s.id), 0) "
        "FROM sales s WHERE s.id = ?", (sale_id,)).fetchone()
    return received * (earlier + return_total) // sale_total - received * earlier // sale_total


def for_sale(con: sqlite3.Connection, sale_id: int) -> list[tuple]:
    """(category, description, qty, value) received on an invoice, for its preview and print."""
    if not enabled(con):
        return []
    return con.execute("SELECT category, description, qty, value FROM sale_trade_ins WHERE sale_id=? ORDER BY line_no",
                       (sale_id,)).fetchall()


def reverse_sale(con: sqlite3.Connection, by, *, request_key: str, sale_id: int, reason: str) -> PostedOldGoodsReversal:
    """Reverses one resale once with a mirrored entry dated today; its units return to the shelf."""
    require_permission(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise OldGoodsError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise OldGoodsError("سبب العكس مطلوب (3 أحرف على الأقل)")
    digest = hashlib.sha256(json.dumps([sale_id, reason], ensure_ascii=False).encode("utf-8")).hexdigest()
    with transaction(con):
        require_permission(con, by)
        old = con.execute("SELECT v.id, v.number, v.sale_id, v.payload_hash, g.total FROM old_goods_sale_reversals v "
                          "JOIN old_goods_sales g ON g.id = v.sale_id WHERE v.request_key=?", (key,)).fetchone()
        if old:
            if old[3] != digest:
                raise OldGoodsError("مفتاح الطلب سبق استخدامه لعكس بمحتوى مختلف")
            return PostedOldGoodsReversal(old[0], old[1], old[2], old[4], True)
        sale = con.execute("SELECT number, total, journal_entry_id FROM old_goods_sales WHERE id=?",
                           (sale_id,)).fetchone()
        if sale is None:
            raise OldGoodsError("بيع القديم غير موجود")
        if con.execute("SELECT 1 FROM old_goods_sale_reversals WHERE sale_id=?", (sale_id,)).fetchone():
            raise OldGoodsError("بيع القديم معكوس سابقًا")
        mirror = [(account, credit, debit) for account, debit, credit in con.execute(
            "SELECT account_code, debit, credit FROM journal_lines WHERE entry_id=? ORDER BY line_no", (sale[2],))]
        day = date.today().isoformat()
        rev_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM old_goods_sale_reversals").fetchone()[0]
        number = f"OGR-{rev_id:06d}"
        try:
            entry_id = ledger.post_entry(con, by, day, "old_goods_sale_reversal", rev_id,
                                         f"عكس بيع قديم {sale[0]} {number}: {reason}", mirror)
        except ledger.LedgerError as e:
            raise OldGoodsError(str(e)) from e
        con.execute("INSERT INTO old_goods_sale_reversals (id, number, request_key, payload_hash, sale_id, "
                    "reversal_date, reason, journal_entry_id, user_id) VALUES (?,?,?,?,?,?,?,?,?)",
                    (rev_id, number, key, digest, sale_id, day, reason, entry_id, by.id))
        audit(con, by, "old_goods.sale_reverse", "old_goods_sale_reversal", rev_id,
              f"{number} عكس {sale[0]} · {sale[1]}")
    return PostedOldGoodsReversal(rev_id, number, sale_id, sale[1], False)


def history(con: sqlite3.Connection) -> list[tuple]:
    """Resales and their reversals, newest first, as rows for the history dialog."""
    out = []
    for gid, number, day, total, reference, reversed_ in con.execute(
            "SELECT g.id, g.number, g.sale_date, g.total, coalesce(g.reference, ''), "
            "EXISTS (SELECT 1 FROM old_goods_sale_reversals v WHERE v.sale_id = g.id) FROM old_goods_sales g"):
        lines = con.execute(
            "SELECT t.description, l.qty, l.price FROM old_goods_sale_lines l JOIN sale_trade_ins t ON t.id = l.trade_in_id "
            "WHERE l.sale_id = ? ORDER BY l.id", (gid,)).fetchall()
        out.append(("sale", gid, number, day, total, reference, bool(reversed_),
                    "\n".join(f"{d} · الكمية {q} · السعر {p}" for d, q, p in lines)))
    for vid, number, day, total, original, reason in con.execute(
            "SELECT v.id, v.number, v.reversal_date, g.total, g.number, v.reason FROM old_goods_sale_reversals v "
            "JOIN old_goods_sales g ON g.id = v.sale_id"):
        out.append(("reversal", vid, number, day, total, original, False, reason))
    return sorted(out, key=lambda r: (r[3], r[2]), reverse=True)
