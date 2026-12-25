"""NRV valuation documents: prepare, approve, reject, cancel, void; posts to accounts 1490 and 5150."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import inventory_nrv
from morv.infra import ledger, settings, users
from morv.infra.db.connection import transaction
from morv.infra.users import audit

ALLOWANCE, LOSS = "1490", "5150"
ENABLED_KEY = "inventory.nrv_enabled"
SEPARATE_APPROVER_KEY = "inventory.writedown.separate_approver"


class WritedownError(ValueError):
    pass


@dataclass(frozen=True)
class LineIn:
    layer_id: int
    expected_price: int
    selling_cost: int


@dataclass(frozen=True)
class Writedown:
    id: int
    number: str
    status: str
    replayed: bool


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(list(parts), ensure_ascii=False).encode("utf-8")).hexdigest()


def _need(con, by, perm: str) -> None:
    users.require(con, by, perm, WritedownError)


def _commercial_gate(con) -> None:
    """Creation of valuations stays closed until the owner opens P07 after all stages are done."""
    if settings.get(con, ENABLED_KEY, "0") != "1":
        raise WritedownError("تقييم المخزون بصافي القيمة البيعية غير مفعّل تجاريًا بعد")


def _text(value, what: str) -> str:
    value = (value or "").strip()
    if len(value) < 3:
        raise WritedownError(f"{what} مطلوب (3 أحرف على الأقل)")
    return value


def _key(request_key) -> str:
    key = (request_key or "").strip()
    if len(key) < 8:
        raise WritedownError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    return key


def _day(text, what: str) -> str:
    try:
        day = ledger.valid_date(text, what)
    except ledger.LedgerError as e:
        raise WritedownError(str(e)) from e
    if day > date.today().isoformat():
        raise WritedownError(f"{what} لا يكون بعد اليوم")
    return day


def _open_period(con, day: str) -> None:
    locked = ledger.locked_through(con)
    if locked and day <= locked:
        raise WritedownError(f"الفترة المالية مقفلة حتى {locked}: لا تقييم بتاريخ داخلها")


def _movement_mark(con, layer_id: int) -> int:
    return con.execute("SELECT coalesce(max(id), 0) FROM cost_allocations WHERE layer_id=?", (layer_id,)).fetchone()[0]


_LAST_MOVEMENT = (
    "SELECT max(e.entry_date) FROM cost_allocations a "
    "LEFT JOIN stock_issues si ON si.id = a.issue_id "
    "LEFT JOIN sale_return_lines srl ON srl.id = a.return_line_id LEFT JOIN sale_returns sr ON sr.id = srl.return_id "
    "LEFT JOIN purchase_return_lines prl ON prl.id = a.purchase_return_line_id "
    "LEFT JOIN purchase_returns pr ON pr.id = prl.return_id "
    "LEFT JOIN stock_adjustment_lines sal ON sal.id = a.adjustment_line_id "
    "LEFT JOIN stock_adjustments sa ON sa.id = sal.adjustment_id "
    "LEFT JOIN opening_balance_lines ob ON ob.id = a.opening_line_id "
    "JOIN journal_entries e ON e.id = coalesce(si.journal_entry_id, sr.journal_entry_id, pr.journal_entry_id, "
    "sa.journal_entry_id, ob.journal_entry_id) WHERE a.layer_id = ?")
_LAST_VALUATION = ("SELECT max(w.valuation_date) FROM inventory_writedown_lines l "
                   "JOIN inventory_writedowns w ON w.id = l.writedown_id WHERE l.layer_id = ? AND w.status = 'posted'")


def last_valuation(con, layer_id: int) -> str | None:
    """Date of the newest posted valuation document of the layer, a voiding one included."""
    return con.execute(_LAST_VALUATION, (layer_id,)).fetchone()[0]


def _check_history(con, layer_id: int, received: str, day: str) -> None:
    """Movements or valuations dated after the valuation date make it describe a vanished state."""
    moved = con.execute(_LAST_MOVEMENT, (layer_id,)).fetchone()[0]
    valued = last_valuation(con, layer_id)
    for label, when in (("استلام الطبقة", received), ("حركة على الطبقة", moved), ("تقييم سابق للطبقة", valued)):
        if when and when > day:
            raise WritedownError(f"طبقة {layer_id}: {label} بتاريخ {when} بعد تاريخ التقييم {day}")


def _layer(con, layer_id: int):
    row = con.execute("SELECT qty_remaining, cost_remaining, writedown_remaining, received_date FROM cost_layers "
                      "WHERE id=?", (layer_id,)).fetchone()
    if row is None:
        raise WritedownError(f"طبقة {layer_id} غير موجودة")
    return row


def _entry_lines(deltas) -> list:
    up = sum(d for d in deltas if d > 0)
    down = -sum(d for d in deltas if d < 0)
    out = []
    if up:
        out += [(LOSS, up, 0), (ALLOWANCE, 0, up)]
    if down:
        out += [(ALLOWANCE, down, 0), (LOSS, 0, down)]
    return out


def _next_number(con, day: str) -> tuple[int, str]:
    new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM inventory_writedowns").fetchone()[0]
    return new_id, f"NW-{day[:4]}-{new_id:06d}"


def prepare(con: sqlite3.Connection, by, *, request_key: str, valuation_date: str, reason: str, basis: str,
            lines: list[LineIn]) -> Writedown:
    _need(con, by, "inventory.writedown.prepare")
    _commercial_gate(con)
    key, reason, basis = _key(request_key), _text(reason, "السبب"), _text(basis, "الأساس")
    day = _day(valuation_date, "تاريخ التقييم")
    if not lines or len({ln.layer_id for ln in lines}) != len(lines):
        raise WritedownError("أسطر التقييم مطلوبة وبلا طبقة مكررة")
    if any(type(v) is not int or v < 0 for ln in lines for v in (ln.expected_price, ln.selling_cost)):
        raise WritedownError("السعر المتوقع وتكلفة البيع أعداد صحيحة بالقرش ولا تقل عن صفر")
    h = _digest("valuation", day, reason, basis, sorted((ln.layer_id, ln.expected_price, ln.selling_cost)
                                                        for ln in lines))
    with transaction(con):
        old = con.execute("SELECT id, number, status, payload_hash FROM inventory_writedowns WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != h:
                raise WritedownError("مفتاح الطلب سبق استخدامه لمستند بمحتوى مختلف")
            return Writedown(old[0], old[1], old[2], True)
        _open_period(con, day)
        rows = []
        for no, ln in enumerate(lines, start=1):
            qty, cost, current, received = _layer(con, ln.layer_id)
            if qty <= 0:
                raise WritedownError(f"طبقة {ln.layer_id} بلا رصيد")
            _check_history(con, ln.layer_id, received, day)
            unit = inventory_nrv.nrv_unit(ln.expected_price, ln.selling_cost)
            target = inventory_nrv.target_writedown(cost, qty, unit)
            rows.append((no, ln, qty, cost, current, unit, target, _movement_mark(con, ln.layer_id)))
        new_id, number = _next_number(con, day)
        con.execute("INSERT INTO inventory_writedowns (id, number, request_key, payload_hash, kind, status, "
                    "valuation_date, reason, basis, prepared_by) VALUES (?,?,?,?,'valuation','prepared',?,?,?,?)",
                    (new_id, number, key, h, day, reason, basis, by.id))
        for no, ln, qty, cost, current, unit, target, mark in rows:
            con.execute("INSERT INTO inventory_writedown_lines (writedown_id, line_no, layer_id, qty_at_time, "
                        "cost_at_time, writedown_before, expected_price, selling_cost, nrv_unit, target, delta, "
                        "movement_mark) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (new_id, no, ln.layer_id, qty, cost, current, ln.expected_price, ln.selling_cost, unit,
                         target, target - current, mark))
        audit(con, by, "inventory.writedown.prepare", "inventory_writedown", new_id, f"{number} · {day}")
    return Writedown(new_id, number, "prepared", False)


def _header(con, writedown_id: int):
    row = con.execute("SELECT number, status, valuation_date, kind, prepared_by, reverses_id FROM inventory_writedowns "
                      "WHERE id=?", (writedown_id,)).fetchone()
    if row is None:
        raise WritedownError("مستند التقييم غير موجود")
    return row


def _lines(con, writedown_id: int) -> list:
    return con.execute("SELECT layer_id, qty_at_time, cost_at_time, writedown_before, target, delta, movement_mark, "
                       "expected_price, selling_cost, nrv_unit FROM inventory_writedown_lines WHERE writedown_id=? "
                       "ORDER BY line_no", (writedown_id,)).fetchall()


def _apply(con, by, writedown_id: int, number: str, day: str, lines: list, memo: str) -> int | None:
    """Posts the net effect of the lines to the layers and the ledger; returns the entry id or None."""
    deltas = [ln[5] for ln in lines]
    entry_id = None
    if any(deltas):
        try:
            entry_id = ledger.post_entry(con, by, day, "inventory_writedown", writedown_id,
                                         f"{memo} {number}", _entry_lines(deltas))
        except ledger.LedgerError as e:
            raise WritedownError(str(e)) from e
        for ln in lines:
            if ln[5]:
                con.execute("UPDATE cost_layers SET writedown_remaining = writedown_remaining + ? WHERE id=?",
                            (ln[5], ln[0]))
    return entry_id


def _finalize(con, by, writedown_id: int, status: str, reason: str | None, entry_id: int | None) -> None:
    con.execute("UPDATE inventory_writedowns SET status=?, decided_by=?, decided_at=strftime('%Y-%m-%d %H:%M:%S', "
                "'now', 'localtime'), decision_reason=?, entry_id=? WHERE id=?",
                (status, by.id, reason, entry_id, writedown_id))


def approve(con: sqlite3.Connection, by, *, writedown_id: int) -> Writedown:
    _need(con, by, "inventory.writedown.approve")
    _commercial_gate(con)
    with transaction(con):
        number, status, day, kind, preparer, _ = _header(con, writedown_id)
        if status != "prepared":
            raise WritedownError("المستند ليس معدًّا")
        if settings.get(con, SEPARATE_APPROVER_KEY, "0") == "1" and preparer == by.id:
            raise WritedownError("لا يعتمد المُعِدّ مستنده")
        _open_period(con, day)
        lines = _lines(con, writedown_id)
        for layer_id, qty, cost, before, _, _, mark, *_rest in lines:
            cur_qty, cur_cost, cur_w, received = _layer(con, layer_id)
            if (cur_qty, cur_cost, cur_w) != (qty, cost, before):
                raise WritedownError(f"طبقة {layer_id}: تغيّرت الكمية أو التكلفة أو الانخفاض بعد الإعداد؛ ارفض المستند وأعدّ غيره")
            if _movement_mark(con, layer_id) != mark:
                raise WritedownError(f"طبقة {layer_id}: وقعت حركة على الطبقة بعد الإعداد؛ ارفض المستند وأعدّ غيره")
            _check_history(con, layer_id, received, day)
        entry_id = _apply(con, by, writedown_id, number, day, lines, "تقييم مخزون")
        _finalize(con, by, writedown_id, "posted", None, entry_id)
        _close_requests(con, writedown_id, day)
        audit(con, by, "inventory.writedown.approve", "inventory_writedown", writedown_id, number)
    return Writedown(writedown_id, number, "posted", False)


def _close(con, by, writedown_id: int, status: str, reason: str) -> Writedown:
    reason = _text(reason, "سبب القرار")
    with transaction(con):
        number, current, *_ = _header(con, writedown_id)
        if current != "prepared":
            raise WritedownError("المستند ليس معدًّا")
        _finalize(con, by, writedown_id, status, reason, None)
        audit(con, by, f"inventory.writedown.{'reject' if status == 'rejected' else 'cancel'}",
              "inventory_writedown", writedown_id, f"{number} · {reason}")
    return Writedown(writedown_id, number, status, False)


def reject(con: sqlite3.Connection, by, *, writedown_id: int, reason: str) -> Writedown:
    _need(con, by, "inventory.writedown.approve")
    return _close(con, by, writedown_id, "rejected", reason)


def cancel(con: sqlite3.Connection, by, *, writedown_id: int, reason: str) -> Writedown:
    """Never gated by the commercial switch, so a pending blocker can always be cleared."""
    owner = con.execute("SELECT prepared_by FROM inventory_writedowns WHERE id=?", (writedown_id,)).fetchone()
    if by is None or not (owner and owner[0] == by.id or users.has_permission(con, by, "inventory.writedown.approve")):
        raise WritedownError("الإلغاء للمُعِدّ أو لمن يملك صلاحية الاعتماد")
    return _close(con, by, writedown_id, "cancelled", reason)


def void(con: sqlite3.Connection, by, *, request_key: str, writedown_id: int, void_date: str,
         reason: str) -> Writedown:
    _need(con, by, "inventory.writedown.reverse")
    _commercial_gate(con)
    key, reason = _key(request_key), _text(reason, "السبب")
    day = _day(void_date, "تاريخ الإبطال")
    h = _digest("void", writedown_id, day, reason)
    with transaction(con):
        old = con.execute("SELECT id, number, status, payload_hash FROM inventory_writedowns WHERE request_key=?",
                          (key,)).fetchone()
        if old:
            if old[3] != h:
                raise WritedownError("مفتاح الطلب سبق استخدامه لإبطال بمحتوى مختلف")
            return Writedown(old[0], old[1], old[2], True)
        number, status, orig_day, kind, *_ = _header(con, writedown_id)
        if kind != "valuation" or status != "posted":
            raise WritedownError("يُبطل مستند تقييم مرحَّل فقط")
        if con.execute("SELECT 1 FROM inventory_writedowns WHERE reverses_id=?", (writedown_id,)).fetchone():
            raise WritedownError("المستند مُبطَل سابقًا")
        if day < orig_day:
            raise WritedownError("تاريخ الإبطال قبل تاريخ المستند")
        _open_period(con, day)
        lines = _lines(con, writedown_id)
        for layer_id, qty, cost, _, target, _, mark, *_rest in lines:
            if _layer(con, layer_id)[:3] != (qty, cost, target):
                raise WritedownError(f"طبقة {layer_id}: تغيّرت الكمية أو التكلفة أو الانخفاض بعد المستند")
            if _movement_mark(con, layer_id) != mark:
                raise WritedownError(f"طبقة {layer_id}: وقعت حركة على الطبقة بعد المستند")
            later = con.execute("SELECT 1 FROM inventory_writedown_lines l JOIN inventory_writedowns w "
                                "ON w.id = l.writedown_id WHERE l.layer_id=? AND w.status='posted' AND w.id > ?",
                                (layer_id, writedown_id)).fetchone()
            if later:
                raise WritedownError(f"طبقة {layer_id}: يوجد تقييم لاحق عليها؛ أبطله أولًا")
        new_id, new_number = _next_number(con, day)
        flipped = [(ln[0], ln[1], ln[2], ln[4], ln[3], -ln[5]) for ln in lines]
        entry_id = _apply(con, by, new_id, new_number, day, flipped, "إبطال تقييم مخزون")
        con.execute("INSERT INTO inventory_writedowns (id, number, request_key, payload_hash, kind, status, "
                    "valuation_date, reason, basis, reverses_id, entry_id, prepared_by, decided_by, decided_at) "
                    "VALUES (?,?,?,?,'void','posted',?,?,?,?,?,?,?,strftime('%Y-%m-%d %H:%M:%S','now','localtime'))",
                    (new_id, new_number, key, h, day, reason, f"إبطال {number}", writedown_id, entry_id, by.id,
                     by.id))
        for no, (layer_id, qty, cost, before, target, delta, mark, price, sell, unit) in enumerate(lines, start=1):
            con.execute("INSERT INTO inventory_writedown_lines (writedown_id, line_no, layer_id, qty_at_time, "
                        "cost_at_time, writedown_before, expected_price, selling_cost, nrv_unit, target, delta, "
                        "movement_mark) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (new_id, no, layer_id, qty, cost, target, price, sell, unit, before, -delta, mark))
        audit(con, by, "inventory.writedown.void", "inventory_writedown", new_id, f"{new_number} يبطل {number}")
    return Writedown(new_id, new_number, "posted", False)


def review_days(con) -> int:
    value = settings.get(con, "inventory.nrv_review_days", "")
    return int(value) if value.isdigit() else inventory_nrv.REVIEW_DAYS_DEFAULT


def latest_valuation(con, layer_id: int, day: str):
    """Newest posted, unvoided valuation of the layer dated on or before day; None when absent."""
    row = con.execute(
        "SELECT l.nrv_unit, w.valuation_date FROM inventory_writedown_lines l JOIN inventory_writedowns w "
        "ON w.id = l.writedown_id WHERE l.layer_id = ? AND w.status = 'posted' AND w.kind = 'valuation' "
        "AND w.valuation_date <= ? AND NOT EXISTS (SELECT 1 FROM inventory_writedowns v WHERE v.reverses_id = w.id "
        "AND v.status = 'posted') ORDER BY w.valuation_date DESC, w.id DESC LIMIT 1", (layer_id, day)).fetchone()
    if not row:
        return None
    current = inventory_nrv.is_current(date.fromisoformat(row[1]), date.fromisoformat(day), review_days(con))
    return inventory_nrv.Valuation(row[0], current)


def _close_requests(con, writedown_id: int, day: str) -> None:
    """A posted valuation on the same layer, dated on or after the return, answers its revaluation request."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='inventory_revaluation_requests'").fetchone():
        return
    con.execute("UPDATE inventory_revaluation_requests SET status='closed', closed_by_writedown_id=?, "
                "closed_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE status='open' AND return_date <= ? AND layer_id IN "
                "(SELECT layer_id FROM inventory_writedown_lines WHERE writedown_id=?)", (writedown_id, day, writedown_id))


