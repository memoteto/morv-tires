"""Defective-stock disposals: classify, impair, recover and reversals (1430 against 5150)."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import defective
from morv.infra import inventory_defective, inventory_writedowns, ledger, settings, stock_adjustments, users
from morv.infra.db.connection import transaction
from morv.infra.users import audit

LOSS = inventory_writedowns.LOSS
SCRAP_ACCOUNT = "5290"
SCRAP_KEY = "inventory.defective.scrap_enabled"
TARGETS = ("cosmetic", "safety")
SAFETY_NOTE = "غير صالح للطريق"


class DefectiveError(ValueError):
    pass


@dataclass(frozen=True)
class SegmentIn:
    segment_id: int
    amount: int = 0


@dataclass(frozen=True)
class ScrapIn:
    segment_id: int
    qty: int


@dataclass(frozen=True)
class RepairIn:
    segment_id: int
    qty: int
    nrv: int                      # documented net realisable value of the whole quantity after repair


@dataclass(frozen=True)
class Disposal:
    id: int
    number: str
    replayed: bool


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(list(parts), ensure_ascii=False).encode("utf-8")).hexdigest()


def _common(con, by, perm: str, request_key, reason, reference, day_text) -> tuple:
    users.require(con, by, perm, DefectiveError)
    if settings.get(con, inventory_writedowns.ENABLED_KEY, "0") != "1":
        raise DefectiveError("تصرفات المخزون المعيب غير مفعّلة تجاريًا بعد")
    key = (request_key or "").strip()
    if len(key) < 8:
        raise DefectiveError("مفتاح الطلب مطلوب (8 أحرف على الأقل)")
    reason, reference = (reason or "").strip(), (reference or "").strip()
    if len(reason) < 3 or len(reference) < 3:
        raise DefectiveError("السبب والمرجع مطلوبان (3 أحرف على الأقل)")
    try:
        day = ledger.valid_date(day_text, "تاريخ التصرف")
    except ledger.LedgerError as e:
        raise DefectiveError(str(e)) from e
    if day > date.today().isoformat():
        raise DefectiveError("تاريخ التصرف لا يكون بعد اليوم")
    locked = ledger.locked_through(con)
    if locked and day <= locked:
        raise DefectiveError(f"الفترة المالية مقفلة حتى {locked}")
    return key, reason, reference, day


def _replayed(con, key: str, h: str):
    old = con.execute("SELECT id, number, payload_hash FROM defective_disposals WHERE request_key=?", (key,)).fetchone()
    if not old:
        return None
    if old[2] != h:
        raise DefectiveError("مفتاح الطلب سبق استخدامه لتصرف بمحتوى مختلف")
    return Disposal(old[0], old[1], True)


def _segment(con, segment_id: int) -> tuple:
    row = con.execute("SELECT id, qty_in, qty_remaining, base_in, carried_remaining, status, received_date "
                      "FROM defective_stock WHERE id=?", (segment_id,)).fetchone()
    if not row:
        raise DefectiveError(f"القطعة {segment_id} غير موجودة")
    if row[2] <= 0:
        raise DefectiveError(f"القطعة {segment_id}: لا كمية متبقية")
    return row


def _last_date(con, segment_id: int) -> str:
    return con.execute(
        "SELECT coalesce(max(d.disposal_date), '') FROM defective_disposal_lines l JOIN defective_disposals d "
        "ON d.id = l.disposal_id WHERE l.segment_id = ? AND d.reverses_id IS NULL AND NOT EXISTS "
        "(SELECT 1 FROM defective_disposals x WHERE x.reverses_id = d.id)", (segment_id,)).fetchone()[0]


def _insert_header(con, by, kind: str, key: str, h: str, day: str, reason: str, reference: str, amount: int,
                   reverses_id: int | None, memo: str, lines: list, entry_id: int | None = None,
                   purchase_return_id: int | None = None, sale_id: int | None = None) -> tuple:
    new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM defective_disposals").fetchone()[0]
    number = f"DD-{day[:4]}-{new_id:06d}"
    if amount and entry_id is None:
        try:
            entry_id = ledger.post_entry(con, by, day, "defective_disposal", new_id, f"{memo} {number}", lines)
        except ledger.LedgerError as e:
            raise DefectiveError(str(e)) from e
    columns = ("id, number, kind, disposal_date, reference, reason, request_key, payload_hash, reverses_id, "
               "ledger_amount, entry_id, user_id, purchase_return_id")
    values = (new_id, number, kind, day, reference, reason, key, h, reverses_id, amount, entry_id, by.id,
              purchase_return_id)
    if sale_id is not None:
        columns += ", sale_id"
        values += (sale_id,)
    con.execute(f"INSERT INTO defective_disposals ({columns}) VALUES ({','.join('?' for _ in values)})", values)
    return new_id, number


def _value_entry(kind: str, amount: int) -> list:
    loss_side = (LOSS, amount, 0) if kind == "impair" else (LOSS, 0, amount)
    stock_side = ("1430", 0, amount) if kind == "impair" else ("1430", amount, 0)
    return [loss_side, stock_side]


def _value_event(con, by, kind: str, request_key, lines: list, disposal_date, reason, reference) -> Disposal:
    key, reason, reference, day = _common(con, by, "inventory.defective.dispose", request_key, reason, reference,
                                          disposal_date)
    if not lines or len({x.segment_id for x in lines}) != len(lines):
        raise DefectiveError("اختر قطعًا غير مكررة")
    if any(type(x.amount) is not int or x.amount <= 0 for x in lines):
        raise DefectiveError("مبلغ كل قطعة عدد صحيح موجب بالقرش")
    h = _digest(kind, day, reason, reference, [[x.segment_id, x.amount] for x in lines])
    with transaction(con):
        if (old := _replayed(con, key, h)):
            return old
        planned = []
        for x in lines:
            seg = _segment(con, x.segment_id)
            if day < seg[6] or day < _last_date(con, seg[0]):
                raise DefectiveError(f"القطعة {seg[0]}: التاريخ قبل دخولها أو قبل آخر تصرف عليها")
            history = inventory_defective.events(con, seg[0])
            done = seg[1] - seg[2]
            try:
                now = defective.replay(seg[3], seg[1], [*history, (kind, x.amount, done)])
            except ValueError as e:
                impairable, recoverable = defective.limits(seg[3], seg[1], history, done)
                cap = impairable if kind == "impair" else recoverable
                raise DefectiveError(f"القطعة {seg[0]}: المبلغ يتجاوز الحد المسموح ({cap})") from e
            planned.append((seg, done, x.amount, sum(now[done:])))
        total = sum(p[2] for p in planned)
        new_id, number = _insert_header(con, by, kind, key, h, day, reason, reference, total, None,
                                        "انخفاض معيب" if kind == "impair" else "استرداد انخفاض معيب",
                                        _value_entry(kind, total))
        for seg, done, amount, carried in planned:
            con.execute("INSERT INTO defective_disposal_lines (disposal_id, segment_id, unit_from, qty, amount) "
                        "VALUES (?,?,?,?,?)", (new_id, seg[0], done, seg[2], amount))
            con.execute("UPDATE defective_stock SET carried_remaining=? WHERE id=?", (carried, seg[0]))
        audit(con, by, f"inventory.defective.{kind}", "defective_disposal", new_id, f"{number} · {total}")
    return Disposal(new_id, number, False)


def impair(con: sqlite3.Connection, by, *, request_key: str, lines: list[SegmentIn], disposal_date: str,
           reason: str, reference: str) -> Disposal:
    """Direct impairment: Dr 5150 / Cr 1430, spread over the segment's remaining units by current value."""
    return _value_event(con, by, "impair", request_key, lines, disposal_date, reason, reference)


