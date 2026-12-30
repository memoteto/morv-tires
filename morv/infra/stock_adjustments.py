"""Stock count adjustments: gains create lots and layers, losses issue FIFO cost to 5270."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import item_kinds
from morv.core.money import fmt
from morv.core import dot as dotmod
from morv.infra import inventory, inventory_writedowns, ledger
from morv.infra.db.connection import transaction
from morv.infra.users import audit, require
from morv.infra import item_kind_sql

INVENTORY_ACCOUNT = "1410"
SHORTAGE_ACCOUNT = "5270"     # loss and damage
SURPLUS_ACCOUNT = "4220"      # gains, kept apart so a shortage is never hidden behind a surplus


class StockAdjustError(ValueError):
    """Adjustment refused, with a message fit to show."""


class StockChanged(StockAdjustError):
    """The stock moved since the preview; str() has no figures, detail names the old and new cost."""

    def __init__(self, message: str, detail: str):
        super().__init__(message)
        self.detail = detail


@dataclass(frozen=True)
class AdjustLine:
    item_id: int
    direction: str                      # "gain" or "loss"
    qty: int
    picks: dict | None = None           # loss: physical lots; default is the oldest DOT first
    dot: str | None = None              # gain: DOT of the found units
    source_lot_id: int | None = None    # gain: lot whose recorded cost applies
    manual_unit_cost: int | None = None # gain: only when no recorded cost exists


@dataclass(frozen=True)
class Priced:
    line: AdjustLine
    value: int
    cost_source: str
    source_lot_id: int | None
    unit_cost: int | None               # gain only
    alloc: tuple                        # loss only: (layer_id, qty, cost)
    lots: dict                          # loss only: lot_id -> qty
    dot: str | None
    released: tuple = ()                # loss only: writedown released per allocation


@dataclass(frozen=True)
class PostedAdjustment:
    id: int
    number: str
    gain_total: int
    loss_total: int
    replayed: bool


def _shape(lines) -> list:
    if not lines:
        raise StockAdjustError("التسوية بلا أسطر")
    seen = set()
    for i, ln in enumerate(lines, start=1):
        if ln.direction not in ("gain", "loss"):
            raise StockAdjustError(f"السطر {i}: النوع زيادة أو عجز")
        if type(ln.qty) is not int or ln.qty <= 0:
            raise StockAdjustError(f"السطر {i}: الكمية عدد صحيح موجب")
        if ln.item_id in seen:
            raise StockAdjustError(f"السطر {i}: الصنف مكرر في التسوية نفسها")
        seen.add(ln.item_id)
    return list(lines)


def _layer_unit_cost(con, lot_id: int) -> int:
    """Unit cost the lot's layer carries after discount, freight and tax."""
    total, qty = con.execute(
        "SELECT c.cost_total, c.qty_received FROM stock_lots l JOIN cost_layers c "
        "ON c.purchase_line_id IS l.purchase_line_id AND c.adjustment_line_id IS l.adjustment_line_id "
        "AND c.opening_line_id IS l.opening_line_id WHERE l.id=?", (lot_id,)).fetchone()
    return max(1, (total + qty // 2) // qty)


def _gain_cost(con, i: int, ln: AdjustLine) -> tuple:
    """Recorded cost first (source lot, then last purchase); a manual cost only when no record exists."""
    ref = None
    if ln.source_lot_id is not None:
        ref = con.execute("SELECT id FROM stock_lots WHERE id=? AND item_id=?",
                          (ln.source_lot_id, ln.item_id)).fetchone()
        if not ref:
            raise StockAdjustError(f"السطر {i}: الدفعة المصدر لا تتبع هذا الصنف")
        source = ("source_lot", ln.source_lot_id)
    elif ln.dot:
        ref = con.execute("SELECT id FROM stock_lots WHERE item_id=? AND dot=? "
                          "AND adjustment_line_id IS NULL ORDER BY id DESC LIMIT 1", (ln.item_id, ln.dot)).fetchone()
        source = ("source_lot", ref[0] if ref else None)
    if ref:
        if ln.manual_unit_cost is not None:
            raise StockAdjustError(f"السطر {i}: يوجد مرجع تكلفة مسجّل؛ لا تُدخل تكلفة يدوية")
        return _layer_unit_cost(con, ref[0]), source[0], source[1]
    last = con.execute("SELECT id FROM stock_lots WHERE item_id=? AND adjustment_line_id IS NULL "
                       "ORDER BY id DESC LIMIT 1", (ln.item_id,)).fetchone()
    if last is not None:
        if ln.manual_unit_cost is not None:
            raise StockAdjustError(f"السطر {i}: يوجد مرجع تكلفة مسجّل؛ لا تُدخل تكلفة يدوية")
        return _layer_unit_cost(con, last[0]), "last_purchase", None
    if type(ln.manual_unit_cost) is not int or ln.manual_unit_cost <= 0:
        raise StockAdjustError(f"السطر {i}: لا مرجع لتكلفة الصنف؛ أدخل تكلفة يدوية أكبر من صفر")
    return ln.manual_unit_cost, "manual", None


def _price(con, i: int, ln: AdjustLine, day: str) -> Priced:
    kind = con.execute("SELECT kind FROM items WHERE id=?", (ln.item_id,)).fetchone()
    if not kind or kind[0] not in inventory.COGS_ACCOUNTS:
        raise StockAdjustError(f"السطر {i}: صنف غير موجود أو غير مخزّن")
    if ln.direction == "gain":
        if ln.dot and not item_kinds.BY_KEY[kind[0]].allows_dot:
            raise StockAdjustError(f"السطر {i}: لا يُسجَّل DOT لهذا النوع")
        d = None
        if ln.dot:
            try:
                d = dotmod.parse_dot(ln.dot)
            except dotmod.DotError as e:
                raise StockAdjustError(f"السطر {i}: {e}") from e
        unit, source, lot = _gain_cost(con, i, AdjustLine(ln.item_id, ln.direction, ln.qty, None, d,
                                                          ln.source_lot_id, ln.manual_unit_cost))
        return Priced(ln, unit * ln.qty, source, lot, unit, (), {}, d)
    try:
        inventory.suggest_lots(con, ln.item_id, ln.qty)
        suggested = inventory.suggest_lots(con, ln.item_id, ln.qty, day)
        lots = inventory.check_picks(con, ln.item_id, ln.qty, ln.picks, day) if ln.picks else suggested
        layers, alloc = inventory.dated_fifo(con, ln.item_id, ln.qty, day)
    except inventory.StockError as e:
        raise StockAdjustError(f"السطر {i}: {e}") from e
    return Priced(ln, sum(c for _, _, c in alloc), "fifo", None, None, tuple(alloc), lots, None,
                  tuple(inventory.plan_release(layers, alloc)))


def _day(adjust_date: str | None) -> str:
    try:
        return ledger.valid_date(adjust_date or date.today().isoformat(), "تاريخ التسوية")
    except ledger.LedgerError as e:
        raise StockAdjustError(str(e)) from e


def preview(con: sqlite3.Connection, by, lines: list, adjust_date: str | None = None) -> list:
    """What a post would book, with no write: one Priced per line, for review before approval."""
    require(con, by, "stock.adjust", StockAdjustError)
    day = _day(adjust_date)
    return [_price(con, i, ln, day) for i, ln in enumerate(_shape(lines), start=1)]


def fingerprint(priced: list) -> tuple:
    """What a preview showed per line, incl. the released write-down; a post must still match it."""
    return tuple((x.line.item_id, x.line.direction, x.value, tuple(x.alloc), tuple(sorted(x.lots.items())),
                  tuple(x.released), x.cost_source, x.source_lot_id, x.unit_cost, x.dot)
                 for x in priced)


def _require_unchanged(expected: tuple, priced: list) -> None:
    now = fingerprint(priced)
    if now == expected:
        return
    shown, found = (sum(x[2] for x in side if x[1] == "loss") for side in (expected, now))
    gains = (sum(x[2] for x in expected if x[1] == "gain"), sum(x[2] for x in now if x[1] == "gain"))
    split = tuple(sum(sum(x[5]) for x in side if x[1] == "loss") for side in (expected, now))
    detail = (f"تغيّر المخزون منذ المعاينة: تكلفة العجز كانت {fmt(shown)} وصارت {fmt(found)}"
              + (f" وقيمة الزيادة كانت {fmt(gains[0])} وصارت {fmt(gains[1])}" if gains[0] != gains[1] else "")
              + (f"؛ ومخصص انخفاض المخزون المحرَّر كان {fmt(split[0])} وصار {fmt(split[1])} فتغيّر توزيع القيد"
                 if split[0] != split[1] else "")
              + "؛ أعد المعاينة قبل الاعتماد")
    raise StockChanged("تغيّر المخزون منذ المعاينة، أعد المعاينة", detail)


def _digest(kind, day, reason, lines) -> str:
    body = [kind, day, reason, [[x.item_id, x.direction, x.qty, sorted((x.picks or {}).items()), x.dot,
                                 x.source_lot_id, x.manual_unit_cost] for x in lines]]
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()


def _amounts(priced: list) -> tuple[int, int, int]:
    """(gain, loss, writedown released by the losses) of the priced lines."""
    gain = sum(p.value for p in priced if p.line.direction == "gain")
    loss = sum(p.value for p in priced if p.line.direction == "loss")
    released = sum(sum(p.released) for p in priced if p.line.direction == "loss")
    return gain, loss, released


def entry_preview(priced: list) -> list:
    """The (account, debit, credit) lines a post of these priced lines books, in the order it books them."""
    return _entry_lines(*_amounts(priced))


def _entry_lines(gain: int, loss: int, released: int = 0) -> list:
    out = []
    if loss:
        out += inventory.consumption_lines(SHORTAGE_ACCOUNT, loss, released)
    if gain:
        out += [(INVENTORY_ACCOUNT, gain, 0), (SURPLUS_ACCOUNT, 0, gain)]
    return out


def _reversal_lines(restored: int, removed: int, allowance: int = 0, refunded: int = 0) -> list:
    """Mirror entry: a reversed loss credits 5270 net of the released writedown; a gain debits 4220."""
    out = []
    if restored:
        out.append((INVENTORY_ACCOUNT, restored, 0))
        if restored - allowance:
            out.append((SHORTAGE_ACCOUNT, 0, restored - allowance))
        if allowance:
            out.append((inventory.ALLOWANCE_ACCOUNT, 0, allowance))
    if removed:
        out += [(SURPLUS_ACCOUNT, removed, 0), (INVENTORY_ACCOUNT, 0, removed)]
    if refunded:                                   # a removed gain takes its layer's writedown back to 5150
        out += [(inventory.ALLOWANCE_ACCOUNT, refunded, 0), (inventory_writedowns.LOSS, 0, refunded)]
    return out


def _new_header(con, by, key, digest, kind, day, reason, reverses_id, memo, gain, loss, released=0, refunded=0):
    """released is the writedown released by a loss, or restored again by the reversal of one."""
    adj_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM stock_adjustments").fetchone()[0]
    number = f"SA-{adj_id:06d}"
    try:
        entry_id = ledger.post_entry(con, by, day, "stock_adjustment", adj_id, f"{memo} {number}: {reason}",
                                     _reversal_lines(gain, loss, released, refunded) if kind == "reversal" else _entry_lines(gain, loss, released))
    except ledger.LedgerError as e:
        raise StockAdjustError(str(e)) from e
    con.execute("INSERT INTO stock_adjustments (id, number, request_key, payload_hash, kind, adjust_date, reason, "
                "reverses_id, journal_entry_id, user_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (adj_id, number, key, digest, kind, day, reason, reverses_id, entry_id, by.id))
    return adj_id, number


def _write_gain(con, by, adj_id: int, number: str, no: int, p: Priced, day: str) -> None:
    ln = p.line
    line_id = con.execute("INSERT INTO stock_adjustment_lines (adjustment_id, line_no, item_id, direction, qty, "
                          "value, cost_source, source_lot_id) VALUES (?,?,?,'gain',?,?,?,?)",
                          (adj_id, no, ln.item_id, ln.qty, p.value, p.cost_source, p.source_lot_id)).lastrowid
    lot_id = con.execute(
        "INSERT INTO stock_lots (ref_no, item_id, adjustment_line_id, dot, mfg_key, received_date, qty_received, "
        "qty_on_hand, purchase_unit_cost) VALUES (?,?,?,?,?,?,?,?,?)",
        (f"{number}/{no}", ln.item_id, line_id, p.dot, dotmod.mfg_key(p.dot) if p.dot else None, day,
         ln.qty, ln.qty, p.unit_cost)).lastrowid
    con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, adjustment_line_id, user_id) "
                "VALUES (?,?,'adjust_in',?,?,?)", (ln.item_id, lot_id, ln.qty, line_id, by.id))
    con.execute("INSERT INTO cost_layers (item_id, adjustment_line_id, received_date, qty_received, cost_total, "
                "qty_remaining, cost_remaining) VALUES (?,?,?,?,?,?,?)",
                (ln.item_id, line_id, day, ln.qty, p.value, ln.qty, p.value))


def link_gains(con, by, *, key: str, digest: str, day: str, reason: str, entry_id: int, priced: list) -> str:
    """Opens a lot and a layer per priced gain under a header that points at an entry posted elsewhere."""
    adj_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM stock_adjustments").fetchone()[0]
    number = f"SA-{adj_id:06d}"
    con.execute("INSERT INTO stock_adjustments (id, number, request_key, payload_hash, kind, adjust_date, reason, "
                "journal_entry_id, user_id) VALUES (?,?,?,?,'adjustment',?,?,?,?)",
                (adj_id, number, key, digest, day, reason, entry_id, by.id))
    for no, p in enumerate(priced, start=1):
        _write_gain(con, by, adj_id, number, no, p, day)
    return number


def unlink_gains(con, by, *, key: str, digest: str, day: str, reason: str, entry_id: int,
                 reversal_entry_id: int) -> None:
    """Removes the untouched lots and layers of gains linked to `entry_id`, under a reversal header."""
    orig = con.execute("SELECT id FROM stock_adjustments WHERE journal_entry_id=? AND kind='adjustment'",
                       (entry_id,)).fetchone()
    if not orig:
        raise StockAdjustError("تسوية الإصلاح الأصلية غير موجودة")
    lines = con.execute("SELECT id, item_id, qty, value FROM stock_adjustment_lines WHERE adjustment_id=? "
                        "ORDER BY line_no", (orig[0],)).fetchall()
    for line_id, *_ in lines:
        if con.execute("SELECT writedown_remaining FROM cost_layers WHERE adjustment_line_id=?",
                       (line_id,)).fetchone()[0]:
            raise StockAdjustError("لا يمكن عكس الزيادة: وقع على طبقتها انخفاض تقييم")
    adj_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM stock_adjustments").fetchone()[0]
    con.execute("INSERT INTO stock_adjustments (id, number, request_key, payload_hash, kind, adjust_date, reason, "
                "reverses_id, journal_entry_id, user_id) VALUES (?,?,?,?,'reversal',?,?,?,?,?)",
                (adj_id, f"SA-{adj_id:06d}", key, digest, day, reason, orig[0], reversal_entry_id, by.id))
    for no, (line_id, item_id, qty, value) in enumerate(lines, start=1):
        _remove_gain(con, by, adj_id, no, line_id, item_id, qty, value, day)


def _write_loss(con, by, adj_id: int, no: int, p: Priced) -> None:
    ln = p.line
    line_id = con.execute("INSERT INTO stock_adjustment_lines (adjustment_id, line_no, item_id, direction, qty, "
                          "value, cost_source) VALUES (?,?,?,'loss',?,?,'fifo')",
                          (adj_id, no, ln.item_id, ln.qty, p.value)).lastrowid
    for lot_id, q in p.lots.items():
        con.execute("UPDATE stock_lots SET qty_on_hand = qty_on_hand - ? WHERE id=?", (q, lot_id))
        con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, adjustment_line_id, user_id) "
                    "VALUES (?,?,'adjust_out',?,?,?)", (ln.item_id, lot_id, -q, line_id, by.id))
    for (layer_id, q, c), w in zip(p.alloc, p.released, strict=True):
        inventory.consume_layer(con, layer_id, q, c, w, "adjustment_line_id", line_id)


