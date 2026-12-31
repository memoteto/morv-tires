"""Physical lots and FIFO layers: issuing, book value, ledger reconciliation."""
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import costing, inventory_nrv, item_kinds
from morv.core.guidance import Fact, GuidedError, Guidance
from morv.core.text import ltr
from morv.infra import inventory_writedowns, ledger, stock_asof
from morv.infra.db.connection import transaction
from morv.infra.users import audit, has_permission

COGS_ACCOUNTS = item_kinds.COGS_ACCOUNTS
INVENTORY_ACCOUNT = "1410"
ALLOWANCE_ACCOUNT = "1490"


class StockError(GuidedError):
    """Issue refused: short balance, invalid lot, or a missing reason."""


@dataclass(frozen=True)
class IssueResult:
    issue_id: int
    cost_total: int
    lot_picks: tuple
    allocations: tuple
    released: int = 0


# The one consumption order: oldest manufacturing first. Display must not invent its own.
_LOT_ORDER = "ORDER BY mfg_key IS NULL, mfg_key, received_date, id"


def _lots(con, item_id: int, day: str | None = None) -> list:
    rows = con.execute("SELECT id, qty_on_hand FROM stock_lots WHERE item_id=? AND qty_on_hand > 0 "
                       + _LOT_ORDER, (item_id,)).fetchall()
    if day is None:
        return rows
    free = stock_asof.free_on(con, item_id, day, lots=True)
    return [(lot_id, min(q, free.get(lot_id, 0))) for lot_id, q in rows]


def available_lots(con, item_id: int) -> list:
    """Lots holding stock, in the very order suggest_lots consumes them."""
    return con.execute("SELECT id, ref_no, dot, received_date, qty_on_hand FROM stock_lots "
                       "WHERE item_id=? AND qty_on_hand > 0 " + _LOT_ORDER, (item_id,)).fetchall()


def check_picks(con, item_id: int, qty: int, picks: dict, day: str | None = None) -> dict:
    """Public gate over the issue path's own validation, so no caller re-implements it."""
    return _check_picks(con, item_id, qty, picks, day)


def _shortage(con, item_id: int, e: costing.InsufficientStock, day: str | None = None) -> StockError:
    """With a day, the stock is there now but was not all available on that day."""
    if e.requested is None or e.available is None:
        return StockError(str(e))
    name = con.execute("SELECT name FROM items WHERE id=?", (item_id,)).fetchone()[0]
    short = e.requested - e.available
    action = (f"خفّض الكمية إلى {e.available} أو استلم مخزونًا إضافيًا." if e.available > 0
              else "لا يوجد رصيد من هذا الصنف؛ استلم مخزونًا أو احذف الصنف.")
    cause = "الكمية المتاحة غير كافية"
    if day:
        cause = f"الكمية المتاحة بتاريخ {ltr(day)} غير كافية"
        action = ("ما وصل بعد هذا التاريخ أو صُرف في عمليات لاحقة لا يُصرف به؛ خفّض الكمية أو سجّل العملية "
                  "بتاريخ لاحق.")
    detail = Guidance(
        "error", "تعذّر صرف المخزون", cause, subject=name,
        facts=(Fact("المتاح", str(e.available)), Fact("المطلوب", str(e.requested)),
               Fact("العجز", str(short), True)),
        action=action, primary_label="مراجعة الكمية", item_id=item_id)
    return StockError(detail.text(), detail)


def suggest_lots(con, item_id: int, qty: int, day: str | None = None) -> dict:
    """Oldest lots first; with a day, only what was in stock on it."""
    try:
        return costing.plan_lots(_lots(con, item_id, day), qty)
    except costing.InsufficientStock as e:
        raise _shortage(con, item_id, e, day) from e


def dated_fifo(con, item_id: int, qty: int, day: str) -> tuple[list, list]:
    """(open layers, FIFO plan) of the day; a layer valued after it is refused, not skipped."""
    layers = open_layers(con, item_id)
    return layers, _plan_dated(con, item_id, layers, stock_asof.free_on(con, item_id, day), qty, day)