def recover(con: sqlite3.Connection, by, *, request_key: str, lines: list[SegmentIn], disposal_date: str,
            reason: str, reference: str) -> Disposal:
    """Recovery of an earlier impairment, capped at what the remaining units still carry as shortfall."""
    return _value_event(con, by, "recover", request_key, lines, disposal_date, reason, reference)


def classify(con: sqlite3.Connection, by, *, request_key: str, segment_ids: list[int], status: str,
             disposal_date: str, reason: str, reference: str) -> Disposal:
    """Moves segments out of pending (or between cosmetic and safety); no ledger effect."""
    key, reason, reference, day = _common(con, by, "inventory.defective.classify", request_key, reason, reference,
                                          disposal_date)
    if status not in TARGETS:
        raise DefectiveError("الحالة الجديدة تجميلي أو سلامة")
    if not segment_ids or len(set(segment_ids)) != len(segment_ids):
        raise DefectiveError("اختر قطعًا غير مكررة")
    h = _digest("classify", day, status, reason, reference, sorted(segment_ids))
    with transaction(con):
        if (old := _replayed(con, key, h)):
            return old
        segs = [_segment(con, i) for i in segment_ids]
        for seg in segs:
            if seg[5] == status:
                raise DefectiveError(f"القطعة {seg[0]} مصنَّفة {status} سابقًا")
            if day < seg[6] or day < _last_date(con, seg[0]):
                raise DefectiveError(f"القطعة {seg[0]}: التاريخ قبل دخولها أو قبل آخر تصرف عليها")
        new_id, number = _insert_header(con, by, "classify", key, h, day, reason, reference, 0, None, "", [])
        for seg in segs:
            con.execute("INSERT INTO defective_disposal_lines (disposal_id, segment_id, unit_from, qty, status_from, "
                        "status_to) VALUES (?,?,?,?,?,?)", (new_id, seg[0], seg[1] - seg[2], seg[2], seg[5], status))
            con.execute("UPDATE defective_stock SET status=? WHERE id=?", (status, seg[0]))
        audit(con, by, "inventory.defective.classify", "defective_disposal", new_id, f"{number} · {status}")
    return Disposal(new_id, number, False)