def post_adjustment(con: sqlite3.Connection, by, *, request_key: str, adjust_date: str | None, reason: str,
                    lines: list, expected: tuple | None = None) -> PostedAdjustment:
    require(con, by, "stock.adjust", StockAdjustError)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise StockAdjustError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise StockAdjustError("سبب التسوية مطلوب")
    day = _day(adjust_date)
    shaped = _shape(lines)
    digest = _digest("adjustment", day, reason, shaped)
    with transaction(con):
        old = con.execute("SELECT id, number, payload_hash FROM stock_adjustments WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[2] != digest:
                raise StockAdjustError("مفتاح الطلب سبق استخدامه لتسوية بمحتوى مختلف")
            g, lo = _totals(con, old[0])
            return PostedAdjustment(old[0], old[1], g, lo, True)
        priced = [_price(con, i, ln, day) for i, ln in enumerate(shaped, start=1)]
        if expected is not None:
            _require_unchanged(expected, priced)
        gain, loss, released = _amounts(priced)
        adj_id, number = _new_header(con, by, key, digest, "adjustment", day, reason, None, "تسوية جرد", gain, loss,
                                     released)
        for no, p in enumerate(priced, start=1):
            if p.line.direction == "gain":
                _write_gain(con, by, adj_id, number, no, p, day)
            else:
                _write_loss(con, by, adj_id, no, p)
                try:
                    inventory.require_history(con, p.line.item_id, day)
                except inventory.StockError as e:
                    raise StockAdjustError(str(e)) from e
        audit(con, by, "stock.adjust", "stock_adjustment", adj_id, f"{number} · زيادة {gain} · عجز {loss}")
    return PostedAdjustment(adj_id, number, gain, loss, False)


def _totals(con, adj_id: int) -> tuple:
    rows = dict(con.execute("SELECT direction, sum(value) FROM stock_adjustment_lines WHERE adjustment_id=? "
                            "GROUP BY direction", (adj_id,)).fetchall())
    return rows.get("gain", 0), rows.get("loss", 0)


def reverse_adjustment(con: sqlite3.Connection, by, *, request_key: str, adjustment_id: int,
                       reason: str) -> PostedAdjustment:
    """Restores a loss to its original lots and layers; removes a gain only while untouched."""
    require(con, by, "stock.adjust", StockAdjustError)
    key = (request_key or "").strip()
    if len(key) < 8:
        raise StockAdjustError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise StockAdjustError("سبب العكس مطلوب")
    digest = _digest("reversal", adjustment_id, reason, [])
    with transaction(con):
        old = con.execute("SELECT id, number, payload_hash FROM stock_adjustments WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[2] != digest:
                raise StockAdjustError("مفتاح الطلب سبق استخدامه لعكس بمحتوى مختلف")
            g, lo = _totals(con, old[0])
            return PostedAdjustment(old[0], old[1], g, lo, True)
        src = con.execute("SELECT number, kind FROM stock_adjustments WHERE id=?", (adjustment_id,)).fetchone()
        if not src or src[1] != "adjustment":
            raise StockAdjustError("تسوية الجرد غير موجودة")
        if inventory.has_table(con, "defective_disposals") and con.execute(
                "SELECT 1 FROM defective_disposals d JOIN stock_adjustments a ON a.journal_entry_id = d.entry_id "
                "WHERE a.id=? AND d.kind='repair'", (adjustment_id,)).fetchone():
            raise StockAdjustError("هذه تسوية إصلاح معيب؛ لا تُعكس من تسويات الجرد")
        if con.execute("SELECT 1 FROM stock_adjustments WHERE reverses_id=?", (adjustment_id,)).fetchone():
            raise StockAdjustError("تسوية الجرد معكوسة سابقًا")
        if inventory.has_table(con, "sale_quantity_corrections"):
            used = con.execute("SELECT number FROM active_sale_quantity_corrections WHERE adjustment_id=? ORDER BY id",
                               (adjustment_id,)).fetchone()
            if used:
                raise StockAdjustError(f"التسوية مرتبطة بتصحيح كمية بيع فعّال {used[0]}؛ اعكس التصحيح أولًا")
        originals = con.execute("SELECT id, item_id, direction, qty, value FROM stock_adjustment_lines "
                                "WHERE adjustment_id=? ORDER BY line_no", (adjustment_id,)).fetchall()
        gain = sum(o[4] for o in originals if o[2] == "loss")      # restoring a loss is a gain, and the reverse
        loss = sum(o[4] for o in originals if o[2] == "gain")
        today = date.today().isoformat()
        restored_writedown = _released_total(con, [o[0] for o in originals if o[2] == "loss"])
        refunded = _gain_writedown(con, [o[0] for o in originals if o[2] == "gain"])
        new_id, number = _new_header(con, by, key, digest, "reversal", today, reason, adjustment_id,
                                     f"عكس تسوية جرد {src[0]}", gain, loss, restored_writedown, refunded)
        for no, (line_id, item_id, direction, qty, value) in enumerate(originals, start=1):
            if direction == "loss":
                _restore_loss(con, by, new_id, no, line_id, item_id, qty, value)
            else:
                _remove_gain(con, by, new_id, no, line_id, item_id, qty, value, today)
        audit(con, by, "stock.adjust.reverse", "stock_adjustment", new_id, f"{number} عكس {src[0]}")
    return PostedAdjustment(new_id, number, gain, loss, False)


def _released_total(con, line_ids: list) -> int:
    if not line_ids or not inventory.has_release(con):
        return 0
    marks = ",".join("?" * len(line_ids))
    return con.execute(f"SELECT coalesce(sum(writedown_released), 0) FROM cost_allocations "
                       f"WHERE adjustment_line_id IN ({marks})", line_ids).fetchone()[0]


def _gain_writedown(con, line_ids: list) -> int:
    if not line_ids or not inventory.has_column(con, "cost_layers", "writedown_remaining"):
        return 0
    marks = ",".join("?" * len(line_ids))
    return con.execute(f"SELECT coalesce(sum(writedown_remaining), 0) FROM cost_layers "
                       f"WHERE adjustment_line_id IN ({marks})", line_ids).fetchone()[0]


def _restore_loss(con, by, new_id: int, no: int, orig_line: int, item_id: int, qty: int, value: int) -> None:
    line_id = con.execute("INSERT INTO stock_adjustment_lines (adjustment_id, line_no, item_id, direction, qty, "
                          "value, cost_source) VALUES (?,?,?,'gain',?,?,'restore')",
                          (new_id, no, item_id, qty, value)).lastrowid
    for lot_id, q in con.execute("SELECT lot_id, -qty FROM stock_movements WHERE adjustment_line_id=? "
                                 "AND kind='adjust_out'", (orig_line,)).fetchall():
        con.execute("UPDATE stock_lots SET qty_on_hand = qty_on_hand + ? WHERE id=?", (q, lot_id))
        con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, adjustment_line_id, user_id) "
                    "VALUES (?,?,'adjust_in',?,?,?)", (item_id, lot_id, q, line_id, by.id))
    released = "writedown_released" if inventory.has_release(con) else "0"
    for layer_id, q, c, w in con.execute(f"SELECT layer_id, qty, cost, {released} FROM cost_allocations "
                                         "WHERE adjustment_line_id=?", (orig_line,)).fetchall():
        inventory.consume_layer(con, layer_id, -q, -c, -w, "adjustment_line_id", line_id)


