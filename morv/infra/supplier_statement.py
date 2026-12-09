"""Supplier statement from posted 2110 entries and their owning documents."""
from dataclasses import dataclass

from morv.infra import ledger
from morv.infra.customer_statement import summarize

TEXTS = {
    "purchase_invoice": "فاتورة شراء",
    "purchase_return": "مرتجع مورد",
    "purchase_return_reversal": "عكس مرتجع مورد",
    "supplier_payment": "سداد مورد",
    "payment_reversal": "عكس سداد مورد",
    "supplier_direct": "سداد مورد مباشر",
    "supplier_direct_reversal": "عكس سداد مورد مباشر",
    "opening_balance": "رصيد افتتاحي",
    "opening_reversal": "عكس رصيد افتتاحي",
}
_MOVES = (
    "SELECT e.entry_date,l.debit,l.credit,CASE "
    "WHEN r.kind='reversal' THEN 'purchase_return_reversal' "
    "WHEN m.kind='reversal' THEN 'payment_reversal' "
    "WHEN m.kind='supplier_payment' THEN 'supplier_payment' "
    "WHEN pf.kind='supplier_direct' THEN 'supplier_direct' "
    "WHEN pf.kind='reversal' THEN 'supplier_direct_reversal' "
    "WHEN ob.kind='reversal' THEN 'opening_reversal' ELSE e.source_type END,e.source_id,"
    "coalesce(p.number,r.number,m.number,pf.number,ob.number,e.source_type || '#' || e.source_id),"
    "coalesce(p.supplier_id,r.supplier_id,m.supplier_id,pf.supplier_id,ol.supplier_id) "
    "FROM journal_lines l JOIN journal_entries e ON e.id=l.entry_id "
    "LEFT JOIN purchase_invoices p ON e.source_type='purchase_invoice' AND p.journal_entry_id=e.id "
    "LEFT JOIN purchase_returns r ON e.source_type='purchase_return' AND r.journal_entry_id=e.id "
    "LEFT JOIN treasury_movements m ON e.source_type='treasury_movement' AND m.journal_entry_id=e.id "
    "LEFT JOIN personal_funding_documents pf ON e.source_type='personal_funding' AND pf.journal_entry_id=e.id "
    "LEFT JOIN opening_balance_lines ol ON e.source_type='opening_balance' AND ol.journal_entry_id=e.id "
    "LEFT JOIN opening_balances ob ON ob.id=ol.opening_id "
    "WHERE l.account_code='2110' AND e.status='posted' AND e.entry_date<=? "
    "ORDER BY e.entry_date,e.id,l.line_no")


def balances_as_of(con, end: str) -> dict[int | None, int]:
    """Group posted control-account movements by supplier, retaining unmapped entries."""
    return dict(con.execute(
        "WITH moves(day,debit,credit,kind,source_id,doc,party_id) AS (" + _MOVES + ") "
        "SELECT party_id,sum(credit-debit) FROM moves GROUP BY party_id", (end,)))


@dataclass(frozen=True)
class SupplierStatement:
    supplier_id: int
    supplier_name: str
    date_from: str
    date_to: str
    opening: int
    debit_total: int
    credit_total: int
    closing: int
    rows: tuple


def statement(con, supplier_id: int, date_from: str, date_to: str) -> SupplierStatement:
    head = con.execute("SELECT name FROM suppliers WHERE id=?", (supplier_id,)).fetchone()
    if head is None:
        raise LookupError("المورد غير موجود")
    start = ledger.valid_date(date_from, "تاريخ البداية")
    end = ledger.valid_date(date_to, "تاريخ النهاية")
    if start > end:
        raise ledger.LedgerError("تاريخ البداية بعد تاريخ النهاية")
    moves = list(con.execute(_MOVES, (end,)))
    if any(row[6] is None for row in moves):
        raise ledger.LedgerError("توجد حركات في حساب الموردين غير مرتبطة بمورد؛ راجع الدفتر")
    return SupplierStatement(supplier_id, head[0], start, end,
                             *summarize(moves, supplier_id, start, end, TEXTS, sign=-1))
