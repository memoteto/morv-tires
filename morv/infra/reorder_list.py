"""Read-only suggested purchase list built on the shortage, sales and supplier offer readers."""
import hashlib
from contextlib import nullcontext
from dataclasses import dataclass
from fractions import Fraction
from datetime import date, datetime, timedelta

from morv.core import reorder_plan
from morv.core.rfq import decode_line, decode_terms
from morv.infra import inventory_report, items, item_kind_sql, reorder_settings, rfq_prices, stock_asof, supplier_offers, users
from morv.infra.db.connection import read_snapshot, transaction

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
    lead_days: int | None = None             # the supplier's own delivery days when the offer states them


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
    qty: int | None = None                   # what the list shows: the smart plan when it has its data, else the old rule
    priority: str = ""
    plan: reorder_plan.Plan | None = None    # None while the speed, supply days or safety days are not trusted
    sound_sold: int = 0                      # sellable units consumed by customers, apart from the accounting `sold`
    suggested_min: int | None = None
    kind: str = ""
    brand: str = ""
    movement: reorder_plan.Movement | None = None
    stockout_days: Fraction | None = None    # days until it runs out, from the smart plan whether or not it is listed


@dataclass(frozen=True)
class ReorderList:
    start: str
    end: str
    days: int
    cover_days: int
    offers_visible: bool
    rows: tuple[Row, ...]
    inputs: str = ""                         # what the figures were computed from: see inputs_signature
    settings: str = ""                       # the planning settings alone: see settings_signature
    computed_at: str = ""                    # local time of the calculation, to show how fresh the figures are
    stock_as_of: str = ""                    # time of the newest stock movement the figures include
    stock_mark: int = 0                      # id of that movement: later movements mean the stock moved on


def can_view(con, by) -> bool:
    return by is not None and any(users.has_permission(con, by, perm) for perm in VIEW_PERMISSIONS)


def can_see_offers(con, by) -> bool:
    """Supplier prices are cost data: they need the offers right and the cost-visibility right."""
    return (by is not None and users.has_permission(con, by, "purchases.rfq.view")
            and rfq_prices.can_see_purchases(con, by))


def inputs_signature(con) -> str:
    """A digest of every reorder minimum and supply/safety value: a change anywhere makes a list stale.

    It is read inside the build's snapshot and again before an action, so a minimum approved, or a supply
    setting saved, in another session is noticed instead of being planned on with old figures.
    """
    seen = (tuple(con.execute("SELECT id, min_qty FROM items ORDER BY id")), reorder_settings.general(con),
            tuple(sorted(reorder_settings.overrides(con).items())), _corrections_mark(con))
    return hashlib.sha256(repr(seen).encode()).hexdigest()


def _corrections_mark(con) -> tuple[int, int]:
    """(count, newest id) of quantity corrections and reversals; they change the demand a plan reads."""
    from morv.infra import sale_quantity_corrections
    if not sale_quantity_corrections.available(con):
        return (0, 0)
    return tuple(con.execute("SELECT count(*), coalesce(max(id), 0) FROM sale_quantity_corrections").fetchone())


def settings_signature(con) -> str:
    """A digest of the planning settings alone (general and per-item supply/safety days)."""
    seen = (reorder_settings.general(con), tuple(sorted(reorder_settings.overrides(con).items())))
    return hashlib.sha256(repr(seen).encode()).hexdigest()


def stock_mark(con) -> tuple[int, str]:
    """(id, time) of the newest stock movement; (0, "") when the stock has never moved."""
    row = con.execute("SELECT id, at FROM stock_movements ORDER BY id DESC LIMIT 1").fetchone()
    return (row[0], row[1]) if row else (0, "")


def stock_moved_since(con, mark: int) -> bool:
    """True when a stock movement was posted after the list's figures were read."""
    return stock_mark(con)[0] != mark


def is_current(con, signature: str) -> bool:
    return bool(signature) and inputs_signature(con) == signature


