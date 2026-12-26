"""Read-only suggested purchase list built on the shortage, sales and supplier offer readers."""
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, timedelta

from morv.core import reorder_plan
from morv.core.rfq import decode_line, decode_terms
from morv.infra import inventory_report, rfq_prices, supplier_offers, users
from morv.infra.db.connection import read_snapshot

PERIODS = (30, 60, 90)
COVER_CHOICES = (15, 30, 60, 90)
DEFAULT_DAYS = 30
DEFAULT_COVER_DAYS = 30
VIEW_PERMISSIONS = ("items.manage", "purchases.requests.view")


class ReorderListError(ValueError):
    pass


@dataclass(frozen=True)
class OfferPrice:
    offer_id: int
    supplier: str
    unit_price: int | None
    basis: str
    expires_on: str


@dataclass(frozen=True)
class Row:
    item_id: int
    code: str
    name: str
    on_hand: int | None
    min_qty: int
    sold: int
    suggestion: reorder_plan.Suggestion
    reason: str
    offers: tuple[OfferPrice, ...]


@dataclass(frozen=True)
class ReorderList:
    start: str
    end: str
    days: int
    cover_days: int
    offers_visible: bool
    rows: tuple[Row, ...]


def can_view(con, by) -> bool:
    return by is not None and any(users.has_permission(con, by, perm) for perm in VIEW_PERMISSIONS)


def can_see_offers(con, by) -> bool:
    """Supplier prices are cost data: they need the offers right and the cost-visibility right."""
    return (by is not None and users.has_permission(con, by, "purchases.rfq.view")
            and rfq_prices.can_see_purchases(con, by))


def _offers(con, by, item_id: int) -> tuple[OfferPrice, ...]:
    """Latest sealed offers still in force today for the item; withdrawn and expired ones are not read."""
    found = dict(supplier_offers.offers_for_item(con, by, item_id, state="offered"))
    if not found:
        return ()
    marks = ",".join("?" for _ in found)
    best: dict[int, OfferPrice] = {}
    for offer_id, supplier, expires_on, terms, data in con.execute(
            "SELECT s.id, p.name, q.expires_on, q.terms_json, l.data_json FROM supplier_quote_revisions q "
            "JOIN supplier_quotes s ON s.id = q.quote_id JOIN suppliers p ON p.id = s.supplier_id "
            "JOIN supplier_quote_lines l ON l.quote_revision_id = q.id "
            f"WHERE q.id IN ({marks}) AND l.offered_item_id = ? ORDER BY l.line_no",
            (*found.values(), item_id)):
        price = decode_line(data).unit_price
        old = best.get(offer_id)
        if old is None or (price is not None and (old.unit_price is None or price < old.unit_price)):
            best[offer_id] = OfferPrice(offer_id, supplier, price, rfq_prices.BASIS[decode_terms(terms).price_mode],
                                        expires_on)
    return tuple(sorted(best.values(), key=lambda o: (o.unit_price is None, o.unit_price or 0, o.offer_id)))


def build(con, by, *, days: int = DEFAULT_DAYS, cover_days: int = DEFAULT_COVER_DAYS,
          today: str | None = None) -> ReorderList:
    if not can_view(con, by):
        raise ReorderListError("لا تملك صلاحية عرض قائمة الشراء المقترحة")
    end = today or date.today().isoformat()
    try:
        reorder_plan.suggest(0, 1, 0, days, cover_days)
        start = (date.fromisoformat(end) - timedelta(days=days - 1)).isoformat()
    except (ValueError, OverflowError):
        raise ReorderListError("مدة البيع أو التغطية غير صالحة") from None
    with nullcontext() if con.in_transaction else read_snapshot(con):
        shortages = inventory_report.reorder_items(con)
        has_history = {row[0] for row in con.execute("SELECT DISTINCT item_id FROM stock_lots")}
        sold = inventory_report.net_sold(con, start, end)
        offers_visible = can_see_offers(con, by)
        rows = []
        for item_id, code, name, on_hand, min_qty, _short in shortages:
            known = on_hand if item_id in has_history else None
            suggestion = reorder_plan.suggest(known, min_qty, sold.get(item_id, 0), days, cover_days)
            offers = _offers(con, by, item_id) if offers_visible else ()
            rows.append(Row(item_id, code, name, known, min_qty, max(0, sold.get(item_id, 0)), suggestion,
                            reorder_plan.reason_text(suggestion), offers))
    return ReorderList(start, end, days, cover_days, offers_visible, tuple(rows))