def _plan_dated(con, item_id: int, layers, free: dict, qty: int, day: str) -> list:
    """The FIFO plan over the given layers and the stock each held that day; the one place it is made."""
    try:
        alloc = costing.plan_fifo([(*row[:3], free.get(row[0], 0)) for row in layers], qty)
    except costing.InsufficientStock as e:
        raise _shortage(con, item_id, e, day) from e
    for layer_id, _q, _c in alloc:
        require_not_valued_after(con, layer_id, day)
    return alloc


def preview_net_costs(con, wanted, day: str) -> list:
    """Read-only net cost of each (item, qty) if issued on day, None where the issue would fail.

    Lines of one item take the layers one after another, as consecutive issues do.
    """
    state: dict = {}
    out = []
    for item_id, qty in wanted:
        if item_id not in state:
            state[item_id] = ([list(r) for r in open_layers(con, item_id)], dict(stock_asof.free_on(con, item_id, day)))
        layers, free = state[item_id]
        rows = [tuple(r) for r in layers]
        try:
            alloc = _plan_dated(con, item_id, rows, free, qty, day)
        except StockError:
            out.append(None)
            continue
        released = plan_release(rows, alloc)
        out.append(sum(c for _, _, c in alloc) - sum(released))
        by_layer = {r[0]: r for r in layers}
        for (layer_id, q, c), w in zip(alloc, released, strict=True):
            by_layer[layer_id][1] -= q
            by_layer[layer_id][2] -= c
            by_layer[layer_id][3] -= w
            free[layer_id] = free.get(layer_id, 0) - q
    return out


def require_not_valued_after(con, layer_id: int, day: str) -> None:
    """A write-down or quantity correction measured its layer on its date; an earlier-dated issue is refused."""
    if has_table(con, "inventory_writedowns"):
        valued = inventory_writedowns.last_valuation(con, layer_id)
        if valued and valued > day:
            raise StockError(f"قُيّمت تكلفة مخزون هذا الصنف بتاريخ {ltr(valued)}؛ لا يُصرف منه بتاريخ سابق "
                             f"({ltr(day)}). سجّل العملية بتاريخ {ltr(valued)} أو بعده")
    if has_table(con, "quantity_corrections"):
        # Same guard, for a purchase-quantity correction: issuing before its posting_date would retroactively
        # draw on a qty/unit-cost split that, as of that earlier date, did not yet exist.
        corrected = con.execute(
            "SELECT max(posting_date) FROM active_quantity_corrections "
            "WHERE doc_type='purchase' AND cost_layer_id=?", (layer_id,)).fetchone()[0]
        if corrected and corrected > day:
            raise StockError(f"صُححت كمية هذه الدفعة بتاريخ {ltr(corrected)}؛ لا يُصرف منها بتاريخ سابق "
                             f"({ltr(day)}). سجّل العملية بتاريخ {ltr(corrected)} أو بعده")


def require_layer_free(con, item_id: int, layer_id: int, lot_id: int, qty: int, day: str) -> None:
    """A document naming its layer and lot takes only what both held on every day from its date."""
    held = min(stock_asof.free_on(con, item_id, day).get(layer_id, 0),
               stock_asof.free_on(con, item_id, day, lots=True).get(lot_id, 0))
    if qty > held:
        raise _shortage(con, item_id, costing.InsufficientStock("short", qty, held), day)
    require_not_valued_after(con, layer_id, day)


def issue(con: sqlite3.Connection, by, item_id: int, qty: int, *, source_type: str, source_id: int,
          source_line_id: int, picks: dict | None = None, reason: str | None = None, issue_date: str | None = None) -> IssueResult:
    with transaction(con):
        return issue_in_tx(con, by, item_id, qty, source_type=source_type, source_id=source_id,
                           source_line_id=source_line_id, picks=picks, reason=reason, issue_date=issue_date)


