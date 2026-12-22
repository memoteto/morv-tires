"""Old goods taken from customers: receiving, separate stock, and later resale."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import old_goods as rules
from morv.core.old_goods import OldGoodsError, TradeIn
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
class PostedOldGoodsSale:
    id: int
    number: str
    total: int
    cost_total: int
    replayed: bool


def enabled(con: sqlite3.Connection) -> bool:
    """False on historical fixtures built before the old-goods migration."""
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sale_trade_ins'").fetchone() is not None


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
    """Items still held: neither sold nor handed back to the customer on a returned invoice."""
    rows = con.execute(
        "SELECT t.id, s.number, s.sale_date, t.category, t.description, t.qty, t.value FROM sale_trade_ins t "
        "JOIN sales s ON s.id = t.sale_id "
        "WHERE NOT EXISTS (SELECT 1 FROM old_goods_sale_lines l WHERE l.trade_in_id = t.id) "
        "AND NOT EXISTS (SELECT 1 FROM sale_return_trade_ins r WHERE r.sale_id = t.sale_id AND r.handling = 'item') "
        + ("AND t.category = ? " if category else "") + "ORDER BY s.sale_date, t.id",
        (category,) if category else ()).fetchall()
    return [StockRow(*r) for r in rows]


def stock_value(con: sqlite3.Connection) -> int:
    return sum(r.value for r in stock(con))


def _hash(day, method, reference, lines, inclusive) -> str:
    body = [day, method, reference, sorted(lines), inclusive]
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()


def sell(con: sqlite3.Connection, by, *, request_key: str, lines: list[tuple[int, int]], method: str,
         sale_date: str | None = None, reference: str | None = None, notes: str | None = None,
         prices_tax_inclusive: bool = True) -> PostedOldGoodsSale:
    """Sell held old goods; lines are (trade_in_id, agreed price); cost is the value recorded on receipt."""
    require_permission(con, by)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise OldGoodsError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    if not lines or len({i for i, _ in lines}) != len(lines):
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
        cost = price = 0
        for item_id, p in lines:
            if item_id not in held:
                raise OldGoodsError("قديم غير متاح في المخزون (بِيع أو رُدّ للعميل)")
            if day < held[item_id].sale_date:
                raise OldGoodsError("تاريخ البيع قبل تاريخ استلام القديم")
            if type(p) is not int or p <= 0:
                raise OldGoodsError("سعر البيع عدد صحيح موجب بالقرش")
            cost += held[item_id].value
            price += p
        cfg = tax_settings.load(con)
        net, vat, gross = rules.sale_amounts(price, cfg.rate_bp, cfg.enabled, bool(prices_tax_inclusive))
        below = net < cost
        if below and not has_permission(con, by, "sales.below_cost"):
            raise OldGoodsError("السعر أقل من تكلفة القديم ولا تملك صلاحية ذلك")
        sale_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM old_goods_sales").fetchone()[0]
        number = f"OG-{sale_id:06d}"
        entry = [(PAYMENT_ACCOUNT[method], gross, 0), (rules.COST_ACCOUNT, cost, 0),
                 (rules.REVENUE_ACCOUNT, 0, net), (rules.STOCK_ACCOUNT, 0, cost)]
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
        for item_id, p in lines:
            con.execute("INSERT INTO old_goods_sale_lines (sale_id, trade_in_id, price) VALUES (?,?,?)",
                        (sale_id, item_id, p))
        audit(con, by, "old_goods.sale", "old_goods_sale", sale_id,
              f"{number} · {gross} · تكلفة {cost}" + (" · بأقل من التكلفة" if below else ""))
    return PostedOldGoodsSale(sale_id, number, gross, cost, False)
