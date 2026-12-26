"""Manager-only correction of a lot's DOT code: audited, atomic, and never touching stock or money."""
import sqlite3

from morv.core import dot as dot_rules, item_kinds
from morv.infra.db.connection import transaction
from morv.infra.users import audit, is_active_manager


class LotDotError(Exception):
    pass


def correct(con: sqlite3.Connection, by, lot_id: int, new_dot: str, reason: str, *, expected_dot: str) -> str:
    """Replace the lot's DOT; expected_dot is what the manager saw, so a concurrent change is refused."""
    reason = (reason or "").strip()
    with transaction(con):
        if by is None or not is_active_manager(con, by):
            raise LotDotError("تصحيح رمز DOT للمدير فقط")
        row = con.execute("SELECT l.dot, l.ref_no, i.kind FROM stock_lots l JOIN items i ON i.id = l.item_id "
                          "WHERE l.id=?", (lot_id,)).fetchone()
        if row is None:
            raise LotDotError("الدفعة غير موجودة")
        current, ref, kind = row
        if not item_kinds.BY_KEY[kind].allows_dot or not current:
            raise LotDotError("هذه الدفعة بلا رمز DOT لتصحيحه")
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
        audit(con, by, "lot.dot_correct", "stock_lot", lot_id, f"{ref}: {current} ← {fixed} · {reason}")
        con.execute("UPDATE stock_lots SET dot=?, mfg_key=? WHERE id=?", (fixed, dot_rules.mfg_key(fixed), lot_id))
    return fixed