def plan_release(layers, alloc) -> list:
    """Writedown released per allocation: its cumulative share of the layer writedown."""
    state = {layer_id: (cost, written) for layer_id, _, cost, written in layers}
    return [inventory_nrv.writedown_part(state[layer_id][1], state[layer_id][0], 0, c) if state[layer_id][1] else 0
            for layer_id, _, c in alloc]


def has_column(con: sqlite3.Connection, table: str, column: str) -> bool:
    """False on older schemas, which tests still use to seed pre-upgrade data."""
    return bool(con.execute("SELECT 1 FROM pragma_table_info(?) WHERE name=?", (table, column)).fetchone())


def has_table(con: sqlite3.Connection, name: str) -> bool:
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def has_release(con: sqlite3.Connection) -> bool:
    return has_column(con, "cost_allocations", "writedown_released")


def open_layers(con: sqlite3.Connection, item_id: int) -> list:
    wd = "writedown_remaining" if has_release(con) else "0"
    return con.execute(f"SELECT id, qty_remaining, cost_remaining, {wd} FROM cost_layers "
                       "WHERE item_id=? AND qty_remaining > 0 ORDER BY id", (item_id,)).fetchall()


def consume_layer(con: sqlite3.Connection, layer_id: int, q: int, c: int, w: int, ref_column: str, ref_id: int) -> None:
    if not has_release(con):
        con.execute("UPDATE cost_layers SET qty_remaining = qty_remaining - ?, cost_remaining = cost_remaining - ? "
                    "WHERE id=?", (q, c, layer_id))
        con.execute(f"INSERT INTO cost_allocations ({ref_column}, layer_id, qty, cost) VALUES (?,?,?,?)",
                    (ref_id, layer_id, q, c))
        return
    con.execute("UPDATE cost_layers SET qty_remaining = qty_remaining - ?, cost_remaining = cost_remaining - ?, "
                "writedown_remaining = writedown_remaining - ? WHERE id=?", (q, c, w, layer_id))
    con.execute(f"INSERT INTO cost_allocations ({ref_column}, layer_id, qty, cost, writedown_released) "
                "VALUES (?,?,?,?,?)", (ref_id, layer_id, q, c, w))


def consumption_lines(expense_account: str, cost: int, released: int) -> list:
    """Expense takes cost net of the release, 1490 the release, 1410 the full cost."""
    out = []
    if cost - released:
        out.append((expense_account, cost - released, 0))
    if released:
        out.append((ALLOWANCE_ACCOUNT, released, 0))
    return out + [(INVENTORY_ACCOUNT, 0, cost)]


