"""One-shot backfill of old defective returns into segments; apply needs owner approval."""
import sqlite3
from dataclasses import dataclass, field

from morv.core import costing, defective, inventory_nrv
from morv.infra import inventory, inventory_defective, ledger, sale_returns
from morv.infra.db.connection import transaction
from morv.infra.users import audit, require


class BackfillError(ValueError):
    """The backfill was refused; nothing was written."""


@dataclass
class Plan:
    lines: list = field(default_factory=list)       # (return_line_id, item_id, day, layer_parts, lot_parts)
    hist: int = 0
    released: int = 0
    carried: int = 0
    book: int = 0
    problems: list = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return not self.problems


def plan(con: sqlite3.Connection) -> Plan:
    out = Plan()
    if not inventory.has_table(con, "defective_stock"):
        out.problems.append("جدول سجل المعيب غير موجود؛ رقِّ قاعدة البيانات أولًا")
        return out
    done = con.execute("SELECT coalesce(sum(carried_remaining), 0) FROM defective_stock").fetchone()[0]
    out.book = ledger.account_balance(con, inventory_defective.ACCOUNT)
    for row in con.execute(
            "SELECT l.id, l.sale_line_id, l.qty, l.cost, l.writedown_released, r.sale_id, r.return_date, sl.item_id "
            "FROM sale_return_lines l JOIN sale_returns r ON r.id = l.return_id "
            "JOIN sale_lines sl ON sl.id = l.sale_line_id WHERE l.condition = 'defective' AND NOT EXISTS "
            "(SELECT 1 FROM defective_stock s WHERE s.return_line_id = l.id) ORDER BY l.id").fetchall():
        line_id, sale_line, qty, cost, released, sale_id, day, item_id = row
        already = con.execute("SELECT coalesce(sum(qty), 0) FROM sale_return_lines WHERE sale_line_id=? AND id<?",
                              (sale_line, line_id)).fetchone()[0]
        try:
            layers, lots = sale_returns._issue_parts(con, sale_id, sale_line)
            layer_parts = inventory_nrv.return_parts(layers, already, qty)
            lot_parts = costing.take_units(lots, already, qty)
            defective.segments(layer_parts, lot_parts)
        except (sale_returns.ReturnError, costing.InsufficientStock, ValueError) as e:
            out.problems.append(f"سطر مرتجع {line_id}: {e}")
            continue
        r = sum(p[3] for p in layer_parts)
        if sum(p[2] for p in layer_parts) != cost:
            out.problems.append(f"سطر مرتجع {line_id}: تكلفة الأجزاء لا تطابق تكلفة السطر")
        if r:
            out.problems.append(f"سطر مرتجع {line_id}: انخفاض محرَّر {r} عند البيع؛ يلزم قيد تصحيح بقرار المحاسب")
        out.lines.append((line_id, item_id, day, layer_parts, lot_parts))
        out.hist += cost
        out.released += r
        out.carried += cost - r
    if out.carried + done != out.book:
        out.problems.append(f"مجموع القيم الدفترية {out.carried + done} ≠ رصيد المعيب في الدفتر {out.book}")
    return out


def apply(con: sqlite3.Connection, by) -> int:
    """Write segments for every old defective line, all pending; refuses unless the plan is exact."""
    require(con, by, "inventory.defective.backfill")
    with transaction(con):
        p = plan(con)
        if not p.ready:
            raise BackfillError("؛ ".join(p.problems))
        for line_id, item_id, day, layer_parts, lot_parts in p.lines:
            inventory_defective.record_in_tx(con, line_id, item_id, day, layer_parts, lot_parts)
        audit(con, by, "inventory.defective.backfill", "defective_stock", None, f"{len(p.lines)} · {p.carried}")
    return len(p.lines)
