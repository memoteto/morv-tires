"""Read-only quick facts about one item for the invoice screens: stock, tier prices, last deals."""
import sqlite3
from dataclasses import dataclass

from morv.core import item_kinds
from morv.infra import inventory, items, lot_prices, sales_options, users

LOT_COLUMNS = {"retail": 0, "wholesale": 1, "super": 2}      # the order lot_prices.effective returns


@dataclass(frozen=True)
class QuickLot:
    ref_no: str
    dot: str | None
    qty_on_hand: int
    own_prices: dict | None     # tier -> piasters, only when the batch overrides the item's prices
    unit_cost: int | None       # None unless the reader may show cost


@dataclass(frozen=True)
class QuickSale:
    number: str
    date: str
    qty: int
    unit_price: int
    customer: str | None        # None unless the reader may show customer names
    basis: str = ""             # the sale price's tax basis; empty for a sale without tax


@dataclass(frozen=True)
class QuickPurchase:
    number: str
    date: str
    qty: int
    unit_cost: int
    supplier: str
    basis: str = ""        # the entered price's tax basis; empty for an invoice without tax


@dataclass(frozen=True)
class QuickItem:
    item_id: int
    kind: str
    name: str
    code: str
    spec: str
    brand: str
    brand_country: str
    origin: str
    on_hand: int | None         # None for a kind that carries no stock
    min_qty: int
    lots: tuple[QuickLot, ...]
    tier_prices: dict           # enabled tier -> piasters
    last_sale: QuickSale | None
    last_purchase: QuickPurchase | None     # always None unless the reader may show cost
    cost_visible: bool


def _spec(attrs: dict) -> str:
    if attrs.get("size"):
        return attrs["size"]
    return f"{attrs['ah']} أمبير" if attrs.get("ah") else ""


def _last_sale(con: sqlite3.Connection, item_id: int, show_customer: bool) -> QuickSale | None:
    """Posted sales only: a return is its own document and never counts as a sale."""
    row = con.execute(
        "SELECT s.number, s.sale_date, sl.qty, sl.unit_price, coalesce(c.name, 'عميل نقدي'), "
        "CASE WHEN sl.tax_rate = 0 THEN '' WHEN s.prices_tax_inclusive = 1 THEN 'شامل الضريبة' "
        "ELSE 'قبل الضريبة' END FROM sale_lines sl "
        "JOIN sales s ON s.id = sl.sale_id LEFT JOIN customers c ON c.id = s.customer_id "
        "WHERE sl.item_id = ? ORDER BY s.sale_date DESC, s.id DESC, sl.line_no DESC LIMIT 1", (item_id,)).fetchone()
    return QuickSale(*row[:4], row[4] if show_customer else None, row[5]) if row else None


def _last_purchase(con: sqlite3.Connection, item_id: int) -> QuickPurchase | None:
    """Latest posted purchase line, the same order purchasing.last_cost uses for the entered price."""
    row = con.execute(
        "SELECT p.number, p.invoice_date, pl.qty, pl.unit_cost, sp.name, "
        "CASE WHEN p.prices_tax_inclusive = 1 THEN 'شامل الضريبة' WHEN pl.tax_rate > 0 THEN 'قبل الضريبة' "
        "ELSE '' END FROM purchase_lines pl "
        "JOIN purchase_invoices p ON p.id = pl.invoice_id JOIN suppliers sp ON sp.id = p.supplier_id "
        "WHERE pl.item_id = ? ORDER BY pl.id DESC LIMIT 1", (item_id,)).fetchone()
    return QuickPurchase(*row) if row else None


def _lots(con: sqlite3.Connection, item_id: int, tiers: tuple, base: tuple, show_cost: bool) -> tuple[QuickLot, ...]:
    lots = []
    for lot_id, ref_no, dot, _received, _qty_received, on_hand, cost in inventory.list_lots(con, item_id):
        if on_hand <= 0:
            continue
        own = lot_prices.effective(con, item_id, lot_id)
        differs = own != base
        lots.append(QuickLot(ref_no, dot, on_hand,
                             {tier: own[LOT_COLUMNS[tier]] for tier in tiers} if differs else None,
                             cost if show_cost else None))
    return tuple(lots)


def visible_tiers(con: sqlite3.Connection, user, current: str | None = None) -> tuple[str, ...]:
    """Every enabled tier for an active manager; anyone else sees only the tier in force (as in the POS)."""
    enabled = sales_options.load(con).price_tiers
    if users.is_active_manager(con, user):
        return enabled
    return (current if current in enabled else enabled[0],)


def load(con: sqlite3.Connection, item_id: int, *, show_cost: bool, show_customer: bool,
         tiers: tuple[str, ...] | None = None) -> QuickItem:
    """Cost, its lots' costs and the last purchase (with its supplier) are read only when show_cost is set."""
    item = items.get(con, item_id)
    enabled = sales_options.load(con).price_tiers
    tiers = tuple(t for t in enabled if tiers is None or t in tiers) or enabled[:1]
    base = lot_prices.effective(con, item_id, None)
    stocked = item.kind in item_kinds.STOCKED
    return QuickItem(
        item.id, item.kind, item.name, item.code, _spec(item.attrs), item.brand,
        item.attrs.get("brand_country", ""), item.attrs.get("origin", ""),
        inventory.on_hand(con, item_id) if stocked else None, item.min_qty,
        _lots(con, item_id, tiers, base, show_cost) if stocked else (),
        {tier: lot_prices.tier_price(con, item_id, None, tier) for tier in tiers},
        _last_sale(con, item_id, show_customer),
        _last_purchase(con, item_id) if show_cost and stocked else None, show_cost)

