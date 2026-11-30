"""Defective-stock disposals: classify, impair, recover and reversals (1430 against 5150)."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from morv.core import defective
from morv.infra import inventory_defective, inventory_writedowns, ledger, settings, users
from morv.infra.db.connection import transaction
from morv.infra.users import audit

LOSS = inventory_writedowns.LOSS
TARGETS = ("cosmetic", "safety")


class DefectiveError(ValueError):
    pass


@dataclass(frozen=True)
class SegmentIn:
    segment_id: int
    amount: int = 0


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
                   reverses_id: int | None, memo: str, lines: list) -> tuple:
    new_id = con.execute("SELECT coalesce(max(id), 0) + 1 FROM defective_disposals").fetchone()[0]
    number = f"DD-{day[:4]}-{new_id:06d}"
    entry_id = None
    if amount:
        try:
            entry_id = ledger.post_entry(con, by, day, "defective_disposal", new_id, f"{memo} {number}", lines)
        except ledger.LedgerError as e:
            raise DefectiveError(str(e)) from e
    con.execute("INSERT INTO defective_disposals (id, number, kind, disposal_date, reference, reason, request_key, "
                "payload_hash, reverses_id, ledger_amount, entry_id, user_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (new_id, number, kind, day, reference, reason, key, h, reverses_id, amount, entry_id, by.id))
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
                                        "هبوط معيب" if kind == "impair" else "استرداد هبوط معيب",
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
        if not head or head[3] is not None or head[0] not in ("classify", "impair", "recover"):
            raise DefectiveError("يُعكس مستند تصنيف أو هبوط أو استرداد أصلي فقط")
        if con.execute("SELECT 1 FROM defective_disposals WHERE reverses_id=?", (disposal_id,)).fetchone():
            raise DefectiveError("المستند معكوس سابقًا")
        if day < head[1]:
            raise DefectiveError("تاريخ العكس قبل تاريخ المستند")
        lines = con.execute("SELECT id, segment_id, unit_from, qty, amount, status_from, status_to "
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
        mirrored = [(a, c, d) for a, d, c in _value_entry(head[0], amount)] if amount else []
        new_id, number = _insert_header(con, by, head[0], key, h, day, reason, head[2], amount, disposal_id,
                                        f"عكس {head[5]}", mirrored)
        for ln in lines:
            con.execute("INSERT INTO defective_disposal_lines (disposal_id, segment_id, unit_from, qty, amount, "
                        "status_from, status_to) VALUES (?,?,?,?,?,?,?)",
                        (new_id, ln[1], ln[2], ln[3], ln[4], ln[6], ln[5]))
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