def issue_in_tx(con: sqlite3.Connection, by, item_id: int, qty: int, *, source_type: str, source_id: int,
                source_line_id: int, picks: dict | None = None, reason: str | None = None, issue_date: str | None = None) -> IssueResult:
    if not con.in_transaction:
        raise StockError("الصرف يجب أن يكون داخل معاملة")
    if by is None:
        raise StockError("الصرف يحتاج مستخدمًا")
    if type(qty) is not int or qty <= 0:
        raise StockError("الكمية عدد صحيح موجب")
    if type(source_id) is not int or type(source_line_id) is not int or not source_type:
        raise StockError("مرجع المصدر (المستند والسطر) مطلوب")
    if con.execute("SELECT 1 FROM stock_issues WHERE source_type=? AND source_id=? AND source_line_id=?",
                   (source_type, source_id, source_line_id)).fetchone():
        raise StockError("سطر المصدر هذا صُرف من قبل؛ لا يُصرف مرتين")
    item = con.execute("SELECT kind FROM items WHERE id=?", (item_id,)).fetchone()
    if not item or item[0] not in COGS_ACCOUNTS:
        raise StockError("صنف غير موجود أو غير مخزّن")
    try:
        day = ledger.valid_date(issue_date or date.today().isoformat(), "تاريخ الصرف")
    except ledger.LedgerError as e:
        raise StockError(str(e)) from e
    suggest_lots(con, item_id, qty)
    require_history(con, item_id, day, qty)
    suggested = suggest_lots(con, item_id, qty, day)
    chosen = _check_picks(con, item_id, qty, picks, day) if picks else suggested
    override = chosen != suggested
    if override:
        if not has_permission(con, by, "stock.pick_lot"):
            raise StockError("لا تملك صلاحية اختيار دفعة غير الأقدم")
        if len((reason or "").strip()) < 3:
            raise StockError("اختيار دفعة غير الأقدم يحتاج سببًا مسجلًا")
    layers, alloc = dated_fifo(con, item_id, qty, day)
    cost_total = sum(c for _, _, c in alloc)
    released = plan_release(layers, alloc)
    issue_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM stock_issues").fetchone()[0]
    entry_id = ledger.post_entry(con, by, day, "stock_issue", issue_id, f"تكلفة صرف #{issue_id}",
                                 consumption_lines(COGS_ACCOUNTS[item[0]], cost_total, sum(released)))
    con.execute("INSERT INTO stock_issues (id, item_id, qty, cost_total, source_type, source_id, source_line_id, "
                "journal_entry_id, user_id) VALUES (?,?,?,?,?,?,?,?,?)",
                (issue_id, item_id, qty, cost_total, source_type, source_id, source_line_id, entry_id, by.id))
    for lot_id, q in chosen.items():
        con.execute("UPDATE stock_lots SET qty_on_hand = qty_on_hand - ? WHERE id=?", (q, lot_id))
        con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, issue_id, picked_non_oldest, "
                    "override_reason, user_id) VALUES (?,?,?,?,?,?,?,?)",
                    (item_id, lot_id, "issue", -q, issue_id, int(override), (reason or "").strip() or None, by.id))
    for (layer_id, q, c), w in zip(alloc, released, strict=True):
        consume_layer(con, layer_id, q, c, w, "issue_id", issue_id)
    audit(con, by, "stock.issue", "stock_issue", issue_id,
          f"صنف {item_id} · {qty} · {cost_total}" + (f" · دفعة غير الأقدم: {reason.strip()}" if override else ""))
    return IssueResult(issue_id, cost_total, tuple(chosen.items()), tuple(alloc), sum(released))


def require_history(con: sqlite3.Connection, item_id: int, day: str, taking: int = 0) -> None:
    """Refuse a stock-out dated before the stock arrived or one that starves a later-dated stock-out.

    taking is a quantity about to leave on the day; 0 when the stock-out is already written.
    """
    short = stock_asof.first_shortfall(con, item_id, day, taking)
    if short:
        raise StockError(f"الرصيد غير كافٍ بتاريخ {short[0]}: ينقص {-short[1]}؛ "
                         "البضاعة لم تكن قد استُلمت بعد أو تستغرقها عمليات لاحقة")


def _check_picks(con, item_id: int, qty: int, picks: dict, day: str | None = None) -> dict:
    out = {}
    free = stock_asof.free_on(con, item_id, day, lots=True) if day else None
    for lot_id, q in picks.items():
        if type(q) is not int or q <= 0:
            raise StockError("كمية الدفعة المختارة عدد صحيح موجب")
        row = con.execute("SELECT qty_on_hand FROM stock_lots WHERE id=? AND item_id=?", (lot_id, item_id)).fetchone()
        if not row:
            raise StockError("دفعة لا تتبع هذا الصنف")
        if q > row[0]:
            raise StockError("الكمية المختارة أكبر من رصيد الدفعة")
        if free is not None and q > free.get(lot_id, 0):
            raise StockError(f"الكمية المختارة أكبر من رصيد الدفعة المتاح بتاريخ {ltr(day)}")
        out[lot_id] = q
    if sum(out.values()) != qty:
        raise StockError("مجموع كميات الدفعات المختارة لا يساوي الكمية المطلوبة")
    return out