def reverse(con: sqlite3.Connection, by, *, request_key: str, disposal_id: int, reverse_date: str,
            reason: str) -> Disposal:
    """Mirror of the latest operation on each segment; refused once anything came after it."""
    key, reason, _, day = _common(con, by, "inventory.defective.reverse", request_key, reason, "عكس", reverse_date)
    h = _digest("reverse", disposal_id, day, reason)
    with transaction(con):
        if (old := _replayed(con, key, h)):
            return old
        head = con.execute("SELECT kind, disposal_date, reference, reverses_id, ledger_amount, number "
                           "FROM defective_disposals WHERE id=?", (disposal_id,)).fetchone()
        if not head or head[3] is not None or head[0] not in ("classify", "impair", "recover", "scrap_loss", "repair"):
            raise DefectiveError("يُعكس مستند تصنيف أو انخفاض أو استرداد أو شطب أو إصلاح أصلي فقط (ومرتجع المورد بعكسه)")
        if con.execute("SELECT 1 FROM defective_disposals WHERE reverses_id=?", (disposal_id,)).fetchone():
            raise DefectiveError("المستند معكوس سابقًا")
        if day < head[1]:
            raise DefectiveError("تاريخ العكس قبل تاريخ المستند")
        lines = con.execute("SELECT id, segment_id, unit_from, qty, amount, status_from, status_to, carried, hist "
                            "FROM defective_disposal_lines WHERE disposal_id=? ORDER BY id", (disposal_id,)).fetchall()
        for ln in lines:
            if con.execute("SELECT 1 FROM defective_disposal_lines l JOIN defective_disposals d ON d.id = l.disposal_id "
                           "WHERE l.segment_id=? AND l.id > ? AND d.reverses_id IS NULL AND NOT EXISTS "
                           "(SELECT 1 FROM defective_disposals x WHERE x.reverses_id = d.id)",
                           (ln[1], ln[0])).fetchone():
                raise DefectiveError(f"القطعة {ln[1]}: جرى عليها تصرف بعد المستند؛ اعكسه أولًا")
            if ln[5] and con.execute("SELECT status FROM defective_stock WHERE id=?", (ln[1],)).fetchone()[0] != ln[6]:
                raise DefectiveError(f"القطعة {ln[1]}: تغيّرت حالتها بعد المستند")
        amount = head[4]
        if head[0] == "repair":
            original = con.execute("SELECT entry_id FROM defective_disposals WHERE id=?", (disposal_id,)).fetchone()[0]
            mirrored = [(a, c, d) for a, d, c in con.execute(
                "SELECT account_code, debit, credit FROM journal_lines WHERE entry_id=? ORDER BY line_no",
                (original,))]
        elif head[0] == "scrap_loss":
            mirrored = [("1430", amount, 0), (SCRAP_ACCOUNT, 0, amount)] if amount else []
        else:
            mirrored = [(a, c, d) for a, d, c in _value_entry(head[0], amount)] if amount else []
        new_id, number = _insert_header(con, by, head[0], key, h, day, reason, head[2], amount, disposal_id,
                                        f"عكس {head[5]}", mirrored)
        if head[0] == "repair":
            reversal_entry = con.execute("SELECT entry_id FROM defective_disposals WHERE id=?", (new_id,)).fetchone()[0]
            try:
                stock_adjustments.unlink_gains(con, by, key=f"{key}:repair", digest=h, day=day, reason=reason,
                                               entry_id=original, reversal_entry_id=reversal_entry)
            except stock_adjustments.StockAdjustError as e:
                raise DefectiveError(str(e)) from e
        for ln in lines:
            con.execute("INSERT INTO defective_disposal_lines (disposal_id, segment_id, unit_from, qty, amount, "
                        "status_from, status_to, carried, hist) VALUES (?,?,?,?,?,?,?,?,?)",
                        (new_id, ln[1], ln[2], ln[3], ln[4], ln[6], ln[5], ln[7], ln[8]))
            if head[0] in ("scrap_loss", "repair"):
                con.execute("UPDATE defective_stock SET qty_remaining = qty_remaining + ?, carried_remaining = "
                            "carried_remaining + ? WHERE id=?", (ln[3], ln[7], ln[1]))
                continue
            seg = con.execute("SELECT base_in, qty_in, qty_remaining FROM defective_stock WHERE id=?",
                              (ln[1],)).fetchone()
            if ln[5]:
                con.execute("UPDATE defective_stock SET status=? WHERE id=?", (ln[5], ln[1]))
            else:
                now = defective.replay(seg[0], seg[1], inventory_defective.events(con, ln[1]))
                con.execute("UPDATE defective_stock SET carried_remaining=? WHERE id=?",
                            (sum(now[seg[1] - seg[2]:]), ln[1]))
        audit(con, by, "inventory.defective.reverse", "defective_disposal", new_id, f"{number} يعكس {head[5]}")
    return Disposal(new_id, number, False)


