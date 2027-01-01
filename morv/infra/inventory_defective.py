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


def events(con: sqlite3.Connection, segment_id: int) -> list:
    """Active impair/recover events of a segment as (kind, amount, from_unit); reversed pairs are skipped."""
    return [tuple(r) for r in con.execute(
        "SELECT d.kind, l.amount, l.unit_from FROM defective_disposal_lines l JOIN defective_disposals d "
        "ON d.id = l.disposal_id WHERE l.segment_id = ? AND d.kind IN ('impair', 'recover') AND d.reverses_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM defective_disposals x WHERE x.reverses_id = d.id) ORDER BY l.id", (segment_id,))]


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
    if inventory.has_column(con, "defective_disposal_lines", "sale_line_id"):
        for r in q("SELECT l.sale_line_id, sum(l.qty), sl.qty FROM defective_disposal_lines l JOIN sale_lines sl "
                   "ON sl.id = l.sale_line_id GROUP BY l.sale_line_id HAVING sum(l.qty) <> sl.qty"):
            bad.append(f"سطر بيع معيب {r[0]}: كمية التصرف {r[1]} لا تساوي كمية السطر {r[2]}")
    for r in q("SELECT id FROM defective_stock WHERE qty_remaining = 0 AND carried_remaining <> 0"):
        bad.append(f"قطعة معيب {r[0]}: كمية صفر بقيمة دفترية")
    if inventory.has_table(con, "defective_disposals"):
        for r in q("SELECT id, base_in, qty_in, qty_remaining, carried_remaining FROM defective_stock"):
            try:
                now = sum(defective.replay(r[1], r[2], events(con, r[0]))[r[2] - r[3]:])
            except ValueError:
                bad.append(f"قطعة معيب {r[0]}: أحداث الانخفاض والاسترداد غير صالحة")
                continue
            if now != r[4]:
                bad.append(f"قطعة معيب {r[0]}: القيمة الدفترية {r[4]} ≠ المعاد حسابها من الأحداث {now}")
        for r in q("SELECT s.id, s.qty_in, s.qty_remaining, coalesce(sum(l.qty), 0) FROM defective_stock s "
                   "LEFT JOIN (SELECT x.segment_id, x.qty FROM defective_disposal_lines x JOIN defective_disposals h "
                   "ON h.id = x.disposal_id WHERE h.kind IN ('sell', 'supplier_return', 'repair', 'scrap_loss') "
                   "AND h.reverses_id IS NULL AND NOT EXISTS (SELECT 1 FROM defective_disposals v "
                   "WHERE v.reverses_id = h.id)) l ON l.segment_id = s.id GROUP BY s.id "
                   "HAVING s.qty_in - coalesce(sum(l.qty), 0) <> s.qty_remaining"):
            bad.append(f"قطعة معيب {r[0]}: الكمية المتبقية {r[2]} ≠ الداخل {r[1]} ناقص الخارج {r[3]}")
        for r in q("SELECT d.id FROM defective_disposals d WHERE (SELECT coalesce(sum(debit), 0) FROM journal_lines "
                   "WHERE entry_id = d.entry_id) <> d.ledger_amount OR (d.kind IN ('impair', 'recover') AND "
                   "(SELECT coalesce(sum(amount), 0) FROM defective_disposal_lines WHERE disposal_id = d.id) "
                   "<> d.ledger_amount)"):
            bad.append(f"تصرف معيب {r[0]}: مبلغ القيد لا يطابق المستند")
    book = ledger.account_balance(con, ACCOUNT)
    carried = q("SELECT coalesce(sum(carried_remaining), 0) FROM defective_stock").fetchone()[0]
    if book != carried:
        bad.append(f"حساب المعيب {ACCOUNT} = {book} ≠ مجموع قيم قطع المعيب {carried}")
    return bad