def on_hand(con, item_id: int) -> int:
    return con.execute("SELECT coalesce(sum(qty_on_hand), 0) FROM stock_lots WHERE item_id=?", (item_id,)).fetchone()[0]


def on_hand_many(con, item_ids) -> dict[int, int]:
    ids = tuple(dict.fromkeys(item_ids))
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    balances = dict(con.execute(
        f"SELECT item_id, sum(qty_on_hand) FROM stock_lots WHERE item_id IN ({placeholders}) "
        "GROUP BY item_id", ids).fetchall())
    return {item_id: balances.get(item_id, 0) for item_id in ids}


def book_value(con, item_id: int | None = None) -> int:
    if item_id is None:
        return con.execute("SELECT coalesce(sum(cost_remaining), 0) FROM cost_layers").fetchone()[0]
    return con.execute("SELECT coalesce(sum(cost_remaining), 0) FROM cost_layers WHERE item_id=?",
                       (item_id,)).fetchone()[0]


def list_lots(con, item_id: int) -> list:
    return con.execute("SELECT id, ref_no, dot, received_date, qty_received, qty_on_hand, purchase_unit_cost "
                       "FROM stock_lots WHERE item_id=? ORDER BY mfg_key IS NULL, mfg_key, id", (item_id,)).fetchall()