def authorize(con, by) -> None:
    """Permission and commercial gate for documents that move defective units out (supplier return)."""
    users.require(con, by, "inventory.defective.dispose", DefectiveError)
    if settings.get(con, inventory_writedowns.ENABLED_KEY, "0") != "1":
        raise DefectiveError("تصرفات المخزون المعيب غير مفعّلة تجاريًا بعد")


def take_values(con, segment_id: int, qty: int, day: str) -> tuple[int, int, int]:
    """Carried and historical value of the next `qty` units of a segment, and the unit index they start at."""
    seg = _segment(con, segment_id)
    if type(qty) is not int or not 0 < qty <= seg[2]:
        raise DefectiveError(f"القطعة {segment_id}: الكمية المتاحة {seg[2]}")
    if day < seg[6] or day < _last_date(con, segment_id):
        raise DefectiveError(f"القطعة {segment_id}: التاريخ قبل دخولها أو قبل آخر تصرف عليها")
    done = seg[1] - seg[2]
    values = defective.replay(seg[3], seg[1], inventory_defective.events(con, segment_id))
    hist_in = con.execute("SELECT hist_in FROM defective_stock WHERE id=?", (segment_id,)).fetchone()[0]
    hist = defective.cumulative(hist_in, seg[1], done + qty) - defective.cumulative(hist_in, seg[1], done)
    return sum(values[done:done + qty]), hist, done


def record_move(con, by, *, kind: str, key: str, h: str, day: str, reason: str, reference: str, entry_id: int | None,
                purchase_return_id: int | None, reverses_id: int | None, rows: list, restore: bool) -> int:
    """Writes header and lines for units leaving or returning; rows are (segment, from, qty, ...)."""
    amount = 0
    if entry_id:
        amount = con.execute("SELECT coalesce(sum(debit), 0) FROM journal_lines WHERE entry_id=?",
                             (entry_id,)).fetchone()[0]
    new_id, _ = _insert_header(con, by, kind, key, h, day, reason, reference, amount, reverses_id, "", [],
                               entry_id, purchase_return_id)
    sign = 1 if restore else -1
    for segment_id, first, qty, carried, hist, line_id in rows:
        con.execute("INSERT INTO defective_disposal_lines (disposal_id, segment_id, unit_from, qty, carried, hist, "
                    "purchase_return_line_id) VALUES (?,?,?,?,?,?,?)",
                    (new_id, segment_id, first, qty, carried, hist, line_id))
        con.execute("UPDATE defective_stock SET qty_remaining = qty_remaining + ?, carried_remaining = "
                    "carried_remaining + ? WHERE id=?", (sign * qty, sign * carried, segment_id))
    return new_id


