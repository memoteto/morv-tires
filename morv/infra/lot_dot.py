"""Manager-only correction of a tyre lot DOT: recorded, audited, atomic, and never touching stock."""
import sqlite3
from dataclasses import dataclass

from morv.core import dot as dot_rules
from morv.infra.db.connection import transaction
from morv.infra.users import audit, is_active_manager


class LotDotError(Exception):
    pass


def correctable(con: sqlite3.Connection, lot_id: int) -> bool:
    """Only a tyre lot that carries a DOT code has one to correct."""
    row = con.execute("SELECT l.dot, i.kind FROM stock_lots l JOIN items i ON i.id = l.item_id WHERE l.id=?",
                      (lot_id,)).fetchone()
    return bool(row and row[0] and row[1] == "tire")


def correct(con: sqlite3.Connection, by, lot_id: int, new_dot: str, reason: str, *, expected_dot: str) -> str:
    """Replace the lot's DOT; expected_dot is what the manager saw, so a concurrent change is refused."""
    reason = (reason or "").strip()
    with transaction(con):
        if by is None or not is_active_manager(con, by):
            raise LotDotError("تصحيح رمز DOT للمدير فقط")
        row = con.execute("SELECT dot, ref_no FROM stock_lots WHERE id=?", (lot_id,)).fetchone()
        if row is None:
            raise LotDotError("الدفعة غير موجودة")
        current, ref = row
        if not correctable(con, lot_id):
            raise LotDotError("تصحيح DOT للإطارات التي لها رمز فقط")
        if current != expected_dot:
            raise LotDotError(f"تغيّر رمز الدفعة إلى {current}؛ أعد فتح التصحيح وراجع الرمز")
        if len(reason) < 3:
            raise LotDotError("اكتب سبب التصحيح (3 أحرف على الأقل)")
        if len(reason) > 300:
            raise LotDotError("سبب التصحيح أطول من 300 حرف")
        try:
            fixed = dot_rules.parse_dot(new_dot)
        except dot_rules.DotError as error:
            raise LotDotError(str(error)) from error
        if fixed == current:
            raise LotDotError("الرمز الجديد مطابق للرمز الحالي")
        con.execute("INSERT INTO stock_lot_dot_corrections (lot_id, old_dot, new_dot, reason, user_id) "
                    "VALUES (?,?,?,?,?)", (lot_id, current, fixed, reason, by.id))
        audit(con, by, "lot.dot_correct", "stock_lot", lot_id, f"{ref}: {current} ← {fixed} · {reason}")
        con.execute("UPDATE stock_lots SET dot=?, mfg_key=? WHERE id=?", (fixed, dot_rules.mfg_key(fixed), lot_id))
    return fixed


@dataclass(frozen=True)
class Correction:
    lot_id: int
    ref_no: str
    item_id: int
    at: str
    old_dot: str
    new_dot: str
    reason: str


def history(con: sqlite3.Connection, lot_id: int | None = None) -> list[Correction]:
    """Corrections oldest first, for one lot or all of them."""
    sql = ("SELECT c.lot_id, l.ref_no, l.item_id, c.at, c.old_dot, c.new_dot, c.reason "
           "FROM stock_lot_dot_corrections c JOIN stock_lots l ON l.id = c.lot_id")
    rows = con.execute(sql + (" WHERE c.lot_id=? ORDER BY c.id" if lot_id else " ORDER BY c.id"),
                       (lot_id,) if lot_id else ()).fetchall()
    return [Correction(*row) for row in rows]


class LaterCorrections:
    """Marks a DOT shown for a past moment when the lot's code was corrected after it."""

    def __init__(self, con: sqlite3.Connection):
        self.items = history(con)

    def note(self, ref_no: str, when: str) -> str:
        first = next((c for c in self.items if c.ref_no == ref_no and c.at >= when), None)
        return f" (صُحّح لاحقًا من {first.old_dot})" if first else ""

    def note_for_item(self, item_id: int, dot: str, when: str) -> str:
        for ref in dict.fromkeys(c.ref_no for c in self.items if c.item_id == item_id):
            if [c for c in self.items if c.ref_no == ref][-1].new_dot == dot and (note := self.note(ref, when)):
                return note
        return ""