def pending_blockers(con: sqlite3.Connection, through: str) -> list[str]:
    """Prepared documents and open requests with a restored writedown block a lock through the date."""
    rows = con.execute("SELECT w.number, w.valuation_date, u.username FROM inventory_writedowns w "
                       "JOIN users u ON u.id = w.prepared_by WHERE w.status = 'prepared' AND w.valuation_date <= ? "
                       "ORDER BY w.id", (through,)).fetchall()
    out = [f"مستند تقييم مخزون معدّ {n} بتاريخ {d} (أعدّه {u}): اعتمده أو ارفضه أو ألغه بسبب موثق"
           for n, d, u in rows]
    return out + [f"طلب إعادة تقييم مفتوح للطبقة {layer} (مرتجع بتاريخ {d}، انخفاض مستعاد {r}): اعتمد تقييمًا جديدًا"
                  for layer, d, r in _open_requests(con, through, positive=True)]


def _open_requests(con, through: str, *, positive: bool) -> list:
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='inventory_revaluation_requests'").fetchone():
        return []
    return con.execute("SELECT layer_id, return_date, released FROM inventory_revaluation_requests WHERE status='open' "
                       "AND return_date <= ? AND (released > 0) = ? ORDER BY id", (through, int(positive))).fetchall()


def revaluation_warnings(con: sqlite3.Connection, through: str) -> list[str]:
    return [f"طلب إعادة تقييم مفتوح للطبقة {layer} (مرتجع بتاريخ {d}) دون انخفاض مستعاد"
            for layer, d, _ in _open_requests(con, through, positive=False)]