def scrap_loss(con: sqlite3.Connection, by, *, request_key: str, lines: list[ScrapIn], disposal_date: str,
               reason: str, reference: str) -> Disposal:
    """Writes off classified units at carried value (Dr 5290 / Cr 1430); gated by a setting."""
    key, reason, reference, day = _common(con, by, "inventory.defective.dispose", request_key, reason, reference,
                                          disposal_date)
    if settings.get(con, SCRAP_KEY, "0") != "1":
        raise DefectiveError("شطب المعيب مغلق حتى يعتمد المحاسب أثره الضريبي")
    if not lines or len({x.segment_id for x in lines}) != len(lines):
        raise DefectiveError("اختر قطعًا غير مكررة")
    h = _digest("scrap_loss", day, reason, reference, [[x.segment_id, x.qty] for x in lines])
    with transaction(con):
        if (old := _replayed(con, key, h)):
            return old
        rows = []
        for x in lines:
            if _segment(con, x.segment_id)[5] == "pending":
                raise DefectiveError(f"القطعة {x.segment_id}: بانتظار الفحص؛ صنِّفها قبل الشطب")
            carried, hist, first = take_values(con, x.segment_id, x.qty, day)
            rows.append((x.segment_id, first, x.qty, carried, hist, None))
        total = sum(r[3] for r in rows)
        entry = [(SCRAP_ACCOUNT, total, 0), ("1430", 0, total)] if total else []
        new_id, number = _insert_header(con, by, "scrap_loss", key, h, day, reason, reference, total, None,
                                        "شطب معيب", entry)
        for segment_id, first, qty, carried, hist, _ in rows:
            con.execute("INSERT INTO defective_disposal_lines (disposal_id, segment_id, unit_from, qty, carried, hist) "
                        "VALUES (?,?,?,?,?,?)", (new_id, segment_id, first, qty, carried, hist))
            con.execute("UPDATE defective_stock SET qty_remaining = qty_remaining - ?, carried_remaining = "
                        "carried_remaining - ? WHERE id=?", (qty, carried, segment_id))
        audit(con, by, "inventory.defective.scrap_loss", "defective_disposal", new_id, f"{number} · {total}")
    return Disposal(new_id, number, False)


def has_later(con, segment_id: int, line_id: int) -> bool:
    """True when an active operation on the segment came after the given disposal line."""
    return bool(con.execute(
        "SELECT 1 FROM defective_disposal_lines l JOIN defective_disposals d ON d.id = l.disposal_id "
        "WHERE l.segment_id=? AND l.id > ? AND d.reverses_id IS NULL AND NOT EXISTS "
        "(SELECT 1 FROM defective_disposals x WHERE x.reverses_id = d.id)", (segment_id, line_id)).fetchone())


def sell_in_tx(con, by, *, key: str, h: str, day: str, sale_id: int, number: str, rows: list, cogs: dict) -> int:
    """Records the defective units of a sale and posts their cost (Dr cost of sales / Cr 1430) once."""
    total = sum(r[3] for r in rows)
    entry = ([(acc, v, 0) for acc, v in sorted(cogs.items()) if v] + [("1430", 0, total)]) if total else []
    new_id, _ = _insert_header(con, by, "sell", key, h, day, f"بيع معيب {number}", number, total, None,
                               f"تكلفة بيع معيب {number}", entry, sale_id=sale_id)
    for segment_id, first, qty, carried, hist, sale_line_id in rows:
        con.execute("INSERT INTO defective_disposal_lines (disposal_id, segment_id, unit_from, qty, carried, hist, "
                    "sale_line_id) VALUES (?,?,?,?,?,?,?)", (new_id, segment_id, first, qty, carried, hist,
                                                              sale_line_id))
        con.execute("UPDATE defective_stock SET qty_remaining = qty_remaining - ?, carried_remaining = "
                    "carried_remaining - ? WHERE id=?", (qty, carried, segment_id))
    return new_id


