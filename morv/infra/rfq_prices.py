"""Read-only supplier price history from quote revisions and posted purchase lines."""
from dataclasses import dataclass
from datetime import date
import json

from morv.core.rfq import RfqError, decode_terms, integer
from morv.infra.users import has_permission
from morv.infra import inventory

BASIS = {"inclusive": "شامل الضريبة", "exclusive": "قبل الضريبة", "none": "بلا ضريبة", "unknown": "غير محدد"}
MAX_PAGE = 200
_INVOICE_COLUMNS = (
    "'invoice', p.invoice_date, s.name, i.name, l.qty, l.unit_cost, "
    "CASE WHEN EXISTS(SELECT 1 FROM purchase_return_lines r WHERE r.purchase_line_id=l.id) THEN 'returned' "
    "WHEN EXISTS(SELECT 1 FROM purchase_rfq_links k WHERE k.purchase_line_id=l.id) THEN 'rfq' ELSE '' END, "
    "NULL, CAST(p.prices_tax_inclusive AS TEXT), l.dot, p.number, l.id, "
    "(SELECT q.terms_json FROM purchase_rfq_links k JOIN rfq_award_lines a ON a.id=k.award_line_id "
    "JOIN supplier_quote_lines ql ON ql.id=a.quote_line_id "
    "JOIN supplier_quote_revisions q ON q.id=ql.quote_revision_id WHERE k.purchase_line_id=l.id) ")
_INVOICE_FROM = (
    "FROM purchase_lines l JOIN purchase_invoices p ON p.id=l.invoice_id "
    "JOIN suppliers s ON s.id=p.supplier_id JOIN items i ON i.id=l.item_id ")



@dataclass(frozen=True)
class PricePoint:
    kind: str
    day: str
    supplier: str
    item: str
    qty: int | None
    unit_price: int | None
    basis: str
    dot: str
    status: str
    ref: str


def history(con, by, *, item_id=None, supplier_id=None, start=None, end=None, source=None, limit=100, offset=0,
            today=None, item_text=None):
    """Raw unit prices, newest first; actual purchases need cost permission, quotes need RFQ view."""
    if by is None or not has_permission(con, by, "purchases.rfq.view"):
        raise RfqError("لا تملك صلاحية عرض العروض السابقة")
    if source not in (None, "quote", "invoice"):
        raise RfqError("مصدر السعر غير معروف")
    integer(limit, "حجم الصفحة", 1, MAX_PAGE)
    integer(offset, "الإزاحة")
    for value, name in ((item_id, "الصنف"), (supplier_id, "المورد")):
        if value is not None:
            integer(value, name, 1)
    for value in (start, end):
        if value is not None:
            date.fromisoformat(value)
    text = (item_text or "").strip()
    actual = can_see_purchases(con, by)
    parts = []
    filters = " AND ".join(x for x in (
        "{item}=:item" if item_id is not None else "", "{sup}=:sup" if supplier_id is not None else "",
        "{day}>=:start" if start else "", "{day}<=:end" if end else "",
        "({iname} LIKE :text ESCAPE '\\' OR {icode} LIKE :text ESCAPE '\\')" if text else "") if x)

    def clause(**names):
        return f" AND {filters.format(**names)}" if filters else ""
    if source in (None, "quote"):
        parts.append(
            "SELECT 'quote', q.issued_on, s.name, i.name, l.available_qty, l.unit_price, q.state, q.expires_on, "
            "q.terms_json, l.data_json, 'Q' || q.id, l.id, NULL FROM supplier_quote_lines l "
            "JOIN supplier_quote_revisions q ON q.id=l.quote_revision_id AND q.sealed=1 "
            "JOIN suppliers s ON s.id=q.supplier_id JOIN items i ON i.id=l.offered_item_id WHERE 1=1"
            + clause(item="l.offered_item_id", sup="q.supplier_id", day="q.issued_on", iname="i.name", icode="i.code"))
    if actual and source in (None, "invoice"):
        parts.append(
            "SELECT " + _INVOICE_COLUMNS + _INVOICE_FROM + "WHERE 1=1" + clause(item="l.item_id", sup="p.supplier_id", day="p.invoice_date", iname="i.name", icode="i.code"))
    if not parts:
        return []
    like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" if text else None
    params = dict(item=item_id, sup=supplier_id, start=start, end=end, text=like, limit=limit, offset=offset)
    rows = con.execute(f"SELECT * FROM ({' UNION ALL '.join(parts)}) ORDER BY 2 DESC, 1, 12 DESC LIMIT :limit OFFSET :offset",
                       {k: v for k, v in params.items() if v is not None or k in ("limit", "offset")}).fetchall()
    today = today or date.today().isoformat()
    return [_point(r, today) for r in rows]


def _point(r, today):
    if r[0] == "invoice":
        basis = BASIS[decode_terms(r[12]).price_mode] if r[12] else (
            BASIS["inclusive"] if r[8] == "1" else BASIS["exclusive"])
        status = {"returned": "فيه مرتجع", "rfq": "من اعتماد عروض", "": "فاتورة"}[r[6]]
        return PricePoint("invoice", r[1], r[2], r[3], r[4], r[5], basis, r[9] or "", status, r[10])
    status = "مسحوب" if r[6] == "withdrawn" else "منتهٍ" if r[7] < today else "ساري"
    line = json.loads(r[9])
    return PricePoint("quote", r[1], r[2], r[3], r[4] if line.get('quantity_known', True) else None, r[5],
                      BASIS[decode_terms(r[8]).price_mode], line.get("dot") or "", status, r[10])


@dataclass(frozen=True)
class ItemReference:
    stock: int
    purchases: tuple[PricePoint, ...]
    cost_visible: bool


def can_see_purchases(con, by):
    return by is not None and (has_permission(con, by, "purchases.post")
                              or has_permission(con, by, "items.cost_view"))


def references(con, by, item_ids):
    """Read in the caller's snapshot; latest invoice by date/ID retains all raw lots after returns."""
    if by is None or not has_permission(con, by, "purchases.rfq.view"):
        raise RfqError("لا تملك صلاحية عرض مرجع طلب الأسعار")
    ids = tuple(dict.fromkeys(item_ids))
    for item_id in ids:
        integer(item_id, "الصنف", 1)
    if not ids:
        return {}
    visible = can_see_purchases(con, by)
    balances = inventory.on_hand_many(con, ids)
    points = {item_id: [] for item_id in ids}
    if visible:
        placeholders = ','.join('?' for _ in ids)
        rows = con.execute(
            "WITH latest AS (SELECT DISTINCT l.item_id, p.id invoice_id, "
            "dense_rank() OVER(PARTITION BY l.item_id ORDER BY p.invoice_date DESC, p.id DESC) seq "
            "FROM purchase_lines l JOIN purchase_invoices p ON p.id=l.invoice_id "
            f"WHERE l.item_id IN ({placeholders})) "
            "SELECT l.item_id, " + _INVOICE_COLUMNS + _INVOICE_FROM +
            "JOIN latest z ON z.item_id=l.item_id AND z.invoice_id=p.id AND z.seq=1 "
            "ORDER BY l.item_id, l.line_no, l.id", ids).fetchall()
        today = date.today().isoformat()
        for row in rows:
            points[row[0]].append(_point(row[1:], today))
    return {item_id: ItemReference(balances[item_id], tuple(points[item_id]), visible) for item_id in ids}