def _remove_gain(con, by, new_id: int, no: int, orig_line: int, item_id: int, qty: int, value: int,
                 day: str) -> None:
    lot = con.execute("SELECT id, qty_on_hand FROM stock_lots WHERE adjustment_line_id=?", (orig_line,)).fetchone()
    layer = con.execute("SELECT id, qty_remaining, cost_remaining FROM cost_layers WHERE adjustment_line_id=?",
                        (orig_line,)).fetchone()
    if lot[1] != qty or layer[1] != qty or layer[2] != value:
        raise StockAdjustError("لا يمكن عكس الزيادة: بعض وحداتها صُرفت أو بيعت")
    line_id = con.execute("INSERT INTO stock_adjustment_lines (adjustment_id, line_no, item_id, direction, qty, "
                          "value, cost_source) VALUES (?,?,?,'loss',?,?,'fifo')",
                          (new_id, no, item_id, qty, value)).lastrowid
    con.execute("UPDATE stock_lots SET qty_on_hand = 0 WHERE id=?", (lot[0],))
    con.execute("INSERT INTO stock_movements (item_id, lot_id, kind, qty, adjustment_line_id, user_id) "
                "VALUES (?,?,'adjust_out',?,?,?)", (item_id, lot[0], -qty, line_id, by.id))
    refund = con.execute("SELECT writedown_remaining FROM cost_layers WHERE id=?", (layer[0],)).fetchone()[0] \
        if inventory.has_column(con, "cost_layers", "writedown_remaining") else 0
    inventory.consume_layer(con, layer[0], qty, value, refund, "adjustment_line_id", line_id)
    try:
        inventory.require_history(con, item_id, day)
    except inventory.StockError as e:
        raise StockAdjustError(str(e)) from e


def stocked_items(con: sqlite3.Connection) -> list[tuple]:
    """Active stocked items for the adjustment screen: (id, code, name, on hand)."""
    return con.execute(
        "SELECT i.id, i.code, i.name, coalesce(sum(l.qty_on_hand), 0) FROM items i "
        f"LEFT JOIN stock_lots l ON l.item_id = i.id WHERE i.kind IN {item_kind_sql.in_list()} AND i.active = 1 "
        "GROUP BY i.id ORDER BY i.name_norm").fetchall()


def history(con: sqlite3.Connection) -> list[tuple]:
    """Adjustments and reversals, newest first: (id, number, kind, date, gain, loss, reason, reversed)."""
    return con.execute(
        "SELECT a.id, a.number, a.kind, a.adjust_date, "
        "coalesce((SELECT sum(value) FROM stock_adjustment_lines WHERE adjustment_id = a.id AND direction='gain'), 0), "
        "coalesce((SELECT sum(value) FROM stock_adjustment_lines WHERE adjustment_id = a.id AND direction='loss'), 0), "
        "a.reason, EXISTS (SELECT 1 FROM stock_adjustments x WHERE x.reverses_id = a.id) "
        "FROM stock_adjustments a ORDER BY a.id DESC").fetchall()
