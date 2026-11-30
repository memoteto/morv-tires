"""Defective-stock segments (account 1430): recording on return and reconciliation checks."""
import sqlite3

from morv.core import defective
from morv.infra import inventory, ledger

ACCOUNT = "1430"


def record_in_tx(con: sqlite3.Connection, return_line_id: int, item_id: int, day: str,
                 layer_parts: list, lot_parts: list) -> None:
    if not inventory.has_table(con, "defective_stock"):
        return                                              # schemas before 0049 keep the old behaviour
    for no, seg in enumerate(defective.segments(layer_parts, lot_parts), start=1):
        con.execute("INSERT INTO defective_stock (return_line_id, segment_no, item_id, layer_id, lot_id, qty_in, "
                    "qty_remaining, hist_in, base_in, carried_remaining, received_date) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (return_line_id, no, item_id, seg.layer_id, seg.lot_id, seg.qty, seg.qty, seg.hist, seg.base,
                     seg.base, day))


def reconcile(con: sqlite3.Connection) -> list:
    if not inventory.has_table(con, "defective_stock"):
        return []
    q = con.execute
    bad = []
    for r in q("SELECT l.id, l.qty, l.cost, l.writedown_released, coalesce(sum(s.qty_in), 0), "
               "coalesce(sum(s.hist_in), 0), coalesce(sum(s.base_in), 0), count(s.id) FROM sale_return_lines l "
               "LEFT JOIN defective_stock s ON s.return_line_id = l.id WHERE l.condition = 'defective' "
               "GROUP BY l.id"):
        if not r[7]:
            if r[2]:
                bad.append(f"سطر مرتجع معيب {r[0]}: لم يُرحَّل إلى سجل المعيب")
        elif (r[4], r[5], r[6]) != (r[1], r[2], r[2] - r[3]):
            bad.append(f"سطر مرتجع معيب {r[0]}: القطع لا تطابق الكمية والتكلفة والقيمة الدفترية")
    for r in q("SELECT id FROM defective_stock WHERE qty_remaining = 0 AND carried_remaining <> 0"):
        bad.append(f"قطعة معيب {r[0]}: كمية صفر بقيمة دفترية")
    book = ledger.account_balance(con, ACCOUNT)
    carried = q("SELECT coalesce(sum(carried_remaining), 0) FROM defective_stock").fetchone()[0]
    if book != carried:
        bad.append(f"حساب المعيب {ACCOUNT} = {book} ≠ مجموع قيم قطع المعيب {carried}")
    return bad
