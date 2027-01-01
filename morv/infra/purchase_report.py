"""Purchase-side report data: return documents, supplier volumes and tax-exclusive item prices."""
import sqlite3
from collections import Counter
from dataclasses import dataclass

GROUP_CHOICES = (("supplier", "حسب المورد ثم الصنف"), ("item", "حسب الصنف"), ("brand", "حسب الماركة"))
NO_BRAND = "بلا ماركة"
# Reversals carry the original reason and count negatively, dated by their own posting entry.
_SIGN = "CASE r.kind WHEN 'reversal' THEN -1 ELSE 1 END"


def supplier_labels(con: sqlite3.Connection) -> dict[int, str]:
    """Supplier id -> display name; suppliers sharing a name get their unique mobile appended."""
    rows = con.execute("SELECT id, name, mobile FROM suppliers").fetchall()
    counts = Counter(name for _i, name, _m in rows)
    labels = {sid: f"{name} · {mobile}" if counts[name] > 1 else name for sid, name, mobile in rows}
    used = Counter(labels.values())
    # A generated label must never equal a real name or another label; the id then makes it unique.
    return {sid: f"{labels[sid]} · #{sid}" if counts[name] > 1 and (used[labels[sid]] > 1 or counts[labels[sid]])
            else labels[sid] for sid, name, _m in rows}


@dataclass(frozen=True)
class ReturnDoc:
    number: str
    day: str
    supplier_id: int
    supplier: str
    reversal: bool
    reason: str
    qty: int
    settlement: int
    book: int


def return_docs(con: sqlite3.Connection, start: str, end: str) -> list[ReturnDoc]:
    """Supplier return and reversal documents posted in the range, signed so reversals subtract."""
    labels = supplier_labels(con)
    return [ReturnDoc(no, day, sid, labels[sid], kind == "reversal", reason, sign * qty, sign * settle, sign * book)
            for no, day, sid, kind, reason, qty, settle, book, sign in con.execute(
                "SELECT r.number, e.entry_date, s.id, r.kind, coalesce(o.reason, r.reason), "
                "coalesce(q.qty, 0), r.settlement_amount, r.total, " + _SIGN + " "
                "FROM purchase_returns r JOIN journal_entries e ON e.id = r.journal_entry_id "
                "JOIN suppliers s ON s.id = r.supplier_id LEFT JOIN purchase_returns o ON o.id = r.reverses_id "
                "LEFT JOIN (SELECT return_id, sum(qty) AS qty FROM purchase_return_lines GROUP BY return_id) q "
                "ON q.return_id = r.id WHERE e.status = 'posted' AND e.entry_date BETWEEN ? AND ? "
                "ORDER BY e.entry_date, r.id", (start, end))]


def earlier_invoice_qty(con: sqlite3.Connection, start: str, end: str) -> dict[int, int]:
    """Net returned units per supplier whose purchase invoice was posted before the range started."""
    return dict(con.execute(
        "SELECT r.supplier_id, sum(" + _SIGN + " * rl.qty) FROM purchase_returns r "
        "JOIN journal_entries e ON e.id = r.journal_entry_id JOIN purchase_return_lines rl ON rl.return_id = r.id "
        "JOIN purchase_lines pl ON pl.id = rl.purchase_line_id JOIN purchase_invoices p ON p.id = pl.invoice_id "
        "JOIN journal_entries pe ON pe.id = p.journal_entry_id "
        "WHERE e.status = 'posted' AND e.entry_date BETWEEN ? AND ? AND pe.entry_date < ? GROUP BY r.supplier_id",
        (start, end, start)))


def supplier_volumes(con: sqlite3.Connection, start: str, end: str) -> dict[int, tuple[str, int, int]]:
    """Supplier -> (name, invoice count, payable total) of invoices posted in the range."""
    labels = supplier_labels(con)
    return {sid: (labels[sid], n, total) for sid, n, total in con.execute(
        "SELECT s.id, count(*), sum(p.total) FROM purchase_invoices p "
        "JOIN journal_entries e ON e.id = p.journal_entry_id JOIN suppliers s ON s.id = p.supplier_id "
        "WHERE e.status = 'posted' AND e.entry_date BETWEEN ? AND ? GROUP BY s.id", (start, end))}


# Price basis: after discounts and with freight shares, never the VAT, so inclusive and exclusive invoices compare.
_BASIS = "pl.net_total - CASE p.prices_tax_inclusive WHEN 1 THEN pl.tax_amount ELSE 0 END"
_KEYS = {"supplier": "s.id, i.code, i.name", "item": "i.code, i.name",
         "brand": f"coalesce(nullif(trim(i.brand), ''), '{NO_BRAND}')"}


def invoice_units_sql(con) -> str:
    """Both price reports count corrections through the range end, including later reversals."""
    from morv.infra import quantity_corrections
    if not quantity_corrections.available(con):
        return "pl.qty"
    return ("pl.qty + coalesce((SELECT sum(CASE WHEN (c.kind='correction') = (c.direction='increase') "
            "THEN c.qty ELSE -c.qty END) FROM quantity_corrections c WHERE c.purchase_line_id=pl.id "
            "AND c.doc_type='purchase' AND c.posting_date<=:end), 0)")


def item_prices(con: sqlite3.Connection, start: str, end: str, group: str) -> dict[tuple, tuple[int, int, int]]:
    """Group key -> (units, payable total, tax-exclusive basis) of purchase lines posted in the range."""
    if group not in _KEYS:
        raise ValueError(group)
    keys = _KEYS[group]
    return {tuple(row[:-3]): tuple(row[-3:]) for row in con.execute(
        f"SELECT {keys}, sum({invoice_units_sql(con)}), sum(pl.net_total + CASE p.prices_tax_inclusive WHEN 0 THEN pl.tax_amount ELSE 0 END), "
        f"sum({_BASIS}) FROM purchase_invoices p "
        "JOIN journal_entries e ON e.id = p.journal_entry_id JOIN suppliers s ON s.id = p.supplier_id "
        "JOIN purchase_lines pl ON pl.invoice_id = p.id JOIN items i ON i.id = pl.item_id "
        f"WHERE e.status = 'posted' AND e.entry_date BETWEEN :start AND :end GROUP BY {keys} ORDER BY {keys}",
        {"start": start, "end": end})}
