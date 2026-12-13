"""Read-only views of posted purchase invoices."""
from dataclasses import dataclass

from morv.core.text import norm_ar


@dataclass(frozen=True)
class InvoiceLine:
    line_no: int
    item_name: str
    item_code: str
    dot: str | None
    qty: int
    unit_cost: int
    line_total: int
    line_discount: int
    invoice_share: int
    freight_share: int
    net_total: int
    tax_amount: int = 0


@dataclass(frozen=True)
class InvoiceView:
    id: int
    number: str
    supplier_id: int
    supplier_name: str
    supplier_invoice_no: str
    invoice_date: str
    received_date: str
    total: int
    notes: str
    returned: int
    freight_amount: int
    freight_basis: str
    invoice_discount: int
    lines: list
    tax_total: int = 0
    prices_tax_inclusive: bool = False


def list_invoices(con, query: str = "", limit: int = 300, offset: int = 0) -> list[tuple]:
    q = (query or "").strip()
    where, params = "", []
    if q:
        where = " WHERE (p.number LIKE ? OR s.name_norm LIKE ? OR p.supplier_invoice_no LIKE ?)"
        params = [f"%{q}%", f"%{norm_ar(q)}%", f"%{q}%"]
    sql = ("SELECT p.id, p.number, s.name, p.supplier_invoice_no, p.invoice_date, p.total, "
           "(SELECT coalesce(sum(CASE WHEN r.kind = 'return' THEN rl.value ELSE -rl.value END), 0) "
           "FROM purchase_return_lines rl JOIN purchase_returns r ON r.id = rl.return_id "
           "JOIN purchase_lines pl ON pl.id = rl.purchase_line_id WHERE pl.invoice_id = p.id) "
           "FROM purchase_invoices p JOIN suppliers s ON s.id = p.supplier_id" + where +
           " ORDER BY p.id DESC LIMIT ? OFFSET ?")
    return con.execute(sql, (*params, limit, offset)).fetchall()


def count(con) -> int:
    return con.execute("SELECT count(*) FROM purchase_invoices").fetchone()[0]


def get_invoice(con, invoice_id: int) -> InvoiceView:
    h = con.execute(
        "SELECT p.id, p.number, p.supplier_id, s.name, p.supplier_invoice_no, p.invoice_date, p.received_date, "
        "p.total, p.notes, "
        "(SELECT coalesce(sum(CASE WHEN r.kind = 'return' THEN rl.value ELSE -rl.value END), 0) "
           "FROM purchase_return_lines rl JOIN purchase_returns r ON r.id = rl.return_id "
           "JOIN purchase_lines pl ON pl.id = rl.purchase_line_id WHERE pl.invoice_id = p.id), "
        "p.freight_amount, p.freight_basis, p.invoice_discount, p.tax_total, p.prices_tax_inclusive "
        "FROM purchase_invoices p JOIN suppliers s ON s.id = p.supplier_id WHERE p.id = ?", (invoice_id,)).fetchone()
    if not h:
        raise KeyError(invoice_id)
    lines = [InvoiceLine(*r) for r in con.execute(
        "SELECT l.line_no, i.name, i.code, l.dot, l.qty, l.unit_cost, l.line_total, "
        "l.line_discount, l.invoice_share, l.freight_share, l.net_total, l.tax_amount "
        "FROM purchase_lines l JOIN items i ON i.id = l.item_id WHERE l.invoice_id = ? ORDER BY l.line_no",
        (invoice_id,))]
    return InvoiceView(h[0], h[1], h[2], h[3], h[4], h[5], h[6], h[7], h[8] or "",
                       h[9], h[10], h[11], h[12], lines, h[13], bool(h[14]))


def supplier_totals(con, supplier_id: int) -> tuple[int, int]:
    return tuple(con.execute("SELECT count(*), coalesce(sum(total), 0) FROM purchase_invoices WHERE supplier_id = ?",
                             (supplier_id,)).fetchone())


def invoice_document(con, identity, *, include_returns=False):
    from morv.infra import reports

    inv = get_invoice(con, identity)
    if inv.returned and not include_returns:
        raise ValueError("للفاتورة مرتجعات؛ اختر بيان المرتجع أو كشف حساب المورد")
    # No FIFO, allocated economic cost, deductible VAT or internal notes.
    payable, = con.execute("SELECT coalesce(sum(l.credit-l.debit),0) FROM purchase_invoices p "
                    "JOIN journal_entries e ON e.id=p.journal_entry_id AND e.status='posted' "
                    "JOIN journal_lines l ON l.entry_id=e.id AND l.account_code='2110' WHERE p.id=?", (identity,)).fetchone()
    if payable != inv.total or not inv.lines:
        raise ValueError("قيمة الفاتورة لا تطابق القيد المرحّل")
    rows = [("line", (ln.item_name, ln.dot or "", str(ln.qty), ln.unit_cost, ln.line_discount))
            for ln in inv.lines]
    rows += [("total", ("إجمالي الأصناف قبل الخصم", "", "", None, sum(ln.line_total for ln in inv.lines))),
             ("total", ("خصم الأصناف", "", "", None, sum(ln.line_discount for ln in inv.lines))),
             ("total", ("خصم الفاتورة", "", "", None, inv.invoice_discount)),
             ("total", ("الشحن المثبت", "", "", None, inv.freight_amount)),
             ("total", ("ضريبة الفاتورة", "", "", None, inv.tax_total)),
             ("grand", ("إجمالي المستند المرحّل", "", "", None, payable))]
    if inv.returned:
        rows += [("total", ("إجمالي المرتجعات المثبتة", "", "", None, inv.returned)),
                 ("grand", ("الصافي بعد المرتجعات", "", "", None, inv.total - inv.returned))]
    table = reports.Table("email_purchase", f"بيان فاتورة شراء {inv.number}",
                   f"{inv.supplier_name} · مرجع المورد {inv.supplier_invoice_no} · {inv.invoice_date}"
                   f" · الاستلام {inv.received_date} · "
                   + ("الأسعار شاملة الضريبة" if inv.prices_tax_inclusive else "الأسعار غير شاملة الضريبة")
                   + " · ليس فاتورة ضريبية صادرة من المحل",
                   ("الصنف / البيان", "DOT", "الكمية", "سعر الوحدة", "المبلغ / الخصم"),
                   (reports.TEXT, reports.CODE, reports.CODE, reports.MONEY, reports.MONEY), tuple(rows))
    return inv.supplier_id, inv.number, table