def reconcile(con: sqlite3.Connection) -> list:
    bad = []
    q = con.execute
    # Items from both sides, so one present on a single side cannot slip through
    for r in q("SELECT x.item_id, coalesce(l.q, 0), coalesce(c.q, 0) FROM "
               "(SELECT item_id FROM stock_lots UNION SELECT item_id FROM cost_layers) x "
               "LEFT JOIN (SELECT item_id, sum(qty_on_hand) q FROM stock_lots GROUP BY item_id) l USING (item_id) "
               "LEFT JOIN (SELECT item_id, sum(qty_remaining) q FROM cost_layers GROUP BY item_id) c USING (item_id) "
               "WHERE coalesce(l.q, 0) <> coalesce(c.q, 0)"):
        bad.append(f"صنف {r[0]}: رصيد الدفعات {r[1]} ≠ رصيد الطبقات {r[2]}")
    for item_id, day, short in stock_asof.negative_history(con):
        bad.append(f"صنف {item_id}: رصيد الكمية سالب بتاريخ {day} ({short}) — صرف سبق استلام البضاعة")
    for r in q("SELECT p.id FROM purchase_lines p WHERE "
               "(SELECT count(*) FROM stock_lots WHERE purchase_line_id = p.id) <> 1 "
               "OR (SELECT count(*) FROM cost_layers WHERE purchase_line_id = p.id) <> 1"):
        bad.append(f"سطر شراء {r[0]}: ليس له دفعة وطبقة واحدة بالضبط")
    for table, label in (("stock_lots", "دفعة"), ("cost_layers", "طبقة")):
        for r in q(f"SELECT t.id, t.item_id, p.item_id FROM {table} t JOIN purchase_lines p ON p.id = t.purchase_line_id "
                   "WHERE t.item_id <> p.item_id"):
            bad.append(f"{label} {r[0]}: الصنف {r[1]} ≠ صنف سطر الشراء {r[2]}")
    for r in q("SELECT l.id FROM stock_adjustment_lines l WHERE l.direction = 'gain' AND l.cost_source <> 'restore' AND "
               "((SELECT count(*) FROM stock_lots WHERE adjustment_line_id = l.id) <> 1 "
               "OR (SELECT count(*) FROM cost_layers WHERE adjustment_line_id = l.id) <> 1)"):
        bad.append(f"سطر تسوية {r[0]}: ليس له دفعة وطبقة واحدة بالضبط")
    for r in q("SELECT l.id FROM stock_adjustment_lines l WHERE "
               "coalesce((SELECT sum(qty) FROM stock_movements WHERE adjustment_line_id = l.id), 0) "
               "<> CASE l.direction WHEN 'gain' THEN l.qty ELSE -l.qty END "
               "OR coalesce((SELECT sum(qty) FROM cost_allocations WHERE adjustment_line_id = l.id), 0) "
               "<> CASE WHEN l.direction = 'loss' THEN l.qty WHEN l.cost_source = 'restore' THEN -l.qty ELSE 0 END "
               "OR coalesce((SELECT sum(cost) FROM cost_allocations WHERE adjustment_line_id = l.id), 0) "
               "<> CASE WHEN l.direction = 'loss' THEN l.value WHEN l.cost_source = 'restore' THEN -l.value ELSE 0 END"):
        bad.append(f"سطر تسوية {r[0]}: الحركات أو التخصيصات لا تطابق الكمية والقيمة")
    for r in q("SELECT l.id FROM opening_balance_lines l JOIN opening_balances o ON o.id = l.opening_id "
               "WHERE l.kind = 'inventory' AND o.kind = 'opening' AND "
               "((SELECT count(*) FROM stock_lots WHERE opening_line_id = l.id) <> 1 "
               "OR (SELECT count(*) FROM cost_layers WHERE opening_line_id = l.id) <> 1)"):
        bad.append(f"سطر افتتاحي {r[0]}: ليس له دفعة وطبقة واحدة بالضبط")
    for r in q("SELECT l.id FROM opening_balance_lines l JOIN opening_balances o ON o.id = l.opening_id "
               "WHERE l.kind = 'inventory' AND ("
               "coalesce((SELECT sum(qty) FROM stock_movements WHERE opening_line_id = l.id), 0) "
               "<> CASE o.kind WHEN 'opening' THEN l.qty ELSE -l.qty END "
               "OR coalesce((SELECT sum(qty) FROM cost_allocations WHERE opening_line_id = l.id), 0) "
               "<> CASE o.kind WHEN 'opening' THEN 0 ELSE l.qty END "
               "OR coalesce((SELECT sum(cost) FROM cost_allocations WHERE opening_line_id = l.id), 0) "
               "<> CASE o.kind WHEN 'opening' THEN 0 ELSE l.amount END)"):
        bad.append(f"سطر افتتاحي {r[0]}: الحركات أو التخصيصات لا تطابق الكمية والقيمة")
    for r in q("SELECT m.id FROM stock_movements m LEFT JOIN stock_lots l ON l.id = m.lot_id WHERE l.id IS NULL"):
        bad.append(f"حركة {r[0]}: دفعتها غير موجودة")
    for r in q("SELECT a.id FROM cost_allocations a LEFT JOIN cost_layers c ON c.id = a.layer_id WHERE c.id IS NULL"):
        bad.append(f"تخصيص {r[0]}: طبقته غير موجودة")
    for r in q("SELECT l.id, l.qty_on_hand, coalesce(sum(m.qty), 0) FROM stock_lots l "
               "LEFT JOIN stock_movements m ON m.lot_id = l.id GROUP BY l.id "
               "HAVING l.qty_on_hand <> coalesce(sum(m.qty), 0)"):
        bad.append(f"دفعة {r[0]}: الرصيد {r[1]} ≠ مجموع الحركات {r[2]}")
    for r in q("SELECT c.id, c.qty_remaining, c.cost_remaining, c.qty_received - coalesce(sum(a.qty), 0), "
               "c.cost_total - coalesce(sum(a.cost), 0) FROM cost_layers c LEFT JOIN cost_allocations a "
               "ON a.layer_id = c.id GROUP BY c.id "
               "HAVING c.qty_remaining <> c.qty_received - coalesce(sum(a.qty), 0) "
               "OR c.cost_remaining <> c.cost_total - coalesce(sum(a.cost), 0)"):
        bad.append(f"طبقة {r[0]}: ({r[1]}, {r[2]}) ≠ المتوقع من التخصيصات ({r[3]}, {r[4]})")
    for r in q("SELECT s.id FROM stock_issues s "
               "LEFT JOIN (SELECT issue_id, sum(qty) q, sum(cost) c FROM cost_allocations GROUP BY issue_id) a "
               "ON a.issue_id = s.id "
               "LEFT JOIN (SELECT issue_id, -sum(qty) q FROM stock_movements WHERE issue_id IS NOT NULL "
               "GROUP BY issue_id) m ON m.issue_id = s.id "
               "WHERE s.qty <> coalesce(a.q, 0) OR s.cost_total <> coalesce(a.c, 0) OR s.qty <> coalesce(m.q, 0)"):
        bad.append(f"صرف {r[0]}: الرأس لا يطابق الحركات والتخصيصات")
    # Databases not yet upgraded to 0046 cannot hold a valuation, so these checks start with that migration
    if q("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'inventory_writedowns'").fetchone():
        has_release = bool(q("SELECT 1 FROM pragma_table_info('cost_allocations') WHERE name = 'writedown_released'")
                           .fetchone())
        released = ("coalesce((SELECT sum(a.writedown_released) FROM cost_allocations a WHERE a.layer_id = c.id), 0)"
                    if has_release else "0")
        for r in q("SELECT c.id, c.writedown_remaining, coalesce(sum(l.delta), 0) - " + released + " FROM cost_layers c "
                   "LEFT JOIN (SELECT x.layer_id, x.delta FROM inventory_writedown_lines x JOIN inventory_writedowns w "
                   "ON w.id = x.writedown_id WHERE w.status = 'posted') l ON l.layer_id = c.id GROUP BY c.id "
                   "HAVING c.writedown_remaining <> coalesce(sum(l.delta), 0) - " + released):
            bad.append(f"طبقة {r[0]}: الانخفاض {r[1]} ≠ المستندات المرحَّلة بعد التحرير {r[2]}")
        if has_release:
            for r in q("SELECT s.id FROM stock_issues s WHERE s.source_type <> 'purchase_return' AND "
                       "(SELECT coalesce(sum(writedown_released), 0) FROM cost_allocations WHERE issue_id = s.id) "
                       "<> (SELECT coalesce(sum(debit), 0) FROM journal_lines WHERE entry_id = s.journal_entry_id "
                       "AND account_code = '1490')"):
                bad.append(f"صرف {r[0]}: تحرير الانخفاض لا يطابق مدين 1490 في قيده")
            for r in q("SELECT a.id FROM stock_adjustments a WHERE a.kind = 'adjustment' AND "
                       "(SELECT coalesce(sum(x.writedown_released), 0) FROM cost_allocations x JOIN "
                       "stock_adjustment_lines l ON l.id = x.adjustment_line_id WHERE l.adjustment_id = a.id) "
                       "<> (SELECT coalesce(sum(debit), 0) FROM journal_lines WHERE entry_id = a.journal_entry_id "
                       "AND account_code = '1490')"):
                bad.append(f"تسوية {r[0]}: تحرير الانخفاض لا يطابق مدين 1490 في قيدها")
        if has_column(con, "sale_return_lines", "writedown_released"):
            for r in q("SELECT r.id FROM sale_returns r WHERE "
                       "-(SELECT coalesce(sum(x.writedown_released), 0) FROM cost_allocations x JOIN sale_return_lines l "
                       "ON l.id = x.return_line_id WHERE l.return_id = r.id) "
                       "<> (SELECT coalesce(sum(credit), 0) FROM journal_lines WHERE entry_id = r.journal_entry_id "
                       "AND account_code = '1490')"):
                bad.append(f"مرتجع {r[0]}: استعادة الانخفاض لا تطابق دائن 1490 في قيده")
            for r in q("SELECT l.id FROM sale_return_lines l WHERE l.writedown_released > 0 AND NOT EXISTS "
                       "(SELECT 1 FROM cost_allocations x WHERE x.return_line_id = l.id) AND l.condition = 'sound'"):
                bad.append(f"سطر مرتجع {r[0]}: انخفاض محرَّر بلا تخصيص")
            for r in q("SELECT a.id FROM stock_adjustments a WHERE a.kind = 'reversal' AND "
                       "-(SELECT coalesce(sum(x.writedown_released), 0) FROM cost_allocations x JOIN "
                       "stock_adjustment_lines l ON l.id = x.adjustment_line_id WHERE l.adjustment_id = a.id) "
                       "<> (SELECT coalesce(sum(credit - debit), 0) FROM journal_lines WHERE entry_id = a.journal_entry_id "
                       "AND account_code = '1490')"):
                bad.append(f"عكس تسوية {r[0]}: حركة الانخفاض لا تطابق حركة 1490 في قيده")
            for r in q("SELECT p.id FROM purchase_returns p WHERE "
                       "(SELECT coalesce(sum(x.writedown_released), 0) FROM cost_allocations x JOIN "
                       "purchase_return_lines l ON l.id = x.purchase_return_line_id OR l.issue_id = x.issue_id "
                       "WHERE l.return_id = p.id) "
                       "<> (SELECT coalesce(sum(debit - credit), 0) FROM journal_lines WHERE entry_id = p.journal_entry_id "
                       "AND account_code = '1490')"):
                bad.append(f"مرتجع مورد {r[0]}: الانخفاض المسترد لا يطابق حركة 1490 في قيده")
        allowance = -ledger.account_balance(con, "1490")
        if allowance != q("SELECT coalesce(sum(writedown_remaining), 0) FROM cost_layers").fetchone()[0]:
            bad.append(f"حساب مخصص انخفاض المخزون 1490 = {allowance} ≠ مجموع انخفاض الطبقات")
        for r in q("SELECT w.id, w.status, w.entry_id, "
                   "coalesce(sum(CASE WHEN l.delta > 0 THEN l.delta END), 0), "
                   "coalesce(-sum(CASE WHEN l.delta < 0 THEN l.delta END), 0) FROM inventory_writedowns w "
                   "LEFT JOIN inventory_writedown_lines l ON l.writedown_id = w.id GROUP BY w.id"):
            up, down = r[3], r[4]
            entry = q("SELECT coalesce(sum(CASE WHEN account_code = '5150' THEN debit END), 0), "
                      "coalesce(sum(CASE WHEN account_code = '5150' THEN credit END), 0) FROM journal_lines "
                      "WHERE entry_id = ?", (r[2],)).fetchone() if r[2] else (0, 0)
            if r[1] == "posted" and (bool(up or down) != (r[2] is not None) or entry != (up, down)):
                bad.append(f"مستند تقييم {r[0]}: القيد لا يطابق أسطره")
            if r[1] != "posted" and r[2] is not None:
                bad.append(f"مستند تقييم {r[0]}: غير مرحَّل وله قيد")
    ledger_value = ledger.account_balance(con, INVENTORY_ACCOUNT)
    if ledger_value != book_value(con):
        bad.append(f"حساب المخزون {INVENTORY_ACCOUNT} = {ledger_value} ≠ قيمة الطبقات {book_value(con)}")
    for e in ledger.unbalanced_entries(con):
        bad.append(f"قيد {e} غير متوازن")
    for e in ledger.open_entries(con):
        bad.append(f"قيد {e}: عالق مفتوحًا لم يُرحَّل")
    for e in ledger.incomplete_entries(con):
        bad.append(f"قيد {e}: عدد السطور لا يطابق المعلن")
    from morv.infra import inventory_defective          # imported late: that module depends on this one
    return bad + inventory_defective.reconcile(con)