def _offers(con, by, item_id: int, end: str) -> tuple[OfferPrice, ...]:
    """Latest sealed offers still valid on the reference date; withdrawn and expired ones are skipped."""
    found = dict(supplier_offers.offers_for_item(con, by, item_id, state="offered", today=end))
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
        if expires_on < end:                         # in force on the same reference date as the sales and the stock
            continue
        price = decode_line(data).unit_price
        old = best.get(offer_id)
        if old is None or (price is not None and (old.unit_price is None or price < old.unit_price)):
            decoded = decode_terms(terms)
            best[offer_id] = OfferPrice(offer_id, supplier, price, rfq_prices.BASIS[decoded.price_mode], expires_on,
                                        decoded.lead_days)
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
        shortages = {row[0]: row for row in inventory_report.reorder_items(con)}
        held = dict(con.execute("SELECT item_id, sum(qty_on_hand) FROM stock_lots GROUP BY item_id"))
        sold = inventory_report.net_sold(con, start, end)
        flow = stock_asof.flow(con, start, end)               # one batch read, the same window and date as the sales
        signature = inputs_signature(con)          # taken in the same snapshot as every figure below
        settings = settings_signature(con)
        mark_id, mark_at = stock_mark(con)
        general = reorder_settings.general(con)
        own = reorder_settings.overrides(con)
        offers_visible = can_see_offers(con, by)
        stocked = {row[0]: row[1:] for row in con.execute(
            f"SELECT id, code, name, min_qty, kind, brand FROM items WHERE active = 1 AND kind IN {item_kind_sql.in_list()}")}
        rows, risk = [], []
        for item_id in [*shortages, *(i for i in stocked if i in held and i not in shortages)]:
            code, name, min_qty, kind, brand = stocked[item_id]
            known = held.get(item_id)
            lead, safety = reorder_settings.resolve(general, own.get(item_id))
            avail = reorder_plan.available_days(flow.opening.get(item_id, 0), flow.events.get(item_id, []), start, days)
            smart = reorder_plan.plan(known, min_qty, flow.sound_net(item_id), avail, days, cover_days, lead, safety)
            # The smart plan is used when it has what it needs: a trusted speed with both supply values set, or an
            # untrusted speed (a new item) where it falls back to the approved minimum instead of the old rule,
            # whose speed is diluted by the days the item was not yet available.
            ready = known is not None and smart.priority != reorder_plan.UNSURE and (
                smart.speed_per_day is None or (lead is not None and safety is not None))
            legacy = reorder_plan.suggest(known, min_qty, sold.get(item_id, 0), days, cover_days)
            if item_id in shortages:
                chosen = smart if ready else None
                priority = smart.priority if ready else _legacy_priority(known)
            elif ready and (smart.qty or 0) > 0:
                chosen, priority = smart, smart.priority          # above the minimum but short of the cover target
            else:
                continue
            offers = _offers(con, by, item_id, end) if offers_visible else ()
            row = Row(item_id, code, name, known, min_qty, max(0, sold.get(item_id, 0)), legacy,
                      chosen.reason if chosen else reorder_plan.reason_text(legacy), offers,
                      chosen.qty if chosen else legacy.qty, priority, chosen, flow.sound_net(item_id),
                      smart.suggested_min, kind, brand,
                      reorder_plan.movement(flow.opening.get(item_id, 0), flow.events.get(item_id, []),
                                            flow.demand.get(item_id, {}), start, days,
                                            flow.first_seen.get(item_id)),
                      reorder_plan.stockout_days(smart))
            (rows if item_id in shortages else risk).append(row)
        risk.sort(key=lambda r: (reorder_plan.PRIORITIES.index(r.priority), r.plan.days_left is None,
                                 r.plan.days_left or 0, r.code))
    return ReorderList(start, end, days, cover_days, offers_visible, tuple(rows + risk), signature, settings,
                       datetime.now().strftime("%Y-%m-%d %H:%M"), mark_at, mark_id)


def _legacy_priority(on_hand: int | None) -> str:
    """Old-rule rows: unknown balance is unsure, an empty shelf is urgent, the rest is near."""
    if on_hand is None:
        return reorder_plan.UNSURE
    return reorder_plan.URGENT if on_hand <= 0 else reorder_plan.NEAR


class MinimumChangeError(ValueError):
    pass


class StaleListError(MinimumChangeError):
    """The list was calculated from a minimum or setting that has since changed: refresh before approving."""


def approve_minimums(con, by, changes, *, settings: str | None = None) -> int:
    """Set min_qty for the listed items only: [(item_id, minimum the screen saw, new minimum)].

    Every item is checked inside one transaction against the value the screen showed, so a minimum
    someone else changed meanwhile refuses the whole batch and nothing is written. Only `min_qty` changes.
    When the screen passes the planning-settings signature it computed from, it is checked here too: the
    suggestions rest on those settings, so a change made while the manager was confirming refuses the batch.
    """
    changes = list(changes)
    if not changes:
        raise MinimumChangeError("لا توجد حدود لاعتمادها")
    seen = set()
    for item_id, seen_min, new_min in changes:
        if any(type(v) is not int for v in (item_id, seen_min, new_min)) or new_min < 0 or seen_min < 0 \
                or new_min > items.MAX_MIN_QTY or item_id in seen:
            raise MinimumChangeError("بيانات اعتماد الحد غير صالحة")
        seen.add(item_id)
    with transaction(con):
        users.require(con, by, "items.manage", MinimumChangeError)
        if not users.is_active_manager(con, by):
            raise MinimumChangeError("اعتماد حد الطلب للمدير فقط")
        if settings is not None and settings_signature(con) != settings:
            raise StaleListError("تغيّرت إعدادات التخطيط أثناء التأكيد؛ حدّث القائمة ثم أعد الاعتماد")
        for item_id, seen_min, _new in changes:
            row = con.execute("SELECT code, min_qty, active FROM items WHERE id=?", (item_id,)).fetchone()
            if row is None or not row[2]:
                raise MinimumChangeError("الصنف غير موجود أو غير نشط")
            if row[1] != seen_min:
                raise StaleListError(f"تغيّر حد الصنف {row[0]} أثناء فتح النافذة؛ أعد فتح القائمة")
        for item_id, seen_min, new_min in changes:
            if new_min != seen_min:
                con.execute("UPDATE items SET min_qty=?, updated_at=strftime('%Y-%m-%d %H:%M:%S','now','localtime') "
                            "WHERE id=?", (new_min, item_id))
                code = con.execute("SELECT code FROM items WHERE id=?", (item_id,)).fetchone()[0]
                users.audit(con, by, "item.min_qty", "item", item_id, f"{code} · حد الطلب {seen_min} → {new_min}")
    return sum(1 for _i, old, new in changes if old != new)