def sellable(con, segment_id: int, declared: bool, notes: str | None) -> None:
    """Refuses segments not cleared for sale: pending ones, and safety ones without a scrap declaration."""
    status = _segment(con, segment_id)[5]
    if status == "pending":
        raise DefectiveError(f"القطعة {segment_id}: بانتظار الفحص؛ صنِّفها قبل البيع")
    if status == "safety" and not (declared and SAFETY_NOTE in (notes or "")):
        raise DefectiveError(f"القطعة {segment_id}: فئة السلامة تُباع خردة فقط بإقرار وملاحظة «{SAFETY_NOTE}»")


def repair_quote(con, x: RepairIn, day: str) -> tuple[int, int, int, int]:
    """(carried, historical, first unit, value kept) for a repair line; refuses what repair() refuses."""
    if _segment(con, x.segment_id)[5] != "cosmetic":
        raise DefectiveError(f"القطعة {x.segment_id}: الإصلاح لفئة التجميلي فقط")
    carried, hist, first = take_values(con, x.segment_id, x.qty, day)
    if type(x.nrv) is not int or x.nrv <= 0:
        raise DefectiveError("صافي القيمة القابلة للتحقق بعد الإصلاح عدد صحيح موجب بالقرش")
    value = min(carried, x.nrv)
    if value <= 0:
        raise DefectiveError(f"القطعة {x.segment_id}: لا قيمة دفترية للإصلاح")
    return carried, hist, first, value


def repair(con: sqlite3.Connection, by, *, request_key: str, lines: list[RepairIn], disposal_date: str,
           reason: str, reference: str) -> Disposal:
    """Moves cosmetic units back to sellable stock at min(carried, NRV); repair cost stays an expense."""
    key, reason, reference, day = _common(con, by, "inventory.defective.dispose", request_key, reason, reference,
                                          disposal_date)
    if not lines or len({x.segment_id for x in lines}) != len(lines):
        raise DefectiveError("اختر قطعًا غير مكررة")
    if any(type(x.nrv) is not int or x.nrv <= 0 for x in lines):
        raise DefectiveError("صافي القيمة القابلة للتحقق بعد الإصلاح عدد صحيح موجب بالقرش")
    h = _digest("repair", day, reason, reference, [[x.segment_id, x.qty, x.nrv] for x in lines])
    with transaction(con):
        if (old := _replayed(con, key, h)):
            return old
        rows, priced, kept, cut = [], [], 0, 0
        for x in lines:
            carried, hist, first, value = repair_quote(con, x, day)
            item_id, lot_id = con.execute("SELECT item_id, lot_id FROM defective_stock WHERE id=?",
                                          (x.segment_id,)).fetchone()
            dot = con.execute("SELECT dot FROM stock_lots WHERE id=?", (lot_id,)).fetchone()[0] if lot_id else None
            priced.append(stock_adjustments.Priced(stock_adjustments.AdjustLine(item_id, "gain", x.qty), value,
                                                   "manual", lot_id, max(1, value // x.qty), (), {}, dot))
            rows.append((x.segment_id, first, x.qty, carried, hist))
            kept += value
            cut += carried - value
        total = kept + cut
        entry = [("1410", kept, 0)] + ([(inventory_writedowns.LOSS, cut, 0)] if cut else []) + [("1430", 0, total)]
        new_id, number = _insert_header(con, by, "repair", key, h, day, reason, reference, total, None,
                                        "إصلاح معيب", entry)
        entry_id = con.execute("SELECT entry_id FROM defective_disposals WHERE id=?", (new_id,)).fetchone()[0]
        stock_adjustments.link_gains(con, by, key=f"{key}:repair", digest=h, day=day, reason=reason,
                                     entry_id=entry_id, priced=priced)
        for segment_id, first, qty, carried, hist in rows:
            con.execute("INSERT INTO defective_disposal_lines (disposal_id, segment_id, unit_from, qty, carried, hist) "
                        "VALUES (?,?,?,?,?,?)", (new_id, segment_id, first, qty, carried, hist))
            con.execute("UPDATE defective_stock SET qty_remaining = qty_remaining - ?, carried_remaining = "
                        "carried_remaining - ? WHERE id=?", (qty, carried, segment_id))
        audit(con, by, "inventory.defective.repair", "defective_disposal", new_id, f"{number} · {total}")
    return Disposal(new_id, number, False)
